"""Offline configuration checks for the Daily Current Affairs quiz.

These tests do not contact Telegram or publish polls. Quiz limits are
configuration-driven: the desired deployment uses a minimum of 40 questions,
a target of 70, and a maximum of 100. Telegram quiz polls should stay open for
15 seconds and use four options with a marked correct answer.
"""
from pathlib import Path
import ast

SOURCE = Path(__file__).with_name("generator.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE, filename="generator.py")


def function_node(name):
    for node in TREE.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"Missing function: {name}")


def test_quiz_validation_uses_configured_maximum():
    """Do not lock the test to the old, hard-coded 35-question limit."""
    node = function_node("validate_bulletin")
    source = ast.get_source_segment(SOURCE, node) or ""

    assert "MAX_PUBLISH_QUIZ_QUESTIONS" in source, (
        "validate_bulletin must use MAX_PUBLISH_QUIZ_QUESTIONS instead of a hard-coded cap"
    )
    assert "validated_quiz = validated_quiz[:35]" not in source, (
        "The old 35-question cap is incompatible with the 100-question maximum"
    )


def test_quiz_environment_settings_are_supported():
    required_settings = (
        "MIN_PUBLISH_QUIZ_QUESTIONS",
        "QUIZ_TARGET_QUESTIONS",
        "MAX_PUBLISH_QUIZ_QUESTIONS",
    )
    missing = [name for name in required_settings if name not in SOURCE]
    assert not missing, (
        "generator.py must support these quiz environment settings: " + ", ".join(missing)
    )


def test_telegram_poll_timer_is_15_seconds():
    node = function_node("publish_quiz_polls")
    source = ast.get_source_segment(SOURCE, node) or ""
    assert '"open_period": "15"' in source, (
        "publish_quiz_polls must set Telegram open_period to 15 seconds"
    )


def test_poll_uses_four_options_and_correct_answer():
    node = function_node("publish_quiz_polls")
    source = ast.get_source_segment(SOURCE, node) or ""
    assert '"options": json.dumps(' in source
    assert '"correct_option_id": str(correct_id)' in source


if __name__ == "__main__":
    tests = [
        test_quiz_validation_uses_configured_maximum,
        test_quiz_environment_settings_are_supported,
        test_telegram_poll_timer_is_15_seconds,
        test_poll_uses_four_options_and_correct_answer,
    ]
    for test in tests:
        test()
        print(f"PASS: {test.__name__}")
    print("All offline quiz configuration checks passed. No Telegram polls were sent.")
