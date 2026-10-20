import os
import logging

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

# ---------------- CONFIGURATION ----------------

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "").strip()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logging.getLogger("httpx").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


# ---------------- ADMIN CHECK ----------------

def is_admin(update: Update) -> bool:
    user = update.effective_user

    return (
        user is not None
        and ADMIN_ID.isdigit()
        and user.id == int(ADMIN_ID)
    )


async def require_admin(update: Update) -> bool:
    if is_admin(update):
        return True

    message = update.effective_message

    if message:
        await message.reply_text(
            "⛔ This command is restricted to the administrator."
        )

    return False


# ---------------- DASHBOARD ----------------

def dashboard_keyboard() -> InlineKeyboardMarkup:
    keyboard = [
        [
            InlineKeyboardButton(
                "📊 Status",
                callback_data="status",
            ),
            InlineKeyboardButton(
                "📝 Generate",
                callback_data="generate",
            ),
        ],
        [
            InlineKeyboardButton(
                "👁 Preview",
                callback_data="preview",
            ),
            InlineKeyboardButton(
                "✅ Approve",
                callback_data="approve",
            ),
        ],
        [
            InlineKeyboardButton(
                "❌ Reject",
                callback_data="reject",
            ),
            InlineKeyboardButton(
                "ℹ️ Help",
                callback_data="help",
            ),
        ],
    ]

    return InlineKeyboardMarkup(keyboard)


# ---------------- PUBLIC COMMANDS ----------------

async def start(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    await update.effective_message.reply_text(
        "🪷 Welcome to Ph Admin Control Bot!\n\n"
        "Your control panel for the Daily Current Affairs project.\n\n"
        "Commands:\n"
        "/start - Start the bot\n"
        "/help - Show commands\n"
        "/about - About the bot\n"
        "/admin - Open admin dashboard"
    )


async def help_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    await update.effective_message.reply_text(
        "📚 COMMANDS\n\n"
        "Public:\n"
        "/start\n"
        "/help\n"
        "/about\n\n"
        "Administrator:\n"
        "/admin - Open dashboard\n"
        "/status - Check bot status\n"
        "/generate - Request content generation\n"
        "/preview - Check draft preview\n"
        "/approve - Approval placeholder\n"
        "/reject - Rejection placeholder\n\n"
        "Note: Content generation, approval, and publishing "
        "are not connected to the main bot yet."
    )


async def about(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    await update.effective_message.reply_text(
        "🪷 PH ADMIN CONTROL BOT\n\n"
        "A control panel for the Daily Current Affairs project.\n\n"
        "The dashboard is operational when the bot is running. "
        "Integration with the news, RTF, and quiz generator "
        "is a separate step."
    )


# ---------------- ADMIN DASHBOARD ----------------

async def admin_dashboard(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not await require_admin(update):
        return

    await update.effective_message.reply_text(
        "🛠 PH ADMIN DASHBOARD\n\n"
        "Choose an action:",
        reply_markup=dashboard_keyboard(),
    )


# ---------------- ADMIN COMMANDS ----------------

async def status(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not await require_admin(update):
        return

    await update.effective_message.reply_text(
        "🟢 ADMIN BOT STATUS\n\n"
        "Admin Control Bot: Running\n"
        "Dashboard: Available\n\n"
        "Main content generator: Not connected\n"
        "Draft preview system: Not connected\n"
        "Approval workflow: Not connected\n"
        "Automatic publishing: Not connected"
    )


async def generate(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not await require_admin(update):
        return

    await update.effective_message.reply_text(
        "📝 GENERATION NOT CONNECTED\n\n"
        "The main news and quiz generator has not been connected "
        "to this dashboard yet.\n\n"
        "No content has been generated or published."
    )


async def preview(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not await require_admin(update):
        return

    await update.effective_message.reply_text(
        "👁 DRAFT PREVIEW\n\n"
        "The draft storage and preview system are not connected yet.\n\n"
        "There is no draft available to preview."
    )


async def approve(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not await require_admin(update):
        return

    await update.effective_message.reply_text(
        "⚠️ APPROVAL UNAVAILABLE\n\n"
        "The approval workflow is not connected to the publishing "
        "system yet.\n\n"
        "Nothing has been published."
    )


async def reject(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    if not await require_admin(update):
        return

    await update.effective_message.reply_text(
        "ℹ️ REJECTION UNAVAILABLE\n\n"
        "The draft management system is not connected yet.\n\n"
        "No content has been changed."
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
        await query.message.reply_text(
            "⛔ This dashboard is restricted to the administrator."
        )
        return

    responses = {
        "status": (
            "🟢 ADMIN BOT STATUS\n\n"
            "Admin Control Bot: Running\n"
            "Dashboard: Available\n\n"
            "Content generator: Not connected\n"
            "Draft preview: Not connected\n"
            "Approval workflow: Not connected\n"
            "Publishing: Not connected"
        ),
        "generate": (
            "📝 GENERATION NOT CONNECTED\n\n"
            "The main content generator has not been integrated yet.\n"
            "No content has been published."
        ),
        "preview": (
            "👁 PREVIEW NOT AVAILABLE\n\n"
            "The draft storage system has not been connected yet."
        ),
        "approve": (
            "⚠️ APPROVAL NOT CONNECTED\n\n"
            "Nothing has been published."
        ),
        "reject": (
            "ℹ️ REJECTION NOT CONNECTED\n\n"
            "No content has been changed."
        ),
        "help": (
            "📚 ADMIN COMMANDS\n\n"
            "/admin - Dashboard\n"
            "/status - Bot status\n"
            "/generate - Generate content\n"
            "/preview - Preview draft\n"
            "/approve - Approve draft\n"
            "/reject - Reject draft"
        ),
    }

    response = responses.get(query.data)

    if response is None:
        await query.message.reply_text("Unknown dashboard action.")
        return

    await query.message.reply_text(response)


# ---------------- ERROR HANDLER ----------------

async def error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    error = context.error

    if error is not None:
        logger.error(
            "An error occurred while processing an update.",
            exc_info=(
                type(error),
                error,
                error.__traceback__,
            ),
        )


# ---------------- MAIN ----------------

def main() -> None:
    if not TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is missing from environment variables."
        )

    if not ADMIN_ID.isdigit():
        raise RuntimeError(
            "TELEGRAM_ADMIN_ID is missing or must be a numeric Telegram ID."
        )

    application = (
        Application.builder()
        .token(TOKEN)
        .build()
    )

    # Public commands
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("about", about))

    # Administrator commands
    application.add_handler(
        CommandHandler("admin", admin_dashboard)
    )
    application.add_handler(CommandHandler("status", status))
    application.add_handler(CommandHandler("generate", generate))
    application.add_handler(CommandHandler("preview", preview))
    application.add_handler(CommandHandler("approve", approve))
    application.add_handler(CommandHandler("reject", reject))

    # Dashboard buttons
    application.add_handler(
        CallbackQueryHandler(button_handler)
    )

    # Error logging
    application.add_error_handler(error_handler)

    logger.info("Ph Admin Control Bot is starting...")

    application.run_polling()


if __name__ == "__main__":
    main()
