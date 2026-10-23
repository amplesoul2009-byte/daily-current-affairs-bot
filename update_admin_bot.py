"""Create an updated admin_bot.py with safe poll-option repair for pending drafts.

Usage: python update_admin_bot.py [path-to-admin_bot.py]
Writes admin_bot_updated.py beside the input; leaves the original untouched.
Requires the matching generator_poll_fix.py to be installed as generator.py.
"""
from pathlib import Path
import sys

source = Path(sys.argv[1] if len(sys.argv) > 1 else "admin_bot.py")
if not source.is_file():
    raise SystemExit(f"Cannot find {source}. Put this script beside admin_bot.py or pass its path.")
text = source.read_text(encoding="utf-8")
original = text

def replace_once(old: str, new: str, label: str) -> None:
    global text
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"Safe patch stopped: expected one match for {label}, found {count}. Original file unchanged.")
    text = text.replace(old, new, 1)

replace_once(
'''        [InlineKeyboardButton("👁 Preview", callback_data="preview"), InlineKeyboardButton("✅ Approve & Publish", callback_data="approve")],''',
'''        [InlineKeyboardButton("👁 Preview", callback_data="preview"), InlineKeyboardButton("🛠 Fix Poll Options", callback_data="fix")],
        [InlineKeyboardButton("✅ Approve & Publish", callback_data="approve")],''',
"dashboard buttons")

replace_once(
'''            "/pending_groups /approve_group <chat_id> /revoke_group <chat_id> /groups\\n\\n"''',
'''            "/fix — repair overlong options in a pending quiz, then preview again\\n"
            "/pending_groups /approve_group <chat_id> /revoke_group <chat_id> /groups\\n\\n"''',
"help command list")

anchor = '''async def preview(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    state = pending_draft()
    if not state:
        await update.effective_message.reply_text("👁 No pending draft is available. Use /generate first.")
        return
    await send_long_message(update, build_preview(state["bulletin"]))
'''
addition = anchor + '''

# ---------------- POLL OPTION REPAIR ----------------
def fix_pending_draft_sync() -> tuple[dict[str, Any], str | None]:
    """Repair only overlong options in a pending draft; never publish anything."""
    with workflow_lock:
        state = load_state()
        if state.get("status") != "pending" or not isinstance(state.get("bulletin"), dict):
            raise RuntimeError("No pending draft is available. /fix only works before approval/publication.")
        bulletin = state["bulletin"]
        quiz = bulletin.get("quiz", [])
        if not isinstance(quiz, list) or not quiz:
            raise RuntimeError("This draft has no quiz questions to repair.")
        compactor = getattr(generator, "compact_long_poll_options", None)
        if not callable(compactor):
            raise RuntimeError(
                "The installed generator.py does not include compact_long_poll_options(). "
                "Install generator_poll_fix.py as generator.py first, then restart the admin bot."
            )
        # The compactor changes only overlong option text, preserving option order and answer index.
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
        return state, validation_error


async def fix_options(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await require_admin(update):
        return
    notice = await update.effective_message.reply_text(
        "🛠 Checking the pending quiz and repairing overlong poll options. Nothing will be published…"
    )
    try:
        state, validation_error = await asyncio.to_thread(fix_pending_draft_sync)
        if validation_error:
            await notice.edit_text(
                "⚠️ The draft was saved, but quiz validation still has issues. Nothing was published.\\n\\n"
                + validation_error[:2200]
                + "\\n\\nUse /preview to inspect the saved draft. If the issue remains, reject it and generate a fresh draft."
            )
        else:
            await notice.edit_text(
                "✅ Poll options repaired and validated. Nothing has been published.\\n"
                f"Quiz questions: {state.get('quiz_count', 0)}\\n\\n"
                "Now use /preview to review the full draft, then /approve when ready."
            )
    except Exception as exc:
        logger.exception("Poll option repair failed")
        await notice.edit_text(f"❌ Poll option repair could not finish. Nothing was published.\\n\\nReason: {str(exc)[:1500]}")
'''
replace_once(anchor, addition, "preview handler insertion point")

replace_once(
'''                f"⛔ PUBLICATION BLOCKED — quiz poll validation failed. Nothing has been published.\\n{str(exc)[:1200]}"''',
'''                f"⛔ PUBLICATION BLOCKED — quiz poll validation failed. Nothing has been published.\\n{str(exc)[:1000]}\\n\\nIf the issue is an overlong option, run /fix, then /preview and /approve again."''',
"approval validation guidance")

replace_once(
'''    handlers = {"status": status, "generate": generate, "preview": preview, "approve": approve, "reject": reject, "help": help_command}''',
'''    handlers = {"status": status, "generate": generate, "preview": preview, "fix": fix_options, "approve": approve, "reject": reject, "help": help_command}''',
"dashboard callback mapping")

replace_once(
'''    application.add_handler(CommandHandler("preview", preview))
    application.add_handler(CommandHandler("approve", approve))''',
'''    application.add_handler(CommandHandler("preview", preview))
    application.add_handler(CommandHandler("fix", fix_options))
    application.add_handler(CommandHandler("approve", approve))''',
"command registration")

output = source.with_name("admin_bot_updated.py")
output.write_text(text, encoding="utf-8")
compile(text, str(output), "exec")
print(f"Updated file created: {output.resolve()}")
print("Python syntax check: passed")
print("Original admin_bot.py was left unchanged.")
