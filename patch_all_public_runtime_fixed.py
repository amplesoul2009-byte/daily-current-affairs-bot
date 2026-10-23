#!/usr/bin/env python3
# Apply the public-runtime fixes in one pass.
# Run beside public_runtime.py and quiz_controls.py:
#     python patch_all_public_runtime.py
#
# Adds quiz-control integration plus:
#   /leaderboard_quiz [quiz_id]
#   /leaderboard_date YYYY-MM-DD
#   /leaderboard_yesterday
#
# Creates public_runtime.py.bak and restores the original if syntax checking fails.

from pathlib import Path
import re
import sys
import py_compile

path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("public_runtime.py")
if not path.is_file():
    raise SystemExit(f"ERROR: {path} not found. Run this beside public_runtime.py or pass its path.")

original = path.read_text(encoding="utf-8")
updated = original

if not re.search(r"^import\s+sqlite3\s*$", updated, re.M):
    raise SystemExit("ERROR: public_runtime.py must import sqlite3; no changes made.")
if not re.search(r"^import\s+asyncio\s*$", updated, re.M):
    raise SystemExit("ERROR: public_runtime.py must import asyncio; no changes made.")
if not re.search(r"^import\s+generator\s*$", updated, re.M):
    raise SystemExit("ERROR: Expected standalone 'import generator'; no changes made.")

if not re.search(r"^import\s+quiz_controls\s*$", updated, re.M):
    updated = re.sub(r"^(import generator\s*)$", r"\1\nimport quiz_controls", updated, count=1, flags=re.M)

if "async def _leaderboard_for_quiz_id(" not in updated:
    anchor = re.search(
        r'async def leaderboard_monthly\(update: Update, context: ContextTypes\.DEFAULT_TYPE\) -> None:\n'
        r'    await _leaderboard\(update, "monthly"\)\n',
        updated,
    )
    if not anchor:
        raise SystemExit("ERROR: Could not locate leaderboard_monthly(); no changes made.")

    addition = """

async def _leaderboard_for_quiz_id(update: Update, quiz_id: str) -> None:
    # Render the leaderboard for a single quiz ID.
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        if message:
            await message.reply_text(
                "Use leaderboard commands inside the Telegram group whose scores you want to view."
            )
        return
    if not await _group_access_allowed(update) or message is None:
        return

    result = await asyncio.to_thread(
        generator.leaderboard_text, str(chat.id), "quiz", str(quiz_id), None, None
    )
    await _reply_long(update, result)


async def leaderboard_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    # Show one quiz leaderboard; optionally provide its quiz ID.
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        if message:
            await message.reply_text(
                "Use /leaderboard_quiz inside the Telegram group whose quiz scores you want to view."
            )
        return
    if not await _group_access_allowed(update) or message is None:
        return

    generator.init_score_db()
    requested_id = context.args[0].strip() if context.args else ""
    try:
        with sqlite3.connect(generator.SCORE_DB) as db:
            if requested_id:
                row = db.execute(
                    '''SELECT p.quiz_id
                       FROM quiz_polls p
                       LEFT JOIN quiz_runs r ON r.quiz_id = p.quiz_id
                       WHERE p.chat_id = ? AND p.quiz_id = ?
                       GROUP BY p.quiz_id
                       LIMIT 1''',
                    (str(chat.id), requested_id),
                ).fetchone()
            else:
                row = db.execute(
                    '''SELECT p.quiz_id
                       FROM quiz_polls p
                       LEFT JOIN quiz_runs r ON r.quiz_id = p.quiz_id
                       WHERE p.chat_id = ?
                         AND (r.status IN ('published', 'completed', 'partial')
                              OR r.quiz_id IS NULL)
                       GROUP BY p.quiz_id
                       ORDER BY MAX(COALESCE(p.sent_at, r.created_at, '')) DESC,
                                p.quiz_id DESC
                       LIMIT 1''',
                    (str(chat.id),),
                ).fetchone()
    except sqlite3.Error:
        logger.exception("Could not retrieve a quiz for its leaderboard")
        await message.reply_text(
            "⚠️ Could not retrieve quiz records. Check the score database and try again."
        )
        return

    if not row:
        await message.reply_text(
            "No quiz polls were found for this group yet. "
            "The bot must use the same score database that recorded the quiz."
        )
        return
    await _leaderboard_for_quiz_id(update, str(row[0]))


async def _leaderboard_for_date(update: Update, selected: date) -> None:
    # Show each quiz whose first poll was sent on the selected India date.
    chat = update.effective_chat
    message = update.effective_message
    if not chat or chat.type not in ("group", "supergroup"):
        if message:
            await message.reply_text(
                "Use leaderboard commands inside the Telegram group whose scores you want to view."
            )
        return
    if not await _group_access_allowed(update) or message is None:
        return

    generator.init_score_db()
    day_start = datetime.combine(
        selected, datetime_time.min, tzinfo=generator.IST
    ).isoformat()
    day_end = (
        datetime.combine(selected, datetime_time.min, tzinfo=generator.IST)
        + timedelta(days=1)
    ).isoformat()

    try:
        with sqlite3.connect(generator.SCORE_DB) as db:
            rows = db.execute(
                '''SELECT p.quiz_id,
                          MIN(COALESCE(p.sent_at, r.created_at, '')) AS first_poll
                   FROM quiz_polls p
                   LEFT JOIN quiz_runs r ON r.quiz_id = p.quiz_id
                   WHERE p.chat_id = ?
                   GROUP BY p.quiz_id
                   HAVING MIN(COALESCE(p.sent_at, r.created_at, '')) >= ?
                      AND MIN(COALESCE(p.sent_at, r.created_at, '')) < ?
                   ORDER BY first_poll ASC, p.quiz_id ASC''',
                (str(chat.id), day_start, day_end),
            ).fetchall()
    except sqlite3.Error:
        logger.exception("Could not retrieve quizzes by date")
        await message.reply_text(
            "⚠️ Could not retrieve quiz records. Check the score database and try again."
        )
        return

    if not rows:
        await message.reply_text(
            f"No quiz polls were found for {selected.isoformat()} in this group. "
            "Try /leaderboard_quiz for the latest quiz, and verify that the bot is using "
            "the same score database that recorded the polls."
        )
        return

    await message.reply_text(
        f"🏆 Found {len(rows)} quiz(es) first published on {selected.isoformat()}. "
        "Showing each separately."
    )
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

"""
    updated = updated[:anchor.end()] + addition + updated[anchor.end():]

