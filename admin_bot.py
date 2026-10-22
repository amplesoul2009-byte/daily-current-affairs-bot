import asyncio
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

import generator
import public_runtime

# ---------------- CONFIGURATION ----------------
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()  # Admin Control Bot token
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "").strip()
DRAFT_FILE = Path(os.getenv("DRAFT_FILE", "data/current_draft.json"))
ARCHIVE_DIR = Path(os.getenv("ARCHIVE_DIR", "data/archive"))
MIN_APPROVAL_STORIES = max(1, int(os.getenv("MIN_APPROVAL_STORIES", "30")))
MIN_APPROVAL_QUIZ = max(35, int(os.getenv("MIN_APPROVAL_QUIZ", "35")))

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# Serialize generate/approve/reject operations in this process.
workflow_lock = threading.Lock()


# ---------------- ADMIN / STORAGE ----------------
def is_admin(update: Update) -> bool:
    user = update.effective_user
    return user is not None and ADMIN_ID.isdigit() and user.id == int(ADMIN_ID)


async def require_admin(update: Update) -> bool:
    if is_admin(update):
        return True
    message = update.effective_message
    if message:
        await message.reply_text("⛔ This command is restricted to the administrator.")
    return False


def load_state() -> dict[str, Any]:
    try:
        if DRAFT_FILE.exists():
            with DRAFT_FILE.open("r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        logger.exception("Could not read draft state file")
    return {}


def save_state(state: dict[str, Any]) -> None:
    DRAFT_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = DRAFT_FILE.with_suffix(DRAFT_FILE.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    temp.replace(DRAFT_FILE)


def pending_draft() -> dict[str, Any] | None:
    state = load_state()
    if state.get("status") == "pending" and isinstance(state.get("bulletin"), dict):
        return state
    return None


def build_preview(bulletin: dict[str, Any]) -> str:
    lines = [
        f"🪷 DAILY CURRENT AFFAIRS — {generator.CURRENT_DATE}",
        "🔎 PRIVATE DRAFT — NOT PUBLISHED",
        f"📊 Stories: {sum(len(s.get('stories', [])) for s in bulletin.get('sections', []))} | Quiz questions: {len(bulletin.get('quiz', []))}",
        "",
    ]
    for section in bulletin.get("sections", []):
        lines.append(f"\n📌 {section.get('name', 'Section')}")
        for story in section.get("stories", []):
            lines.append(f"• {story.get('headline', '')}")
            lines.append(f"  {story.get('summary', '')}")
            if story.get("url"):
                lines.append(f"  Source: {story['url']}")
    lines.append("\n📝 QUIZ DRAFT")
    quiz = bulletin.get("quiz", [])
    if not quiz:
        lines.append("No quiz questions passed validation.")
    for i, q in enumerate(quiz, 1):
        lines.append(f"\nQ{i}. {q.get('question', '')}")
        for j, option in enumerate(q.get("options", [])):
            lines.append(f"  {chr(65 + j)}. {option}")
        options = q.get("options", [])
        correct_id = q.get("correct_option_id")
        if isinstance(correct_id, int) and 0 <= correct_id < len(options):
            lines.append(f"  Answer: {options[correct_id]}")
        if q.get("explanation"):
            lines.append(f"  Explanation: {q['explanation']}")
        if q.get("url"):
            lines.append(f"  Source: {q['url']}")
    return "\n".join(lines)


async def send_long_message(update: Update, text: str) -> None:
    # Telegram text messages are limited to 4096 characters; leave a margin.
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
        [InlineKeyboardButton("👁 Preview", callback_data="preview"), InlineKeyboardButton("✅ Approve & Publish", callback_data="approve")],
        [InlineKeyboardButton("❌ Reject", callback_data="reject"), InlineKeyboardButton("ℹ️ Help", callback_data="help")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "🪷 Welcome to Ph Admin Control Bot!\n\n"
        "Generate a private draft, review it, then approve it before publishing.\n\n"
        "/admin — dashboard\n/help — commands\n/about — about\n/archive — list or retrieve saved bulletins"
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "📚 COMMANDS\n\nPublic: /start /help /about\n\n"
        "Admin: /admin /status /generate /preview /approve /reject /archive [YYYY-MM-DD]\n"
        "/pending_groups /approve_group <chat_id> /revoke_group <chat_id> /groups\n\n"
        "Public bot commands: /today /yesterday /news YYYY-MM-DD /quiz /quiz_weekly /quiz_monthly /leaderboard_daily /leaderboard_weekly /leaderboard_monthly /notes_daily /monthly_notes.\n\n"
        "Workflow: Generate → Preview → Approve. Nothing is sent to the channel before approval."
    )


async def about(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        "🪷 PH ADMIN CONTROL BOT\n\n"
        "Private approval dashboard for the Daily Current Affairs generator. "
        "The admin bot uses its own token; publishing uses MAIN_BOT_TOKEN."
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
    tokens_separate = bool(generator.BOT_TOKEN and TOKEN and generator.BOT_TOKEN != TOKEN)
    generator_ready = bool(
        tokens_separate
        and generator.CHAT_ID
        and (generator.GEMINI_KEY or generator.GROQ_KEY)
    )
    await update.effective_message.reply_text(
        "🟢 ADMIN BOT STATUS\n\n"
        "Admin Control Bot: Running\n"
        f"Generator configuration: {'Ready' if generator_ready else 'Missing required environment variables or separate publishing token'}\n"
        f"Pending draft: {'Yes' if draft_status == 'pending' else 'No'}\n"
        f"Last workflow state: {draft_status}\n\n"
        "Publishing is only triggered by /approve."
    )


# ---------------- GENERATION ----------------
def generate_draft_sync() -> dict[str, Any]:
    with workflow_lock:
        existing = load_state()
        if existing.get("status") == "pending":
            raise RuntimeError("A draft is already awaiting approval. Use /preview or /reject first.")
        if not generator.BOT_TOKEN:
            raise RuntimeError("MAIN_BOT_TOKEN is missing. Set it to the Daily Current Affairs publishing bot token.")
        if generator.BOT_TOKEN == TOKEN:
            raise RuntimeError(
                "Security stop: admin and publishing bots must use separate Telegram tokens. "
                "Set TELEGRAM_BOT_TOKEN to the admin bot token and MAIN_BOT_TOKEN to the publishing bot token."
            )
        if not generator.CHAT_ID:
            raise RuntimeError("TELEGRAM_CHAT_ID is missing.")
        if not (generator.GEMINI_KEY or generator.GROQ_KEY):
            raise RuntimeError("Set GEMINI_API_KEY or GROQ_API_KEY.")

        articles = generator.collect_news()
        if not articles:
            raise RuntimeError("No RSS articles were collected; stopped to avoid fabricated news.")
        raw = generator.generate_bulletin(articles)
        bulletin = generator.validate_bulletin(raw)
        # Shuffle each question exactly once before preview. The saved draft is the
        # exact quiz that will be published, so answers cannot drift after approval.
        bulletin["quiz"] = generator.prepare_quiz(bulletin)
        story_count = sum(len(section.get("stories", [])) for section in bulletin.get("sections", []))
        if story_count == 0:
            raise RuntimeError("No valid news stories remained after validation.")
        quiz_count = len(bulletin.get("quiz", []))
        required_quiz_count = max(MIN_APPROVAL_QUIZ, story_count + 5)
        logger.info(
            "Validated draft counts: stories=%d, quiz=%d; approval minimums are stories>=%d and quiz>=%d (stories + 5)",
            story_count, quiz_count, MIN_APPROVAL_STORIES, required_quiz_count,
        )
        if story_count < MIN_APPROVAL_STORIES or quiz_count < required_quiz_count:
            logger.warning("Draft generated below approval threshold; it will remain private and /approve will be blocked")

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
            f"News stories: {state['story_count']}\nQuiz questions: {state['quiz_count']}\n\n"
            "Use /preview to review it, then /approve to publish or /reject to discard."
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


# ---------------- PERSISTENT LOCAL ARCHIVE ----------------
def archive_published_state(state: dict[str, Any]) -> Path:
    """Save the approved bulletin for historical retrieval on persistent hosts."""
    bulletin = state.get("bulletin")
    if not isinstance(bulletin, dict):
        raise RuntimeError("Cannot archive a missing bulletin.")
    created = str(state.get("created_at", ""))
    try:
        date_key = generator.datetime.fromisoformat(created).astimezone(generator.IST).strftime("%Y-%m-%d")
    except Exception:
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
    """Publish the news and daily RTF first so the archive is available before poll delivery."""
    bulletin = state["bulletin"]
    # These functions use generator.BOT_TOKEN, which is MAIN_BOT_TOKEN on the host.
    generator.send_bulletin_messages(bulletin)
    rtf_path = generator.save_rtf(bulletin)
    generator.send_rtf_document(rtf_path)


async def approve(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    with workflow_lock:
        state = load_state()
        if state.get("status") != "pending" or not isinstance(state.get("bulletin"), dict):
            await update.effective_message.reply_text("⚠️ No pending draft to approve. Use /generate first.")
            return
        bulletin = state["bulletin"]
        actual_stories = sum(len(section.get("stories", [])) for section in bulletin.get("sections", []))
        actual_quiz = len(bulletin.get("quiz", []))
        required_quiz_count = max(MIN_APPROVAL_QUIZ, actual_stories + 5)
        if actual_stories < MIN_APPROVAL_STORIES or actual_quiz < required_quiz_count:
            await update.effective_message.reply_text(
                "⛔ PUBLICATION BLOCKED — draft is incomplete. Nothing has been sent.\n\n"
                f"Current draft: {actual_stories} stories, {actual_quiz} quiz questions.\n"
                f"Minimum required: {MIN_APPROVAL_STORIES} stories and at least {required_quiz_count} quiz questions (35 minimum, or stories + 5).\n\n"
                "Review the draft and retry generation when source coverage/API limits allow. No stories or questions will be fabricated to meet the target."
            )
            return
        state["story_count"] = actual_stories
        state["quiz_count"] = actual_quiz
        state["status"] = "publishing"
        state["approved_at"] = generator.datetime.now(generator.IST).isoformat()
        save_state(state)
    notice = await update.effective_message.reply_text("🚀 Approval received. Publishing the bulletin, RTF document, and quiz now…")
    try:
        await asyncio.to_thread(publish_sync, state)
        # Save the approved news/notes before publishing the long sequence of polls.
        # If Telegram later rejects a poll, the already-sent news remains retrievable.
        archive_path = await asyncio.to_thread(archive_published_state, state)
        quiz = state.get("bulletin", {}).get("quiz", [])
        if quiz:
            await asyncio.to_thread(generator.publish_quiz_polls, quiz)
        with workflow_lock:
            state["status"] = "published"
            state["archive_path"] = str(archive_path)
            state.pop("bulletin", None)
            save_state(state)
        published_quiz_count = int(state.get("quiz_count", 0))
        await notice.edit_text(
            "✅ Published successfully: news bulletin and RTF document.\n"
            f"Quiz polls published: {published_quiz_count}.\n"
            f"Archive saved: {state.get('archive_path', 'local archive')}"
        )
    except Exception as exc:
        logger.exception("Publishing failed or may be partially complete")
        with workflow_lock:
            state["status"] = "publishing_failed_check_channel"
            state["error"] = str(exc)[:1000]
            save_state(state)
        await notice.edit_text(
            "⚠️ Publishing stopped because Telegram/API returned an error. Some items may already have been sent, so I have disabled automatic retry to avoid duplicates. Check the channel before trying anything again.\n\n"
            f"Error: {str(exc)[:1000]}"
        )




async def archive_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show recent archived bulletin dates; /archive YYYY-MM-DD sends that day's RTF."""
    if not await require_admin(update):
        return
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    if context.args:
        date_key = context.args[0].strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_key):
            await update.effective_message.reply_text("Use /archive YYYY-MM-DD")
            return
        path = ARCHIVE_DIR / f"{date_key}.json"
        if not path.is_file():
            await update.effective_message.reply_text(f"No archived bulletin for {date_key}.")
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            bulletin = data["bulletin"]
            rtf_path = await asyncio.to_thread(generator.save_rtf, bulletin)
            await update.effective_message.reply_document(document=Path(rtf_path).open("rb"), filename=f"Daily_Current_Affairs_{date_key}.rtf", caption=f"🪷 Archived RTF notes — {date_key}\nCreated by Ph")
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
    if approved:
        lines.extend(f"• {group_id}" for group_id in approved)
    else:
        lines.append("No approved groups are configured.")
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
    if not is_admin(update):
        if query.message:
            await query.message.reply_text("⛔ This dashboard is restricted to the administrator.")
        return
    handlers = {
        "status": status,
        "generate": generate,
        "preview": preview,
        "approve": approve,
        "reject": reject,
        "help": help_command,
    }
    handler = handlers.get(query.data)
    if handler is None:
        if query.message:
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
        raise RuntimeError(
            "Admin and publishing bots must use separate tokens. "
            "Use TELEGRAM_BOT_TOKEN for admin_bot.py and MAIN_BOT_TOKEN for generator.py."
        )

    application = Application.builder().token(TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("about", about))
    application.add_handler(CommandHandler("admin", admin_dashboard))
    application.add_handler(CommandHandler("status", status))
    application.add_handler(CommandHandler("generate", generate))
    application.add_handler(CommandHandler("preview", preview))
    application.add_handler(CommandHandler("approve", approve))
    application.add_handler(CommandHandler("reject", reject))
    application.add_handler(CommandHandler("archive", archive_command))
    application.add_handler(CommandHandler("pending_groups", pending_groups))
    application.add_handler(CommandHandler("approve_group", approve_group))
    application.add_handler(CommandHandler("revoke_group", revoke_group))
    application.add_handler(CommandHandler("groups", groups))
    application.add_handler(CallbackQueryHandler(button_handler))
    application.add_error_handler(error_handler)
    # The public/publishing bot uses a different token. It handles group commands,
    # PollAnswer updates, and group-local final leaderboards while this process
    # continues to own the private approval dashboard.
    public_thread = public_runtime.run_public_bot_thread()
    if public_thread:
        logger.info("Public bot runtime started in a separate thread.")
    logger.info("Ph Admin Control Bot is starting...")
    application.run_polling()


if __name__ == "__main__":
    main()
