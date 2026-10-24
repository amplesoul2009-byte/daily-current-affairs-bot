"""Separate daily English-grammar quiz engine for PH Current Affairs Intelligence.

Generates 60 questions (30 Basic, 30 Banking Prelims), audits grammar with Gemini,
validates structure and persistent duplicates, and stores drafts/history in SQLite.
Human review is still required before approval.
"""
from __future__ import annotations

import hashlib
import json
import re
from difflib import SequenceMatcher
import os
import random
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import generator

ENGINE_VERSION = "2026-10-24-grammar-gemini-audit-v8-semantic-duplicate-gate-live-progress-v1"
IST = ZoneInfo("Asia/Kolkata")
BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("GRAMMAR_DB_PATH", str(BASE_DIR / "data" / "grammar_quiz.sqlite3"))).expanduser()
if not DB_PATH.is_absolute():
    DB_PATH = BASE_DIR / DB_PATH
DAILY_COUNTS = {"Basic": 30, "Banking Prelims": 30}
TOPICS = [
    "subject-verb agreement", "tenses", "articles", "prepositions", "pronouns",
    "adjectives and adverbs", "conjunctions", "modifiers", "parallelism",
    "nouns and number", "determiners", "verbs and verb forms", "conditionals",
    "active and passive voice", "direct and indirect speech", "sentence improvement",
    "error spotting", "fill in the blanks", "phrase replacement", "connectors",
    "word usage in context", "redundancy and concision", "comparison structures",
    "relative clauses", "gerunds and infinitives", "punctuation and sentence structure",
    "modal verbs", "determiners and quantifiers", "participles", "non-finite verbs",
    "question tags", "inversion", "subjunctive mood", "conditional clauses",
    "noun clauses", "adverb clauses", "adjective clauses", "sentence connectors",
    "tense consistency", "verb patterns", "phrasal verbs in context", "idioms in context",
    "subject and object pronouns", "possessives", "countable and uncountable nouns",
    "articles with proper/common nouns", "comparatives and superlatives", "word order",
    "parallel construction", "misplaced modifiers", "dangling modifiers", "concision",
    "redundant expressions", "sentence completion", "cloze-test grammar", "multiple fillers",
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


def _normalize_option(text: str) -> str:
    """Normalize option casing/spacing but preserve punctuation.

    Punctuation is often the tested distinction in grammar questions, so
    options such as `Let's eat, Grandma.` and `Let's eat Grandma.` must not
    be incorrectly treated as duplicates.
    """
    return " ".join(str(text).casefold().split())


def _clean_question(raw: Any, level: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Each question must be a JSON object.")
    question = str(raw.get("question", "")).strip()
    options = raw.get("options")
    answer = raw.get("correct_option_id", raw.get("answer_index"))
    explanation = str(raw.get("explanation", "")).strip()
    topic = str(raw.get("topic", "General grammar")).strip() or "General grammar"
    difficulty = str(raw.get("difficulty", "")).strip().title()
    timer_by_difficulty = {"Easy": 10, "Moderate": 15, "Difficult": 20, "Advanced": 25}
    if difficulty not in timer_by_difficulty:
        raise ValueError(f"Question '{question[:70]}' needs difficulty Easy, Moderate, Difficult, or Advanced.")
    if not question or len(question) > 280:
        raise ValueError("Question text must contain 1–280 characters so numbered Telegram polls remain within limits.")
    if not isinstance(options, list) or len(options) != 4:
        raise ValueError(f"Question '{question[:70]}' must have exactly four options.")
    options = [str(option).strip() for option in options]
    if any(not option or len(option) > 100 for option in options):
        raise ValueError(f"Question '{question[:70]}' has an empty or overlong option.")
    if len({_normalize_option(option) for option in options}) != 4:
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
        "difficulty": difficulty, "time_limit_seconds": timer_by_difficulty[difficulty],
    }


def _deterministic_quality_check(item: dict[str, Any]) -> None:
    """Reject a few objectively risky constructions before the AI audit.

    This is a conservative quality gate, not a complete grammar checker. The
    independent audit and human approval remain mandatory.
    """
    stem = item["question"].casefold()
    options = [o.casefold() for o in item["options"]]
    combined = " ".join([stem, *options]).casefold()

    # A quiz item should not depend on a dialect choice unless the dialect is stated.
    dialect_sensitive_patterns = (
        "committee have", "team have", "board have", "the committee have",
        "the team have", "the board have", "his or her",
    )
    if any(pattern in combined for pattern in dialect_sensitive_patterns):
        raise ValueError(
            f"Question '{item['question'][:70]}' may rely on dialect-sensitive collective-noun or pronoun usage; rewrite with neutral context."
        )

    # These wording patterns are frequent sources of answer ambiguity in generated quizzes.
    risky_stems = (
        "the ___ of the book is", "the contents of the book", "the content of the book",
        "the weather is ___ today", "the bank is situated ___ the river bank",
    )
    if any(pattern in stem for pattern in risky_stems):
        raise ValueError(
            f"Question '{item['question'][:70]}' uses a known context-sensitive template; provide clearer context."
        )

    if len(set(options)) != 4:
        raise ValueError(f"Question '{item['question'][:70]}' has equivalent options after case normalization.")


def _stem_tokens(text: str) -> list[str]:
    """Normalize a stem for conservative lexical near-duplicate detection."""
    return re.findall(r"[a-z0-9]+", str(text).casefold())


def _is_near_duplicate(stem: str, other: str) -> bool:
    """Catch obvious paraphrase/copy variants without treating topic overlap as duplication.

    This is a lexical gate only. Semantic/template repetition is separately checked by
    the independent Gemini audit; similarity alone must not be treated as proof that
    two different grammar questions are duplicates.
    """
    a = " ".join(_stem_tokens(stem))
    b = " ".join(_stem_tokens(other))
    if not a or not b:
        return False
    if a == b:
        return True
    ratio = SequenceMatcher(None, a, b).ratio()
    ta, tb = set(_stem_tokens(stem)), set(_stem_tokens(other))
    jaccard = len(ta & tb) / max(1, len(ta | tb))
    # Require strong evidence from either character sequence or shared vocabulary.
    return ratio >= 0.86 or (jaccard >= 0.78 and min(len(ta), len(tb)) >= 6)


def validate_questions(raw_questions: Any, level: str, expected_count: int = 30,
                       existing_hashes: set[str] | None = None,
                       existing_questions: list[str] | None = None) -> list[dict[str, Any]]:
    if not isinstance(raw_questions, list) or len(raw_questions) != expected_count:
        actual = len(raw_questions) if isinstance(raw_questions, list) else "invalid"
        raise ValueError(f"{level}: expected {expected_count} questions, received {actual}.")
    existing_hashes = existing_hashes or set()
    cleaned: list[dict[str, Any]] = []
    local_hashes: set[str] = set()
    local_stems: list[str] = []
    prior_stems = list(existing_questions or [])
    for raw in raw_questions:
        item = _clean_question(raw, level)
        _deterministic_quality_check(item)
        digest = _question_hash(item["question"])
        if digest in local_hashes or digest in existing_hashes:
            raise ValueError(f"Exact duplicate/repeated question detected: {item['question'][:100]}")
        for prior in prior_stems + local_stems:
            if _is_near_duplicate(item["question"], prior):
                raise ValueError(
                    f"Near-duplicate question stem detected against prior question '{prior[:90]}': "
                    f"{item['question'][:100]}"
                )
        local_hashes.add(digest)
        local_stems.append(item["question"])
        cleaned.append(item)
    return cleaned


def _recent_questions(limit: int = 300) -> tuple[list[str], set[str]]:
    init_db()
    with _connect() as db:
        rows = db.execute(
            "SELECT question, question_hash FROM grammar_history ORDER BY first_seen DESC LIMIT ?", (limit,)
        ).fetchall()
    return [row["question"] for row in rows], {row["question_hash"] for row in rows}


def _audit_questions(questions: list[dict[str, Any]], level: str, recent_questions: list[str] | None = None) -> list[dict[str, Any]]:
    """Audit grammar and answer keys with Gemini only; fail closed on unusable output."""
    compact = [{"index": i, "question": q["question"], "options": q["options"],
                "marked_correct_option_id": q["correct_option_id"],
                "explanation": q["explanation"], "topic": q["topic"]}
               for i, q in enumerate(questions)]
    prompt = (
        "You are a strict English grammar examiner and item-quality auditor for Indian competitive exams. "
        "Use established standard-English guidance consistent with Cambridge English Grammar Today, British Council LearnEnglish, and reputable learner dictionaries; if uncertain, flag rather than guess. "
        "Independently check each item for grammatical accuracy, exactly one defensible answer, answer-index correctness, "
        "explanation correctness, ambiguity, duplicate/equivalent options, natural usage, and banking-exam relevance. "
        "Also compare all items with each other and the supplied recent-history stems: flag exact/near paraphrase duplicates, "
        "recycled sentence templates that test the same rule in substantially the same way, and repetitive items whose "
        "tested construction is effectively identical. Do NOT flag items merely because they share a broad topic. "
        "Be conservative: flag an item if two options can reasonably be defended, if the explanation overstates a rule, "
        "if a collective-noun/pronoun rule depends on dialect not specified, or if the answer relies on missing context. "
        "Do not flag a valid alternative merely because another wording is more common. Flag every doubtful item. "
        "Do not rewrite items. Return JSON only in this shape: "
        '{"issues":[{"index":0,"reason":"brief specific reason"}]}. Use {"issues":[]} only if all pass.\n'
        f"Level: {level}\nItems: {json.dumps(compact, ensure_ascii=False)}\n"
        f"Recent question stems to compare against (historical, not part of this batch): "
        f"{json.dumps((recent_questions or [])[-150:], ensure_ascii=False)}"
    )
    # Do not use generate_ai_json here: that helper can silently fall back to Groq.
    raw = generator.call_gemini(prompt)
    if not isinstance(raw, str):
        raise ValueError(f"{level}: Gemini grammar audit returned non-text; refusing draft.")
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1]
        if raw.endswith("```"):
            raw = raw[:-3].strip()
    try:
        result = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{level}: Gemini grammar audit returned invalid JSON; refusing draft.") from exc
    issues = result.get("issues") if isinstance(result, dict) else None
    if not isinstance(issues, list):
        raise ValueError(f"{level}: Gemini grammar audit schema invalid; refusing draft.")
    cleaned = []
    seen = set()
    for issue in issues:
        if not isinstance(issue, dict):
            raise ValueError(f"{level}: Gemini grammar audit returned malformed issue data.")
        try:
            idx = int(issue.get("index"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{level}: Gemini audit returned an invalid item index.") from exc
        if idx not in range(len(questions)):
            raise ValueError(f"{level}: Gemini audit returned out-of-range index {idx}.")
        if idx not in seen:
            cleaned.append({"index": idx, "reason": str(issue.get("reason", "accuracy issue"))[:180]})
            seen.add(idx)
    return cleaned


def _generate_level(level: str, count: int, topic_pool: list[str], recent_questions: list[str], repair_feedback: list[str] | None = None, progress_callback=None) -> list[dict[str, Any]]:
    """Generate and validate a level, retrying instead of failing on one bad batch."""
    history_questions, history_hashes = _recent_questions()
    recent_hashes = {_question_hash(question) for question in recent_questions}
    blocked_hashes = history_hashes | recent_hashes
    blocked_stems = list(dict.fromkeys(history_questions + recent_questions))[-300:]
    last_error: Exception | None = None

    for attempt in range(1, 5):
        if progress_callback:
            progress_callback({"event": "attempt", "stage": f"Generating {level} questions", "attempt": attempt, "max_attempts": 4})
        retry_instruction = ""
        if attempt > 1:
            retry_instruction = (
                "\nIMPORTANT RETRY: the previous batch failed validation. Generate a completely "
                "fresh batch. Every stem must be unique and substantively specific; do not repeat "
                "generic stems such as 'Select the correct sentence', 'Identify the error-free sentence', "
                "or 'Select the sentence with correct punctuation'. Give each item its own sentence, "
                "context, and grammatical construction. Do not repeat prior stems, close paraphrases, or "
                "the same tested construction from the blocked-stem list included in the main prompt."
            )

        repair_block = ""
        if repair_feedback:
            repair_block = "\nREPAIR FEEDBACK FROM INDEPENDENT AUDIT — do not repeat these failure patterns: " + json.dumps(repair_feedback, ensure_ascii=False)

        prompt = f"""
Create exactly {count} original English grammar multiple-choice quiz questions for Indian competitive-exam aspirants.
Level: {level}.
Choose a varied mix of topics from this pool; do not force a fixed daily topic schedule: {json.dumps(topic_pool)}.
Avoid reusing these recent question stems, close paraphrases, or the same sentence template/testing construction: {json.dumps(blocked_stems, ensure_ascii=False)}.
Requirements: Use standard, widely accepted contemporary English grammar consistent with reputable references such as Cambridge English Grammar Today and British Council LearnEnglish; do not claim a question is copied from an official exam or source. Prefer stable, exam-relevant rules over disputed style preferences. Avoid repeating the same narrow construction more than once in this batch unless the contexts and tested distinction are genuinely different.
 one unambiguous correct answer; exactly four concise, distinct options; explain the rule briefly; use natural, correct English; no current-affairs questions; no repeated stems; vary formats. Assign difficulty exactly Easy, Moderate, Difficult, or Advanced. Easy means direct rule application; Moderate means standard exam-level application; Difficult means multi-rule or nuanced exam-level reasoning; Advanced means challenging but fair banking-exam grammar. Do not claim external verification.
IMPORTANT: All {count} question stems must be unique within this batch and must not repeat a blocked/recent stem. Avoid generic template-only stems. For punctuation questions, make each option meaningfully distinct and ensure there is exactly one best answer. Avoid dialect-dependent rules unless the dialect is stated. Avoid questions where two options can both be grammatical under reasonable context. Do not test disputed or style-only preferences as absolute grammar rules. Use enough context to determine the answer. Distractors must be plausible but unequivocally wrong in the given sentence.
Return exactly this JSON shape: {{"questions":[{{"question":"...","options":["...","...","...","..."],"correct_option_id":0,"explanation":"...","topic":"...","difficulty":"Easy|Moderate|Difficult|Advanced"}}]}}.
Correct option index is zero-based. Keep each question <=280 characters, each option <=100 characters, each explanation <=200 characters.{retry_instruction}{repair_block}
""".strip()
        try:
            result = generator.generate_ai_json(prompt)
            raw_questions = result.get("questions") if isinstance(result, dict) else None
            return validate_questions(raw_questions, level, count, blocked_hashes, blocked_stems)
        except (ValueError, TypeError, KeyError) as exc:
            last_error = exc
            # Add no questionable output to history. Retry with explicit constraints.
            continue

    raise ValueError(
        f"{level}: validation failed after 4 generation attempts. "
        f"Last issue: {last_error}"
    ) from last_error


def generate_daily_set(force: bool = False, progress_callback=None) -> dict[str, Any]:
    """Generate a new 60-question set and persist it as an unapproved draft.

    Legacy published sets are preserved during migration from the old
    75-question format to the current 60-question format.

    progress_callback, when supplied, receives dictionaries describing real
    generation milestones. Callback errors are ignored so status reporting
    can never break quiz generation.
    """
    progress = 0
    selected_by_level = {"Basic": 0, "Banking Prelims": 0}
    validated_by_level = {"Basic": 0, "Banking Prelims": 0}

    def report(stage: str, milestone: int, detail: str = "", event: str = "stage") -> None:
        nonlocal progress
        progress = max(progress, min(100, milestone))
        if progress_callback:
            payload = {
                "event": event,
                "stage": stage,
                "detail": detail,
                "progress": progress,
                "selected": sum(selected_by_level.values()),
                "target": sum(DAILY_COUNTS.values()),
                "basic_selected": selected_by_level["Basic"],
                "prelims_selected": selected_by_level["Banking Prelims"],
                "validated": sum(validated_by_level.values()),
                "basic_validated": validated_by_level["Basic"],
                "prelims_validated": validated_by_level["Banking Prelims"],
            }
            try:
                progress_callback(payload)
            except Exception:
                pass

    init_db()
    report("Checking existing drafts and question history", 3)
    today = datetime.now(IST).date().isoformat()

    with _connect() as db:
        existing = db.execute(
            "SELECT * FROM grammar_sets WHERE quiz_date=? ORDER BY created_at DESC LIMIT 1",
            (today,),
        ).fetchone()

    legacy_published = False

    if existing:
        try:
            existing_questions = json.loads(existing["questions_json"])
        except (TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                "The existing grammar set contains invalid question data. "
                "It has been preserved; refusing to overwrite it."
            ) from exc

        if not isinstance(existing_questions, list):
            raise RuntimeError(
                "The existing grammar set has an invalid format. "
                "It has been preserved; refusing to overwrite it."
            )

        existing_counts = {
            level: sum(
                1 for question in existing_questions
                if isinstance(question, dict) and question.get("level") == level
            )
            for level in ("Basic", "Banking Prelims", "Banking Mains")
        }

        is_current_format = (
            len(existing_questions) == 60
            and existing_counts["Basic"] == 30
            and existing_counts["Banking Prelims"] == 30
            and existing_counts["Banking Mains"] == 0
        )

        # Allow migration only from a published set that does not match
        # the current 60-question format. Never alter the old record.
        legacy_published = (
            existing["status"] == "published" and not is_current_format
        )

        # A new set is always inserted as a separate row; the existing set,
        # its poll references, and its attempt/leaderboard history are retained.
        # Only block while a publish is in progress or a prior delivery may be
        # partial, because generating/publishing concurrently could cause confusion.
        protected_statuses = {"publishing", "partial"}
        if existing["status"] in protected_statuses:
            raise RuntimeError(
                f"Today's grammar set is {existing['status']}; refusing to generate "
                "another set until the existing delivery is checked."
            )

        # Preserve the old safety rule for an ordinary unreviewed draft.
        # Published/approved/rejected sets can remain in history while a new
        # draft is created, because no existing row is overwritten.
        if existing["status"] == "draft" and not force:
            raise RuntimeError(
                "A grammar draft already exists for today. Preview it, "
                "or use force=True to replace an unapproved draft."
            )

    recent_questions, prior_hashes = _recent_questions()
    shuffled_topics = TOPICS[:]
    random.shuffle(shuffled_topics)
    questions: list[dict[str, Any]] = []

    for idx, (level, count) in enumerate(DAILY_COUNTS.items()):
        pool = shuffled_topics[idx * 8:] + shuffled_topics[:idx * 8]
        report(f"Generating {level} questions", 5 if level == "Basic" else 38,
               "Generating and checking candidate questions")
        level_questions = _generate_level(
            level, count, pool,
            recent_questions + [q["question"] for q in questions],
            progress_callback=lambda data, _level=level: report(
                str(data.get("stage", f"Generating {_level} questions")),
                5 if _level == "Basic" else 38,
                f"Generation attempt {data.get('attempt', 1)}/{data.get('max_attempts', 4)}",
                "attempt",
            ),
        )
        selected_by_level[level] = len(level_questions)
        report(f"{level} questions selected", 20 if level == "Basic" else 53,
               f"{len(level_questions)}/{count} questions selected")

        # Gemini independently audits every answer key and explanation.
        # If audit/repair fails, no new draft is saved.
        cleared = False
        for audit_round in range(1, 4):
            report(f"Auditing {level} grammar accuracy", (24 if level == "Basic" else 60) + (audit_round - 1) * 3,
                   f"Accuracy, answer keys and duplicate checks — audit round {audit_round}/3")
            audit_history = recent_questions + [q["question"] for q in questions]
            issues = _audit_questions(level_questions, level, audit_history)
            if not issues:
                cleared = True
                validated_by_level[level] = len(level_questions)
                report(f"{level} validation passed", 35 if level == "Basic" else 70,
                       f"{len(level_questions)}/{count} questions passed the level audit")
                break

            bad_indices = sorted({int(issue["index"]) for issue in issues})
            bad_reasons = "; ".join(
                f"Q{i + 1}: {next(x['reason'] for x in issues if int(x['index']) == i)}"
                for i in bad_indices[:4]
            )
            if audit_round == 3:
                raise ValueError(
                    f"{level}: Gemini audit did not clear after 3 rounds; "
                    f"no draft saved. {bad_reasons}"
                )

            blocked = prior_hashes | {
                _question_hash(q["question"]) for q in questions + level_questions
            }
            report(f"Replacing rejected {level} questions", (27 if level == "Basic" else 63),
                   f"{len(bad_indices)} question(s) require replacement")
            replacements = _generate_level(
                level, len(bad_indices), pool,
                recent_questions + [q["question"] for q in questions + level_questions],
                repair_feedback=[f"Q{i + 1}: {next(x['reason'] for x in issues if int(x['index']) == i)}" for i in bad_indices],
                progress_callback=lambda data, _level=level: report(
                    f"Replacing rejected {_level} questions", (27 if _level == "Basic" else 63),
                    f"Replacement generation attempt {data.get('attempt', 1)}/{data.get('max_attempts', 4)}",
                    "attempt",
                ),
            )
            for replacement in replacements:
                digest = _question_hash(replacement["question"])
                if digest in blocked:
                    raise ValueError(
                        f"{level}: replacement duplicated an existing question; no draft saved."
                    )
                blocked.add(digest)
            for index, replacement in zip(bad_indices, replacements):
                level_questions[index] = replacement
            selected_by_level[level] = len(level_questions)

        if not cleared:
            raise ValueError(f"{level}: Gemini grammar audit failed; no draft saved.")

        questions.extend(
            validate_questions(
                level_questions, level, count,
                prior_hashes | {_question_hash(q["question"]) for q in questions},
                recent_questions + [q["question"] for q in questions],
            )
        )
        report(f"{level} questions structurally validated", 36 if level == "Basic" else 72,
               f"{len(questions)}/60 total questions selected")

    if len(questions) != 60:
        raise RuntimeError(f"Internal count mismatch: expected 60, got {len(questions)}")

    # One final independent whole-set audit catches semantic/template repeats across levels.
    # Repair only the flagged positions, then re-audit; fail closed if quality still does not pass.
    whole_set_cleared = False
    for whole_round in range(1, 4):
        report("Final combined-set accuracy and duplicate audit", 76 + (whole_round - 1) * 4,
               f"Checking all 60 questions — final audit round {whole_round}/3")
        whole_set_issues = _audit_questions(questions, "combined Basic + Banking Prelims set", recent_questions)
        if not whole_set_issues:
            whole_set_cleared = True
            validated_by_level["Basic"] = 30
            validated_by_level["Banking Prelims"] = 30
            report("Final combined-set audit passed", 88, "All 60 questions passed the combined audit")
            break
        bad_indices = sorted({int(issue["index"]) for issue in whole_set_issues})
        if any(i not in range(len(questions)) for i in bad_indices):
            raise ValueError("Whole-set audit returned an invalid question index; no draft saved.")
        if whole_round == 3:
            details = "; ".join(
                f"Q{int(issue['index']) + 1}: {issue['reason']}" for issue in whole_set_issues[:6]
            )
            raise ValueError(
                "Whole-set quality audit did not clear after 3 rounds. No draft saved. " + details
            )

        replacements_by_level: dict[str, list[int]] = {}
        for bad_index in bad_indices:
            replacements_by_level.setdefault(questions[bad_index]["level"], []).append(bad_index)
        for level, indices in replacements_by_level.items():
            level_pool = shuffled_topics[:]
            feedback = [
                f"Q{i + 1}: " + next(
                    (str(issue.get("reason", "quality issue")) for issue in whole_set_issues
                     if int(issue["index"]) == i), "quality issue"
                )
                for i in indices
            ]
            other_stems = recent_questions + [
                q["question"] for idx, q in enumerate(questions) if idx not in indices
            ]
            report(f"Replacing combined-audit failures ({level})", 80,
                   f"Replacing {len(indices)} question(s) flagged in the final audit")
            replacements = _generate_level(
                level, len(indices), level_pool, other_stems, repair_feedback=feedback,
                progress_callback=lambda data, _level=level: report(
                    f"Replacing combined-audit failures ({_level})", 80,
                    f"Replacement generation attempt {data.get('attempt', 1)}/{data.get('max_attempts', 4)}",
                    "attempt",
                ),
            )
            for index, replacement in zip(indices, replacements):
                questions[index] = replacement

    if not whole_set_cleared:
        raise ValueError("Whole-set quality audit failed; no draft saved.")

    # Revalidate the repaired 60-question set, including cross-level exact and lexical duplicates.
    seen_stems = list(recent_questions)
    seen_hashes = set(prior_hashes)
    report("Final structural and duplicate revalidation", 91, "Rechecking all 60 stems and answer structures")
    for item in questions:
        checked = validate_questions([item], item["level"], 1, seen_hashes, seen_stems)
        seen_hashes.add(_question_hash(checked[0]["question"]))
        seen_stems.append(checked[0]["question"])

    # Shuffle options while preserving the correct answer index.
    for item in questions:
        original_options = list(item["options"])
        correct_text = original_options[int(item["correct_option_id"])]
        random.shuffle(item["options"])
        if item["options"] == original_options and len(item["options"]) > 1:
            item["options"] = item["options"][1:] + item["options"][:1]
        item["correct_option_id"] = item["options"].index(correct_text)

    report("Saving unapproved grammar draft", 96, "All required checks passed; writing draft to SQLite")
    set_id = uuid.uuid4().hex
    now = datetime.now(IST).isoformat()
    payload = json.dumps(questions, ensure_ascii=False)
    with _connect() as db:
        # Insert a separate record; never update/delete the legacy published set.
        db.execute(
            "INSERT INTO grammar_sets(set_id, quiz_date, status, questions_json, created_at) VALUES(?,?,?,?,?)",
            (set_id, today, "draft", payload, now),
        )
        for item in questions:
            db.execute(
                "INSERT OR IGNORE INTO grammar_history(question_hash, question, level, topic, first_seen, set_id) VALUES(?,?,?,?,?,?)",
                (_question_hash(item["question"]), item["question"], item["level"], item["topic"], now, set_id),
            )

    report("Draft saved — ready for human review", 100, "60/60 questions saved; nothing published", "completed")
    return {
        "set_id": set_id,
        "quiz_date": today,
        "status": "draft",
        "questions": questions,
        "created_at": now,
    }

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
            f"Basic {levels['Basic']}/30, Prelims {levels['Banking Prelims']}/30, "
            f"Total {len(latest['questions'])}/60 | ID {latest['set_id'][:8]}")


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
    if len(questions) != 60:
        raise RuntimeError(f"Expected 60 questions, got {len(questions)}.")
    # Preflight all Telegram limits before sending anything.
    for idx, q in enumerate(questions, 1):
        if len(f"Q{idx}. {q['question']}") > 300:
            raise RuntimeError(f"Question {idx} exceeds Telegram's 300-character limit after numbering.")
        if len(q["options"]) != 4 or any(not o or len(o) > 100 for o in q["options"]):
            raise RuntimeError(f"Question {idx} has invalid Telegram options.")
        if int(q["correct_option_id"]) not in range(4):
            raise RuntimeError(f"Question {idx} has an invalid answer index.")
        timer_map = {"Easy": 10, "Moderate": 15, "Difficult": 20, "Advanced": 25}
        if q.get("difficulty") not in timer_map or int(q.get("time_limit_seconds", 0)) != timer_map[q["difficulty"]]:
            raise RuntimeError(f"Question {idx} has an invalid difficulty/timer combination.")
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
            "🟢 Basic: 30 | 🔵 Banking Prelims: 30\n"
            "60 questions • Each poll has a difficulty-based 10–25 second timer\nCreated by PH",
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
                "open_period": str(int(q.get("time_limit_seconds", 15))),
            }
            result = generator.telegram_api("sendPoll", payload=payload)
            generator.register_poll(
                result, quiz_id, str(group_id), index, q["question"],
                int(q["correct_option_id"]), result.get("message_id"),
            )
            sent += 1
            if index < len(questions):
                time.sleep(int(q.get("time_limit_seconds", 15)))
                generator.send_message(
                    group_id,
                    f"⏱️ <b>Q{index} closed.</b> Next question in 3 seconds…",
                )
                time.sleep(3)
        with sqlite3.connect(generator.SCORE_DB) as db:
            db.execute("UPDATE quiz_runs SET created_at=?, status='published' WHERE quiz_id=?", (datetime.now(IST).isoformat(), quiz_id))
    except Exception:
        with sqlite3.connect(generator.SCORE_DB) as db:
            db.execute("UPDATE quiz_runs SET status='partial' WHERE quiz_id=?", (quiz_id,))
        raise
    return sent
