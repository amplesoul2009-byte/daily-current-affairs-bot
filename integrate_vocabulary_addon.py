#!/usr/bin/env python3
"""Safely add the vocabulary handlers to the existing PH admin bot.

Run from the repository root. This script edits only small, known insertion
points in admin_bot.py, creates a timestamped backup first, and refuses to
continue if the expected source anchors are missing. It never replaces the
whole file and is safe to run more than once.
"""
from __future__ import annotations
import sys
from datetime import datetime
from pathlib import Path

TARGET = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("admin_bot.py")

if not TARGET.is_file():
    raise SystemExit(f"ERROR: {TARGET} not found. Run this from the repository root or pass the admin bot path.")

original = TARGET.read_text(encoding="utf-8")
updated = original
changes: list[str] = []

# 1) Import the new module without touching existing imports.
import_anchor = "import public_runtime\n"
import_line = "from vocabulary_admin import install_vocabulary_handlers\n"
if import_line.strip() not in updated:
    if import_anchor not in updated:
        raise SystemExit("ERROR: could not find the expected 'import public_runtime' anchor; no files changed.")
    updated = updated.replace(import_anchor, import_anchor + import_line, 1)
    changes.append("added vocabulary handler import")

# 2) Add vocabulary commands to the existing private help message.
help_anchor = '        "/grammar_status — show grammar set status\\n\\n"\n'
help_addition = (
    '        "EDITORIAL VOCABULARY\\n"\n'
    '        "/vocab_generate — generate a private vocabulary draft\\n"\n'
    '        "/vocab_preview — review words, sources, quiz questions and answers\\n"\n'
    '        "/vocab_approve — approve vocabulary without publishing\\n"\n'
    '        "/vocab_publish <group_id> — confirm publishing to an approved group\\n"\n'
    '        "/vocab_status — vocabulary generation and delivery status\\n\\n"\n'
)
if '"/vocab_generate — generate a private vocabulary draft' not in updated:
    if help_anchor not in updated:
        raise SystemExit("ERROR: could not find the grammar help anchor; no files changed.")
    updated = updated.replace(help_anchor, help_anchor + help_addition, 1)
    changes.append("added vocabulary commands to /help")

# 3) Add vocabulary commands to the admin-only Telegram command menu.
menu_anchor = '        BotCommand("grammar_status", "Check grammar quiz status"),\n'
menu_addition = (
    '        BotCommand("vocab_generate", "Generate vocabulary draft"),\n'
    '        BotCommand("vocab_preview", "Preview vocabulary and answers"),\n'
    '        BotCommand("vocab_approve", "Approve vocabulary without publishing"),\n'
    '        BotCommand("vocab_publish", "Publish approved vocabulary set"),\n'
    '        BotCommand("vocab_status", "Check vocabulary set status"),\n'
)
if 'BotCommand("vocab_generate"' not in updated:
    if menu_anchor not in updated:
        raise SystemExit("ERROR: could not find the grammar command-menu anchor; no files changed.")
    updated = updated.replace(menu_anchor, menu_anchor + menu_addition, 1)
    changes.append("added vocabulary commands to private command menu")

# 4) Register new handlers before the broad callback handler so the namespaced
# vocabulary confirmation callback is handled first.
callback_anchor = '    application.add_handler(CallbackQueryHandler(button_handler))\n'
install_line = '    install_vocabulary_handlers(application, is_admin)\n'
if install_line.strip() not in updated:
    if callback_anchor not in updated:
        raise SystemExit("ERROR: could not find the general callback handler anchor; no files changed.")
    updated = updated.replace(callback_anchor, install_line + callback_anchor, 1)
    changes.append("registered vocabulary commands and confirmation callback")

if not changes:
    print(f"No changes needed: vocabulary integration already present in {TARGET}.")
    raise SystemExit(0)

# Ensure the target still contains all required integrations before writing.
required = [import_line.strip(), '"/vocab_generate — generate a private vocabulary draft',
            'BotCommand("vocab_generate"', install_line.strip()]
missing = [item for item in required if item not in updated]
if missing:
    raise SystemExit("ERROR: integration verification failed; no files changed: " + ", ".join(missing))

stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
backup = TARGET.with_name(TARGET.name + f".backup_before_vocabulary_{stamp}")
backup.write_text(original, encoding="utf-8")
TARGET.write_text(updated, encoding="utf-8")
print("Vocabulary integration added successfully.")
print("Changes:")
for change in changes:
    print(f" - {change}")
print(f"Backup: {backup}")
print("Next: run `python -m py_compile admin_bot.py vocabulary_admin.py vocabulary_engine.py` and restart the admin bot.")
