#!/usr/bin/env python3
"""Safely integrate the approved English grammar group command into public_runtime.py.
Run: python apply_grammar_quiz_fix.py public_runtime.py
Creates a .bak backup and rolls back if syntax validation fails.
"""
from pathlib import Path
import py_compile
import shutil
import sys

path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("public_runtime.py")
if not path.is_file():
    raise SystemExit(f"ERROR: {path} not found. Run this beside your existing public_runtime.py.")
original = path.read_text(encoding="utf-8")
updated = original

if "import quiz_controls" not in updated:
    anchor = "import generator\n"
    if updated.count(anchor) != 1:
        raise SystemExit("ERROR: Could not uniquely find 'import generator'; no changes made.")
    updated = updated.replace(anchor, anchor + "import quiz_controls\n", 1)

help_anchor = '            "/leaderboard_daily /leaderboard_weekly /leaderboard_monthly — this group\'s rankings\\n"\n'
help_line = '            "/grammar_quiz — start the latest owner-approved English grammar quiz (group admins only)\\n"\n'
if "/grammar_quiz — start" not in updated:
    if updated.count(help_anchor) != 1:
        raise SystemExit("ERROR: Could not uniquely find the help command section; no changes made.")
    updated = updated.replace(help_anchor, help_line + help_anchor, 1)

install_anchor = "    app.add_handler(PollAnswerHandler(poll_answer))\n"
if "quiz_controls.install_quiz_handlers(app)" not in updated:
    if updated.count(install_anchor) != 1:
        raise SystemExit("ERROR: Could not uniquely find PollAnswerHandler registration; no changes made.")
    updated = updated.replace(install_anchor, "    quiz_controls.install_quiz_handlers(app)\n" + install_anchor, 1)

backup = path.with_suffix(path.suffix + ".bak")
if not backup.exists():
    shutil.copy2(path, backup)
path.write_text(updated, encoding="utf-8")
try:
    py_compile.compile(str(path), doraise=True)
except Exception:
    path.write_text(original, encoding="utf-8")
    raise SystemExit("ERROR: Syntax validation failed; original file restored.")
print(f"SUCCESS: integrated grammar quiz command into {path}; backup: {backup}")
print("Next: ensure quiz_controls.py and grammar_engine.py are beside public_runtime.py, then restart the bot.")
