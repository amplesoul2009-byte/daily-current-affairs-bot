#!/usr/bin/env python3
"""Add quiz-specific and date-specific leaderboard commands safely.

Run in the directory containing public_runtime.py:
    python patch_public_runtime_leaderboards.py

Adds:
  /leaderboard_quiz [quiz_id]
  /leaderboard_date YYYY-MM-DD
  /leaderboard_yesterday

Creates public_runtime.py.bak before editing and syntax-checks the result.
"""
from pathlib import Path
import re
import py_compile
import sys

path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("public_runtime.py")
if not path.is_file():
    raise SystemExit(f"ERROR: {path} was not found. No changes made.")
original = path.read_text(encoding="utf-8")
updated = original
# Remove the help wording from an earlier version of the quiz-leaderboard patch.
updated = updated.replace('            "/leaderboard_quiz [quiz_id] — latest completed quiz, or a specific quiz by ID\\n"\n', "")

if "async def _leaderboard_for_quiz_id(" not in updated:
    # If an earlier patch added an older leaderboard_quiz implementation,
    # remove that block first so the new implementation is the one that runs.
    old_start = re.search(r"^async def leaderboard_quiz\(update: Update, context: ContextTypes\.DEFAULT_TYPE\) -> None:\n", updated, re.M)
    if old_start:
        old_end = re.search(r"^async def notes_daily\(", updated[old_start.end():], re.M)
        if not old_end:
            raise SystemExit("ERROR: Found an older leaderboard_quiz but could not find notes_daily() after it; no changes made.")
        absolute_end = old_start.end() + old_end.start()
        updated = updated[:old_start.start()] + updated[absolute_end:]
    anchor = re.search(
        r'async def leaderboard_monthly\(update: Update, context: ContextTypes\.DEFAULT_TYPE\) -> None:\n'
        r'    await _leaderboard\(update, "monthly"\)\n', updated)
    if not anchor:
        raise SystemExit("ERROR: Could not safely find leaderboard_monthly(); no changes made.")
    addition = '''

async def _leaderboard_for_quiz_id(update: Update, quiz_id: str) -> None:
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        if message:
            await message.reply_text("Use leaderboard commands inside the Telegram group whose scores you want to view.")
        return
    if not await _group_access_allowed(update):
        return
    if message is None:
        return
    result = await asyncio.to_thread(
        generator.leaderboard_text, str(chat.id), "quiz", str(quiz_id), None, None
    )
    await _reply_long(update, result)


async def leaderboard_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show one quiz only; default to the latest fully published/finalized quiz."""
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        if message:
            await message.reply_text("Use /leaderboard_quiz inside the Telegram group whose quiz scores you want to view.")
        return
    if not await _group_access_allowed(update):
        return
    if message is None:
        return

    generator.init_score_db()
    requested_id = context.args[0].strip() if context.args else ""
    try:
        with sqlite3.connect(generator.SCORE_DB) as db:
            if requested_id:
                row = db.execute(
                    """SELECT p.quiz_id FROM quiz_polls p
                       LEFT JOIN quiz_runs r ON r.quiz_id=p.quiz_id
                       WHERE p.chat_id=? AND p.quiz_id=?
                       GROUP BY p.quiz_id LIMIT 1""",
                    (str(chat.id), requested_id),
                ).fetchone()
            else:
                row = db.execute(
                    """SELECT p.quiz_id
                       FROM quiz_polls p LEFT JOIN quiz_runs r ON r.quiz_id=p.quiz_id
                       WHERE p.chat_id=?
                         AND (r.status IN ('published','completed','partial') OR r.quiz_id IS NULL)
                       GROUP BY p.quiz_id
                       ORDER BY MAX(COALESCE(p.sent_at, r.created_at, '')) DESC,
                                p.quiz_id DESC
                       LIMIT 1""",
                    (str(chat.id),),
                ).fetchone()
    except sqlite3.Error:
        logger.exception("Could not retrieve a quiz for its leaderboard")
        await message.reply_text("⚠️ Could not retrieve quiz records. Check the score database and try again.")
        return

    if not row:
        await message.reply_text(
            "No published quiz polls were found for this group yet. "
            "The bot must use the same score database that recorded the quiz."
        )
        return
    await _leaderboard_for_quiz_id(update, str(row[0]))


async def _leaderboard_for_date(update: Update, selected: date) -> None:
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        if message:
            await message.reply_text("Use leaderboard commands inside the Telegram group whose scores you want to view.")
        return
    if not await _group_access_allowed(update):
        return
    if message is None:
        return

    generator.init_score_db()
    day_start = datetime.combine(selected, datetime_time.min, tzinfo=generator.IST).isoformat()
    day_end = (datetime.combine(selected, datetime_time.min, tzinfo=generator.IST) + timedelta(days=1)).isoformat()
    try:
        with sqlite3.connect(generator.SCORE_DB) as db:
            rows = db.execute(
                """SELECT p.quiz_id, MIN(COALESCE(p.sent_at, r.created_at, '')) AS first_poll
                   FROM quiz_polls p LEFT JOIN quiz_runs r ON r.quiz_id=p.quiz_id
                   WHERE p.chat_id=?
                   GROUP BY p.quiz_id
                   HAVING MIN(COALESCE(p.sent_at, r.created_at, '')) >= ?
                      AND MIN(COALESCE(p.sent_at, r.created_at, '')) < ?
                   ORDER BY first_poll ASC, p.quiz_id ASC""",
                (str(chat.id), day_start, day_end),
            ).fetchall()
    except sqlite3.Error:
        logger.exception("Could not retrieve quizzes by date")
        await message.reply_text("⚠️ Could not retrieve quiz records. Check the score database and try again.")
        return

    if not rows:
        await message.reply_text(
            f"No quiz polls were found for {selected.isoformat()} in this group. "
            "Try /leaderboard_quiz to view the latest quiz, or verify the bot's score database."
        )
        return
    await message.reply_text(f"🏆 Found {len(rows)} quiz(es) first published on {selected.isoformat()}. Showing each separately.")
    for row in rows:
        await _leaderboard_for_quiz_id(update, str(row[0]))


async def leaderboard_date(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = context.args[0].strip() if context.args else ""
    try:
        selected = date.fromisoformat(raw)
    except ValueError:
        if update.effective_message:
            await update.effective_message.reply_text("Use /leaderboard_date YYYY-MM-DD")
        return
    await _leaderboard_for_date(update, selected)


async def leaderboard_yesterday(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    selected = datetime.now(generator.IST).date() - timedelta(days=1)
    await _leaderboard_for_date(update, selected)
'''
    updated = updated[:anchor.end()] + addition + updated[anchor.end():]

