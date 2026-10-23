#!/usr/bin/env python3
"""Safely integrate quiz_controls into an existing public_runtime.py.

Run from the directory containing public_runtime.py and quiz_controls.py:
    python patch_public_runtime.py [path/to/public_runtime.py]

Only adds the import, help entries, and handler registration. It preserves all
other code and refuses to write if expected anchors are missing or ambiguous.
"""
from pathlib import Path
import re
import sys

path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("public_runtime.py")
if not path.is_file():
    raise SystemExit(f"ERROR: {path} was not found. Put this script beside public_runtime.py or pass its path.")

original = path.read_text(encoding="utf-8")
updated = original
changes = []

# Import quiz_controls next to the existing generator import.
if re.search(r"^\s*import\s+quiz_controls\s*$", updated, re.M):
    pass
else:
    matches = list(re.finditer(r"^(?P<indent>\s*)import\s+generator\s*$", updated, re.M))
    if len(matches) != 1:
        raise SystemExit("ERROR: Expected exactly one standalone 'import generator' line; no file changes made.")
    m = matches[0]
    end = m.end()
    updated = updated[:end] + "\nimport quiz_controls" + updated[end:]
    changes.append("added import quiz_controls")

# Add command help text inside help_public() without replacing existing help.
help_start = re.search(r"^async\s+def\s+help_public\s*\(", updated, re.M)
if not help_start:
    raise SystemExit("ERROR: help_public() was not found; no file changes made.")
next_def = re.search(r"^async\s+def\s+\w+\s*\(|^def\s+\w+\s*\(", updated[help_start.end():], re.M)
help_end = help_start.end() + next_def.start() if next_def else len(updated)
help_block = updated[help_start.start():help_end]
help_lines = [
    "/quiz_start current_affairs — start a current-affairs quiz",
    "/quiz_start english — start an English grammar quiz",
    "/quiz_stop — pause the quiz",
    "/quiz_resume — resume the quiz",
    "/quiz_cancel — cancel the quiz",
    "/quiz_status — show quiz progress",
]
missing = [line for line in help_lines if line not in help_block]
if missing:
    # Insert into the first multiline string in help_public(), preserving the function's style.
    # Prefer a command-list string ending in a newline; otherwise add a separate help reply.
    string_anchor = re.search(r'(?P<q>"""|\'\'\'|"|\')(?P<body>.*?)(?P=q)', help_block, re.S)
    if not string_anchor:
        raise SystemExit("ERROR: Could not safely find help text inside help_public(); no file changes made.")
    q = string_anchor.group("q")
    body = string_anchor.group("body")
    if len(q) == 1:
        # A single/double quoted Python string must receive escaped newlines.
        addition = "\\n".join(missing)
        new_body = body.rstrip() + "\\n" + addition + "\\n"
    else:
        addition = "\n".join(missing)
        new_body = body.rstrip() + "\n" + addition + "\n"
    new_string = q + new_body + q
    help_block = help_block[:string_anchor.start()] + new_string + help_block[string_anchor.end():]
    updated = updated[:help_start.start()] + help_block + updated[help_end:]
    changes.append("added quiz-control commands to help_public()")

# Register controls after the existing command-handler loop, before PollAnswerHandler.
registration = "    quiz_controls.install_quiz_handlers(app)\n"
if "quiz_controls.install_quiz_handlers(app)" not in updated:
    anchor = re.compile(
        r"(?P<loop>^[ \t]*for command, callback in handlers\.items\(\):\n"
        r"^[ \t]+app\.add_handler\(CommandHandler\(command, callback\)\)\n)"
        r"(?P<poll>^[ \t]*app\.add_handler\(PollAnswerHandler\(poll_answer\)\)\s*$)",
        re.M,
    )
    matches = list(anchor.finditer(updated))
    if len(matches) != 1:
        raise SystemExit("ERROR: Could not uniquely find command-handler loop followed by PollAnswerHandler(poll_answer); no file changes made.")
    m = matches[0]
    updated = updated[:m.start("poll")] + registration + updated[m.start("poll"):]
    changes.append("registered quiz-control handlers while preserving PollAnswerHandler")

if updated == original:
    print(f"No changes needed: {path} already appears integrated.")
    raise SystemExit(0)

# Write a backup once, then update the target.
backup = path.with_suffix(path.suffix + ".bak")
if not backup.exists():
    backup.write_text(original, encoding="utf-8")
path.write_text(updated, encoding="utf-8")

# Syntax-check the patched file before reporting success. Restore on failure.
import py_compile
try:
    py_compile.compile(str(path), doraise=True)
except Exception as exc:
    path.write_text(original, encoding="utf-8")
    raise SystemExit(f"ERROR: Syntax check failed; original file restored. Details: {exc}")

print(f"SUCCESS: Patched {path}")
for item in changes:
    print(f"- {item}")
print(f"- Backup saved as {backup}")
print("- Existing news/archive/leaderboard/poll-answer code was preserved.")
