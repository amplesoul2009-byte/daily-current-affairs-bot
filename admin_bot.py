import asyncio
import json
import logging
import os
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

# ---------------- CONFIGURATION ----------------
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "").strip()
DRAFT_FILE = Path(os.getenv("DRAFT_FILE", "data/current_draft.json"))

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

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
        await message.reply_text(
            "⛔ This command is restricted to the administrator."
        )
    return False


def load_state() -> dict[str, Any]:
    try:
        if DRAFT_FILE.exists():
            with DRAFT_FILE.open("r", encoding="utf-8") as file:
                data = json.load(file)
                return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        logger.exception("Could not read draft state file")

    return {}


def save_state(state: dict[str, Any]) -> None:
    DRAFT_FILE.parent.mkdir(parents=True, exist_ok=True)

    temp = DRAFT_FILE.with_suffix(DRAFT_FILE.suffix + ".tmp")

    with temp.open("w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)

    temp.replace(DRAFT_FILE)


def pending_draft() -> dict[str, Any] | None:
    state = load_state()

    if (
        state.get("status") == "pending"
        and isinstance(state.get("bulletin"), dict)
    ):
        return state

    return None


# ---------------- PREVIEW ----------------
def build_preview(bulletin: dict[str, Any]) -> str:
    lines = [
        f"🪷 DAILY CURRENT AFFAIRS — {generator.CURRENT_DATE}",
        "🔎 PRIVATE DRAFT — NOT PUBLISHED",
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

    for index, question in enumerate(quiz, 1):
        lines.append(f"\nQ{index}. {question.get('question', '')}")

        options = question.get("options", [])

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

            chunk = text[:split_at]
            text = text[split_at:].lstrip("\n")

        await message.reply_text(
            chunk,
            disable_web_page_preview=True,
        )


# ---------------- DASHBOARD ----------------
def dashboard_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 Status", callback_data="status"),
            InlineKeyboardButton("📝 Generate", callback_data="generate"),
        ],
        [
            InlineKeyboardButton("👁 Preview", callback_data="preview"),
            InlineKeyboardButton("✅ Approve & Publish", callback_data="approve"),
        ],
        [
            InlineKeyboardButton("❌ Reject", callback_data="reject"),
            InlineKeyboardButton("ℹ️ Help", callback_data="help"),
        ],
    ])


async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    await update.effective_message.reply_text(
        "🪷 Welcome to Ph Admin Control Bot!\n\n"
        "Generate a private draft, review it, then approve it before publishing.\n\n"
        "/admin — dashboard\n"
        "/help — commands\n"
        "/about — about"
    )


async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    await update.effective_message.reply_text(
        "📚 COMMANDS\n\n"
        "Public: /start /help /about\n\n"
        "Admin: /admin /status /generate /preview /approve /reject\n\n"
        "Workflow: Generate → Preview → Approve.\n"
        "Nothing is published before approval."
    )