# Register all new commands next to existing leaderboard handlers.
for command in ("leaderboard_quiz", "leaderboard_date", "leaderboard_yesterday"):
    if re.search(rf'"{command}"\s*:', updated):
        continue
    anchor = re.search(r'^[ \t]*"leaderboard_monthly": leaderboard_monthly,', updated, re.M)
    if not anchor:
        raise SystemExit("ERROR: Could not find leaderboard handler registration; no changes made.")
    updated = updated[:anchor.end()] + f'\n        "{command}": {command},' + updated[anchor.end():]

help_lines = [
    "/leaderboard_quiz [quiz_id] — one quiz only; defaults to latest",
    "/leaderboard_date YYYY-MM-DD — quizzes first published on a date",
    "/leaderboard_yesterday — yesterday's quiz leaderboard(s)",
]
if not all(line in updated for line in help_lines):
    anchor = re.search(
        r'^[ \t]*"/leaderboard_daily /leaderboard_weekly /leaderboard_monthly — this group\'s rankings\\n"',
        updated, re.M)
    if not anchor:
        raise SystemExit("ERROR: Could not find leaderboard help line; no changes made.")
    insert = "\n".join('            "' + line + r'\n"' for line in help_lines)
    updated = updated[:anchor.end()] + "\n" + insert + updated[anchor.end():]

if updated == original:
    print(f"No changes needed: {path} already has the new leaderboard commands.")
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
print(f"SUCCESS: Updated {path}")
print(f"Backup: {backup}")
print("Commands added: /leaderboard_quiz, /leaderboard_date, /leaderboard_yesterday")
