import os
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
Application,
CommandHandler,
CallbackQueryHandler,
ContextTypes,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(name)

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID")

def is_admin(user_id: int) -> bool:
return ADMIN_ID is not None and str(user_id) == ADMIN_ID

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
await update.message.reply_text(
"👋 Welcome to Ph Admin Control Bot!\n\n"
"Use /help to see available commands."
)

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
await update.message.reply_text(
"📌 Available commands\n\n"
"/start - Start the bot\n"
"/help - Show help\n"
"/about - About this bot\n"
"/admin - Open admin dashboard\n"
"/status - Check bot status\n"
"/generate - Prepare a content draft"
)

async def about(update: Update, context: ContextTypes.DEFAULT_TYPE):
await update.message.reply_text(
"Ph Admin Control Bot\n"
"Manage daily current affairs and quiz approvals."
)

async def admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
if not is_admin(update.effective_user.id):
await update.message.reply_text("⛔ Admin access only.")
return

keyboard = [
    [InlineKeyboardButton("📰 Generate News", callback_data="generate_news")],
    [InlineKeyboardButton("📝 Generate Quiz", callback_data="generate_quiz")],
    [InlineKeyboardButton("📊 Status", callback_data="status")],
]

await update.message.reply_text(
    "⚙️ Admin Dashboard",
    reply_markup=InlineKeyboardMarkup(keyboard),
)

async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
if not is_admin(update.effective_user.id):
await update.message.reply_text("⛔ Admin access only.")
return

await update.message.reply_text("✅ Admin Control Bot is running.")

async def generate(update: Update, context: ContextTypes.DEFAULT_TYPE):
if not is_admin(update.effective_user.id):
await update.message.reply_text("⛔ Admin access only.")
return

await update.message.reply_text(
    "Draft generation is not connected yet. "
    "We'll connect it to your existing news and quiz code next."
)

async def dashboard_callback(
update: Update, context: ContextTypes.DEFAULT_TYPE
):
query = update.callback_query
await query.answer()

if not is_admin(query.from_user.id):
    await query.edit_message_text("⛔ Admin access only.")
    return

if query.data == "generate_news":
    text = "📰 News draft generation will be connected next."
elif query.data == "generate_quiz":
    text = "📝 Quiz draft generation will be connected next."
elif query.data == "status":
    text = "✅ Admin Control Bot is running."
else:
    text = "Unknown action."

await query.edit_message_text(text)

def main():
if not TOKEN:
raise RuntimeError("TELEGRAM_BOT_TOKEN is missing.")

if not ADMIN_ID:
    raise RuntimeError("TELEGRAM_ADMIN_ID is missing.")

app = Application.builder().token(TOKEN).build()

app.add_handler(CommandHandler("start", start))
app.add_handler(CommandHandler("help", help_command))
app.add_handler(CommandHandler("about", about))
app.add_handler(CommandHandler("admin", admin))
app.add_handler(CommandHandler("status", status))
app.add_handler(CommandHandler("generate", generate))
app.add_handler(CallbackQueryHandler(dashboard_callback))

logger.info("Starting Ph Admin Control Bot")
app.run_polling()

if name == "main":
main()
