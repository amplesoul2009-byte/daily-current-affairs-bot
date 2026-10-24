"""
PATCH FOR grammar_engine_v7.py
==============================

This patch file contains the replacement _generate_level() implementation
for V7. It is intentionally NOT a complete grammar_engine_v7.py replacement.
Keep a backup of your existing engine before applying changes.

Apply:
1. Open grammar_engine_v7.py.
2. Replace the entire existing _generate_level() function with the function below.
3. The Gemini audit block in generate_daily_set() also needs a separate targeted
   change before the engine is production-ready. Do not deploy this partial patch
   alone: the current audit loop can still abort a whole level.
"""

from __future__ import annotations

import json
from typing import Any

import generator


def _generate_level(
    level: str,
    count: int,
    topic_pool: list[str],
    recent_questions: list[str],
    repair_feedback: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Keep valid candidates and retry only to fill the missing question slots."""
    _, history_hashes = _recent_questions()
    blocked_hashes = history_hashes | {
        _question_hash(question) for question in recent_questions
    }

    accepted: list[dict[str, Any]] = []
    accepted_hashes: set[str] = set()
    rejected_reasons: list[str] = []

    for attempt in range(1, 6):
        missing = count - len(accepted)
        if missing <= 0:
            break

        retry_instruction = ""
        if attempt > 1:
            retry_instruction = (
                f"\nRECOVERY ATTEMPT {attempt}: Generate ONLY {missing} "
                "replacement questions. Previously accepted questions are kept. "
                "Do not repeat any existing, rejected, or duplicate stem. "
                "Use different contexts and grammar patterns."
            )

        repair_block = ""
        if repair_feedback:
            repair_block = (
                "\nAvoid these identified problems: "
                + json.dumps(repair_feedback, ensure_ascii=False)
            )

        prompt = f"""
Create exactly {missing} original English grammar MCQs for Indian competitive exams.
Level: {level}
Choose a varied mix of topics from this pool: {json.dumps(topic_pool, ensure_ascii=False)}
Avoid these recent question stems and close paraphrases:
{json.dumps(recent_questions[-100:], ensure_ascii=False)}

Requirements:
- Exactly four distinct options and exactly one defensible correct answer.
- correct_option_id is zero-based.
- Brief, accurate explanation, maximum 200 characters.
- Natural English, clear context, and banking-exam relevance.
- Difficulty must be Easy, Moderate, Difficult, or Advanced.
- Question maximum 280 characters; each option maximum 100 characters.
- Avoid ambiguous, disputed, or dialect-dependent rules.
- Never repeat questions within this batch or existing history.

Return JSON only:
{{"questions":[{{"question":"...","options":["...","...","...","..."],
"correct_option_id":0,"explanation":"...","topic":"...","difficulty":"Moderate"}}]}}
{retry_instruction}
{repair_block}
""".strip()

        try:
            result = generator.generate_ai_json(prompt)
        except Exception as exc:
            rejected_reasons.append(
                f"Generation attempt {attempt} failed: {str(exc)[:150]}"
            )
            continue

        raw_questions = result.get("questions") if isinstance(result, dict) else None
        if not isinstance(raw_questions, list):
            rejected_reasons.append(f"Attempt {attempt}: invalid questions list.")
            continue

        # Validate each candidate independently; one bad candidate does not
        # invalidate the other candidates returned in the same response.
        for raw in raw_questions:
            if len(accepted) >= count:
                break
            try:
                item = _clean_question(raw, level)
                _deterministic_quality_check(item)
                digest = _question_hash(item["question"])

                if digest in blocked_hashes or digest in accepted_hashes:
                    rejected_reasons.append(
                        "Duplicate rejected: " + item["question"][:100]
                    )
                    continue

                accepted.append(item)
                accepted_hashes.add(digest)

            except (ValueError, TypeError, KeyError) as exc:
                rejected_reasons.append(str(exc)[:180])

    if len(accepted) != count:
        raise ValueError(
            f"{level}: obtained {len(accepted)}/{count} valid questions after "
            f"5 attempts. No incomplete set may be saved. "
            f"Recent issues: {' | '.join(rejected_reasons[-5:])}"
        )

    return accepted


# These names are supplied by grammar_engine_v7.py when this function is pasted
# into that module: _recent_questions, _question_hash, _clean_question,
# _deterministic_quality_check. This file is a reference patch, not a standalone
# runnable engine.
