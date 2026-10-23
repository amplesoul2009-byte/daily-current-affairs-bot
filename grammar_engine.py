"""Separate daily English-grammar quiz engine for PH Current Affairs Intelligence.

Generates 75 questions (25 Basic, 25 Banking Prelims, 25 Banking Mains),
validates structure and persistent duplicates, and stores drafts/history in SQLite.
Actual factual/grammatical correctness still requires human review before approval.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import generator

IST = ZoneInfo("Asia/Kolkata")
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("GRAMMAR_DB_PATH", str(BASE_DIR / "data" / "grammar_quiz.sqlite3"))).expanduser()
if not DB_PATH.is_absolute():
    DB_PATH = BASE_DIR / DB_PATH
DAILY_COUNTS = {"Basic": 25, "Banking Prelims": 25, "Banking Mains": 25}
TOPICS = [
    "subject-verb agreement", "tenses", "articles", "prepositions", "pronouns",
    "adjectives and adverbs", "conjunctions", "modifiers", "parallelism",
    "nouns and number", "determiners", "verbs and verb forms", "conditionals",
    "active and passive voice", "direct and indirect speech", "sentence improvement",
    "error spotting", "fill in the blanks", "phrase replacement", "connectors",
    "word usage in context", "redundancy and concision", "comparison structures",
    "relative clauses", "gerunds and infinitives", "punctuation and sentence structure",
]


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(DB_PATH), timeout=30)
    db.row_factory = sqlite3.Row
    return db


def init_db() -> None:
    with _connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS grammar_sets (
            set_id TEXT PRIMARY KEY, quiz_date TEXT NOT NULL, status TEXT NOT NULL,
            questions_json TEXT NOT NULL, created_at TEXT NOT NULL,
            approved_at TEXT, published_at TEXT, target_group TEXT, error TEXT
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS grammar_history (
            question_hash TEXT PRIMARY KEY, question TEXT NOT NULL, level TEXT NOT NULL,
            topic TEXT NOT NULL, first_seen TEXT NOT NULL, set_id TEXT NOT NULL
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS idx_grammar_sets_date ON grammar_sets(quiz_date)")


def _normalize(text: str) -> str:
    return " ".join("".join(ch.lower() if ch.isalnum() else " " for ch in text).split())


def _question_hash(question: str) -> str:
    return hashlib.sha256(_normalize(question).encode("utf-8")).hexdigest()


def _clean_question(raw: Any, level: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Each question must be a JSON object.")
    question = str(raw.get("question", "")).strip()
    options = raw.get("options")
    answer = raw.get("correct_option_id", raw.get("answer_index"))
    explanation = str(raw.get("explanation", "")).strip()
    topic = str(raw.get("topic", "General grammar")).strip() or "General grammar"
    if not question or len(question) > 280:
        raise ValueError("Question text must contain 1–280 characters so numbered Telegram polls remain within limits.")
    if not isinstance(options, list) or len(options) != 4:
        raise ValueError(f"Question '{question[:70]}' must have exactly four options.")
    options = [str(option).strip() for option in options]
    if any(not option or len(option) > 100 for option in options):
        raise ValueError(f"Question '{question[:70]}' has an empty or overlong option.")
    if len({_normalize(option) for option in options}) != 4:
        raise ValueError(f"Question '{question[:70]}' has duplicate options.")
    try:
        answer = int(answer)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Question '{question[:70]}' has no valid correct_option_id.") from exc
    if answer not in range(4):
        raise ValueError(f"Question '{question[:70]}' answer index must be 0–3.")
    if not explanation or len(explanation) > 200:
        raise ValueError(f"Question '{question[:70]}' needs an explanation of at most 200 characters.")
    return {
        "level": level, "topic": topic[:80], "question": question,
        "options": options, "correct_option_id": answer, "explanation": explanation,
    }


def validate_questions(raw_questions: Any, level: str, expected_count: int = 25,
                       existing_hashes: set[str] | None = None) -> list[dict[str, Any]]:
    if not isinstance(raw_questions, list) or len(raw_questions) != expected_count:
        actual = len(raw_questions) if isinstance(raw_questions, list) else "invalid"
        raise ValueError(f"{level}: expected {expected_count} questions, received {actual}.")
    existing_hashes = existing_hashes or set()
    cleaned: list[dict[str, Any]] = []
    local_hashes: set[str] = set()
    for raw in raw_questions:
        item = _clean_question(raw, level)
        digest = _question_hash(item["question"])
        if digest in local_hashes or digest in existing_hashes:
            raise ValueError(f"Duplicate/repeated question detected: {item['question'][:100]}")
        local_hashes.add(digest)
        cleaned.append(item)
    return cleaned


def _recent_questions(limit: int = 100) -> tuple[list[str], set[str]]:
    init_db()
    with _connect() as db:
        rows = db.execute(
            "SELECT question, question_hash FROM grammar_history ORDER BY first_seen DESC LIMIT ?", (limit,)
        ).fetchall()
    return [row["question"] for row in rows], {row["question_hash"] for row in rows}


def _generate_level(
    level: str,
    count: int,
    topic_pool: list[str],
    recent_questions: list[str],
    existing_hashes: set[str] | None = None,
    max_attempts: int = 3,
) -> list[dict[str, Any]]:
    """Generate and validate one level, retrying recoverable model-quality failures."""
    _, history_hashes = _recent_questions()
    blocked_hashes = set(history_hashes)
    blocked_hashes.update(existing_hashes or set())
    feedback = ""

    for attempt in range(1, max_attempts + 1):
        prompt = f"""
