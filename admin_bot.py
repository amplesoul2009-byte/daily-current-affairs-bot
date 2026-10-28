# -*- coding: utf-8 -*-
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

from telegram import (Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand, BotCommandScopeDefault, BotCommandScopeChat)
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

import generator
import grammar_engine
import public_runtime

# ---------------- CONFIGURATION ----------------
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()  # private admin bot
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "").strip()
AUTHOR_ID = os.getenv("TELEGRAM_AUTHOR_ID", "").strip()
# Optional comma-separated extra owner/author IDs. Only these IDs can use this private bot.
EXTRA_AUTHORIZED_IDS = {
    value.strip() for value in os.getenv("TELEGRAM_AUTHORIZED_IDS", "").split(",")
    if value.strip().isdigit()
}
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
    """True only for the configured admin, author, or explicitly authorized IDs."""
    user = update.effective_user
    if user is None:
        return False
    allowed = set(EXTRA_AUTHORIZED_IDS)
    if ADMIN_ID.isdigit():
        allowed.add(ADMIN_ID)
    if AUTHOR_ID.isdigit():
        allowed.add(AUTHOR_ID)
    return str(user.id) in allowed


async def require_admin(update: Update) -> bool:
    message = update.effective_message
    if not is_admin(update):
        if message:
            await message.reply_text("⛔ This private admin bot is restricted to the configured admin/author accounts.")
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
        [InlineKeyboardButton("✅ Approve Draft", callback_data="approve"), InlineKeyboardButton("📤 Publish", callback_data="publish")],
        [InlineKeyboardButton("❌ Reject", callback_data="reject"), InlineKeyboardButton("ℹ️ Help", callback_data="help")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_message:
        return
    if not is_admin(update):
        await update.effective_message.reply_text(
            "🔒 This bot is private. Access is limited to the configured admin/author accounts."
        )
        return
    if update.effective_chat is None or update.effective_chat.type != "private":
        await update.effective_message.reply_text(
            "🔒 Please use the Admin Control Bot in a private chat."
        )
        return
    await update.effective_message.reply_text(
        "🪷 Welcome to Ph Admin Control Bot!\n\n"
        "Generate and review a draft, approve it without publishing, then publish bulletin, RTF notes, and quiz polls independently to groups you select.\n\n"
        "/admin — dashboard\n/help — full command list\n/about — about"
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    await update.effective_message.reply_text(
        "📚 PH ADMIN CONTROL BOT — PRIVATE COMMANDS\n\n"
        "WORKFLOW\n"
        "/generate — create a private draft\n"
        "/preview — review bulletin and quiz\n"
        "/fix — repair overlong quiz poll options\n"
        "/approve — approve only; sends nothing\n"
        "/publish — choose content type to publish\n"
        "/publish_bulletin — choose groups for bulletin only\n"
        "/publish_rtf — choose groups for RTF notes only\n"
        "/publish_quiz — choose groups for quiz polls only\n"
        "/status — workflow and delivery status\n"
        "/reject — discard pending/approved draft\n"
        "/cancel_today — back up/cancel today's workflow\n"
        "/refresh_workflow — recover a stuck workflow after explicit confirmation\n"
        "/cancel_all — back up and cancel current workflow state (confirmation required)\n"
        "/archive [YYYY-MM-DD] — list/retrieve archive\n\n"
        "GROUP ACCESS\n"
        "/pending_groups — list access requests\n"
        "/approve_group <chat_id> — approve group\n"
        "/revoke_group <chat_id> — revoke group\n"
        "/groups — list approved/stored groups\n\n"
        "GENERAL\n/start /help /about /admin\n\n"
        "Each content type has its own group selection and confirmation. Only selected, currently approved groups receive that content. This command list is visible only to authorized admin/author accounts.\n"
        "ENGLISH GRAMMAR QUIZZES\n"
        "/grammar_generate — generate 60 fresh questions (30 Basic + 30 Banking Prelims)\n"
        "/grammar_preview — preview current grammar draft\n"
        "/grammar_approve — approve grammar draft without publishing\n"
        "/grammar_publish <group_id> — select an approved group and confirm publishing\n"
        "/grammar_status — show grammar set status\n\n"
        f"Daily CA quiz target: {generator.QUIZ_TARGET_QUESTIONS}; maximum: {generator.MAX_PUBLISH_QUIZ_QUESTIONS}."
    )


async def about(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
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
    deliveries = state.get("deliveries", {}) if isinstance(state.get("deliveries", {}), dict) else {}
    def delivery_label(key: str) -> str:
        item = deliveries.get(key, {}) if isinstance(deliveries.get(key, {}), dict) else {}
        return str(item.get("status", "not published"))
    await update.effective_message.reply_text(
        "🟢 ADMIN BOT STATUS\n\n"
        "Admin Control Bot: Running\n"
        f"Generator configuration: {'Ready' if generator_ready else 'Missing required environment variables or separate publishing token'}\n"
        f"Approved quiz groups: {'Configured' if groups_ready else 'None configured'}\n"
        f"Pending draft: {'Yes' if draft_status == 'pending' else 'No'}\n"
        f"Last workflow state: {draft_status}\n"
        f"Bulletin delivery: {delivery_label('bulletin')}\n"
        f"RTF notes delivery: {delivery_label('rtf')}\n"
        f"Quiz polls delivery: {delivery_label('quiz')}\n\n"
        "No minimum story or quiz count is required for approval. /approve only approves. Each content type publishes separately to selected groups."
    )


# ---------------- GENERATION ----------------
def generate_draft_sync() -> dict[str, Any]:
    with workflow_lock:
        existing = load_state()
        if existing.get("status") in ("pending", "approved", "publishing", "archiving", "archiving_failed", "publishing_failed_check_channel"):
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
            + "Use /preview to review it, /approve to approve without publishing, then /publish to choose Bulletin, RTF notes, or Quiz polls and select groups separately. No minimum count is required."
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


# ---------------- APPROVE / SELECT GROUPS / PUBLISH ----------------
async def approve(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    with workflow_lock:
        state = load_state()
        if state.get("status") != "pending" or not isinstance(state.get("bulletin"), dict):
            await update.effective_message.reply_text(
                "⚠️ No pending draft to approve. If a previous publication may be partial, check /status and the target groups first."
            )
            return
        try:
            bulletin = generator.validate_bulletin(state["bulletin"], enforce_minimums=False)
            actual_stories = sum(len(section.get("stories", [])) for section in bulletin.get("sections", []) if isinstance(section, dict))
            actual_quiz = len(bulletin.get("quiz", []))
            if actual_quiz:
                generator.validate_quiz_for_telegram(bulletin.get("quiz", []))
        except Exception as exc:
            await update.effective_message.reply_text(
                f"⛔ APPROVAL BLOCKED — draft or quiz validation failed. Nothing has been published.\n{str(exc)[:1000]}\n\nIf an option is too long, run /fix, then /preview and /approve again."
            )
            return
        bulletin["date"] = bulletin.get("date") or generator.datetime.now(generator.IST).strftime("%Y-%m-%d")
        state["bulletin"] = bulletin
        state["story_count"] = actual_stories
        state["quiz_count"] = actual_quiz
        state["status"] = "approved"
        state["approved_at"] = generator.datetime.now(generator.IST).isoformat()
        state["deliveries"] = {
            "bulletin": {"status": "pending", "groups": []},
            "rtf": {"status": "pending", "groups": []},
            "quiz": {"status": "pending" if actual_quiz else "skipped", "groups": []},
        }
        state["publish_selected_groups_by_type"] = {"bulletin": [], "rtf": [], "quiz": []}
        save_state(state)
    await update.effective_message.reply_text(
        "✅ APPROVED — NOT PUBLISHED\n\n"
        f"Stories: {actual_stories} | Quiz questions: {actual_quiz}\n\n"
        "Nothing was sent to Telegram groups. Use /publish to choose Bulletin, RTF notes, or Quiz polls. Each content type has its own group selection and confirmation."
    )


def available_publish_groups() -> list[tuple[str, str]]:
    """Return currently approved target groups with readable labels."""
    approved = set(str(x) for x in generator.approved_quiz_groups())
    titles: dict[str, str] = {}
    try:
        for group_id, title, status_value in generator.group_access_list():
            if str(status_value) == "approved":
                titles[str(group_id)] = str(title or group_id)
    except Exception:
        logger.exception("Could not read group titles")
    return [(group_id, titles.get(group_id, group_id)) for group_id in sorted(approved)]


PUBLISH_TYPES = {
    "bulletin": {"label": "Bulletin message", "command": "/publish_bulletin"},
    "rtf": {"label": "RTF notes file", "command": "/publish_rtf"},
    "quiz": {"label": "Quiz polls", "command": "/publish_quiz"},
}


def publish_one_sync(state: dict[str, Any], content_type: str, target_groups: list[str]) -> None:
    """Publish exactly one content type to exactly the explicitly selected groups."""
    bulletin = state["bulletin"]
    if content_type == "bulletin":
        generator.send_bulletin_messages(bulletin, target_groups=target_groups)
    elif content_type == "rtf":
        rtf_path = generator.save_rtf(bulletin)
        for group_id in target_groups:
            generator.send_rtf_document(rtf_path, chat_id=group_id)
    elif content_type == "quiz":
        quiz = bulletin.get("quiz", [])
        if not quiz:
            raise RuntimeError("This draft has no quiz questions to publish.")
        generator.publish_quiz_polls(quiz, target_groups=target_groups)
    else:
        raise ValueError("Unknown content type.")


def publish_type_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("📣 Bulletin message", callback_data="pub_kind:bulletin")],
        [InlineKeyboardButton("📘 RTF notes file", callback_data="pub_kind:rtf")],
        [InlineKeyboardButton("🗳 Quiz polls", callback_data="pub_kind:quiz")],
    ]
    return InlineKeyboardMarkup(rows)


def publish_selection_keyboard(content_type: str, groups: list[tuple[str, str]], selected: set[str]) -> InlineKeyboardMarkup:
    rows = []
    for group_id, title in groups:
        mark = "☑️" if group_id in selected else "⬜"
        label = f"{mark} {title}"[:60]
        rows.append([InlineKeyboardButton(label, callback_data=f"pub_toggle:{content_type}:{group_id}")])
    rows.append([InlineKeyboardButton(f"📤 Confirm {PUBLISH_TYPES[content_type]['label']}", callback_data=f"pub_confirm:{content_type}")])
    rows.append([InlineKeyboardButton("✖ Cancel", callback_data=f"pub_cancel:{content_type}")])
    return InlineKeyboardMarkup(rows)


async def begin_publish_selection(message, content_type: str) -> None:
    state = load_state()
    if state.get("status") != "approved" or not isinstance(state.get("bulletin"), dict):
        await message.reply_text("⚠️ No approved draft is available. Run /generate → /preview → /approve first. Approval does not publish.")
        return
    deliveries = state.get("deliveries", {}) if isinstance(state.get("deliveries", {}), dict) else {}
    delivery = deliveries.get(content_type, {}) if isinstance(deliveries.get(content_type, {}), dict) else {}
    delivery_status = delivery.get("status", "pending")
    if delivery_status == "published":
        await message.reply_text(f"✅ {PUBLISH_TYPES[content_type]['label']} is already published. Duplicate publishing is blocked.")
        return
    if delivery_status in ("publishing", "failed_check_channel"):
        await message.reply_text(f"⚠️ {PUBLISH_TYPES[content_type]['label']} is marked '{delivery_status}'. Check the selected groups before taking further action; automatic retry is blocked to prevent duplicates.")
        return
    if delivery_status == "skipped":
        await message.reply_text(f"ℹ️ {PUBLISH_TYPES[content_type]['label']} is unavailable for this draft.")
        return
    groups = available_publish_groups()
    if not groups:
        await message.reply_text("⛔ No approved groups are available. Use /pending_groups and /approve_group <chat_id> first.")
        return
    selected_map = state.get("publish_selected_groups_by_type", {})
    if not isinstance(selected_map, dict):
        selected_map = {}
    approved_ids = {group_id for group_id, _ in groups}
    selected = set(str(x) for x in selected_map.get(content_type, []) if str(x) in approved_ids)
    selected_map[content_type] = sorted(selected)
    state["publish_selected_groups_by_type"] = selected_map
    save_state(state)
    await message.reply_text(
        f"📤 SELECT GROUPS — {PUBLISH_TYPES[content_type]['label'].upper()}\n\n"
        f"Select the groups that should receive only this content type. Other content types are not sent by this action. Nothing is sent until you confirm.",
        reply_markup=publish_selection_keyboard(content_type, groups, selected),
    )


async def publish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    state = load_state()
    if state.get("status") != "approved" or not isinstance(state.get("bulletin"), dict):
        await update.effective_message.reply_text("⚠️ No approved draft. Run /generate → /preview → /approve first.")
        return
    await update.effective_message.reply_text(
        "📤 CHOOSE WHAT TO PUBLISH\n\nEach item has independent group selection, confirmation, and duplicate protection:",
        reply_markup=publish_type_keyboard(),
    )


async def publish_bulletin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await require_admin(update):
        await begin_publish_selection(update.effective_message, "bulletin")


async def publish_rtf(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await require_admin(update):
        await begin_publish_selection(update.effective_message, "rtf")


async def publish_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await require_admin(update):
        await begin_publish_selection(update.effective_message, "quiz")


async def handle_publish_callback(query) -> None:
    data = str(query.data or "")
    if data.startswith("pub_kind:"):
        content_type = data.split(":", 1)[1]
        if content_type not in PUBLISH_TYPES:
            await query.answer("Unknown content type.", show_alert=True)
            return
        await query.answer()
        await begin_publish_selection(query.message, content_type)
        return
    parts = data.split(":", 2)
    action = parts[0]
    content_type = parts[1] if len(parts) > 1 else ""
    if content_type not in PUBLISH_TYPES:
        await query.answer("Unknown publishing action.", show_alert=True)
        return
    if action == "pub_cancel":
        await query.answer()
        await query.edit_message_text(f"✖ Cancelled {PUBLISH_TYPES[content_type]['label']} publishing. Nothing was sent by this action.")
        return

    state = load_state()
    if state.get("status") != "approved" or not isinstance(state.get("bulletin"), dict):
        await query.edit_message_text("⚠️ This draft is no longer approved. Nothing was sent.")
        return
    deliveries = state.get("deliveries", {}) if isinstance(state.get("deliveries", {}), dict) else {}
    delivery = deliveries.get(content_type, {}) if isinstance(deliveries.get(content_type, {}), dict) else {}
    if delivery.get("status", "pending") != "pending":
        await query.answer("This content is not pending. Check /status.", show_alert=True)
        return
    groups = available_publish_groups()
    approved_ids = {group_id for group_id, _ in groups}
    selected_map = state.get("publish_selected_groups_by_type", {})
    if not isinstance(selected_map, dict):
        selected_map = {}
    selected = set(str(x) for x in selected_map.get(content_type, []) if str(x) in approved_ids)

    if action == "pub_toggle" and len(parts) == 3:
        group_id = parts[2]
        if group_id not in approved_ids:
            await query.answer("That group is not currently approved.", show_alert=True)
            return
        if group_id in selected:
            selected.remove(group_id)
        else:
            selected.add(group_id)
        selected_map[content_type] = sorted(selected)
        state["publish_selected_groups_by_type"] = selected_map
        save_state(state)
        await query.answer()
        await query.edit_message_reply_markup(reply_markup=publish_selection_keyboard(content_type, groups, selected))
        return

    if action != "pub_confirm":
        await query.answer("Unknown publishing action.", show_alert=True)
        return
    if not selected:
        await query.answer("Select at least one group first.", show_alert=True)
        return
    await query.answer()
    selected = sorted(selected)
    with workflow_lock:
        state = load_state()
        if state.get("status") != "approved" or not isinstance(state.get("bulletin"), dict):
            await query.edit_message_text("⚠️ Draft state changed; nothing was sent. Check /status.")
            return
        deliveries = state.setdefault("deliveries", {})
        delivery = deliveries.setdefault(content_type, {"status": "pending", "groups": []})
        if delivery.get("status", "pending") != "pending":
            await query.edit_message_text("⚠️ This content type is no longer pending. Nothing was sent.")
            return
        current_approved = set(str(x) for x in generator.approved_quiz_groups())
        if any(group_id not in current_approved for group_id in selected):
            await query.edit_message_text("⛔ One or more selected groups are no longer approved. Nothing was sent. Run the content-specific publish command again.")
            return
        if any((isinstance(v, dict) and v.get("status") == "publishing") for v in deliveries.values()):
            await query.edit_message_text("⏳ Another content type is currently publishing. Wait for it to finish before starting another.")
            return
        delivery["status"] = "publishing"
        delivery["groups"] = selected
        delivery["started_at"] = generator.datetime.now(generator.IST).isoformat()
        selected_map[content_type] = selected
        state["publish_selected_groups_by_type"] = selected_map
        save_state(state)

    await query.edit_message_text(f"⏳ Publishing {PUBLISH_TYPES[content_type]['label']} to {len(selected)} selected group(s) only. Other content types will not be sent by this action.")
    try:
        await asyncio.to_thread(publish_one_sync, state, content_type, selected)
        # Persist delivery success before archive work; a local archive failure must not
        # mislabel already-sent Telegram content as safe to retry.
        with workflow_lock:
            state = load_state()
            deliveries = state.setdefault("deliveries", {})
            delivery = deliveries.setdefault(content_type, {})
            delivery["status"] = "published"
            delivery["published_at"] = generator.datetime.now(generator.IST).isoformat()
            delivery["groups"] = selected
            complete = all(
                isinstance(deliveries.get(kind), dict) and deliveries[kind].get("status") in ("published", "skipped")
                for kind in PUBLISH_TYPES
            )
            state["status"] = "archiving" if complete else "approved"
            save_state(state)
        archive_error = None
        if complete:
            try:
                archive_path = await asyncio.to_thread(archive_published_state, state)
                with workflow_lock:
                    state = load_state()
                    state["status"] = "published"
                    state["published_at"] = generator.datetime.now(generator.IST).isoformat()
                    state["archive_path"] = str(archive_path)
                    state.pop("bulletin", None)
                    save_state(state)
            except Exception as exc:
                archive_error = str(exc)
                logger.exception("All content was sent, but saving the local archive failed")
                with workflow_lock:
                    state = load_state()
                    state["status"] = "archiving_failed"
                    state["archive_error"] = archive_error[:1000]
                    save_state(state)
        result_lines = [
            f"✅ {PUBLISH_TYPES[content_type]['label']} published successfully.",
            f"Selected groups: {len(selected)}",
            *[f"• {group_id}" for group_id in selected],
            "Other content types were not sent by this action.",
        ]
        if complete and not archive_error:
            result_lines.append(f"All applicable content types are complete. Archive: {state.get('archive_path', 'saved')}")
        elif complete and archive_error:
            result_lines.append("All content types were sent, but local archive saving failed. Do not republish any content. Contact the host maintainer to recover the archive.")
        else:
            result_lines.append("Use /publish to choose another content type, or its dedicated command. Remaining items stay unpublished.")
        await query.message.reply_text("\n".join(result_lines))
    except Exception as exc:
        logger.exception("Content-specific publishing failed or may be partially complete")
        with workflow_lock:
            state = load_state()
            deliveries = state.setdefault("deliveries", {})
            delivery = deliveries.setdefault(content_type, {})
            delivery["status"] = "failed_check_channel"
            delivery["error"] = str(exc)[:1000]
            delivery["failed_at"] = generator.datetime.now(generator.IST).isoformat()
            state["status"] = "approved"
            save_state(state)
        await query.message.reply_text(
            f"⚠️ {PUBLISH_TYPES[content_type]['label']} stopped after a Telegram/API error. Some messages may already have been sent.\n"
            "Automatic retry for this content type is blocked to prevent duplicates. Check its selected groups manually.\n\n"
            f"Error: {str(exc)[:1000]}\nOther content types can still be published separately if their status is pending."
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


# ---------------- SAFE WORKFLOW RECOVERY ----------------
def refresh_workflow_sync() -> dict[str, Any]:
    """Back up the stuck workflow and unlock generation without deleting posts/polls.

    This deliberately does not retry delivery, delete Telegram messages, delete quiz
    polls, or move/overwrite archives. The caller must explicitly acknowledge the
    possibility that the previous delivery was partial.
    """
    now = generator.datetime.now(generator.IST)
    today = now.strftime("%Y-%m-%d")
    stamp = now.strftime("%Y%m%d_%H%M%S")
    backup_dir = DRAFT_FILE.parent / "recovered_workflows"
    backup_dir.mkdir(parents=True, exist_ok=True)

    with workflow_lock:
        state = load_state()
        current_status = str(state.get("status", "none"))
        if not state or current_status in ("none", "cancelled", "rejected"):
            raise RuntimeError(f"No active workflow to recover (status: {current_status}).")

        backup_path = backup_dir / f"workflow_{today}_{stamp}.json"
        # Avoid overwriting a prior backup if two commands happen in the same second.
        suffix = 1
        while backup_path.exists():
            backup_path = backup_dir / f"workflow_{today}_{stamp}_{suffix}.json"
            suffix += 1
        backup_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # Keep the current content and delivery records for audit/status visibility.
        # A later /generate replaces current_draft.json only after generation succeeds.
        state["status"] = "cancelled"
        state["recovered_at"] = now.isoformat()
        state["recovery_backup"] = str(backup_path)
        state["recovery_note"] = (
            "Generation unlocked by explicit owner recovery. Previous delivery may be "
            "partial; do not retry the old content without checking target groups. "
            "No Telegram messages/polls or archive files were deleted by recovery."
        )
        save_state(state)

    return {
        "date": today,
        "previous_status": current_status,
        "backup": str(backup_path),
        "deliveries": state.get("deliveries", {}),
    }


async def refresh_workflow(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    if not context.args or " ".join(context.args).strip() != "CONFIRM_PARTIAL_DELIVERY_RISK":
        await update.effective_message.reply_text(
            "⚠️ WORKFLOW RECOVERY\n\n"
            "This unlocks /generate after backing up the current workflow. The previous "
            "bulletin/RTF/quiz may have been delivered partially. This command does NOT "
            "delete Telegram posts or polls and does NOT move archives.\n\n"
            "First check the selected groups. If you accept the risk and want to preserve "
            "the current workflow as a backup, send exactly:\n"
            "/refresh_workflow CONFIRM_PARTIAL_DELIVERY_RISK"
        )
        return
    notice = await update.effective_message.reply_text(
        "⏳ Backing up the current workflow and unlocking generation. No Telegram posts, polls, or archives will be deleted…"
    )
    try:
        result = await asyncio.to_thread(refresh_workflow_sync)
        delivery_lines = []
        deliveries = result.get("deliveries", {})
        if isinstance(deliveries, dict):
            for kind in ("bulletin", "rtf", "quiz"):
                item = deliveries.get(kind, {})
                if isinstance(item, dict):
                    delivery_lines.append(f"• {kind}: {item.get('status', 'unknown')}")
        await notice.edit_text(
            "✅ WORKFLOW RECOVERED — GENERATION UNLOCKED\n\n"
            f"Previous workflow status: {result['previous_status']}\n"
            f"Backup: {result['backup']}\n\n"
            "Preserved delivery status:\n"
            + ("\n".join(delivery_lines) if delivery_lines else "• No delivery records found")
            + "\n\n⚠️ Recovery did not delete or retry any content. Check groups before publishing a replacement.\n"
            "Next: /generate → /preview → /approve. Do not republish the old RTF automatically."
        )
    except Exception as exc:
        logger.exception("Workflow recovery failed")
        await notice.edit_text(f"❌ Workflow recovery failed. No new draft was generated.\n\nReason: {str(exc)[:1000]}")


# ---------------- OWNER-ONLY WORKFLOW EMERGENCY CANCEL ----------------
def cancel_all_activities_sync() -> dict[str, Any]:
    """Back up and cancel the current workflow without deleting delivered content.

    This cancels workflow state only. It deliberately preserves Telegram posts/polls,
    archives, databases, group permissions, and grammar data. A hosting restart is a
    separate action performed from the FadeHost dashboard.
    """
    now = generator.datetime.now(generator.IST)
    today = now.strftime("%Y-%m-%d")
    stamp = now.strftime("%Y%m%d_%H%M%S")
    backup_dir = DRAFT_FILE.parent / "emergency_cancelled_workflows"
    backup_dir.mkdir(parents=True, exist_ok=True)

    with workflow_lock:
        state = load_state()
        if not state:
            raise RuntimeError("No workflow state was found; nothing was changed.")
        current_status = str(state.get("status", "none"))
        if current_status in ("cancelled", "rejected", "none"):
            raise RuntimeError(f"Workflow is already inactive (status: {current_status}).")

        backup_path = backup_dir / f"workflow_{today}_{stamp}.json"
        suffix = 1
        while backup_path.exists():
            backup_path = backup_dir / f"workflow_{today}_{stamp}_{suffix}.json"
            suffix += 1
        backup_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

        # Do not delete or retry any Telegram content. Keep published delivery records intact.
        deliveries = state.get("deliveries", {})
        cancelled_types = []
        if isinstance(deliveries, dict):
            for kind, delivery in deliveries.items():
                if not isinstance(delivery, dict):
                    continue
                if str(delivery.get("status", "")).lower() in {
                    "publishing", "pending", "failed_check_channel", "publishing_failed_check_channel"
                }:
                    delivery["status_before_emergency_cancel"] = delivery.get("status")
                    delivery["status"] = "cancelled_by_admin"
                    delivery["cancelled_at"] = now.isoformat()
                    delivery["cancel_note"] = "Admin cancelled workflow state; delivery may be partial. Check target groups manually."
                    cancelled_types.append(str(kind))

        state["status"] = "cancelled"
        state["cancelled_at"] = now.isoformat()
        state["cancel_reason"] = "Owner emergency workflow cancellation"
        state["emergency_cancel_backup"] = str(backup_path)
        state["emergency_cancel_note"] = (
            "Workflow state cancelled. No Telegram messages/polls, archives, databases, or grammar data were deleted. "
            "Any in-progress/partial delivery must be checked manually before publishing again."
        )
        save_state(state)

    return {
        "date": today,
        "previous_status": current_status,
        "backup": str(backup_path),
        "cancelled_types": cancelled_types,
    }


async def cancel_all_activities(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    confirmation = " ".join(context.args).strip()
    if confirmation != "CONFIRM_CANCEL_WORKFLOW_AND_PRESERVE_POSTS":
        await update.effective_message.reply_text(
            "⚠️ EMERGENCY WORKFLOW CANCELLATION\n\n"
            "This backs up and cancels the current workflow state, including a stuck RTF status. "
            "It does NOT delete Telegram posts/polls or archives, does NOT cancel grammar data, "
            "and does NOT restart FadeHost by itself. Partial delivery is possible.\n\n"
            "Check target groups first. If you accept this and want to continue, send exactly:\n"
            "/cancel_all CONFIRM_CANCEL_WORKFLOW_AND_PRESERVE_POSTS"
        )
        return

    notice = await update.effective_message.reply_text("⏳ Backing up and cancelling the current workflow state…")
    try:
        result = await asyncio.to_thread(cancel_all_activities_sync)
        cancelled = ", ".join(result["cancelled_types"]) if result["cancelled_types"] else "none marked in progress"
        await notice.edit_text(
            "🛑 WORKFLOW CANCELLED AND BACKED UP\n\n"
            f"Previous workflow state: {result['previous_status']}\n"
            f"Delivery types marked cancelled: {cancelled}\n"
            f"Backup: {result['backup']}\n\n"
            "No Telegram messages, polls, archives, databases, or grammar data were deleted. "
            "A delivery marked cancelled may already have reached some groups; check them manually.\n\n"
            "NEXT: Open FadeHost → your bot → Restart. Do not press /publish_rtf again. "
            "After the service restarts, send /status to confirm the bot is back online. "
            "Only generate/publish replacement content after checking the groups."
        )
    except Exception as exc:
        logger.exception("Emergency workflow cancellation failed")
        await notice.edit_text(f"❌ Emergency cancellation failed; no new draft was generated.\n\nReason: {str(exc)[:1000]}")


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
        if state.get("status") not in ("pending", "approved"):
            await update.effective_message.reply_text("ℹ️ There is no pending or approved unpublished draft to reject.")
            return
        deliveries = state.get("deliveries", {}) if isinstance(state.get("deliveries", {}), dict) else {}
        if any(isinstance(item, dict) and item.get("status") in ("published", "publishing", "failed_check_channel") for item in deliveries.values()):
            await update.effective_message.reply_text("⚠️ This draft has a published or possibly partial delivery. Reject is blocked to protect the audit trail; check /status and the relevant groups.")
            return
        state["status"] = "rejected"
        state["rejected_at"] = generator.datetime.now(generator.IST).isoformat()
        state.pop("bulletin", None)
        save_state(state)
    await update.effective_message.reply_text("❌ Draft rejected and discarded. Nothing was published.")


# ---------------- ENGLISH GRAMMAR QUIZ ENGINE ----------------
async def grammar_generate_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    message = update.effective_message
    engine_version = getattr(grammar_engine, "ENGINE_VERSION", "LEGACY-ENGINE-NO-VERSION")
    logger.info("Starting grammar generation with engine_version=%s module_path=%s", engine_version, getattr(grammar_engine, "__file__", "unknown"))

    # One Telegram message is edited throughout generation to avoid notification spam.
    notice = await message.reply_text(
        "⏳ GRAMMAR QUIZ GENERATION — IN PROGRESS\n\n"
        "Questions selected: 0/60 (0%)\n"
        "Basic: 0/30 | Banking Prelims: 0/30\n"
        "Questions passed level audit: 0/60\n"
        "Overall process completed: 0%\n"
        "Stage: Initialising\n"
        "No polls will be published."
    )
    loop = asyncio.get_running_loop()
    progress_state = {"last_text": "", "last_update": 0.0}
    progress_lock = threading.Lock()

    def progress_callback(data: dict[str, Any]) -> None:
        """Sync callback from the worker thread; safely edits the existing Telegram message."""
        try:
            selected = int(data.get("selected", 0))
            target = max(1, int(data.get("target", 60)))
            selected_pct = min(100, round(selected * 100 / target))
            basic_selected = int(data.get("basic_selected", 0))
            prelims_selected = int(data.get("prelims_selected", 0))
            validated = int(data.get("validated", 0))
            progress_pct = min(100, max(0, int(data.get("progress", 0))))
            stage = str(data.get("stage", "Working"))
            detail = str(data.get("detail", "")).strip()
            text = (
                "⏳ GRAMMAR QUIZ GENERATION — IN PROGRESS\n\n"
                f"📚 Questions selected: {selected}/{target} ({selected_pct}%)\n"
                f"🟢 Basic: {basic_selected}/30 | 🔵 Banking Prelims: {prelims_selected}/30\n"
                f"🧪 Questions passed level audit: {validated}/60\n"
                f"📊 Overall process completed: {progress_pct}%\n"
                f"🔎 Stage: {stage}\n"
                + (f"ℹ️ {detail}\n" if detail else "")
                + "🚫 No polls will be published during generation."
            )
            now = loop.time()
            with progress_lock:
                if text == progress_state["last_text"]:
                    return
                # Avoid hammering Telegram during rapid callbacks, but always show
                # major percentage changes and the final state.
                previous_update = float(progress_state["last_update"])
                previous_text = str(progress_state["last_text"])
                major_change = (
                    not previous_text
                    or f"Overall process completed: {progress_pct}%" not in previous_text
                    or data.get("event") == "completed"
                )
                if now - previous_update < 1.2 and not major_change:
                    return
                progress_state["last_text"] = text
                progress_state["last_update"] = now
            future = asyncio.run_coroutine_threadsafe(
                context.bot.edit_message_text(
                    chat_id=notice.chat_id,
                    message_id=notice.message_id,
                    text=text,
                ),
                loop,
            )
            # Wait only briefly; Telegram display errors must not interrupt generation.
            try:
                future.result(timeout=5)
            except Exception:
                logger.debug("Could not update grammar progress message", exc_info=True)
        except Exception:
            logger.debug("Grammar progress callback failed", exc_info=True)

    try:
        result = await asyncio.to_thread(
            grammar_engine.generate_daily_set,
            progress_callback=progress_callback,
        )
        await notice.edit_text(
            "✅ GRAMMAR DRAFT GENERATED — NOT PUBLISHED\n"
            f"Date: {result['quiz_date']}\n"
            "Basic: 30/30 | Banking Prelims: 30/30\n"
            "Questions selected: 60/60 (100%)\n"
            "Final validation: PASSED\n"
            "Overall process completed: 100%\n"
            f"Draft ID: {result['set_id'][:8]}\nEngine: {engine_version}\n\n"
            "Use /grammar_preview, then /grammar_approve after human review."
        )
    except Exception as exc:
        logger.exception("Grammar draft generation failed")
        try:
            await notice.edit_text(
                "❌ GRAMMAR GENERATION FAILED — NOTHING PUBLISHED\n\n"
                f"{str(exc)[:900]}\n\n"
                "The draft was not marked as completed. Review the error before retrying."
            )
        except Exception:
            await message.reply_text(f"❌ Grammar generation failed. Nothing was published.\n{str(exc)[:900]}")


async def grammar_preview_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    message = update.effective_message
    draft = grammar_engine.get_latest_set()
    if not draft:
        await message.reply_text("No grammar draft exists. Use /grammar_generate first.")
        return
    draft, _ = grammar_engine.repair_known_question_issues(draft["set_id"])
    questions = draft["questions"]
    await message.reply_text(
        f"📚 ENGLISH GRAMMAR — PRIVATE PREVIEW\nDate: {draft['quiz_date']} | Status: {draft['status']}\n"
        f"Total: {len(questions)} | Basic: {sum(q['level']=='Basic' for q in questions)} | "
        f"Prelims: {sum(q['level']=='Banking Prelims' for q in questions)} | "
        
        "Review answer keys and explanations carefully. Gemini independently audits grammar and answer keys, but please review the questions before approval."
    )
    chunks = []
    current = ""
    for i, q in enumerate(questions, 1):
        correct = q["options"][q["correct_option_id"]]
        block = (f"{i}. [{q['level']} · {q['topic']} · {q.get('difficulty', '?')} / {q.get('time_limit_seconds', '?')}s] {q['question']}\n" +
                 "\n".join(f"{'👉' if j == q['correct_option_id'] else '•'} {chr(65+j)}. {option}" for j, option in enumerate(q["options"])) +
                 f"\nAnswer: {chr(65+q['correct_option_id'])}. {correct}\nWhy: {q['explanation']}\n\n")
        if len(current) + len(block) > 3500:
            chunks.append(current)
            current = ""
        current += block
    if current:
        chunks.append(current)
    for chunk_no, chunk in enumerate(chunks, 1):
        await message.reply_text(f"Preview {chunk_no}/{len(chunks)}\n\n{chunk}")


async def grammar_approve_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    draft = grammar_engine.get_latest_set()
    if not draft:
        await update.effective_message.reply_text("No grammar draft exists. Use /grammar_generate first.")
        return
    if draft["status"] != "draft":
        await update.effective_message.reply_text(f"Cannot approve: latest grammar set status is {draft['status']}.")
        return
    if len(draft["questions"]) != 60:
        await update.effective_message.reply_text("Approval blocked: the set does not contain exactly 60 questions.")
        return
    grammar_engine.set_status(draft["set_id"], "approved", approved_at=generator.datetime.now(generator.IST).isoformat())
    await update.effective_message.reply_text(
        "✅ GRAMMAR SET APPROVED — NOT PUBLISHED\n60 questions are approved for publishing.\n"
        "Use /groups to find an approved group ID, then /grammar_publish <group_id>."
    )


async def grammar_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    await update.effective_message.reply_text(grammar_engine.status_summary())


async def grammar_publish_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    message = update.effective_message
    draft = grammar_engine.get_latest_set()
    if not draft or draft["status"] not in {"approved", "published", "partial"}:
        await message.reply_text("No publishable grammar set is ready. Use /grammar_preview and /grammar_approve first, or wait for any active publishing run to finish.")
        return
    if len(context.args) != 1:
        await message.reply_text("Usage: /grammar_publish <approved_group_id>\nUse /groups to view approved group IDs. Nothing was sent.")
        return
    group_id = str(context.args[0]).strip()
    if group_id not in {str(x) for x in generator.approved_quiz_groups()}:
        await message.reply_text("⛔ That group is not currently approved. Use /groups; nothing was sent.")
        return
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirm publish 60 polls", callback_data=f"grammar_pub_yes:{draft['set_id']}:{group_id}"),
        InlineKeyboardButton("Cancel", callback_data="grammar_pub_no"),
    ]])
    await message.reply_text(
        f"⚠️ CONFIRM ENGLISH GRAMMAR PUBLISHING\nGroup: {group_id}\nQuestions: 60\n"
        "This sends 60 sequential quiz polls, each open for exactly 20 seconds, with a 3-second gap between questions. Total is about 22 minutes 57 seconds, plus network delays. The same set may be sent to another approved group, but never twice to the same group. The existing Current Affairs draft is untouched.\n"
        "Confirm only after reviewing all answer keys.", reply_markup=keyboard
    )


async def handle_grammar_publish_callback(query) -> None:
    data = str(query.data or "")
    await query.answer()
    if data == "grammar_pub_no":
        await query.edit_message_text("Publishing cancelled. Nothing was sent.")
        return
    parts = data.split(":", 2)
    if len(parts) != 3 or parts[0] != "grammar_pub_yes":
        await query.edit_message_text("Invalid grammar publish confirmation. Nothing was sent.")
        return
    _, set_id, group_id = parts
    draft = grammar_engine.get_set(set_id)
    if not draft or draft["status"] not in {"approved", "published", "partial"}:
        await query.edit_message_text("This grammar set is not available for publishing right now. Nothing was sent.")
        return
    if group_id not in {str(x) for x in generator.approved_quiz_groups()}:
        await query.edit_message_text("The selected group is no longer approved. Nothing was sent.")
        return
    # Older releases tracked only the last target group globally; protect that legacy delivery too.
    if draft.get("status") == "published" and draft.get("target_group"):
        previous_group = str(draft.get("target_group"))
        grammar_engine.ensure_legacy_delivery(set_id, previous_group, draft.get("published_at"))
        if previous_group == group_id:
            await query.edit_message_text("This grammar set was already published to this group. Duplicate delivery is blocked.")
            return
    grammar_engine.set_status(set_id, "publishing", target_group=group_id)
    await query.edit_message_text("⏳ Publishing 60 English grammar quiz polls. Each question stays open for 20 seconds, with a 3-second gap between questions. Please do not rerun the command. This takes about 23 minutes plus network delays.")
    try:
        count = await asyncio.to_thread(grammar_engine.publish_to_group, set_id, group_id)
        grammar_engine.set_status(set_id, "published", published_at=generator.datetime.now(generator.IST).isoformat(), target_group=group_id)
        await query.message.reply_text(f"✅ GRAMMAR QUIZ PUBLISHED\nPolls sent: {count}\nGroup: {group_id}\nSet ID: {set_id[:8]}")
    except Exception as exc:
        logger.exception("Grammar publishing failed; it may be partial")
        try:
            grammar_engine.set_status(set_id, "partial", error=str(exc)[:500])
        except Exception:
            logger.exception("Could not persist partial grammar status")
        await query.message.reply_text(
            "⚠️ GRAMMAR PUBLISHING FAILED OR PARTIAL. To prevent duplicate polls, automatic retry is blocked. "
            "Check the target group and quiz run records before taking further action.\n" + str(exc)[:700]
        )


# ---------------- BUTTON HANDLER ----------------
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None:
        return
    if not is_admin(update) or not query.message or query.message.chat.type != "private":
        if query.message:
            await query.message.reply_text("⛔ This dashboard is restricted to the administrator in private chat.")
        return
    if str(query.data or "").startswith("grammar_pub_"):
        await handle_grammar_publish_callback(query)
        return
    if str(query.data or "").startswith("pub_"):
        await handle_publish_callback(query)
        return
    await query.answer()
    handlers = {"status": status, "generate": generate, "preview": preview, "fix": fix_options, "approve": approve, "publish": publish, "reject": reject, "help": help_command}
    handler = handlers.get(query.data)
    if handler is None:
        await query.message.reply_text("Unknown dashboard action.")
        return
    await handler(update, context)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    error = context.error
    if error is not None:
        logger.error("An error occurred while processing an update.", exc_info=(type(error), error, error.__traceback__))


async def configure_command_visibility(application: Application) -> None:
    """Expose the full command menu only to configured admin/author accounts."""
    private_commands = [
        BotCommand("start", "Open private admin bot"),
        BotCommand("help", "Show all private commands"),
        BotCommand("about", "About this bot"),
        BotCommand("admin", "Open dashboard"),
        BotCommand("status", "Workflow and delivery status"),
        BotCommand("generate", "Generate a private draft"),
        BotCommand("preview", "Preview draft"),
        BotCommand("fix", "Fix long poll options"),
        BotCommand("approve", "Approve without publishing"),
        BotCommand("publish", "Choose content to publish"),
        BotCommand("publish_bulletin", "Publish bulletin to selected groups"),
        BotCommand("publish_rtf", "Publish RTF to selected groups"),
        BotCommand("publish_quiz", "Publish polls to selected groups"),
        BotCommand("reject", "Reject draft"),
        BotCommand("cancel_today", "Back up/cancel today's workflow"),
        BotCommand("refresh_workflow", "Back up and unlock a stuck workflow"),
        BotCommand("cancel_all", "Back up and cancel the current workflow"),
        BotCommand("archive", "List or retrieve archives"),
        BotCommand("pending_groups", "View group requests"),
        BotCommand("approve_group", "Approve a group by chat ID"),
        BotCommand("revoke_group", "Revoke a group by chat ID"),
        BotCommand("groups", "List group access"),
        BotCommand("grammar_generate", "Generate 60 grammar questions"),
        BotCommand("grammar_preview", "Preview grammar questions and answers"),
        BotCommand("grammar_approve", "Approve grammar set without publishing"),
        BotCommand("grammar_publish", "Publish approved grammar set to a group"),
        BotCommand("grammar_status", "Check grammar quiz status"),
    ]
    try:
        # Non-authorized users see only minimal entries; all commands still enforce access checks.
        await application.bot.set_my_commands([
            BotCommand("start", "Private admin bot"),
            BotCommand("help", "Access restricted"),
        ], scope=BotCommandScopeDefault())
        allowed_ids = set(EXTRA_AUTHORIZED_IDS)
        if ADMIN_ID.isdigit():
            allowed_ids.add(ADMIN_ID)
        if AUTHOR_ID.isdigit():
            allowed_ids.add(AUTHOR_ID)
        for user_id in sorted(allowed_ids):
            await application.bot.set_my_commands(
                private_commands,
                scope=BotCommandScopeChat(chat_id=int(user_id)),
            )
        logger.info("Configured private command menus for %d authorized account(s).", len(allowed_ids))
    except Exception:
        # Access control is enforced by handlers even if Telegram command-menu scopes fail.
        logger.exception("Could not configure scoped Telegram command menus; handler authorization remains active.")


def main() -> None:
    if not TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is missing for the Admin Control Bot.")
    if not ADMIN_ID.isdigit():
        raise RuntimeError("TELEGRAM_ADMIN_ID is missing or must be a numeric Telegram ID.")
    if generator.BOT_TOKEN and generator.BOT_TOKEN == TOKEN:
        raise RuntimeError("Admin and publishing bots must use separate tokens. Set TELEGRAM_BOT_TOKEN for admin_bot.py and MAIN_BOT_TOKEN for generator.py.")

    application = Application.builder().token(TOKEN).post_init(configure_command_visibility).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("about", about))
    application.add_handler(CommandHandler("admin", admin_dashboard))
    application.add_handler(CommandHandler("status", status))
    application.add_handler(CommandHandler("generate", generate))
    application.add_handler(CommandHandler("preview", preview))
    application.add_handler(CommandHandler("fix", fix_options))
    application.add_handler(CommandHandler("cancel_today", cancel_today))
    application.add_handler(CommandHandler("refresh_workflow", refresh_workflow))
    application.add_handler(CommandHandler("cancel_all", cancel_all_activities))
    application.add_handler(CommandHandler("approve", approve))
    application.add_handler(CommandHandler("publish", publish))
    application.add_handler(CommandHandler("publish_bulletin", publish_bulletin))
    application.add_handler(CommandHandler("publish_rtf", publish_rtf))
    application.add_handler(CommandHandler("publish_quiz", publish_quiz))
    application.add_handler(CommandHandler("reject", reject))
    application.add_handler(CommandHandler("archive", archive_command))
    application.add_handler(CommandHandler("grammar_generate", grammar_generate_command))
    application.add_handler(CommandHandler("grammar_preview", grammar_preview_command))
    application.add_handler(CommandHandler("grammar_approve", grammar_approve_command))
    application.add_handler(CommandHandler("grammar_publish", grammar_publish_command))
    application.add_handler(CommandHandler("grammar_status", grammar_status_command))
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
