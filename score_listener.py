"""Always-on poll-answer collector and quiz scorecard publisher.

Run this alongside admin_bot.py using the MAIN_BOT_TOKEN. Both processes must
share the same persistent directory/database (QUIZ_SCORE_DB).
"""
import os
import sqlite3
import logging
from datetime import datetime
from pathlib import Path

import requests
from telegram import Update
from telegram.ext import Application, CommandHandler, PollAnswerHandler, ContextTypes

TOKEN = os.getenv("MAIN_BOT_TOKEN", os.getenv("TELEGRAM_MAIN_BOT_TOKEN", "")).strip()
ADMIN_ID = os.getenv("TELEGRAM_ADMIN_ID", "").strip()
DB_PATH = os.getenv("QUIZ_SCORE_DB", "data/quiz_scores.sqlite3")
API = f"https://api.telegram.org/bot{TOKEN}" if TOKEN else ""
logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("quiz-score-listener")


def connect():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(DB_PATH)


def save_answer(answer):
    user = answer.user
    if user is None:
        return
    poll_id = str(answer.poll_id)
    username = f"@{user.username}" if user.username else ""
    display = " ".join(x for x in [user.first_name, user.last_name] if x).strip()
    if username:
        display = f"{display} ({username})" if display else username
    with connect() as db:
        exists = db.execute("SELECT 1 FROM quiz_polls WHERE poll_id=?", (poll_id,)).fetchone()
        if not exists:
            return
        if not answer.option_ids:
            db.execute("DELETE FROM quiz_answers WHERE poll_id=? AND user_id=?", (poll_id, user.id))
            return
        # A quiz poll is single-choice; store the current selection, replacing earlier answers.
        db.execute("""INSERT INTO quiz_answers (poll_id,user_id,username,display_name,option_id,answered_at)
            VALUES (?,?,?,?,?,?) ON CONFLICT(poll_id,user_id) DO UPDATE SET
            username=excluded.username, display_name=excluded.display_name,
            option_id=excluded.option_id, answered_at=excluded.answered_at""",
            (poll_id, user.id, username, display or f"User {user.id}", int(answer.option_ids[0]), datetime.utcnow().isoformat()))


async def poll_answer_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.poll_answer:
        try:
            save_answer(update.poll_answer)
        except Exception:
            log.exception("Could not save poll answer")


def api(method, payload):
    response = requests.post(f"{API}/{method}", data=payload, timeout=25)
    response.raise_for_status()
    data = response.json()
    if not data.get("ok"):
        raise RuntimeError(data.get("description", "Telegram API error"))
    return data.get("result")


def latest_run():
    with connect() as db:
        return db.execute("SELECT quiz_id, expected_questions, group_ids FROM quiz_runs WHERE status='published' ORDER BY created_at DESC LIMIT 1").fetchone()


def leaderboard_for_group(quiz_id, chat_id):
    with connect() as db:
        rows = db.execute("""SELECT a.user_id, a.display_name,
            SUM(CASE WHEN a.option_id=p.correct_option_id THEN 1 ELSE 0 END) AS score,
            COUNT(*) AS answered
            FROM quiz_answers a JOIN quiz_polls p ON p.poll_id=a.poll_id
            WHERE p.quiz_id=? AND p.chat_id=? GROUP BY a.user_id, a.display_name
            ORDER BY score DESC, answered DESC, a.display_name COLLATE NOCASE ASC""",
            (quiz_id, str(chat_id))).fetchall()
        total = db.execute("SELECT COUNT(*) FROM quiz_polls WHERE quiz_id=? AND chat_id=?", (quiz_id, str(chat_id))).fetchone()[0]
    return rows, total


def combined_leaderboard(quiz_id):
    # A person's scores across groups are summed by Telegram user ID, not by display name.
    with connect() as db:
        return db.execute("""SELECT a.user_id, MAX(a.display_name) AS display_name,
            SUM(CASE WHEN a.option_id=p.correct_option_id THEN 1 ELSE 0 END) AS score,
            COUNT(*) AS answered, COUNT(DISTINCT p.chat_id) AS groups_played
            FROM quiz_answers a JOIN quiz_polls p ON p.poll_id=a.poll_id
            WHERE p.quiz_id=? GROUP BY a.user_id
            ORDER BY score DESC, answered DESC, display_name COLLATE NOCASE ASC""", (quiz_id,)).fetchall()