async def about(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    await update.effective_message.reply_text(
        "🪷 PH ADMIN CONTROL BOT\n\n"
        "Private approval dashboard for Daily Current Affairs By Ph.\n"
        "The admin bot uses its own token; publishing uses MAIN_BOT_TOKEN."
    )


async def admin_dashboard(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not await require_admin(update):
        return

    await update.effective_message.reply_text(
        "🛠 PH ADMIN DASHBOARD\n\nChoose an action:",
        reply_markup=dashboard_keyboard(),
    )


# ---------------- STATUS ----------------
def has_provider_key() -> bool:
    return any(
        bool(getattr(generator, name, ""))
        for name in (
            "GEMINI_KEY",
            "OPENROUTER_KEY",
            "GROQ_KEY",
        )
    )


async def status(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not await require_admin(update):
        return

    state = load_state()
    draft_status = state.get("status", "none")

    tokens_separate = bool(
        generator.BOT_TOKEN
        and TOKEN
        and generator.BOT_TOKEN != TOKEN
    )

    generator_ready = bool(
        tokens_separate
        and generator.CHAT_ID
        and has_provider_key()
    )

    await update.effective_message.reply_text(
        "🟢 ADMIN BOT STATUS\n\n"
        "Admin Control Bot: Running\n"
        f"Generator configuration: "
        f"{'Ready' if generator_ready else 'Missing configuration'}\n"
        f"Pending draft: {'Yes' if draft_status == 'pending' else 'No'}\n"
        f"Last workflow state: {draft_status}\n\n"
        "Publishing is only triggered by /approve."
    )


# ---------------- GENERATION ----------------
def generate_draft_sync() -> dict[str, Any]:
    with workflow_lock:
        existing = load_state()

        if existing.get("status") == "pending":
            raise RuntimeError(
                "A draft is already awaiting approval. "
                "Use /preview or /reject first."
            )

        if not generator.BOT_TOKEN:
            raise RuntimeError(
                "MAIN_BOT_TOKEN is missing. Set it to the publishing bot token."
            )

        if generator.BOT_TOKEN == TOKEN:
            raise RuntimeError(
                "Security stop: admin and publishing bots must use separate tokens."
            )

        if not generator.CHAT_ID:
            raise RuntimeError("TELEGRAM_CHAT_ID is missing.")

        if not has_provider_key():
            raise RuntimeError(
                "Set GEMINI_API_KEY, OPENROUTER_API_KEY, or GROQ_API_KEY."
            )

        articles = generator.collect_news()

        if not articles:
            raise RuntimeError(
                "No RSS articles were collected. "
                "Stopped to avoid fabricating news."
            )

        raw = generator.generate_bulletin(articles)
        bulletin = generator.validate_bulletin(raw)

        story_count = sum(
            len(section.get("stories", []))
            for section in bulletin.get("sections", [])
        )

        if story_count == 0:
            raise RuntimeError(
                "No valid news stories remained after validation."
            )

        state = {
            "status": "pending",
            "created_at": generator.datetime.now(
                generator.IST
            ).isoformat(),
            "story_count": story_count,
            "quiz_count": len(bulletin.get("quiz", [])),
            "bulletin": bulletin,
        }

        save_state(state)
        return state


async def generate(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not await require_admin(update):
        return

    if pending_draft():
        await update.effective_message.reply_text(
            "⚠️ A draft is already waiting for approval.\n"
            "Use /preview or /reject before generating another."
        )
        return

    notice = await update.effective_message.reply_text(
        "⏳ Collecting RSS news and preparing the draft.\n\n"
        "This may take a few minutes. Nothing will be published yet."
    )

    try:
        state = await asyncio.to_thread(generate_draft_sync)

        await notice.edit_text(
            "✅ DRAFT GENERATED — NOT PUBLISHED\n\n"
            f"News stories: {state['story_count']}\n"
            f"Quiz questions: {state['quiz_count']}\n\n"
            "Use /preview to review it, then /approve to publish "
            "or /reject to discard."
        )

    except Exception as exc:
        logger.exception("Draft generation failed")

        await notice.edit_text(
            "❌ Generation failed. Nothing was published.\n\n"
            f"Reason: {str(exc)[:1500]}"
        )


async def preview(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not await require_admin(update):
        return

    state = pending_draft()

    if not state:
        await update.effective_message.reply_text(
            "👁 No pending draft is available. Use /generate first."
        )
        return

    await send_long_message(
        update,
        build_preview(state["bulletin"]),
    )


# ---------------- APPROVE / PUBLISH ----------------
def publish_sync(state: dict[str, Any]) -> None:
    bulletin = state["bulletin"]

    generator.send_bulletin_messages(bulletin)

    rtf_path = generator.save_rtf(bulletin)
    generator.send_rtf_document(rtf_path)

    quiz = bulletin.get("quiz", [])

    if quiz:
        generator.publish_quiz_polls(quiz)


async def approve(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not await require_admin(update):
        return

    with workflow_lock:
        state = load_state()

        if (
            state.get("status") != "pending"
            or not isinstance(state.get("bulletin"), dict)
        ):
            await update.effective_message.reply_text(
                "⚠️ No pending draft to approve. Use /generate first."
            )
            return

        state["status"] = "publishing"
        state["approved_at"] = generator.datetime.now(
            generator.IST
        ).isoformat()

        save_state(state)

    notice = await update.effective_message.reply_text(
        "🚀 Approval received.\n"
        "Publishing the bulletin, RTF document, and quiz polls…"
    )

    try:
        await asyncio.to_thread(publish_sync, state)

        with workflow_lock:
            state["status"] = "published"
            state.pop("bulletin", None)
            save_state(state)

        await notice.edit_text(
            "✅ Published successfully: news bulletin, RTF document, "
            "and approved quiz polls."
        )

    except Exception as exc:
        logger.exception("Publishing failed or may be partially complete")

        with workflow_lock:
            state["status"] = "publishing_failed_check_channel"
            state["error"] = str(exc)[:1000]
            save_state(state)

        await notice.edit_text(
            "⚠️ Publishing failed or may be incomplete.\n"
            "Some items may already have been sent, so automatic retry "
            "is disabled to prevent duplicates.\n\n"
            "Check the destination before trying again.\n\n"
            f"Error: {str(exc)[:1000]}"
        )


async def reject(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not await require_admin(update):
        return

    with workflow_lock:
        state = load_state()

        if state.get("status") != "pending":
            await update.effective_message.reply_text(
                "ℹ️ There is no pending draft to reject."
            )
            return

        state["status"] = "rejected"
        state["rejected_at"] = generator.datetime.now(
            generator.IST
        ).isoformat()
        state.pop("bulletin", None)

        save_state(state)

    await update.effective_message.reply_text(
        "❌ Draft rejected and discarded. Nothing was published."
    )


# ---------------- BUTTON HANDLER ----------------
async def button_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    query = update.callback_query

    if query is None:
        return

    await query.answer()

    if not is_admin(update):
        if query.message:
            await query.message.reply_text(
                "⛔ This dashboard is restricted to the administrator."
            )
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


# ---------------- ERROR HANDLER ----------------
async def error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    error = context.error

    if error is not None:
        logger.error(
            "An error occurred while processing an update.",
            exc_info=(type(error), error, error.__traceback__),
        )


# ---------------- MAIN ----------------
def main() -> None:
    if not TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is missing for the Admin Control Bot."
        )

    if not ADMIN_ID.isdigit():
        raise RuntimeError(
            "TELEGRAM_ADMIN_ID is missing or must be a numeric Telegram ID."
        )

    if generator.BOT_TOKEN and generator.BOT_TOKEN == TOKEN:
        raise RuntimeError(
            "Admin and publishing bots must use separate tokens. "
            "Use TELEGRAM_BOT_TOKEN for admin_bot.py and "
            "MAIN_BOT_TOKEN for generator.py."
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

    application.add_handler(
        CallbackQueryHandler(button_handler)
    )

    application.add_error_handler(error_handler)

    logger.info("Ph Admin Control Bot is starting...")
    application.run_polling()


if __name__ == "__main__":
    main()