Create exactly {count} original English grammar multiple-choice quiz questions for Indian competitive-exam aspirants.
Level: {level}.
Choose a varied mix of topics from this pool: {json.dumps(topic_pool)}.
Do not reuse these recent question stems or close paraphrases: {json.dumps(recent_questions[-60:], ensure_ascii=False)}.
Avoid generic repeated stems such as “Identify the correct sentence:” or “Select the sentence with correct punctuation:”.
Write specific stems that identify the grammar task and vary the format (error spotting, sentence correction, fill-in-the-blank, usage, voice, narration, punctuation, etc.).
Each question must have exactly four DISTINCT options. Check all four options for duplicates before returning; do not repeat an option with only capitalization or punctuation changes.
Requirements: one unambiguous correct answer; concise options; brief rule explanation; natural, correct English; no current-affairs questions; no repeated stems. Do not claim external verification.
Return exactly this JSON shape: {{"questions":[{{"question":"...","options":["...","...","...","..."],"correct_option_id":0,"explanation":"...","topic":"..."}}]}}.
Correct option index is zero-based. Keep each question <=280 characters, each option <=100 characters, each explanation <=200 characters.
Attempt {attempt} of {max_attempts}. {feedback}
""".strip()
        result = generator.generate_ai_json(prompt)
        questions = result.get("questions") if isinstance(result, dict) else None
        try:
            return validate_questions(questions, level, count, blocked_hashes)
        except ValueError as exc:
            feedback = (
                f"The previous attempt failed validation: {str(exc)}. Regenerate the ENTIRE batch; "
                "replace the offending question and ensure every stem and all four options are unique."
            )
            if attempt == max_attempts:
                raise ValueError(
                    f"{level}: validation failed after {max_attempts} attempts. Last error: {exc}"
                ) from exc
    raise RuntimeError(f"{level}: generation attempts exhausted unexpectedly.")


def generate_daily_set(force: bool = False) -> dict[str, Any]:
    """Generate a new 75-question set and persist it as an unapproved draft."""
    init_db()
    today = datetime.now(IST).date().isoformat()
    with _connect() as db:
        existing = db.execute(
            "SELECT * FROM grammar_sets WHERE quiz_date=? ORDER BY created_at DESC LIMIT 1", (today,)
        ).fetchone()
    if existing and existing["status"] in {"approved", "publishing", "published", "partial"}:
        raise RuntimeError(f"Today's grammar set is {existing['status']}; refusing to overwrite it.")
    if existing and not force:
        raise RuntimeError("A grammar draft already exists for today. Preview it, or use force=True to replace an unapproved draft.")

    recent_questions, prior_hashes = _recent_questions()
    shuffled_topics = TOPICS[:]
    random.shuffle(shuffled_topics)
    questions: list[dict[str, Any]] = []
    for idx, (level, count) in enumerate(DAILY_COUNTS.items()):
        pool = shuffled_topics[idx * 8:] + shuffled_topics[:idx * 8]
        current_hashes = prior_hashes | {_question_hash(q["question"]) for q in questions}
        level_questions = _generate_level(
            level,
            count,
            pool,
            recent_questions + [q["question"] for q in questions],
            existing_hashes=current_hashes,
        )
        # Keep the cross-level check as a final safeguard.
        questions.extend(validate_questions(level_questions, level, count, current_hashes))

    if len(questions) != 75:
        raise RuntimeError(f"Internal count mismatch: expected 75, got {len(questions)}")
    set_id = uuid.uuid4().hex
    now = datetime.now(IST).isoformat()
    payload = json.dumps(questions, ensure_ascii=False)
    with _connect() as db:
        db.execute(
            "INSERT INTO grammar_sets(set_id, quiz_date, status, questions_json, created_at) VALUES(?,?,?,?,?)",
            (set_id, today, "draft", payload, now),
        )
        for item in questions:
            db.execute(
                "INSERT OR IGNORE INTO grammar_history(question_hash, question, level, topic, first_seen, set_id) VALUES(?,?,?,?,?,?)",
                (_question_hash(item["question"]), item["question"], item["level"], item["topic"], now, set_id),
            )
    return {"set_id": set_id, "quiz_date": today, "status": "draft", "questions": questions, "created_at": now}


def get_latest_set() -> dict[str, Any] | None:
    init_db()
    with _connect() as db:
        row = db.execute("SELECT * FROM grammar_sets ORDER BY created_at DESC LIMIT 1").fetchone()
    if not row:
        return None
    result = dict(row)
    result["questions"] = json.loads(result.pop("questions_json"))
    return result


def get_set(set_id: str | None = None) -> dict[str, Any] | None:
    init_db()
    with _connect() as db:
        if set_id:
            row = db.execute("SELECT * FROM grammar_sets WHERE set_id=?", (set_id,)).fetchone()
        else:
            row = db.execute("SELECT * FROM grammar_sets ORDER BY created_at DESC LIMIT 1").fetchone()
    if not row:
        return None
    result = dict(row)
    result["questions"] = json.loads(result.pop("questions_json"))
    return result


def set_status(set_id: str, status: str, **fields: str) -> None:
    allowed = {"draft", "approved", "publishing", "published", "partial", "rejected"}
    if status not in allowed:
        raise ValueError(f"Unsupported grammar-set status: {status}")
    column_map = {"approved_at": "approved_at", "published_at": "published_at", "target_group": "target_group", "error": "error"}
    assignments = ["status=?"]
    values: list[Any] = [status]
    for key, value in fields.items():
        if key not in column_map:
            raise ValueError(f"Unsupported field: {key}")
        assignments.append(f"{column_map[key]}=?")
        values.append(value)
    values.append(set_id)
    init_db()
    with _connect() as db:
        cursor = db.execute(f"UPDATE grammar_sets SET {', '.join(assignments)} WHERE set_id=?", values)
        if cursor.rowcount != 1:
            raise ValueError("Grammar set not found.")


def status_summary() -> str:
    latest = get_latest_set()
    if not latest:
        return "No grammar set exists yet. Use /grammar_generate to create today's draft."
    levels = {level: sum(1 for q in latest["questions"] if q.get("level") == level) for level in DAILY_COUNTS}
    return (f"Grammar set: {latest['quiz_date']} | Status: {latest['status']} | "
            f"Basic {levels['Basic']}/25, Prelims {levels['Banking Prelims']}/25, "
            f"Mains {levels['Banking Mains']}/25 | ID {latest['set_id'][:8]}")


def publish_to_group(set_id: str, group_id: str) -> int:
    """Publish an approved grammar set to one explicitly selected approved group.

    Poll delivery is sequential, matching the existing Current Affairs quiz timing
    and score-registration behavior. A partial run is recorded and must not be
    automatically retried because that could duplicate polls.
    """
    import time

    draft = get_set(set_id)
    if not draft or draft["status"] != "publishing":
        raise RuntimeError("Grammar set must be marked publishing before delivery.")
    if str(group_id) not in {str(x) for x in generator.approved_quiz_groups()}:
        raise RuntimeError("Selected group is not currently approved.")
    questions = draft["questions"]
    if len(questions) != 75:
        raise RuntimeError(f"Expected 75 questions, got {len(questions)}.")
    # Preflight all Telegram limits before sending anything.
    for idx, q in enumerate(questions, 1):
        if len(f"Q{idx}. {q['question']}") > 300:
            raise RuntimeError(f"Question {idx} exceeds Telegram's 300-character limit after numbering.")
        if len(q["options"]) != 4 or any(not o or len(o) > 100 for o in q["options"]):
            raise RuntimeError(f"Question {idx} has invalid Telegram options.")
        if int(q["correct_option_id"]) not in range(4):
            raise RuntimeError(f"Question {idx} has an invalid answer index.")
        if len(q.get("explanation", "")) > 200:
            raise RuntimeError(f"Question {idx} explanation exceeds Telegram's limit.")

    quiz_id = datetime.now(IST).strftime("%Y%m%d") + "-grammar-" + uuid.uuid4().hex[:8]
    started_at = datetime.now(IST).isoformat()
    generator.init_score_db()
    with sqlite3.connect(generator.SCORE_DB) as db:
        db.execute(
            "INSERT INTO quiz_runs (quiz_id, created_at, expected_questions, group_ids, status, period, label) VALUES (?, ?, ?, ?, 'publishing', 'grammar', 'DAILY ENGLISH GRAMMAR')",
            (quiz_id, started_at, len(questions), json.dumps([str(group_id)])),
        )

    sent = 0
    try:
        generator.send_message(
            group_id,
            f"🪷 <b>DAILY ENGLISH GRAMMAR QUIZ</b>\n📅 {draft['quiz_date']}\n"
            "🟢 Basic: 25 | 🔵 Banking Prelims: 25 | 🔴 Banking Mains: 25\n"
            "75 questions • Each poll opens for 15 seconds\nCreated by PH",
        )
        for index, q in enumerate(questions, 1):
            explanation = str(q.get("explanation", ""))[:200]
            payload = {
                "chat_id": str(group_id),
                "question": f"Q{index}. {q['question']}",
                "options": json.dumps(q["options"], ensure_ascii=False),
                "type": "quiz",
                "correct_option_id": str(int(q["correct_option_id"])),
                "is_anonymous": "false",
                "allows_multiple_answers": "false",
                "explanation": explanation,
                "open_period": "15",
            }
            result = generator.telegram_api("sendPoll", payload=payload)
            generator.register_poll(
                result, quiz_id, str(group_id), index, q["question"],
                int(q["correct_option_id"]), result.get("message_id"),
            )
            sent += 1
            if index < len(questions):
                time.sleep(15)
                generator.send_message(group_id, f"⏱️ <b>Q{index} closed.</b> Next question in 3 seconds…")
                time.sleep(3)
        with sqlite3.connect(generator.SCORE_DB) as db:
            db.execute("UPDATE quiz_runs SET created_at=?, status='published' WHERE quiz_id=?", (datetime.now(IST).isoformat(), quiz_id))
    except Exception:
        with sqlite3.connect(generator.SCORE_DB) as db:
            db.execute("UPDATE quiz_runs SET status='partial' WHERE quiz_id=?", (quiz_id,))
        raise
    return sent
