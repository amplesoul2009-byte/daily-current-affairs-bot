"""Owner-only approval dashboard for Daily Current Affairs By Ph.

Run this entry point once. It starts the private admin bot and, in a separate
thread, the public/publishing bot. Keep their Telegram tokens separate.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
from pathlib import Path
from typing import Any

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

import generator
import public_runtime

# ---------------- CONFIGURATION ----------------
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()  # private admin bot
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "").strip()
DRAFT_FILE = Path(os.getenv("DRAFT_FILE", "data/current_draft.json"))
ARCHIVE_DIR = Path(os.getenv("ARCHIVE_DIR", "data/archive"))
# No minimum story or quiz count is required for owner approval.

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# This lock protects draft state transitions within this process.
workflow_lock = threading.Lock()


# ---------------- ADMIN / STORAGE ----------------
def is_admin(update: Update) -> bool:
    user = update.effective_user
    return user is not None and ADMIN_ID.isdigit() and user.id == int(ADMIN_ID)


async def require_admin(update: Update) -> bool:
    message = update.effective_message
    if not is_admin(update):
        if message:
            await message.reply_text("⛔ This command is restricted to the administrator.")
        return False
    # Never let the owner accidentally leak a private draft into a group.
    chat = update.effective_chat
    if chat is None or chat.type != "private":
        if message:
            await message.reply_text("🔒 Please use admin commands in the private chat with the Admin Control Bot.")
        return False
    return True


def load_state() -> dict[str, Any]:
    try:
        if DRAFT_FILE.exists():
            with DRAFT_FILE.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
                return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        logger.exception("Could not read draft state file")
    return {}


def save_state(state: dict[str, Any]) -> None:
    DRAFT_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = DRAFT_FILE.with_suffix(DRAFT_FILE.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    temp.replace(DRAFT_FILE)


def pending_draft() -> dict[str, Any] | None:
    state = load_state()
    if state.get("status") == "pending" and isinstance(state.get("bulletin"), dict):
        return state
    return None


def build_preview(bulletin: dict[str, Any]) -> str:
    story_count = sum(
        len(section.get("stories", []))
        for section in bulletin.get("sections", [])
        if isinstance(section, dict) and isinstance(section.get("stories", []), list)
    )
    quiz = bulletin.get("quiz", []) if isinstance(bulletin.get("quiz", []), list) else []
    lines = [
        f"🪷 DAILY CURRENT AFFAIRS — {bulletin.get('date', generator.CURRENT_DATE)}",
        "🔎 PRIVATE DRAFT — NOT PUBLISHED",
        f"📊 Stories: {story_count} | Quiz questions: {len(quiz)}",
        "",
    ]
    for section in bulletin.get("sections", []):
        if not isinstance(section, dict):
            continue
        lines.append(f"\n📌 {section.get('name', 'Section')}")
        for story in section.get("stories", []):
            if not isinstance(story, dict):
                continue
            lines.append(f"• {story.get('headline', '')}")
            lines.append(f"  {story.get('summary', '')}")
            if story.get("url"):
                lines.append(f"  Source: {story['url']}")
    lines.append("\n📝 QUIZ DRAFT")
    if not quiz:
        lines.append("No quiz questions passed validation.")
    for index, question in enumerate(quiz, 1):
        if not isinstance(question, dict):
            continue
        lines.append(f"\nQ{index}. {question.get('question', '')}")
        options = question.get("options", [])
        if not isinstance(options, list):
            options = []
        for option_index, option in enumerate(options):
            lines.append(f"  {chr(65 + option_index)}. {option}")
        correct_id = question.get("correct_option_id")
        if isinstance(correct_id, int) and 0 <= correct_id < len(options):
            lines.append(f"  Answer: {options[correct_id]}")
        if question.get("explanation"):
            lines.append(f"  Explanation: {question['explanation']}")
        if question.get("url"):
            lines.append(f"  Source: {question['url']}")
    return "\n".join(lines)


async def send_long_message(update: Update, text: str) -> None:
    message = update.effective_message
    if not message:
        return
    limit = 3800
    while text:
        if len(text) <= limit:
            chunk, text = text, ""
        else:
            split_at = text.rfind("\n", 0, limit)
            if split_at < 500:
                split_at = limit
            chunk, text = text[:split_at], text[split_at:].lstrip("\n")
        await message.reply_text(chunk, disable_web_page_preview=True)


# ---------------- DASHBOARD ----------------
def dashboard_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 Status", callback_data="status"), InlineKeyboardButton("📝 Generate", callback_data="generate")],
        [InlineKeyboardButton("👁 Preview", callback_data="preview"), InlineKeyboardButton("🛠 Fix Poll Options", callback_data="fix")],
        [InlineKeyboardButton("✅ Approve & Publish", callback_data="approve")],
        [InlineKeyboardButton("❌ Reject", callback_data="reject"), InlineKeyboardButton("ℹ️ Help", callback_data="help")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message:
        await update.effective_message.reply_text(
            "🪷 Welcome to Ph Admin Control Bot!\n\n"
            "Generate a private draft, review it, then approve it before publishing.\n\n"
            "/admin — dashboard\n/help — commands\n/about — about\n/archive — list or retrieve saved bulletins"
        )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message:
        await update.effective_message.reply_text(
            "📚 COMMANDS\n\nPublic: /start /help /about\n\n"
            "Admin: /admin /status /generate /preview /fix /approve /reject /archive [YYYY-MM-DD]\n"
            "/pending_groups /approve_group <chat_id> /revoke_group <chat_id> /groups\n\n"
            "Public bot commands: /today /yesterday /news YYYY-MM-DD /quiz /quiz_weekly /quiz_monthly "
            "/leaderboard_daily /leaderboard_weekly /leaderboard_monthly /notes_daily /monthly_notes.\n\n"
            f"Workflow: Generate → Preview → Fix Poll Options if needed → Preview again → Approve. "
            f"No minimum story or quiz count is required. Daily quiz target: {generator.QUIZ_TARGET_QUESTIONS}; "
            f"maximum: {generator.MAX_PUBLISH_QUIZ_QUESTIONS}."
        )


async def about(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message:
        await update.effective_message.reply_text(
            "🪷 PH ADMIN CONTROL BOT\n\n"
            "Private approval dashboard for Daily Current Affairs By Ph. The admin bot uses TELEGRAM_BOT_TOKEN; "
            "the separate publishing bot uses MAIN_BOT_TOKEN."
        )


async def admin_dashboard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    await update.effective_message.reply_text("🛠 PH ADMIN DASHBOARD\n\nChoose an action:", reply_markup=dashboard_keyboard())


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    state = load_state()
    draft_status = state.get("status", "none")
    separate_tokens = bool(generator.BOT_TOKEN and TOKEN and generator.BOT_TOKEN != TOKEN)
    generator_ready = bool(separate_tokens and generator.CHAT_ID and (generator.GEMINI_KEY or generator.GROQ_KEY))
    groups_ready = bool(generator.approved_quiz_groups())
    await update.effective_message.reply_text(
        "🟢 ADMIN BOT STATUS\n\n"
        "Admin Control Bot: Running\n"
        f"Generator configuration: {'Ready' if generator_ready else 'Missing required environment variables or separate publishing token'}\n"
        f"Approved quiz groups: {'Configured' if groups_ready else 'None configured'}\n"
        f"Pending draft: {'Yes' if draft_status == 'pending' else 'No'}\n"
        f"Last workflow state: {draft_status}\n\n"
        "No minimum story or quiz count is required for approval.\n"
        "Publishing is only triggered by /approve."
    )


# ---------------- GENERATION ----------------
def generate_draft_sync() -> dict[str, Any]:
    with workflow_lock:
        existing = load_state()
        if existing.get("status") in ("pending", "publishing", "publishing_failed_check_channel"):
            raise RuntimeError(
                f"A draft/workflow is already in state '{existing.get('status')}'. Use /preview for a pending draft; "
                "check the channel before recovering an interrupted/failed publication."
            )
        if not generator.BOT_TOKEN:
            raise RuntimeError("MAIN_BOT_TOKEN is missing. Set it to the Daily Current Affairs publishing bot token.")
        if generator.BOT_TOKEN == TOKEN:
            raise RuntimeError("Security stop: admin and publishing bots must use separate Telegram tokens.")
        if not generator.CHAT_ID:
            raise RuntimeError("TELEGRAM_CHAT_ID is missing.")
        if not (generator.GEMINI_KEY or generator.GROQ_KEY):
            raise RuntimeError("Set GEMINI_API_KEY or GROQ_API_KEY.")

        articles = generator.collect_news()
        if not articles:
            raise RuntimeError("No RSS articles were collected; stopped to avoid fabricated news.")
        raw = generator.generate_bulletin(articles, allow_incomplete=True)
        bulletin = generator.validate_bulletin(raw, enforce_minimums=False)
        bulletin["date"] = generator.datetime.now(generator.IST).strftime("%Y-%m-%d")
        bulletin["quiz"] = generator.prepare_quiz(bulletin)
        story_count = sum(len(section.get("stories", [])) for section in bulletin.get("sections", []))
        quiz_count = len(bulletin.get("quiz", []))
        if story_count == 0:
            raise RuntimeError("No valid news stories remained after validation.")
        logger.info("Validated draft: %d stories and %d MCQs; no minimum count is required for approval.",
                    story_count, quiz_count)
        state = {
            "status": "pending",
            "created_at": generator.datetime.now(generator.IST).isoformat(),
            "story_count": story_count,
            "quiz_count": quiz_count,
            "bulletin": bulletin,
        }
        save_state(state)
        return state


async def generate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    if pending_draft():
        await update.effective_message.reply_text("⚠️ A draft is already waiting for approval. Use /preview or /reject before generating another.")
        return
    notice = await update.effective_message.reply_text("⏳ Collecting RSS news and generating the draft. This may take a few minutes; nothing will be published yet.")
    try:
        state = await asyncio.to_thread(generate_draft_sync)
        await notice.edit_text(
            "✅ DRAFT GENERATED — NOT PUBLISHED\n\n"
            + f"News stories: {state['story_count']}\nQuiz questions: {state['quiz_count']}\n\n"
            + "Use /preview to review it, then /approve to publish or /reject to discard. No minimum count is required."
        )
    except Exception as exc:
        logger.exception("Draft generation failed")
        await notice.edit_text(f"❌ Generation failed. Nothing was published.\n\nReason: {str(exc)[:1500]}")


async def preview(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    state = pending_draft()
    if not state:
        await update.effective_message.reply_text("👁 No pending draft is available. Use /generate first.")
        return
    await send_long_message(update, build_preview(state["bulletin"]))


# ---------------- POLL OPTION REPAIR ----------------
def fix_pending_draft_sync() -> tuple[dict[str, Any], str | None, bool]:
    """Repair overlong options without publishing or changing a failed workflow to pending."""
    with workflow_lock:
        state = load_state()
        current_status = state.get("status")
        if current_status not in ("pending", "publishing_failed_check_channel") or not isinstance(state.get("bulletin"), dict):
            raise RuntimeError("No repairable draft was found. /fix works on a pending draft or a failed workflow with a saved bulletin.")
        bulletin = state["bulletin"]
        quiz = bulletin.get("quiz", [])
        if not isinstance(quiz, list) or not quiz:
            raise RuntimeError("This saved bulletin has no quiz questions to repair.")
        compactor = getattr(generator, "compact_long_poll_options", None)
        if not callable(compactor):
            raise RuntimeError(
                "The installed generator.py does not include compact_long_poll_options(). "
                "Install the matching poll-fix generator.py and restart the admin bot."
            )
        # Changes only overlong option text; option order and correct_option_id remain unchanged.
        compactor(quiz)
        bulletin["quiz"] = quiz
        state["bulletin"] = bulletin
        state["quiz_count"] = len(quiz)
        save_state(state)
        try:
            generator.validate_quiz_for_telegram(quiz)
            validation_error = None
        except Exception as exc:
            validation_error = str(exc)
        return state, validation_error, current_status == "publishing_failed_check_channel"


async def fix_options(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    notice = await update.effective_message.reply_text(
        "🛠 Checking the saved quiz and repairing overlong poll options. Nothing will be published…"
    )
    try:
        state, validation_error, was_failed_workflow = await asyncio.to_thread(fix_pending_draft_sync)
        if validation_error:
            await notice.edit_text(
                "⚠️ The saved quiz was updated, but validation still has issues. Nothing was published by /fix.\n\n"
                + validation_error[:1800]
                + "\n\nReview the channel and archive before taking any publishing action."
            )
        elif was_failed_workflow:
            await notice.edit_text(
                "✅ Saved quiz options repaired and validated. /fix did not publish anything and did not reset the failed workflow.\n\n"
                "⚠️ Workflow remains publishing_failed_check_channel because the bulletin or some polls may already have been sent. "
                "Check the channel, quiz groups, and archive manually before deciding the next step. Do NOT run /approve or /generate; this bot intentionally will not retry a possibly partial publication."
            )
        else:
            await notice.edit_text(
                "✅ Poll options repaired and validated. Nothing has been published.\n"
                f"Quiz questions: {state.get('quiz_count', 0)}\n\n"
                "Now use /preview to review the full draft, then /approve when ready."
            )
    except Exception as exc:
        logger.exception("Poll option repair failed")
        await notice.edit_text(f"❌ Poll option repair could not finish. Nothing was published by /fix.\n\nReason: {str(exc)[:1500]}")


# ---------------- PERSISTENT LOCAL ARCHIVE ----------------
def archive_published_state(state: dict[str, Any]) -> Path:
    bulletin = state.get("bulletin")
    if not isinstance(bulletin, dict):
        raise RuntimeError("Cannot archive a missing bulletin.")
    published = str(state.get("approved_at") or state.get("created_at") or "")
    try:
        date_key = generator.datetime.fromisoformat(published).astimezone(generator.IST).strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        date_key = generator.datetime.now(generator.IST).strftime("%Y-%m-%d")
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    path = ARCHIVE_DIR / f"{date_key}.json"
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps({
        "date": date_key,
        "published_at": generator.datetime.now(generator.IST).isoformat(),
        "story_count": state.get("story_count", 0),
        "quiz_count": state.get("quiz_count", 0),
        "bulletin": bulletin,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
    return path


# ---------------- APPROVE / PUBLISH ----------------
def publish_sync(state: dict[str, Any]) -> None:
    """Send bulletin and RTF via the publishing bot token."""
    bulletin = state["bulletin"]
    generator.send_bulletin_messages(bulletin)
    rtf_path = generator.save_rtf(bulletin)
    generator.send_rtf_document(rtf_path)


async def approve(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    with workflow_lock:
        state = load_state()
        if state.get("status") != "pending" or not isinstance(state.get("bulletin"), dict):
            await update.effective_message.reply_text("⚠️ No pending draft to approve. If a previous publication failed, check the channel and archive first; automatic retry is disabled to avoid duplicates.")
            return
        try:
            bulletin = generator.validate_bulletin(state["bulletin"], enforce_minimums=False)
        except Exception as exc:
            await update.effective_message.reply_text(f"⛔ PUBLICATION BLOCKED — draft validation failed: {str(exc)[:800]}")
            return
        actual_stories = sum(len(section.get("stories", [])) for section in bulletin.get("sections", []))
        actual_quiz = len(bulletin.get("quiz", []))
        try:
            if actual_quiz:
                generator.validate_quiz_for_telegram(bulletin.get("quiz", []))
        except Exception as exc:
            await update.effective_message.reply_text(
                f"⛔ PUBLICATION BLOCKED — quiz poll validation failed. Nothing has been published.\n{str(exc)[:1000]}\n\nIf the issue is an overlong option, run /fix, then /preview and /approve again."
            )
            return
        if not generator.BOT_TOKEN or generator.BOT_TOKEN == TOKEN or not generator.CHAT_ID:
            await update.effective_message.reply_text("⛔ PUBLICATION BLOCKED — check the separate publishing token and TELEGRAM_CHAT_ID configuration.")
            return
        if actual_quiz and not generator.approved_quiz_groups():
            await update.effective_message.reply_text(
                "⛔ PUBLICATION BLOCKED — no approved quiz groups are configured. Approve a group or set APPROVED_GROUP_IDS before publishing. Nothing has been sent."
            )
            return
        bulletin["date"] = bulletin.get("date") or generator.datetime.now(generator.IST).strftime("%Y-%m-%d")
        state["bulletin"] = bulletin
        state["story_count"] = actual_stories
        state["quiz_count"] = actual_quiz
        state["status"] = "publishing"
        state["approved_at"] = generator.datetime.now(generator.IST).isoformat()
        save_state(state)

    notice = await update.effective_message.reply_text("🚀 Approval received. Publishing the bulletin, RTF document, and quiz now…")
    try:
        await asyncio.to_thread(publish_sync, state)
        archive_path = await asyncio.to_thread(archive_published_state, state)
        quiz = state.get("bulletin", {}).get("quiz", [])
        if quiz:
            await asyncio.to_thread(generator.publish_quiz_polls, quiz)
        with workflow_lock:
            state["status"] = "published"
            state["archive_path"] = str(archive_path)
            state.pop("bulletin", None)
            save_state(state)
        await notice.edit_text(
            "✅ Published successfully: news bulletin and RTF document.\n"
            f"Quiz polls published: {state.get('quiz_count', 0)}.\n"
            f"Archive saved: {state.get('archive_path', 'local archive')}"
        )
    except Exception as exc:
        logger.exception("Publishing failed or may be partially complete")
        with workflow_lock:
            state["status"] = "publishing_failed_check_channel"
            state["error"] = str(exc)[:1000]
            save_state(state)
        await notice.edit_text(
            "⚠️ Publishing stopped because Telegram/API returned an error. Some items may already have been sent, "
            "so automatic retry is disabled to avoid duplicates. Check the channel and archive before taking further action.\n\n"
            f"Error: {str(exc)[:1000]}"
        )


# ---------------- CANCEL / RESET A FAILED DAILY WORKFLOW ----------------
def cancel_today_sync() -> dict[str, Any]:
    """Back up the current workflow, remove today's tracked quiz polls where possible, and unlock generation.

    Previously published bulletin/RTF message IDs were not recorded by older versions, so those
    Telegram messages cannot be reliably deleted by this command.
    """
    today = generator.datetime.now(generator.IST).strftime("%Y-%m-%d")
    stamp = generator.datetime.now(generator.IST).strftime("%Y%m%d_%H%M%S")
    backup_dir = DRAFT_FILE.parent / "cancelled_workflows"
    backup_dir.mkdir(parents=True, exist_ok=True)

    with workflow_lock:
        state = load_state()
        if state.get("status") not in ("publishing_failed_check_channel", "publishing", "pending", "published"):
            raise RuntimeError(
                f"Nothing to cancel from the current workflow (status: {state.get('status', 'none')})."
            )
        backup_path = backup_dir / f"workflow_{today}_{stamp}.json"
        backup_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

        # Preserve the existing date archive before a replacement publication could overwrite it.
        archive_path = ARCHIVE_DIR / f"{today}.json"
        archive_backup = None
        if archive_path.is_file():
            archive_backup = backup_dir / f"archive_{today}_{stamp}.json"
            shutil.move(str(archive_path), str(archive_backup))

        # Delete only quiz poll messages recorded for today's quiz runs.
        # This cannot find untracked polls or remove older bulletin/RTF messages.
        deleted_polls = 0
        failed_polls = []
        try:
            generator.init_score_db()
            with sqlite3.connect(generator.SCORE_DB) as db:
                rows = db.execute(
                    "SELECT p.chat_id, p.message_id, p.quiz_id FROM quiz_polls p "
                    "JOIN quiz_runs r ON r.quiz_id=p.quiz_id WHERE substr(r.created_at, 1, 10)=? "
                    "AND p.message_id IS NOT NULL", (today,)
                ).fetchall()
            for chat_id, message_id, quiz_id in rows:
                try:
                    generator.telegram_api("deleteMessage", payload={
                        "chat_id": str(chat_id), "message_id": int(message_id)
                    })
                    deleted_polls += 1
                except Exception as exc:
                    failed_polls.append(f"{chat_id}/{message_id}: {str(exc)[:160]}")
        except Exception as exc:
            failed_polls.append(f"Could not inspect quiz database: {str(exc)[:200]}")

        state["status"] = "cancelled"
        state["cancelled_at"] = generator.datetime.now(generator.IST).isoformat()
        state["cancelled_backup"] = str(backup_path)
        state.pop("error", None)
        save_state(state)

    return {
        "date": today, "backup": str(backup_path),
        "archive_backup": str(archive_backup) if archive_backup else None,
        "deleted_polls": deleted_polls, "failed_polls": failed_polls,
    }


async def cancel_today(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    notice = await update.effective_message.reply_text(
        "⏳ Cancelling today's workflow safely: backing it up, removing tracked quiz polls where possible, and unlocking a fresh draft…"
    )
    try:
        result = await asyncio.to_thread(cancel_today_sync)
        lines = [
            f"🛑 Workflow cancelled for {result['date']}.",
            f"Tracked quiz polls deleted: {result['deleted_polls']}.",
            "A fresh /generate is now allowed.",
            f"Backup saved: {result['backup']}",
        ]
        if result["archive_backup"]:
            lines.append(f"Existing archive backed up: {result['archive_backup']}")
        lines.extend([
            "",
            "IMPORTANT: Old bulletin and RTF Telegram messages were not automatically deleted because their message IDs were not saved by the previous code. Delete those old posts manually from the channel before publishing the replacement.",
        ])
        if result["failed_polls"]:
            lines.append("Some tracked polls could not be deleted:")
            lines.extend(f"• {item}" for item in result["failed_polls"][:5])
            if len(result["failed_polls"]) > 5:
                lines.append(f"• …and {len(result['failed_polls']) - 5} more")
        lines.extend(["", "Next: send /generate, then /preview and confirm all options are valid before /approve."])
        await notice.edit_text("\n".join(lines))
    except Exception as exc:
        logger.exception("Daily workflow cancellation failed")
        await notice.edit_text(f"❌ Cancellation did not finish. No new draft was generated.\n\nReason: {str(exc)[:1000]}")


# ---------------- ARCHIVES ----------------
async def archive_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    if context.args:
        date_key = context.args[0].strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_key):
            await update.effective_message.reply_text("Use /archive YYYY-MM-DD")
            return
        try:
            from datetime import date
            date.fromisoformat(date_key)
        except ValueError:
            await update.effective_message.reply_text("Invalid date. Use /archive YYYY-MM-DD")
            return
        path = ARCHIVE_DIR / f"{date_key}.json"
        if not path.is_file():
            await update.effective_message.reply_text(f"No archived bulletin for {date_key}.")
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            bulletin = data["bulletin"]
            if not isinstance(bulletin, dict):
                raise ValueError("archive bulletin is not an object")
            rtf_path = await asyncio.to_thread(generator.save_rtf, bulletin, f"Daily_Current_Affairs_{date_key}.rtf")
            with open(rtf_path, "rb") as document:
                await update.effective_message.reply_document(
                    document=document,
                    filename=f"Daily_Current_Affairs_{date_key}.rtf",
                    caption=f"🪷 Archived RTF notes — {date_key}\nCreated by Ph",
                )
            await send_long_message(update, build_preview(bulletin))
        except Exception as exc:
            logger.exception("Archive retrieval failed")
            await update.effective_message.reply_text(f"Could not retrieve archive: {str(exc)[:800]}")
        return
    files = sorted(ARCHIVE_DIR.glob("*.json"), reverse=True)[:14]
    if not files:
        await update.effective_message.reply_text("No published archives saved yet. Archives are stored on the host in data/archive/.")
        return
    lines = ["🗂 RECENT PUBLISHED ARCHIVES", "Use /archive YYYY-MM-DD to retrieve a date's RTF and preview.", ""]
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            lines.append(f"• {path.stem} — {data.get('story_count', 0)} stories, {data.get('quiz_count', 0)} quiz questions")
        except Exception:
            lines.append(f"• {path.stem} — archive file could not be read")
    await send_long_message(update, "\n".join(lines))


# ---------------- GROUP ACCESS ----------------
async def pending_groups(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    rows = generator.pending_group_requests()
    if not rows:
        await update.effective_message.reply_text("📭 No pending group-access requests.")
        return
    lines = ["📨 PENDING GROUP ACCESS REQUESTS", "Approve with /approve_group <chat_id>", ""]
    for group_id, title, requester_id, requester_name, requested_at in rows:
        lines.append(f"• {title} | {group_id} | requested by {requester_name} ({requester_id}) | {requested_at}")
    await send_long_message(update, "\n".join(lines))


async def approve_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    if not context.args or not re.fullmatch(r"-?\d+", context.args[0]):
        await update.effective_message.reply_text("Use /approve_group <chat_id>. First check /pending_groups.")
        return
    group_id = context.args[0]
    if not generator.approve_group_access(group_id):
        await update.effective_message.reply_text("No pending request found for that group ID. Ask a real group admin to run /request_access first.")
        return
    await update.effective_message.reply_text(f"✅ Group {group_id} approved. It is now eligible for quiz polls and group commands.")


async def revoke_group(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    if not context.args or not re.fullmatch(r"-?\d+", context.args[0]):
        await update.effective_message.reply_text("Use /revoke_group <chat_id>")
        return
    group_id = context.args[0]
    generator.revoke_group_access(group_id)
    await update.effective_message.reply_text(f"⛔ Group {group_id} access revoked. It will no longer receive owner-approved quiz broadcasts or use group commands.")


async def groups(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    approved = generator.approved_quiz_groups()
    rows = generator.group_access_list()
    lines = ["👥 APPROVED QUIZ GROUPS", ""]
    lines.extend(f"• {group_id}" for group_id in approved) if approved else lines.append("No approved groups are configured.")
    if rows:
        lines.extend(["", "📋 STORED GROUP REQUESTS"])
        lines.extend(f"• {title or group_id} — {group_id} — {status}" for group_id, title, status in rows)
    lines.extend(["", "Use /pending_groups, /approve_group <chat_id>, or /revoke_group <chat_id>."])
    await send_long_message(update, "\n".join(lines))


async def reject(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    with workflow_lock:
        state = load_state()
        if state.get("status") != "pending":
            await update.effective_message.reply_text("ℹ️ There is no pending draft to reject.")
            return
        state["status"] = "rejected"
        state["rejected_at"] = generator.datetime.now(generator.IST).isoformat()
        state.pop("bulletin", None)
        save_state(state)
    await update.effective_message.reply_text("❌ Draft rejected and discarded. Nothing was published.")


# ---------------- BUTTON HANDLER ----------------
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None:
        return
    await query.answer()
    if not is_admin(update) or not query.message or query.message.chat.type != "private":
        if query.message:
            await query.message.reply_text("⛔ This dashboard is restricted to the administrator in private chat.")
        return
    handlers = {"status": status, "generate": generate, "preview": preview, "fix": fix_options, "approve": approve, "reject": reject, "help": help_command}
    handler = handlers.get(query.data)
    if handler is None:
        await query.message.reply_text("Unknown dashboard action.")
        return
    await handler(update, context)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    error = context.error
    if error is not None:
        logger.error("An error occurred while processing an update.", exc_info=(type(error), error, error.__traceback__))


def main() -> None:
    if not TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is missing for the Admin Control Bot.")
    if not ADMIN_ID.isdigit():
        raise RuntimeError("TELEGRAM_ADMIN_ID is missing or must be a numeric Telegram ID.")
    if generator.BOT_TOKEN and generator.BOT_TOKEN == TOKEN:
        raise RuntimeError("Admin and publishing bots must use separate tokens. Set TELEGRAM_BOT_TOKEN for admin_bot.py and MAIN_BOT_TOKEN for generator.py.")

    application = Application.builder().token(TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("about", about))
    application.add_handler(CommandHandler("admin", admin_dashboard))
    application.add_handler(CommandHandler("status", status))
    application.add_handler(CommandHandler("generate", generate))
    application.add_handler(CommandHandler("preview", preview))
    application.add_handler(CommandHandler("fix", fix_options))
    application.add_handler(CommandHandler("cancel_today", cancel_today))
    application.add_handler(CommandHandler("approve", approve))
    application.add_handler(CommandHandler("reject", reject))
    application.add_handler(CommandHandler("archive", archive_command))
    application.add_handler(CommandHandler("pending_groups", pending_groups))
    application.add_handler(CommandHandler("approve_group", approve_group))
    application.add_handler(CommandHandler("revoke_group", revoke_group))
    application.add_handler(CommandHandler("groups", groups))
    application.add_handler(CallbackQueryHandler(button_handler))
    application.add_error_handler(error_handler)

    public_thread = public_runtime.run_public_bot_thread()
    if public_thread:
        logger.info("Public bot runtime started in a separate thread.")
    logger.info("Ph Admin Control Bot is starting...")
    application.run_polling()


if __name__ == "__main__":
    main()
