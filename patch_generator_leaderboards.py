from pathlib import Path
import re, py_compile, sys
src=Path(sys.argv[1]) if len(sys.argv) > 1 else Path("generator.py")
if not src.is_file():
    raise SystemExit(f"ERROR: {src} was not found. No changes made.")
text=src.read_text(encoding="utf-8")
original=text
if "Poll records are the source of truth for questions actually sent." in original and "status IN ('published','partial')" in original:
    print(f"No changes needed: {src} already has the leaderboard fixes.")
    raise SystemExit(0)
start=text.index('def leaderboard_text(')
end=text.index('\ndef publish_due_leaderboards():', start)
new=r'''def leaderboard_text(chat_id, period="daily", quiz_id=None, start=None, end=None, limit=10):
    """Return scores for a group, a date range, or one exact quiz.

    Poll records are the source of truth for questions actually sent. LEFT JOIN
    keeps older/orphaned poll records visible even if a quiz_runs row is missing.
    Date-range leaderboards filter by each poll's publication time; a quiz-specific
    leaderboard uses that run's expected count unless the run was only partially sent.
    """
    init_score_db()
    where = ["p.chat_id=?"]
    params = [str(chat_id)]
    if quiz_id:
        where.append("p.quiz_id=?")
        params.append(str(quiz_id))
    if start:
        where.append("COALESCE(p.sent_at, r.created_at, '')>=?")
        params.append(start.isoformat())
    if end:
        where.append("COALESCE(p.sent_at, r.created_at, '')<?")
        params.append(end.isoformat())
    where_sql = " AND ".join(where)

    with closing(sqlite3.connect(SCORE_DB)) as db:
        runs = db.execute(
            f"""SELECT p.quiz_id, COUNT(DISTINCT p.poll_id) AS actual_questions,
                       MAX(COALESCE(r.expected_questions, 0)) AS expected_questions,
                       MAX(COALESCE(r.status, 'orphan')) AS run_status
                FROM quiz_polls p LEFT JOIN quiz_runs r ON r.quiz_id=p.quiz_id
                WHERE {where_sql}
                GROUP BY p.quiz_id""",
            params,
        ).fetchall()
        if not runs:
            heading = f"{period.upper()} FINAL LEADERBOARD"
            return (
                f"🏆 <b>{html.escape(heading)}</b>\n"
                "No quiz polls were found for this group and selection. "
                "Check the quiz date/ID and make sure the bot is using the same score database."
            )

        # For a period view count polls actually published in that date range.
        # For a whole quiz, use expected count only if it was fully published.
        if quiz_id and start is None and end is None:
            total_questions = 0
            for _, actual, expected, status in runs:
                if str(status) == "partial" or int(expected or 0) <= 0:
                    total_questions += int(actual or 0)
                else:
                    total_questions += max(int(expected or 0), int(actual or 0))
        else:
            total_questions = sum(int(row[1] or 0) for row in runs)

        rows = db.execute(f"""SELECT a.user_id, MAX(a.username), MAX(a.display_name),
                SUM(CASE WHEN a.option_id=p.correct_option_id THEN 1 ELSE 0 END) AS correct_count,
                SUM(CASE WHEN a.option_id<>p.correct_option_id THEN 1 ELSE 0 END) AS wrong_count,
                COUNT(DISTINCT p.poll_id) AS attempted,
                SUM(CASE WHEN a.option_id=p.correct_option_id THEN 1.0
                         WHEN a.option_id<>p.correct_option_id THEN -0.25 ELSE 0.0 END) AS net_score,
                SUM(COALESCE(a.response_seconds, 0)) AS time_used_seconds
            FROM quiz_answers a
            JOIN quiz_polls p ON p.poll_id=a.poll_id
            LEFT JOIN quiz_runs r ON r.quiz_id=p.quiz_id
            WHERE {where_sql}
            GROUP BY a.user_id
            ORDER BY net_score DESC, correct_count DESC, attempted DESC,
                     time_used_seconds ASC, MAX(a.display_name) COLLATE NOCASE ASC""", params).fetchall()

    title = {"daily": "DAILY", "weekly": "WEEKLY", "monthly": "MONTHLY"}.get(period, period.upper())
    lines = [
        f"🏆 <b>{title} FINAL LEADERBOARD</b>",
        "🪷 <b>PH | CURRENT AFFAIRS INTELLIGENCE</b>",
        f"👥 Group ID: <code>{html.escape(str(chat_id))}</code>",
    ]
    if quiz_id:
        lines.append(f"🆔 Quiz ID: <code>{html.escape(str(quiz_id))}</code>")
    lines.extend([
        f"📝 Total Questions: {total_questions}",
        "📌 Marking: +1 correct · −0.25 wrong · 0 unanswered",
        "━━━━━━━━━━━━━━━━━━",
    ])
    medals = ["🥇", "🥈", "🥉"]
    if not rows:
        lines.append("No participants have submitted identifiable answers for this quiz/period yet.")
    else:
        if quiz_id:
            # Percentile compares unique participants who answered this same quiz
            # across all target groups. Polls are kept distinct by their poll IDs.
            with closing(sqlite3.connect(SCORE_DB)) as db:
                percentile_rows = db.execute("""SELECT a.user_id,
                        SUM(CASE WHEN a.option_id=p.correct_option_id THEN 1.0
                                 WHEN a.option_id<>p.correct_option_id THEN -0.25
                                 ELSE 0.0 END) AS net_score
                    FROM quiz_answers a JOIN quiz_polls p ON p.poll_id=a.poll_id
                    WHERE p.quiz_id=?
                    GROUP BY a.user_id""", (str(quiz_id),)).fetchall()
            percentile_scores = {int(uid): float(score or 0.0) for uid, score in percentile_rows}
            scores = list(percentile_scores.values())
        else:
            scores = [float(row[6] or 0.0) for row in rows]
            percentile_scores = None
        participant_count = len(scores)
        display_rows = rows[:max(1, int(limit))]
        for rank, row in enumerate(display_rows, 1):
            user_id, username, display_name, correct_count, wrong_count, attempted, net_score, time_used_seconds = row
            name = display_name or ("@" + username if username else "Participant")
            correct_count = int(correct_count or 0)
            wrong_count = int(wrong_count or 0)
            attempted = int(attempted or 0)
            score = float(net_score or 0.0)
            unanswered = max(0, total_questions - attempted)
            score_percent = (score / total_questions * 100.0) if total_questions else 0.0
            accuracy = (correct_count / attempted * 100.0) if attempted else 0.0
            time_used_seconds = max(0, int(round(float(time_used_seconds or 0))))
            minutes, seconds = divmod(time_used_seconds, 60)
            comparison_score = percentile_scores.get(int(user_id), score) if percentile_scores is not None else score
            below = sum(1 for other in scores if other < comparison_score)
            equal = sum(1 for other in scores if other == comparison_score)
            percentile = ((below + 0.5 * equal) / participant_count) * 100.0 if participant_count else 0.0
            medal = medals[rank - 1] if rank <= 3 else f"{rank}."
            lines.append(
                f"{medal} <b>{html.escape(name)}</b>\n"
                f"🎯 Net Score: <b>{score:.2f}/{total_questions}</b>\n"
                f"📊 Score Percentage: {score_percent:.2f}% · 🏅 Percentile: {percentile:.1f}\n"
                f"🎯 Accuracy: {accuracy:.2f}%\n"
                f"✅ Correct: {correct_count} · ❌ Wrong: {wrong_count}\n"
                f"📝 Attempted: {attempted}/{total_questions} · ⏭️ Unanswered: {unanswered}\n"
                f"⏱️ Time Used: {minutes}:{seconds:02d}"
            )
            if rank < len(display_rows):
                lines.append("━━━━━━━━━━━━━━━━━━")
    lines.extend(["━━━━━━━━━━━━━━━━━━", "✍️ Created by Ph"])
    return "\n".join(lines)
'''
text=text[:start]+new+text[end:]
text=text.replace('runs = db.execute("SELECT quiz_id, created_at, expected_questions, group_ids, period FROM quiz_runs WHERE status=\'published\'").fetchall()',
'''runs = db.execute("SELECT quiz_id, created_at, expected_questions, group_ids, period FROM quiz_runs WHERE status IN ('published','partial')").fetchall()''')
# Make partial runs wait from the last publication/failure moment, not the original start.
text=text.replace('db.execute("UPDATE quiz_runs SET status=\'partial\' WHERE quiz_id=?", (quiz_id,))',
'''db.execute("UPDATE quiz_runs SET created_at=?, status='partial' WHERE quiz_id=?", (datetime.now(IST).isoformat(), quiz_id))''')
backup=src.with_suffix(src.suffix + ".bak")
if not backup.exists():
    backup.write_text(original, encoding="utf-8")
src.write_text(text, encoding="utf-8")
try:
    py_compile.compile(str(src), doraise=True)
except Exception as exc:
    src.write_text(original, encoding="utf-8")
    raise SystemExit(f"ERROR: Syntax check failed; original restored. Details: {exc}")
print(f"SUCCESS: Updated {src}")
print(f"Backup: {backup}")
print("Fixes: poll-based date filtering, quiz-specific totals, missing run-row fallback, and partial-quiz leaderboard recovery.")
