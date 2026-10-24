from pathlib import Path
from datetime import datetime
import ast
import shutil

ENGINE_FUNCTIONS = '\ndef list_sets(quiz_date: str | None = None, limit: int = 100) -> list[dict[str, Any]]:\n    """Return grammar-set metadata for admin inventory; never exposes question text."""\n    init_db()\n    limit = max(1, min(int(limit), 300))\n    with _connect() as db:\n        if quiz_date:\n            rows = db.execute(\n                "SELECT set_id, quiz_date, status, questions_json, created_at, approved_at, published_at, target_group, error, kept "\n                "FROM grammar_sets WHERE quiz_date=? ORDER BY created_at DESC LIMIT ?",\n                (quiz_date, limit),\n            ).fetchall()\n        else:\n            rows = db.execute(\n                "SELECT set_id, quiz_date, status, questions_json, created_at, approved_at, published_at, target_group, error, kept "\n                "FROM grammar_sets ORDER BY quiz_date DESC, created_at DESC LIMIT ?", (limit,)\n            ).fetchall()\n    result: list[dict[str, Any]] = []\n    for row in rows:\n        item = dict(row)\n        try:\n            questions = json.loads(item.pop("questions_json") or "[]")\n        except (TypeError, json.JSONDecodeError):\n            questions = []\n        item["total"] = len(questions) if isinstance(questions, list) else 0\n        item["basic"] = sum(1 for q in questions if isinstance(q, dict) and q.get("level") == "Basic") if isinstance(questions, list) else 0\n        item["prelims"] = sum(1 for q in questions if isinstance(q, dict) and q.get("level") == "Banking Prelims") if isinstance(questions, list) else 0\n        item["mains"] = sum(1 for q in questions if isinstance(q, dict) and q.get("level") == "Banking Mains") if isinstance(questions, list) else 0\n        item["engine"] = ENGINE_VERSION\n        result.append(item)\n    return result\n\n\ndef keep_set(set_id_prefix: str) -> dict[str, Any]:\n    """Protect a specific set from cleanup; approval/publication state is unchanged."""\n    init_db()\n    prefix = set_id_prefix.strip()\n    if len(prefix) < 8:\n        raise ValueError("Use at least the first 8 characters of the draft ID.")\n    with _connect() as db:\n        rows = db.execute("SELECT set_id, quiz_date, status FROM grammar_sets WHERE set_id LIKE ?", (prefix + "%",)).fetchall()\n        if len(rows) != 1:\n            raise ValueError("Draft ID not found or ambiguous; use the full ID or a longer prefix.")\n        row = dict(rows[0])\n        db.execute("UPDATE grammar_sets SET kept=1 WHERE set_id=?", (row["set_id"],))\n    return row\n\n\ndef cleanup_candidates(quiz_date: str) -> list[dict[str, Any]]:\n    """Only older, unkept draft duplicates are eligible. Never approved/published sets."""\n    init_db()\n    with _connect() as db:\n        rows = db.execute(\n            "SELECT set_id, quiz_date, status, created_at, kept FROM grammar_sets "\n            "WHERE quiz_date=? AND status=\'draft\' ORDER BY created_at DESC", (quiz_date,)\n        ).fetchall()\n    drafts = [dict(row) for row in rows]\n    if len(drafts) < 2:\n        return []\n    # Always preserve the newest draft for that date; only older unkept drafts can be removed.\n    return [row for row in drafts[1:] if not int(row.get("kept") or 0)]\n\n\ndef delete_cleanup_candidates(quiz_date: str) -> list[str]:\n    """Delete only currently eligible duplicate drafts; protected statuses are impossible to delete here."""\n    candidates = cleanup_candidates(quiz_date)\n    ids = [row["set_id"] for row in candidates]\n    if not ids:\n        return []\n    with _connect() as db:\n        placeholders = ",".join("?" for _ in ids)\n        # Defensive status predicate and a transaction prevent accidental removal of protected rows.\n        cursor = db.execute(\n            f"DELETE FROM grammar_sets WHERE set_id IN ({placeholders}) AND status=\'draft\' AND COALESCE(kept,0)=0",\n            ids,\n        )\n        deleted_count = cursor.rowcount\n    return ids[:deleted_count]\n'
ADMIN_FUNCTIONS = '\nasync def grammar_sets_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:\n    """Day-wise inventory of stored grammar sets."""\n    if not await require_admin(update):\n        return\n    message = update.effective_message\n    date_key = None\n    if context.args:\n        date_key = context.args[0].strip()\n        if not re.fullmatch(r"\\d{4}-\\d{2}-\\d{2}", date_key):\n            await message.reply_text("Usage: /grammar_sets [YYYY-MM-DD]")\n            return\n    try:\n        sets = grammar_engine.list_sets(date_key, limit=100)\n    except Exception as exc:\n        logger.exception("Unable to list grammar sets")\n        await message.reply_text(f"Could not read grammar-set inventory: {str(exc)[:300]}")\n        return\n    if not sets:\n        await message.reply_text("📚 No grammar sets found for that date." if date_key else "📚 No grammar sets found yet.")\n        return\n    grouped: dict[str, list[dict[str, Any]]] = {}\n    for item in sets:\n        grouped.setdefault(item["quiz_date"], []).append(item)\n    total_sets = len(sets)\n    total_questions = sum(item["total"] for item in sets)\n    statuses = ("draft", "approved", "published", "publishing", "partial", "rejected")\n    counts = {status: sum(1 for item in sets if item["status"] == status) for status in statuses}\n    lines = ["📚 GRAMMAR SET MANAGER", f"Sets shown: {total_sets} | Questions stored: {total_questions}",\n             f"Draft: {counts[\'draft\']} | Approved: {counts[\'approved\']} | Published: {counts[\'published\']}",\n             f"Publishing/Partial: {counts[\'publishing\'] + counts[\'partial\']} | Rejected: {counts[\'rejected\']}"]\n    for day, items in grouped.items():\n        lines.append(f"\\n📅 {day} — {len(items)} set(s), {sum(x[\'total\'] for x in items)} question(s)")\n        for item in items:\n            created = str(item.get("created_at", "")).replace("T", " ")[:19] or "time unavailable"\n            kept = " | ⭐ KEPT" if item.get("kept") else ""\n            lines.append(f"• ID `{item[\'set_id\'][:8]}` | {item[\'status\'].upper()}{kept}\\n  Basic {item[\'basic\']} | Prelims {item[\'prelims\']} | Mains {item[\'mains\']} | Total {item[\'total\']}\\n  Created: {created}\\n  Engine: {item.get(\'engine\', \'unknown\')}")\n    lines.append("\\nCommands: /grammar_keep <draft_id> | /grammar_cleanup YYYY-MM-DD (preview) | /grammar_cleanup_confirm YYYY-MM-DD")\n    chunk = ""\n    for line in lines:\n        if len(chunk) + len(line) + 1 > 3800:\n            await message.reply_text(chunk, parse_mode="Markdown")\n            chunk = ""\n        chunk += line + "\\n"\n    if chunk:\n        await message.reply_text(chunk, parse_mode="Markdown")\n\n\nasync def grammar_keep_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:\n    if not await require_admin(update):\n        return\n    if len(context.args) != 1:\n        await update.effective_message.reply_text("Usage: /grammar_keep <draft_id>\\nThis protects the selected set from duplicate cleanup; it does not approve or publish it.")\n        return\n    try:\n        item = grammar_engine.keep_set(context.args[0])\n    except Exception as exc:\n        await update.effective_message.reply_text(f"Could not keep set: {str(exc)[:300]}")\n        return\n    await update.effective_message.reply_text(f"⭐ Set `{item[\'set_id\'][:8]}` marked KEEP. Status remains {item[\'status\'].upper()}; no approval or publishing occurred.", parse_mode="Markdown")\n\n\nasync def grammar_cleanup_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:\n    if not await require_admin(update):\n        return\n    if len(context.args) != 1 or not re.fullmatch(r"\\d{4}-\\d{2}-\\d{2}", context.args[0]):\n        await update.effective_message.reply_text("Usage: /grammar_cleanup YYYY-MM-DD\\nPreview only; this command does not delete anything.")\n        return\n    date_key = context.args[0]\n    try:\n        candidates = grammar_engine.cleanup_candidates(date_key)\n        all_sets = grammar_engine.list_sets(date_key, limit=100)\n    except Exception as exc:\n        await update.effective_message.reply_text(f"Cleanup preview failed: {str(exc)[:300]}")\n        return\n    if not candidates:\n        await update.effective_message.reply_text(f"🧹 Cleanup preview — {date_key}\\nNo eligible duplicate drafts. Approved, published, publishing, partial, kept, and newest draft records are protected. Nothing deleted.")\n        return\n    lines = [f"🧹 CLEANUP PREVIEW — {date_key}", f"Eligible unapproved duplicate drafts: {len(candidates)}", "These IDs will be deleted only if you run the confirm command:"]\n    lines.extend(f"• `{item[\'set_id\'][:8]}` | DRAFT | created {item[\'created_at\'][:19]}" for item in candidates)\n    protected = sum(1 for item in all_sets if item["status"] != "draft" or item.get("kept"))\n    lines += [f"Protected sets on date: {protected}", "Newest draft is retained. Kept drafts are retained.", f"Confirm with: /grammar_cleanup_confirm {date_key}", "No data has been deleted."]\n    await update.effective_message.reply_text("\\n".join(lines), parse_mode="Markdown")\n\n\nasync def grammar_cleanup_confirm_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:\n    if not await require_admin(update):\n        return\n    if len(context.args) != 1 or not re.fullmatch(r"\\d{4}-\\d{2}-\\d{2}", context.args[0]):\n        await update.effective_message.reply_text("Usage: /grammar_cleanup_confirm YYYY-MM-DD")\n        return\n    date_key = context.args[0]\n    try:\n        deleted = grammar_engine.delete_cleanup_candidates(date_key)\n    except Exception as exc:\n        logger.exception("Grammar cleanup failed")\n        await update.effective_message.reply_text(f"Cleanup failed safely: {str(exc)[:300]}")\n        return\n    if not deleted:\n        await update.effective_message.reply_text(f"No eligible duplicate drafts remained for {date_key}. Nothing deleted.")\n        return\n    await update.effective_message.reply_text(\n        f"🧹 Cleanup complete for {date_key}. Deleted {len(deleted)} unapproved duplicate draft(s): "\n        + ", ".join(f"`{item[:8]}`" for item in deleted)\n        + "\\nApproved/published/history records were not touched.", parse_mode="Markdown")\n'


