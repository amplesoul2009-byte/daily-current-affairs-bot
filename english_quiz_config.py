"""Configuration and validation helpers for PH's two English quiz sections.

This module is deliberately independent of Telegram and the existing Current Affairs
workflow. Import it from grammar_engine.py when wiring the section-specific generators.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

ENGINE_VERSION = "ph-english-sections-v1"

GRAMMAR_SECTION = {
    "name": "English Grammar",
    "total": 30,
    "estimated_seconds": 975,
    "levels": [
        {"name": "Basic", "count": 10, "timer_seconds": 20},
        {"name": "Moderate", "count": 15, "timer_seconds": 35},
        {"name": "Difficult", "count": 5, "timer_seconds": 50},
    ],
    "formats": {
        "error_spotting": 8,
        "sentence_improvement": 6,
        "fillers": 5,
        "sentence_connectors": 4,
        "grammar_application": 4,
        "rule_based_usage": 3,
    },
}

PRELIMS_SECTION = {
    "name": "Banking Prelims English",
    "total": 30,
    "estimated_seconds": 720,
    "formats": [
        {"name": "error_detection", "count": 5, "timer_seconds": 20},
        {"name": "sentence_improvement", "count": 4, "timer_seconds": 20},
        {"name": "fillers", "count": 4, "timer_seconds": 25},
        {"name": "cloze_test", "count": 5, "timer_seconds": 20},
        {"name": "vocabulary_word_usage", "count": 4, "timer_seconds": 20},
        {"name": "para_jumble", "count": 4, "timer_seconds": 45},
        {"name": "sentence_connectors", "count": 2, "timer_seconds": 20},
        {"name": "word_swap_phrase_usage", "count": 2, "timer_seconds": 20},
    ],
}

def expected_question_count(section: str) -> int:
    if section == "grammar":
        return GRAMMAR_SECTION["total"]
    if section == "prelims":
        return PRELIMS_SECTION["total"]
    raise ValueError(f"Unknown English quiz section: {section!r}")

def grammar_timer(level: str) -> int:
    timers = {item["name"]: item["timer_seconds"] for item in GRAMMAR_SECTION["levels"]}
    try:
        return timers[level]
    except KeyError as exc:
        raise ValueError(f"Unknown grammar difficulty: {level!r}") from exc

def prelims_timer(question_type: str) -> int:
    timers = {item["name"]: item["timer_seconds"] for item in PRELIMS_SECTION["formats"]}
    try:
        return timers[question_type]
    except KeyError as exc:
        raise ValueError(f"Unknown Banking Prelims question type: {question_type!r}") from exc

def validate_section_questions(section: str, questions: Any) -> list[str]:
    """Return validation errors; never silently alter a generated question set."""
    errors: list[str] = []
    if not isinstance(questions, list):
        return ["Questions must be a list."]
    expected = expected_question_count(section)
    if len(questions) != expected:
        errors.append(f"{section}: expected {expected} questions, got {len(questions)}.")
        return errors

    seen_stems: set[str] = set()
    for i, q in enumerate(questions, 1):
        prefix = f"{section} Q{i}"
        if not isinstance(q, dict):
            errors.append(f"{prefix}: question must be an object.")
            continue
        stem = " ".join(str(q.get("question", "")).casefold().split())
        options = q.get("options")
        answer = q.get("correct_option_id")
        if not stem:
            errors.append(f"{prefix}: missing question text.")
        elif stem in seen_stems:
            errors.append(f"{prefix}: duplicate question stem.")
        seen_stems.add(stem)
        if not isinstance(options, list) or len(options) != 4:
            errors.append(f"{prefix}: must have exactly four options.")
        else:
            cleaned = [str(x).strip().casefold() for x in options]
            if any(not x for x in cleaned):
                errors.append(f"{prefix}: options cannot be empty.")
            if len(set(cleaned)) != 4:
                errors.append(f"{prefix}: options must be distinct.")
            if any(len(str(x)) > 100 for x in options):
                errors.append(f"{prefix}: an option exceeds Telegram's 100-character limit.")
        if isinstance(answer, bool) or not isinstance(answer, int) or answer not in range(4):
            errors.append(f"{prefix}: correct_option_id must be an integer from 0 to 3.")
        if not str(q.get("explanation", "")).strip():
            errors.append(f"{prefix}: missing explanation.")
        if section == "grammar":
            level = q.get("difficulty")
            try:
                expected_timer = grammar_timer(str(level))
                if q.get("time_limit_seconds") != expected_timer:
                    errors.append(f"{prefix}: timer must be {expected_timer}s for {level}.")
            except ValueError as exc:
                errors.append(f"{prefix}: {exc}")
        else:
            qtype = str(q.get("question_type", ""))
            try:
                expected_timer = prelims_timer(qtype)
                if q.get("time_limit_seconds") != expected_timer:
                    errors.append(f"{prefix}: timer must be {expected_timer}s for {qtype}.")
            except ValueError as exc:
                errors.append(f"{prefix}: {exc}")

    if section == "grammar":
        counts = Counter(str(q.get("difficulty")) for q in questions if isinstance(q, dict))
        expected_levels = {x["name"]: x["count"] for x in GRAMMAR_SECTION["levels"]}
        if counts != Counter(expected_levels):
            errors.append(f"Grammar difficulty counts must be exactly {expected_levels}; got {dict(counts)}.")
    else:
        counts = Counter(str(q.get("question_type")) for q in questions if isinstance(q, dict))
        expected_types = {x["name"]: x["count"] for x in PRELIMS_SECTION["formats"]}
        if counts != Counter(expected_types):
            errors.append(f"Prelims format counts must be exactly {expected_types}; got {dict(counts)}.")
    return errors

def summary() -> str:
    return (
        "ENGLISH QUIZ CONFIGURATION\n"
        "Grammar: 30 questions — Basic 10×20s, Moderate 15×35s, Difficult 5×50s "
        "(maximum 16m 15s)\n"
        "Banking Prelims: 30 questions — Fillers 4×25s, Para Jumbles 4×45s, "
        "remaining 22×20s (maximum 12m)\n"
        "Combined: 60 questions, maximum 28m 15s excluding transitions."
    )