def render_board(title, rows, total_questions):
    lines = [f"🏆 {title}", "━━━━━━━━━━━━━━"]
    medals = ["🥇", "🥈", "🥉"]
    for i, row in enumerate(rows[:30], 1):
        # row shapes: group (id, name, score, answered) / combined (id, name, score, answered, groups)
        name, score, answered = row[1], int(row[2] or 0), int(row[3] or 0)
        # Combined rows include groups_played as a fifth field; show score per answered poll.
        denominator = answered if len(row) >= 5 else (total_questions if total_questions else answered)
        percent = (100 * score / denominator) if denominator else 0
        lines.append(f"{medals[i-1] if i <= 3 else str(i)+'.'} {name} — {score}/{denominator} ({percent:.1f}%; {answered} answered)")
    if not rows:
        lines.append("No participant answers were recorded.")
    lines.append(f"\n👥 Participants: {len(rows)}")
    return "\n".join(lines)


async def finalize_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or not ADMIN_ID.isdigit() or user.id != int(ADMIN_ID):
        await update.effective_message.reply_text("⛔ Author only.")
        return
    run = latest_run()
    if not run:
        await update.effective_message.reply_text("No published quiz run is available to finalize.")
        return
    quiz_id, expected, groups_json = run
    groups = __import__('json').loads(groups_json)
    try:
        with connect() as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(quiz_polls)").fetchall()}
            if "message_id" not in columns:
                raise RuntimeError("Score database is outdated. Republish a quiz with the updated generator first.")
            polls = db.execute("SELECT poll_id, chat_id, message_id FROM quiz_polls WHERE quiz_id=? AND is_closed=0", (quiz_id,)).fetchall()
        for poll_id, chat_id, message_id in polls:
            try:
                api("stopPoll", {"chat_id": chat_id, "message_id": message_id})
            except Exception as exc:
                log.warning("Could not close poll %s: %s", poll_id, exc)
        with connect() as db:
            db.execute("UPDATE quiz_runs SET status='finalized' WHERE quiz_id=?", (quiz_id,))
            db.execute("UPDATE quiz_polls SET is_closed=1 WHERE quiz_id=?", (quiz_id,))
        # Publish group-specific scorecards to each group.
        for chat_id in groups:
            rows, total = leaderboard_for_group(quiz_id, chat_id)
            text = render_board(f"GROUP QUIZ RESULTS — {chat_id}", rows, total or expected)
            api("sendMessage", {"chat_id": str(chat_id), "text": text, "disable_web_page_preview": "true"})
        all_rows = combined_leaderboard(quiz_id)
        all_text = render_board(f"PH MASTER LEADERBOARD — {quiz_id}", all_rows, expected * max(1, len(groups)))
        all_text += f"\n\n🏘 Groups: {len(groups)}\n📊 Group participation entries: {sum(len(leaderboard_for_group(quiz_id, g)[0]) for g in groups)}"
        api("sendMessage", {"chat_id": ADMIN_ID, "text": all_text, "disable_web_page_preview": "true"})
        await update.effective_message.reply_text("✅ Quiz finalized. Group scorecards were sent to the groups, and the combined leaderboard was sent privately to you.")
    except Exception as exc:
        log.exception("Finalization failed")
        await update.effective_message.reply_text(f"⚠️ Finalization failed: {str(exc)[:800]}")


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    run = latest_run()
    if not run:
        await update.effective_message.reply_text("No active published quiz was found.")
        return
    quiz_id, expected, groups = run
    await update.effective_message.reply_text(f"Quiz: {quiz_id}\nQuestions per group: {expected}\nGroups: {groups}\nUse /finalizequiz after participants finish.")


def main():
    if not TOKEN:
        raise RuntimeError("MAIN_BOT_TOKEN is required for score_listener.py")
    if not ADMIN_ID.isdigit():
        raise RuntimeError("TELEGRAM_ADMIN_ID must be your numeric Telegram user ID")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(PollAnswerHandler(poll_answer_handler))
    app.add_handler(CommandHandler("finalizequiz", finalize_quiz))
    app.add_handler(CommandHandler("quizstatus", status))
    log.info("Quiz score listener started; keep this process running continuously.")
    app.run_polling(allowed_updates=["message", "poll_answer"])


if __name__ == "__main__":
    main()