def patch_engine(path: Path) -> str:
    source = path.read_text(encoding="utf-8")
    if "def list_sets(" in source and "def cleanup_candidates(" in source:
        return source
    index_line = '        db.execute("CREATE INDEX IF NOT EXISTS idx_grammar_sets_date ON grammar_sets(quiz_date)")'
    if index_line not in source:
        raise RuntimeError("Cannot find grammar_sets date-index anchor in grammar_engine.py; no files changed.")
    migration = ('        # Safe additive migration for grammar-set cleanup protection.\n'
                 '        columns = {row[1] for row in db.execute("PRAGMA table_info(grammar_sets)").fetchall()}\n'
                 '        if "kept" not in columns:\n'
                 '            db.execute("ALTER TABLE grammar_sets ADD COLUMN kept INTEGER NOT NULL DEFAULT 0")\n')
    if '"kept" not in columns' not in source:
        source = source.replace(index_line, migration + index_line, 1)
    anchor = '\ndef status_summary() -> str:'
    if anchor not in source:
        raise RuntimeError("Cannot find status_summary() anchor in grammar_engine.py; no files changed.")
    source = source.replace(anchor, ENGINE_FUNCTIONS + anchor, 1)
    ast.parse(source, filename=str(path))
    return source


def patch_admin(path: Path) -> str:
    source = path.read_text(encoding="utf-8")
    if "async def grammar_sets_command(" not in source:
        anchor = '\n\nasync def grammar_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:'
        if anchor not in source:
            raise RuntimeError("Cannot find grammar_status_command() anchor in admin_bot.py; no files changed.")
        source = source.replace(anchor, ADMIN_FUNCTIONS + anchor, 1)
    if '"/grammar_sets [YYYY-MM-DD]' not in source:
        status_help = '        "/grammar_status — show grammar set status\\n\\n"'
        if status_help not in source:
            raise RuntimeError("Cannot find grammar help anchor in admin_bot.py; no files changed.")
        replacement = ('        "/grammar_status — show grammar set status\\n"\n'
                       '        "/grammar_sets [YYYY-MM-DD] — list stored sets day-wise\\n"\n'
                       '        "/grammar_keep <draft_id> — protect a set from cleanup\\n"\n'
                       '        "/grammar_cleanup YYYY-MM-DD — preview duplicate-draft cleanup\\n"\n'
                       '        "/grammar_cleanup_confirm YYYY-MM-DD — delete eligible duplicate drafts\\n\\n"')
        source = source.replace(status_help, replacement, 1)
    cmd_anchor = '        BotCommand("grammar_status", "Check grammar quiz status"),'
    if 'BotCommand("grammar_sets"' not in source:
        if cmd_anchor not in source:
            raise RuntimeError("Cannot find grammar BotCommand anchor in admin_bot.py; no files changed.")
        source = source.replace(cmd_anchor, cmd_anchor + '\n        BotCommand("grammar_sets", "List grammar sets day-wise"),\n        BotCommand("grammar_keep", "Protect a grammar set from cleanup"),\n        BotCommand("grammar_cleanup", "Preview duplicate draft cleanup"),\n        BotCommand("grammar_cleanup_confirm", "Confirm duplicate draft cleanup"),', 1)
    handler_anchor = '    application.add_handler(CommandHandler("grammar_status", grammar_status_command))'
    if 'CommandHandler("grammar_sets", grammar_sets_command)' not in source:
        if handler_anchor not in source:
            raise RuntimeError("Cannot find grammar handler anchor in admin_bot.py; no files changed.")
        source = source.replace(handler_anchor, handler_anchor + '\n    application.add_handler(CommandHandler("grammar_sets", grammar_sets_command))\n    application.add_handler(CommandHandler("grammar_keep", grammar_keep_command))\n    application.add_handler(CommandHandler("grammar_cleanup", grammar_cleanup_command))\n    application.add_handler(CommandHandler("grammar_cleanup_confirm", grammar_cleanup_confirm_command))', 1)
    ast.parse(source, filename=str(path))
    return source


def main() -> None:
    root = Path.cwd()
    admin_path = root / "admin_bot.py"
    engine_path = root / "grammar_engine.py"
    if not admin_path.is_file() or not engine_path.is_file():
        raise SystemExit("Run this script from the repository folder containing admin_bot.py and grammar_engine.py.")
    # Build and validate both patched contents before writing either file.
    new_engine = patch_engine(engine_path)
    new_admin = patch_admin(admin_path)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    for path in (admin_path, engine_path):
        backup = path.with_suffix(path.suffix + f".backup_{stamp}")
        shutil.copy2(path, backup)
        print(f"Backup: {backup.name}")
    engine_path.write_text(new_engine, encoding="utf-8")
    admin_path.write_text(new_admin, encoding="utf-8")
    print("PATCH APPLIED. Syntax validation passed for admin_bot.py and grammar_engine.py.")
    print("Current Affairs workflows and approved/published grammar records were not changed by this code patch.")

if __name__ == "__main__":
    main()
