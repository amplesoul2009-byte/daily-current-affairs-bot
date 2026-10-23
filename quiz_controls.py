"""Controllable, group-scoped quiz runner for public_runtime.py.

Integration: `import quiz_controls` then `quiz_controls.install_quiz_handlers(app)`
inside run_public_bot(), before app.run_polling(). Existing PollAnswerHandler remains.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

import generator

logger = logging.getLogger(__name__)
ARCHIVE_DIR = Path(__import__('os').getenv("ARCHIVE_DIR", "data/archive"))
# Per-chat lock/state prevents duplicate runs in the same group. Independent groups can run separately.
_STATES: dict[str, dict] = {}
_STATES_LOCK = asyncio.Lock()


def _load_questions(kind: str) -> tuple[list[dict], str]:
    if kind == "current_affairs":
        day = datetime.now(generator.IST).date()
        path = ARCHIVE_DIR / f"{day.isoformat()}.json"
        if not path.is_file():
            raise RuntimeError(f"No current-affairs archive found for {day.isoformat()}.")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            bulletin = payload.get("bulletin", {})
            questions = bulletin.get("quiz", [])
        except (OSError, json.JSONDecodeError, AttributeError) as exc:
            raise RuntimeError("Today's current-affairs archive is unreadable or has an invalid structure.") from exc
        prepared = generator.prepare_quiz({"quiz": questions})
        if not prepared:
            raise RuntimeError("No validated current-affairs questions are available in today's archive.")
        # Unlike the legacy bulk publisher, a controlled run validates each item as it is sent.
        return prepared, f"Current Affairs — {day.isoformat()}"

    try:
        import grammar_engine
    except ImportError as exc:
        raise RuntimeError("English quiz support requires grammar_engine.py to be installed beside the bot.") from exc
    # Select the latest explicitly approved set from SQLite. Do not accidentally
    # pick a newer draft, rejected set, or already-published set.
    with closing(sqlite3.connect(str(grammar_engine.DB_PATH), timeout=30)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT * FROM grammar_sets WHERE status='approved' ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    if not row:
        raise RuntimeError("No approved English grammar set is available. Generate, review, and approve a set in the private admin bot first.")
    grammar_set = dict(row)
    try:
        grammar_questions = json.loads(grammar_set.pop("questions_json"))
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError("The approved English grammar set is unreadable. Nothing was started.") from exc
    questions = []
    for item in grammar_questions:
        if not isinstance(item, dict):
            continue
        q = dict(item)
        # Grammar engine stores the same Telegram-compatible four-option shape.
        q.setdefault("url", "https://t.me/")
        questions.append(q)
    if not questions:
        raise RuntimeError("The latest English grammar set contains no questions.")
    return questions, f"English Grammar — {grammar_set.get('quiz_date', 'latest set')}"


def _validate_one(question: dict, number: int) -> tuple[str, list[str], int]:
    text = generator.clean_text(question.get("question", ""))
    options = question.get("options")
    try:
        correct = int(question.get("correct_option_id", -1))
    except (TypeError, ValueError):
        correct = -1
    if not text or len(f"Q{number}. {text}") > 300:
        raise RuntimeError(f"Question {number} is empty or exceeds Telegram's 300-character limit.")
    if not isinstance(options, list) or len(options) != 4:
        raise RuntimeError(f"Question {number} must have exactly four options.")
    options = [generator.clean_text(x) for x in options]
    if any(not x or len(x) > 100 for x in options) or len(set(options)) != 4 or correct not in range(4):
        raise RuntimeError(f"Question {number} has invalid options or correct-answer index.")
    return text, options, correct


def _answer_count(poll_id: str) -> int:
    generator.init_score_db()
    with closing(sqlite3.connect(generator.SCORE_DB)) as db:
        row = db.execute("SELECT COUNT(*) FROM quiz_answers WHERE poll_id=?", (poll_id,)).fetchone()
    return int(row[0] or 0)


async def _say(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str) -> None:
    await context.bot.send_message(chat_id=chat_id, text=text, parse_mode="HTML", disable_web_page_preview=True)


async def _runner(app: Application, chat_id: int, state: dict) -> None:
    context = type("BotContext", (), {"bot": app.bot})()
    questions = state["questions"]
    kind = state["kind"]
    label = state["label"]
    quiz_id = state["quiz_id"]
    published = 0
    unanswered_streak = 0
    try:
        await _say(context, chat_id,
                   f"🪷 <b>{label}</b>\n📝 {len(questions)} questions\n"
                   "⏱ Poll timers follow each question's configured duration.\n"
                   "Commands: /quiz_stop, /quiz_resume, /quiz_cancel, /quiz_status")
        generator.init_score_db()
        with closing(sqlite3.connect(generator.SCORE_DB)) as db, db:
            db.execute("INSERT OR REPLACE INTO quiz_runs (quiz_id, created_at, expected_questions, group_ids, status, period, label) VALUES (?, ?, ?, ?, 'publishing', ?, ?)",
                       (quiz_id, datetime.now(generator.IST).isoformat(), len(questions), json.dumps([str(chat_id)]), "english" if kind == "english" else "current_affairs", label))
        for index, question in enumerate(questions, start=1):
            # Pause only between polls; resume continues with the next unsent question.
            await state["resume_event"].wait()
            if state["cancelled"]:
                break
            text, options, correct = _validate_one(question, index)
            explanation = str(question.get("explanation", ""))[:150]
            source = str(question.get("url", ""))
            if source.startswith(("https://", "http://")):
                explanation = (explanation + ("\nSource: " + source if source not in ("https://t.me/",) else ""))[:200]
            difficulty_timers = {"Easy": 10, "Moderate": 15, "Difficult": 20, "Advanced": 25}
            default_timer = 15 if kind == "current_affairs" else difficulty_timers.get(str(question.get("difficulty", "Moderate")).title(), 15)
            try:
                timer_seconds = int(question.get("time_limit_seconds", default_timer))
            except (TypeError, ValueError):
                timer_seconds = default_timer
            timer_seconds = max(5, min(timer_seconds, 600))
            sent = await app.bot.send_poll(
                chat_id=chat_id,
                question=f"Q{index}. {text}",
                options=options,
                type="quiz",
                correct_option_id=correct,
                is_anonymous=False,
                open_period=timer_seconds,
                explanation=explanation or None,
            )
            # Telegram Bot API send_poll returns Message.poll; register_poll accepts its dict form.
            poll_obj = sent.poll
            poll_record = {"poll": {"id": poll_obj.id}}
            generator.register_poll(poll_record, quiz_id, chat_id, index, text, correct, sent.message_id)
            published += 1
            state["current_question"] = index
            state["total_questions"] = len(questions)
            state["current_poll_id"] = poll_obj.id
            await asyncio.sleep(timer_seconds)
            try:
                await app.bot.stop_poll(chat_id=chat_id, message_id=sent.message_id)
            except Exception as exc:
                logger.debug("Poll %s was already closed: %s", poll_obj.id, str(exc)[:120])
            # Allow final PollAnswer updates to be handled before querying persisted answers.
            await asyncio.sleep(0.5)
            answers = await asyncio.to_thread(_answer_count, str(poll_obj.id))
            state["answered_last"] = answers
            if answers == 0:
                unanswered_streak += 1
            else:
                unanswered_streak = 0
            state["unanswered_streak"] = unanswered_streak
            if unanswered_streak >= 3:
                state["status"] = "auto_stopped"
                await _say(context, chat_id,
                           "⏹️ Quiz automatically stopped because three consecutive questions received no answers.\n"
                           f"Progress: {published}/{len(questions)} questions published.")
                break
            if index < len(questions) and not state["cancelled"]:
                await _say(context, chat_id, f"⏱️ <b>Q{index} closed.</b> Next question in 3 seconds…")
                await asyncio.sleep(3)
        if state["cancelled"]:
            final_status = "cancelled"
            await _say(context, chat_id, f"🛑 Quiz cancelled. Progress: {published}/{len(questions)} questions published.")
        elif state["status"] == "auto_stopped":
            final_status = "partial"
        elif published == len(questions):
            final_status = "completed"
            await _say(context, chat_id, f"✅ Quiz completed: {published} questions. Use /leaderboard_daily to view this group's scores.")
        else:
            final_status = "partial"
        with closing(sqlite3.connect(generator.SCORE_DB)) as db, db:
            db.execute("UPDATE quiz_runs SET status=? WHERE quiz_id=?", (final_status, quiz_id))
        state["status"] = final_status if state["status"] != "auto_stopped" else "auto_stopped"
    except asyncio.CancelledError:
        state["status"] = "cancelled"
        raise
    except Exception as exc:
        logger.exception("Controlled quiz failed in chat %s", chat_id)
        state["status"] = "error"
        state["error"] = str(exc)[:300]
        try:
            with closing(sqlite3.connect(generator.SCORE_DB)) as db, db:
                db.execute("UPDATE quiz_runs SET status='partial' WHERE quiz_id=?", (quiz_id,))
            await _say(context, chat_id, f"⚠️ Quiz stopped after {published} question(s): {str(exc)[:300]}")
        except Exception:
            logger.exception("Could not report controlled quiz failure")
    finally:
        state["finished_at"] = datetime.now(generator.IST).isoformat()



async def _is_group_admin(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int | None) -> bool:
    if user_id is None:
        return False
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        return getattr(member, "status", "") in ("administrator", "creator")
    except Exception as exc:
        logger.warning("Could not verify quiz command admin in %s: %s", chat_id, str(exc)[:160])
        return False


async def _quiz_start(update: Update, context: ContextTypes.DEFAULT_TYPE, forced_kind: str | None = None) -> None:
    chat, message = update.effective_chat, update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        if message:
            await message.reply_text("Use /quiz_start current_affairs or /quiz_start english inside an approved group.")
        return
    if message is None:
        return
    if not generator.is_group_approved(chat.id):
        await message.reply_text("🔒 This group is not approved. A group administrator must use /request_access first.")
        return
    user = update.effective_user
    if not await _is_group_admin(context, chat.id, user.id if user else None):
        await message.reply_text("⛔ Only a verified group administrator or creator can start a quiz.")
        return
    if forced_kind is not None:
        kind = forced_kind
    else:
        if len(context.args) != 1 or context.args[0].lower() not in {"current_affairs", "english"}:
            await message.reply_text("Usage: /quiz_start current_affairs OR /quiz_start english")
            return
        kind = context.args[0].lower()
    async with _STATES_LOCK:
        old = _STATES.get(str(chat.id))
        if old and old.get("task") and not old["task"].done():
            await message.reply_text("A quiz is already running or paused in this group. Use /quiz_status or /quiz_cancel first.")
            return
        try:
            questions, label = await asyncio.to_thread(_load_questions, kind)
        except Exception as exc:
            await message.reply_text(f"Cannot start quiz: {str(exc)[:500]}")
            return
        state = {"kind": kind, "label": label, "questions": questions, "quiz_id": datetime.now(generator.IST).strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:8],
                 "resume_event": asyncio.Event(), "cancelled": False, "status": "running", "current_question": 0,
                 "total_questions": len(questions), "unanswered_streak": 0, "answered_last": 0, "current_poll_id": None}
        state["resume_event"].set()
        _STATES[str(chat.id)] = state
        state["task"] = asyncio.create_task(_runner(context.application, chat.id, state), name=f"ph-quiz-{chat.id}")
    await message.reply_text(f"▶️ Starting {label} quiz with {len(questions)} questions.")


async def quiz_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _quiz_start(update, context)


async def grammar_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Start only the latest approved English grammar set in this group."""
    await _quiz_start(update, context, forced_kind="english")


