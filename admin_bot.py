import os
import logging

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
Application,
CommandHandler,
CallbackQueryHandler,
ContextTypes,
)

---------------- CONFIGURATION ----------------

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "").strip()

logging.basicConfig(
format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(name)

---------------- ADMIN CHECK ----------------

def is_admin(update: Update) -> bool:
user = update.effective_user
return bool(user and ADMIN_ID.isdigit() and user.id == int(ADMIN_ID))

async def deny_access(update: Update) -> None:
if update.effective_message:
await update.effective_message.reply_text(
"⛔ This command is available to the administrator only."
)

---------------- DASHBOARD ----------------

def dashboard_keyboard():
return InlineKeyboardMarkup([
[
InlineKeyboardButton("📊 Status", callback_data="status"),
InlineKeyboardButton("📝 Generate", callback_data="generate"),
],
[
InlineKeyboardButton("👁 Preview", callback_data="preview"),
InlineKeyboardButton("✅ Approve", callback_data="approve"),
],
[
InlineKeyboardButton("❌ Reject", callback_data="reject"),
InlineKeyboardButton("ℹ️ Help", callback_data="help"),
],
])

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
await update.effective_message.reply_text(
"🪷 Welcome to Ph Admin Control Bot!\n\n"
"Manage your Daily Current Affairs Bot from here.\n\n"
"Commands:\n"
"/start - Start the bot\n"
"/help - Show commands\n"
"/about - About this bot\n"
"/admin - Open admin dashboard",
)

async def help_command(
update: Update,
context: ContextTypes.DEFAULT_TYPE,
) -> None:
await update.effective_message.reply_text(
"📚 Available commands\n\n"
"Public commands:\n"
"/start\n"
"/help\n"
"/about\n\n"
"Admin commands:\n"
"/admin - Open dashboard\n"
"/status - Check bot status\n"
"/generate - Request a draft\n"
"/preview - Preview draft status\n"
"/approve - Approval placeholder\n"
"/reject - Rejection placeholder\n\n"
"Note: Generation and approval are not yet connected "
"to the actual news and quiz pipeline."
)

async def about(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
await update.effective_message.reply_text(
"🪷 Ph Admin Control Bot\n\n"
"A control panel for the Daily Current Affairs project.\n"
"Content generation, preview, and approval integration "
"will be added in a later step."
)

async def admin_dashboard(
update: Update,
context: ContextTypes.DEFAULT_TYPE,
) -> None:
if not is_admin(update):
await deny_access(update)
return

await update.effective_message.reply_text(
    "🛠 PH ADMIN DASHBOARD\n\n"
    "Choose an action:",
    reply_markup=dashboard_keyboard(),
)

---------------- ADMIN COMMANDS ----------------

async def status(
update: Update,
context: ContextTypes.DEFAULT_TYPE,
) -> None:
if not is_admin(update):
await deny_access(update)
return

await update.effective_message.reply_text(
    "🟢 Admin Control Bot is running.\n\n"
    "📝 Draft generation: Not connected\n"
    "👁 Preview system: Not connected\n"
    "✅ Approval system: Not connected\n"
    "📰 News/RTF/quiz pipeline: Not connected"
)

async def generate(
update: Update,
context: ContextTypes.DEFAULT_TYPE,
) -> None:
if not is_admin(update):
await deny_access(update)
return

await update.effective_message.reply_text(
    "📝 Draft generation is not connected yet.\n\n"
    "No content has been generated or published."
)

async def preview(
update: Update,
context: ContextTypes.DEFAULT_TYPE,
) -> None:
if not is_admin(update):
await deny_access(update)
return

await update.effective_message.reply_text(
    "👁 No draft preview is available yet.\n\n"
    "The preview system must be connected to the content generator."
)

async def approve(
update: Update,
context: ContextTypes.DEFAULT_TYPE,
) -> None:
if not is_admin(update):
await deny_access(update)
return

await update.effective_message.reply_text(
    "⚠️ Approval is not connected to the publishing pipeline.\n\n"
    "Nothing has been published."
)

async def reject(
update: Update,
context: ContextTypes.DEFAULT_TYPE,
) -> None:
if not is_admin(update):
await deny_access(update)
return

await update.effective_message.reply_text(
    "ℹ️ Draft rejection is not connected yet.\n"
    "No content has been changed or published."
)

---------------- BUTTON HANDLER ----------------

async def button_handler(
update: Update,
context: ContextTypes.DEFAULT_TYPE,
) -> None:
query = update.callback_query
await query.answer()

if not is_admin(update):
    await query.edit_message_text(
        "⛔ This dashboard is available to the administrator only."
    )
    return

actions = {
    "status": status,
    "generate": generate,
    "preview": preview,
    "approve": approve,
    "reject": reject,
    "help": help_command,
}

handler = actions.get(query.data)

if handler is None:
    await query.edit_message_text("Unknown action.")
    return

# Reuse the command handler's logic without requiring a command message.
if query.data == "help":
    await query.edit_message_text(
        "📚 Admin commands\n\n"
        "/status - Check status\n"
        "/generate - Request a draft\n"
        "/preview - Preview draft status\n"
        "/approve - Approval placeholder\n"
        "/reject - Rejection placeholder"
    )
else:
    messages = {
        "status": (
            "🟢 Admin Control Bot is running.\n\n"
            "Draft generation, preview, approval, and publishing "
            "are not connected yet."
        ),
        "generate": (
            "📝 Generation is not connected yet.\n"
            "No content has been generated or published."
        ),
        "preview": (
            "👁 Preview is not connected yet.\n"
            "No draft is available."
        ),
        "approve": (
            "⚠️ Approval is not connected yet.\n"
            "Nothing has been published."
        ),
        "reject": (
            "ℹ️ Rejection is not connected yet."
        ),
    }
    await query.edit_message_text(messages[query.data])

---------------- ERROR HANDLER ----------------

async def error_handler(
update: object,
context: ContextTypes.DEFAULT_TYPE,
) -> None:
logger.error(
"An error occurred while processing an update:",
exc_info=context.error,
)

---------------- MAIN ----------------

def main() -> None:
if not TOKEN:
raise RuntimeError(
"TELEGRAM_BOT_TOKEN is missing. Set it in FadeHost environment variables."
)

if not ADMIN_ID.isdigit():
    raise RuntimeError(
        "TELEGRAM_ADMIN_ID is missing or invalid. Set your numeric Telegram user ID."
    )

app = Application.builder().token(TOKEN).build()

app.add_handler(CommandHandler("start", start))
app.add_handler(CommandHandler("help", help_command))
app.add_handler(CommandHandler("about", about))

app.add_handler(CommandHandler("admin", admin_dashboard))
app.add_handler(CommandHandler("status", status))
app.add_handler(CommandHandler("generate", generate))
app.add_handler(CommandHandler("preview", preview))
app.add_handler(CommandHandler("approve", approve))
app.add_handler(CommandHandler("reject", reject))

app.add_handler(CallbackQueryHandler(button_handler))
app.add_error_handler(error_handler)

logger.info("Ph Admin Control Bot is starting...")
app.run_polling()

if name == "main":
main()
