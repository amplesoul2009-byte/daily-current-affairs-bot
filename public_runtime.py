"""Public commands and poll-answer tracking for Daily Current Affairs By Ph.

Uses the publishing bot token. Run exactly one instance per publishing token.
The owner-only admin bot may start this runtime in a worker thread.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import threading
from calendar import monthrange
from datetime import date, datetime, time as datetime_time, timedelta
from pathlib import Path

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, PollAnswerHandler

import generator

logger = logging.getLogger(__name__)
ARCHIVE_DIR = Path(os.getenv("ARCHIVE_DIR", "data/archive"))
_PUBLIC_THREAD_LOCK = threading.Lock()
_PUBLIC_THREAD: threading.Thread | None = None


def _archive_path(day: date) -> Path:
    return ARCHIVE_DIR / f"{day.isoformat()}.json"


def _read_archive(day: date) -> dict | None:
    path = _archive_path(day)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Archive read failed for %s: %s", path, exc)
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("bulletin"), dict):
        logger.warning("Archive has an invalid structure: %s", path)
        return None
    result = dict(payload["bulletin"])
    result["date"] = payload.get("date", day.isoformat())
    return result


async def _reply_long(update: Update, text: str, parse_mode: str | None = "HTML") -> None:
    message = update.effective_message
    if message is None:
        return
    chunks = generator.split_text(text, 3800)
    for chunk in chunks:
        # Avoid sending empty chunks, which Telegram rejects.
        if chunk.strip():
            await message.reply_text(chunk, parse_mode=parse_mode, disable_web_page_preview=True)


def _bulletin_text(bulletin: dict, date_label: str | None = None) -> str:
    return generator.build_telegram_bulletin(bulletin, date_label=date_label or bulletin.get("date"))


async def _group_access_allowed(update: Update) -> bool:
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup") and not generator.is_group_approved(chat.id):
        message = update.effective_message
        if message:
            await message.reply_text(
                "🔒 This group has not been approved for bot access yet.\n"
                "A real group administrator should use /request_access. The owner must approve the request."
            )
        return False
    return True


async def request_access(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat, user, message = update.effective_chat, update.effective_user, update.effective_message
    if not chat or chat.type not in ("group", "supergroup") or user is None or message is None:
        if message:
            await message.reply_text("Use /request_access inside the Telegram group you want approved.")
        return
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        status = getattr(member, "status", "")
        if status not in ("administrator", "creator"):
            await message.reply_text("⛔ Only a real group administrator or creator can request access for this group.")
            return
    except Exception as exc:
        logger.warning("Group-admin verification failed: %s", str(exc)[:200])
        await message.reply_text(
            "I could not verify your administrator status. Make the bot an administrator in this group, "
            "then try /request_access again."
        )
        return
    requester_name = user.full_name or user.username or str(user.id)
    result = generator.request_group_access(chat.id, chat.title or str(chat.id), user.id, requester_name)
    if result == "approved":
        await message.reply_text("✅ This group is already approved.")
    else:
        await message.reply_text(
            "📨 Group access request submitted.\n"
            f"Group: {chat.title or chat.id}\n"
            "The owner must approve it before group commands and quiz polls become available."
        )


async def _send_news_for_day(update: Update, day: date, section_filter: set[str] | None = None) -> None:
    if not await _group_access_allowed(update):
        return
    message = update.effective_message
    if message is None:
        return
    bulletin = _read_archive(day)
    if not bulletin:
        await message.reply_text(
            f"No published current-affairs archive was found for {day.isoformat()}.\n"
            "Only owner-approved bulletins are available in the archive."
        )
        return
    sections = bulletin.get("sections", [])
    if not isinstance(sections, list):
        sections = []
    if section_filter is not None:
        bulletin["sections"] = [
            section for section in sections
            if isinstance(section, dict) and section.get("name") in section_filter
        ]
        if not any(section.get("stories") for section in bulletin["sections"]):
            await message.reply_text(f"No stories for the requested category were archived on {day.isoformat()}.")
            return
    await _reply_long(update, _bulletin_text(bulletin, day.strftime("%d %B %Y")))


async def today(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_news_for_day(update, datetime.now(generator.IST).date())


async def yesterday(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_news_for_day(update, datetime.now(generator.IST).date() - timedelta(days=1))


async def news_date(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = context.args[0] if context.args else datetime.now(generator.IST).date().isoformat()
    try:
        selected = date.fromisoformat(raw)
    except ValueError:
        if update.effective_message:
            await update.effective_message.reply_text("Use /news YYYY-MM-DD")
        return
    await _send_news_for_day(update, selected)


async def _category(update: Update, context: ContextTypes.DEFAULT_TYPE, names: set[str]) -> None:
    await _send_news_for_day(update, datetime.now(generator.IST).date(), names)


async def banking(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _category(update, context, {"Banking & RBI"})


async def economy(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _category(update, context, {"Economy & Finance"})


async def insurance(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _category(update, context, {"Insurance & IRDAI"})


async def sebi(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _category(update, context, {"SEBI & Capital Markets"})


async def nabard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _category(update, context, {"NABARD & Rural Development"})


async def national(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _category(update, context, {"National Affairs & Government Schemes"})


async def international(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _category(update, context, {"International Affairs"})


async def reports(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _category(update, context, {"Reports, Indexes & Rankings"})


async def appointments(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _category(update, context, {"Appointments & Resignations", "Awards & Honours", "Appointments & Awards"})


async def defence(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _category(update, context, {"Defence, Science & Technology"})


async def environment(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _category(update, context, {"Environment & Important Days"})


def _month_dates(day: date) -> tuple[date, date]:
    start = day.replace(day=1)
    end_exclusive = start + timedelta(days=monthrange(day.year, day.month)[1])
    return start, end_exclusive


def _collect_quiz_for_dates(start: date, end_exclusive: date) -> list[dict]:
    questions: list[dict] = []
    seen: set[str] = set()
    day = start
    while day < end_exclusive:
        bulletin = _read_archive(day)
        if bulletin:
            quiz = bulletin.get("quiz", [])
            if isinstance(quiz, list):
                for question in quiz:
                    if not isinstance(question, dict):
                        continue
                    identity = re.sub(r"\s+", " ", str(question.get("question", "")).strip()).casefold()
                    if not identity or identity in seen:
                        continue
                    seen.add(identity)
                    questions.append(dict(question))
        day += timedelta(days=1)
    return questions[:35]


async def _publish_command_quiz(update: Update, period: str, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat, message = update.effective_chat, update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        if message:
            await message.reply_text("Open this command inside the Telegram group where you want quiz polls published.")
        return
    if not await _group_access_allowed(update):
        return
    if message is None:
        return

    today_date = datetime.now(generator.IST).date()
    if period == "daily":
        if context.args:
            try:
                selected = date.fromisoformat(context.args[0])
            except ValueError:
                await message.reply_text("Use /quiz or /quiz YYYY-MM-DD")
                return
            bulletin = _read_archive(selected)
            questions = (bulletin or {}).get("quiz", [])
            date_label = selected.isoformat()
        else:
            bulletin = _read_archive(today_date)
            questions = (bulletin or {}).get("quiz", [])
            date_label = today_date.isoformat()
    elif period == "weekly":
        start = today_date - timedelta(days=6)
        questions = _collect_quiz_for_dates(start, today_date + timedelta(days=1))
        date_label = f"last 7 days through {today_date.isoformat()}"
    else:
        start, end = _month_dates(today_date)
        questions = _collect_quiz_for_dates(start, min(end, today_date + timedelta(days=1)))
        date_label = today_date.strftime("%B %Y")

    if not isinstance(questions, list) or not questions:
        await message.reply_text("No archived, validated quiz questions are available for that period yet. Nothing was published.")
        return
    prepared = generator.prepare_quiz({"quiz": questions})
    if not prepared:
        await message.reply_text("No quiz questions passed validation. Nothing was published.")
        return

    notice = await message.reply_text(
        f"🪷 Preparing {period} interactive quiz polls ({len(prepared)} questions) for this group.\n"
        "The questions come only from archived, owner-approved current affairs."
    )
    try:
        await asyncio.to_thread(generator.publish_quiz_polls, prepared, period, [str(chat.id)])
        await notice.edit_text(
            f"✅ Published {len(prepared)} {period} quiz polls in this group. "
            f"The final leaderboard will be posted here after the polls close.\nSource period: {date_label}"
        )
    except Exception as exc:
        logger.exception("Group quiz publication failed")
        await notice.edit_text(
            "⚠️ Quiz publication stopped; some polls may already have been sent. Check this group before retrying.\n"
            f"{str(exc)[:500]}"
        )


async def quiz_daily(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _publish_command_quiz(update, "daily", context)


async def quiz_weekly(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _publish_command_quiz(update, "weekly", context)


async def quiz_monthly(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _publish_command_quiz(update, "monthly", context)


async def _leaderboard(update: Update, period: str) -> None:
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        if message:
            await message.reply_text("Use leaderboard commands inside the Telegram group whose scores you want to view.")
        return
    if not await _group_access_allowed(update):
        return
    now = datetime.now(generator.IST)
    today_date = now.date()
    start = end = None
    if period == "daily":
        start = datetime.combine(today_date, datetime_time.min, tzinfo=generator.IST)
        end = start + timedelta(days=1)
    elif period == "weekly":
        monday = today_date - timedelta(days=today_date.weekday())
        start = datetime.combine(monday, datetime_time.min, tzinfo=generator.IST)
        end = start + timedelta(days=7)
    elif period == "monthly":
        month_start, month_end = _month_dates(today_date)
        start = datetime.combine(month_start, datetime_time.min, tzinfo=generator.IST)
        end = datetime.combine(month_end, datetime_time.min, tzinfo=generator.IST)
    text = await asyncio.to_thread(generator.leaderboard_text, str(chat.id), period, None, start, end)
    await _reply_long(update, text)


async def leaderboard_daily(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _leaderboard(update, "daily")


async def leaderboard_weekly(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _leaderboard(update, "weekly")


async def leaderboard_monthly(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _leaderboard(update, "monthly")


async def notes_daily(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _group_access_allowed(update):
        return
    message = update.effective_message
    if message is None:
        return
    raw = context.args[0] if context.args else datetime.now(generator.IST).date().isoformat()
    try:
        selected = date.fromisoformat(raw)
    except ValueError:
        await message.reply_text("Use /notes_daily YYYY-MM-DD")
        return
    payload = _read_archive(selected)
    if not payload:
        await message.reply_text(f"No archived RTF notes are available for {selected.isoformat()}.")
        return
    filename = f"Daily_Current_Affairs_{selected.isoformat()}.rtf"
    path = await asyncio.to_thread(generator.save_rtf, payload, filename)
    with open(path, "rb") as handle:
        await message.reply_document(document=handle, filename=filename, caption=f"🪷 Daily Current Affairs RTF Notes — {selected.isoformat()}\nCreated by Ph")


async def monthly_notes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _group_access_allowed(update):
        return
    message = update.effective_message
    if message is None:
        return
    now_day = datetime.now(generator.IST).date()
    raw = context.args[0] if context.args else now_day.strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-\d{2}", raw):
        await message.reply_text("Use /monthly_notes YYYY-MM")
        return
    try:
        year, month = map(int, raw.split("-"))
        start = date(year, month, 1)
        end = start + timedelta(days=monthrange(year, month)[1])
    except ValueError:
        await message.reply_text("Invalid month. Use /monthly_notes YYYY-MM")
        return

    merged = {"title": "MONTHLY CURRENT AFFAIRS NOTES", "date": start.strftime("%B %Y"), "sections": [], "quiz": []}
    buckets: dict[str, list] = {}
    seen: set[str] = set()
    day = start
    while day < min(end, now_day + timedelta(days=1)):
        bulletin = _read_archive(day)
        if bulletin:
            for section in bulletin.get("sections", []):
                if not isinstance(section, dict):
                    continue
                name = str(section.get("name", "Other"))
                for story in section.get("stories", []):
                    if not isinstance(story, dict):
                        continue
                    key = str(story.get("url") or story.get("headline", "")).strip().casefold()
                    if not key or key in seen:
                        continue
                    seen.add(key)
                    item = dict(story)
                    item["published"] = f"{day.isoformat()} | {item.get('published', '')}"
                    buckets.setdefault(name, []).append(item)
        day += timedelta(days=1)
    merged["sections"] = [{"name": name, "stories": stories} for name, stories in buckets.items() if stories]
    if not merged["sections"]:
        await message.reply_text(f"No published archives were found for {raw}.")
        return
    filename = f"Monthly_Current_Affairs_{raw}.rtf"
    path = await asyncio.to_thread(generator.save_rtf, merged, filename)
    with open(path, "rb") as handle:
        await message.reply_document(document=handle, filename=filename, caption=f"🪷 Monthly Current Affairs RTF Notes — {start.strftime('%B %Y')}\nCreated by Ph")


async def archive_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _group_access_allowed(update):
        return
    message = update.effective_message
    if message is None:
        return
    if context.args:
        await news_date(update, context)
        return
    today_date = datetime.now(generator.IST).date()
    days = []
    for offset in range(14):
        day = today_date - timedelta(days=offset)
        payload = _read_archive(day)
        if payload:
            story_count = sum(len(x.get("stories", [])) for x in payload.get("sections", []) if isinstance(x, dict))
            days.append(f"• {day.isoformat()} — {story_count} stories; {len(payload.get('quiz', []))} quiz questions")
    if not days:
        await message.reply_text("No published archives are available yet.")
    else:
        await message.reply_text(
            "🗂 <b>RECENT CURRENT-AFFAIRS ARCHIVES</b>\n"
            "Use /news YYYY-MM-DD to retrieve news and /notes_daily YYYY-MM-DD for RTF notes.\n\n" + "\n".join(days),
            parse_mode="HTML",
        )


async def help_public(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message:
        await update.effective_message.reply_text(
            "🪷 <b>DAILY CURRENT AFFAIRS BY PH — COMMANDS</b>\n\n"
            "/today — today's news\n/yesterday — previous day's news\n/news YYYY-MM-DD — archived news by date\n/archive — recent archive dates\n"
            "/banking /economy /insurance /sebi /nabard /national /international /reports /appointments /defence /environment — today's category\n\n"
            "/quiz [YYYY-MM-DD] — interactive daily quiz polls\n/quiz_weekly — interactive quiz from the last 7 days\n/quiz_monthly — interactive quiz from this month\n"
            "/leaderboard_daily /leaderboard_weekly /leaderboard_monthly — this group's rankings\n"
            "/notes_daily [YYYY-MM-DD] — daily RTF notes\n/monthly_notes [YYYY-MM] — monthly RTF notes\n\n"
            "/request_access — group administrator requests approval\n\n"
            "Quiz polls are interactive Telegram polls. Each approved group has its own scores and leaderboard.\nCreated by Ph",
            parse_mode="HTML",
            disable_web_page_preview=True,
        )


async def poll_answer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    answer = update.poll_answer
    if answer:
        try:
            await asyncio.to_thread(generator.record_poll_answer, answer)
        except Exception:
            logger.exception("Could not record a quiz poll answer")


async def scheduler_loop(application: Application) -> None:
    while True:
        try:
            await asyncio.to_thread(generator.publish_due_leaderboards)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Leaderboard scheduler failed")
        await asyncio.sleep(8)


async def _post_init(application: Application) -> None:
    generator.init_score_db()
    application.create_task(scheduler_loop(application), name="ph-leaderboard-scheduler")


def run_public_bot() -> None:
    """Blocking runner; start this once in a daemon thread beside admin_bot.py."""
    if not generator.BOT_TOKEN:
        logger.warning("Publishing bot token is missing; public commands and poll scoring are disabled.")
        return
    app = Application.builder().token(generator.BOT_TOKEN).post_init(_post_init).build()
    handlers = {
        "start": help_public, "help": help_public, "request_access": request_access,
        "today": today, "yesterday": yesterday, "news": news_date, "archive": archive_command,
        "banking": banking, "economy": economy, "insurance": insurance, "sebi": sebi,
        "nabard": nabard, "national": national, "international": international,
        "reports": reports, "appointments": appointments, "defence": defence,
        "environment": environment, "quiz": quiz_daily, "quiz_weekly": quiz_weekly,
        "quiz_monthly": quiz_monthly, "leaderboard": leaderboard_daily,
        "leaderboard_daily": leaderboard_daily, "leaderboard_weekly": leaderboard_weekly,
        "leaderboard_monthly": leaderboard_monthly, "notes_daily": notes_daily,
        "monthly_notes": monthly_notes,
    }
    for command, callback in handlers.items():
        app.add_handler(CommandHandler(command, callback))
    app.add_handler(PollAnswerHandler(poll_answer))
    logger.info("Publishing bot public command and quiz-scoring runtime is starting.")
    app.run_polling(stop_signals=None, allowed_updates=Update.ALL_TYPES)


def run_public_bot_thread() -> threading.Thread | None:
    """Start at most one public polling thread in this Python process."""
    global _PUBLIC_THREAD
    if not generator.BOT_TOKEN:
        return None
    with _PUBLIC_THREAD_LOCK:
        if _PUBLIC_THREAD is not None and _PUBLIC_THREAD.is_alive():
            logger.warning("Public bot polling thread is already running; refusing to start a duplicate.")
            return _PUBLIC_THREAD

        def runner() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                run_public_bot()
            finally:
                try:
                    pending = asyncio.all_tasks(loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                finally:
                    loop.close()

        _PUBLIC_THREAD = threading.Thread(target=runner, name="ph-public-bot", daemon=True)
        _PUBLIC_THREAD.start()
        return _PUBLIC_THREAD