async def _get_group_state(update: Update, context: ContextTypes.DEFAULT_TYPE, message) -> tuple[str, dict] | None:
    chat = update.effective_chat
    if not chat or chat.type not in ("group", "supergroup"):
        if message:
            await message.reply_text("Use this command inside the group where the quiz is running.")
        return None
    if not generator.is_group_approved(chat.id):
        if message:
            await message.reply_text("🔒 This group is not approved for quiz controls.")
        return None
    user = update.effective_user
    if not await _is_group_admin(context, chat.id, user.id if user else None):
        if message:
            await message.reply_text("⛔ Only a verified group administrator or creator can control this quiz.")
        return None
    state = _STATES.get(str(chat.id))
    if not state:
        if message:
            await message.reply_text("No quiz session is recorded in this bot process for this group.")
        return None
    return str(chat.id), state


async def quiz_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    found = await _get_group_state(update, context, message)
    if not found:
        return
    _, state = found
    if state["task"].done():
        await message.reply_text(f"Quiz is not running. Status: {state['status']}.")
        return
    state["resume_event"].clear()
    state["status"] = "paused"
    await message.reply_text("⏸️ Quiz paused. Use /quiz_resume to continue.")


async def quiz_resume(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    found = await _get_group_state(update, context, message)
    if not found:
        return
    _, state = found
    if state["task"].done() or state["cancelled"]:
        await message.reply_text(f"This quiz cannot be resumed. Status: {state['status']}.")
        return
    state["status"] = "running"
    state["resume_event"].set()
    await message.reply_text("▶️ Quiz resumed.")


async def quiz_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    found = await _get_group_state(update, context, message)
    if not found:
        return
    _, state = found
    if state["task"].done():
        await message.reply_text(f"Quiz has already ended. Status: {state['status']}.")
        return
    state["cancelled"] = True
    state["resume_event"].set()
    await message.reply_text("🛑 Cancellation requested. The quiz will stop without sending further questions.")


async def quiz_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    found = await _get_group_state(update, context, message)
    if not found:
        return
    _, state = found
    active = not state["task"].done()
    status = "paused" if active and not state["resume_event"].is_set() else state["status"]
    await message.reply_text(
        f"🧭 <b>Quiz status</b>\nType: {state['label']}\nStatus: {status}\n"
        f"Progress: {state['current_question']}/{state['total_questions']} polls sent\n"
        f"Last question answers: {state['answered_last']}\n"
        f"Consecutive unanswered questions: {state['unanswered_streak']}\n"
        f"Error: {state.get('error', '—')}", parse_mode="HTML")


def install_quiz_handlers(app: Application) -> None:
    """Register the five control commands on the existing public application."""
    for command, callback in {
        "quiz_start": quiz_start,
        "grammar_quiz": grammar_quiz,
        "quiz_stop": quiz_stop,
        "quiz_resume": quiz_resume,
        "quiz_cancel": quiz_cancel,
        "quiz_status": quiz_status,
    }.items():
        app.add_handler(CommandHandler(command, callback))