for command, callback in (
    ("leaderboard_quiz", "leaderboard_quiz"),
    ("leaderboard_date", "leaderboard_date"),
    ("leaderboard_yesterday", "leaderboard_yesterday"),
):
    if re.search(rf'"{command}"\s*:\s*{callback}\b', updated):
        continue
    anchor = re.search(r'^[ \t]*"leaderboard_monthly": leaderboard_monthly,', updated, re.M)
    if not anchor:
        raise SystemExit("ERROR: Could not locate leaderboard handler registration; no changes made.")
    updated = updated[:anchor.end()] + f'\n        "{command}": {callback},' + updated[anchor.end():]

if "quiz_controls.install_quiz_handlers(app)" not in updated:
    anchor = re.search(
        r'(?P<loop>^[ \t]*for command, callback in handlers\.items\(\):\n'
        r'^[ \t]+app\.add_handler\(CommandHandler\(command, callback\)\)\n)'
        r'(?P<poll>^[ \t]*app\.add_handler\(PollAnswerHandler\(poll_answer\)\)\s*$)',
        updated,
        re.M,
    )
    if not anchor:
        raise SystemExit(
            "ERROR: Could not locate command-handler loop followed by PollAnswerHandler; no changes made."
        )
    updated = updated[:anchor.start("poll")] + "    quiz_controls.install_quiz_handlers(app)\n" + updated[anchor.start("poll"):]

help_lines = [
    "/quiz_start current_affairs — start a current-affairs quiz",
    "/quiz_start english — start an English grammar quiz",
    "/quiz_stop — pause the quiz",
    "/quiz_resume — resume the quiz",
    "/quiz_cancel — cancel the quiz",
    "/quiz_status — show quiz progress",
    "/leaderboard_quiz [quiz_id] — one quiz only; defaults to latest",
    "/leaderboard_date YYYY-MM-DD — quizzes first published on a date",
    "/leaderboard_yesterday — yesterday's quiz leaderboard(s)",
]
help_start = re.search(r"^async\s+def\s+help_public\s*\(", updated, re.M)
if not help_start:
    raise SystemExit("ERROR: help_public() not found; no changes made.")
next_def = re.search(r"^async\s+def\s+\w+\s*\(|^def\s+\w+\s*\(", updated[help_start.end():], re.M)
help_end = help_start.end() + next_def.start() if next_def else len(updated)
help_block = updated[help_start.start():help_end]
missing = [line for line in help_lines if line not in help_block]
if missing:
    string_anchor = re.search(r'(?P<q>"{3}|\'{3}|"|\')(?P<body>.*?)(?P=q)', help_block, re.S)
    if not string_anchor:
        raise SystemExit("ERROR: Could not safely locate help text; no changes made.")
    q, body = string_anchor.group("q"), string_anchor.group("body")
    if len(q) == 1:
        addition = "\\n".join(missing)
        new_body = body.rstrip() + "\\n" + addition + "\\n"
    else:
        addition = "\n".join(missing)
        new_body = body.rstrip() + "\n" + addition + "\n"
    new_string = q + new_body + q
    help_block = help_block[:string_anchor.start()] + new_string + help_block[string_anchor.end():]
    updated = updated[:help_start.start()] + help_block + updated[help_end:]

# Align archive reads with generator.py, which writes JSON archives to its
# configured ARCHIVE_DIR (default: the repository's archives/ directory).
# This prevents /quiz and news/archive commands from silently reading a
# different default folder. Respect generator.py as the single source of truth.
archive_patterns = [
    re.compile(
        r'^(?P<indent>[ \t]*)ARCHIVE_DIR\s*=\s*Path\(os\.getenv\("ARCHIVE_DIR",\s*"data/archive"\)\)\s*$',
        re.M,
    ),
    re.compile(
        r'^(?P<indent>[ \t]*)ARCHIVE_DIR\s*=\s*Path\(os\.getenv\("ARCHIVE_DIR",\s*\'data/archive\'\)\)\s*$',
        re.M,
    ),
]
for archive_pattern in archive_patterns:
    if archive_pattern.search(updated):
        updated = archive_pattern.sub(
            lambda m: m.group("indent") +
            'ARCHIVE_DIR = Path(getattr(generator, "ARCHIVE_DIR", os.getenv("ARCHIVE_DIR", "data/archive")))',
            updated, count=1,
        )
        break

if updated == original:
    print(f"No changes needed: {path} already has all integrations.")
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
print("Added quiz controls, leaderboard_quiz/date/yesterday handlers, and archive-path alignment.")
print("Note: quiz_controls.py is still required because it contains the quiz-control implementation.")
