#!/usr/bin/env python3
"""Safely add a quiz-specific leaderboard command to public_runtime.py.

Run beside public_runtime.py and generator.py:
    python patch_public_runtime_leaderboard.py [path/to/public_runtime.py]

Adds /leaderboard_quiz for the latest completed quiz, or a specific quiz ID.
Daily, weekly and monthly leaderboard handlers are left unchanged. A .bak
backup is created before editing.
"""
from pathlib import Path
import re
import sys
import py_compile

path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("public_runtime.py")
if not path.is_file():
    raise SystemExit(f"ERROR: {path} was not found; no changes made.")

original = path.read_text(encoding="utf-8")
updated = original

if "async def leaderboard_quiz(" not in updated:
    anchor = re.search(
        r"(?P<block>async def leaderboard_monthly\(update: Update, context: ContextTypes\.DEFAULT_TYPE\) -> None:\n"
        r"    await _leaderboard\(update, \"monthly\"\)\n)",
        updated,
    )
    if not anchor:
        raise SystemExit("ERROR: Could not uniquely find leaderboard_monthly(); no changes made.")

    addition = '''

async def leaderboard_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show one completed quiz's leaderboard, not an aggregate of the whole day."""
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        if message:
            await message.reply_text(
                "Use /leaderboard_quiz inside the Telegram group whose quiz scores you want to view."
            )
        return
    if not await _group_access_allowed(update):
        return
    if message is None:
        return

    generator.init_score_db()
    requested_quiz_id = context.args[0].strip() if context.args else None
    try:
        with sqlite3.connect(generator.SCORE_DB) as db:
            if requested_quiz_id:
                row = db.execute(
                    """SELECT r.quiz_id
                       FROM quiz_runs r
                       JOIN quiz_polls p ON p.quiz_id = r.quiz_id
                       WHERE r.quiz_id = ?
                         AND p.chat_id = ?
                         AND r.status = 'completed'
                       GROUP BY r.quiz_id
                       LIMIT 1""",
                    (requested_quiz_id, str(chat.id)),
                ).fetchone()
            else:
                row = db.execute(
                    """SELECT r.quiz_id
                       FROM quiz_runs r
                       JOIN quiz_polls p ON p.quiz_id = r.quiz_id
                       WHERE p.chat_id = ?
                         AND r.status = 'completed'
                       GROUP BY r.quiz_id
                       ORDER BY MAX(COALESCE(p.sent_at, r.created_at)) DESC,
                                r.created_at DESC
                       LIMIT 1""",
                    (str(chat.id),),
                ).fetchone()
    except sqlite3.Error:
        logger.exception("Could not find completed quiz for leaderboard")
        await message.reply_text("⚠️ I couldn't retrieve the quiz leaderboard. Please try again shortly.")
        return

    if not row:
        if requested_quiz_id:
            await message.reply_text(
                "No completed quiz with that ID was found for this group. "
                "Check the quiz ID and try again."
            )
        else:
            await message.reply_text(
                "No completed quiz is available for this group yet. "
                "The quiz leaderboard appears after all its polls close."
            )
        return

    quiz_id = str(row[0])
    result = await asyncio.to_thread(
        generator.leaderboard_text, str(chat.id), "quiz", quiz_id, None, None
    )
    await _reply_long(update, result)
'''
    updated = updated[:anchor.end()] + addition + updated[anchor.end():]

if re.search(r'"leaderboard_quiz"\s*:\s*leaderboard_quiz', updated) is None:
    anchor = re.search(r'(?P<line>^[ \t]*"leaderboard_monthly": leaderboard_monthly,)', updated, re.M)
    if not anchor:
        raise SystemExit("ERROR: Could not find leaderboard_monthly handler registration; no changes made.")
    updated = updated[:anchor.end()] + '\n        "leaderboard_quiz": leaderboard_quiz,' + updated[anchor.end():]

help_command = "/leaderboard_quiz [quiz_id] — latest completed quiz, or a specific quiz by ID"
if help_command not in updated:
    anchor = re.search(
        r'(?P<line>^[ \t]*"/leaderboard_daily /leaderboard_weekly /leaderboard_monthly — this group\'s rankings\\n")',
        updated,
        re.M,
    )
    if not anchor:
        raise SystemExit("ERROR: Could not find leaderboard help line; no changes made.")
    updated = updated[:anchor.end()] + '\n            "' + help_command + '\\n"' + updated[anchor.end():]

if updated == original:
    print(f"No changes needed: {path} already has /leaderboard_quiz.")
    raise SystemExit(0)

backup = path.with_suffix(path.suffix + ".bak")
if not backup.exists():
    backup.write_text(original, encoding="utf-8")
path.write_text(updated, encoding="utf-8")
try:
    py_compile.compile(str(path), doraise=True)
except Exception as exc:
    path.write_text(original, encoding="utf-8")
    raise SystemExit(f"ERROR: Syntax check failed; original restored. Details: {exc}")

print(f"SUCCESS: Added quiz-specific leaderboard command to {path}")
print(f"Backup: {backup}")
print("Existing daily, weekly, monthly, poll-answer, and quiz-control handlers are preserved.")
