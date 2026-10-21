"""Offline configuration checks for the Daily Current Affairs quiz.

This test does not contact Telegram or publish polls. It checks that the
source code caps the validated quiz at 35 questions and sets Telegram poll
open_period to 15 seconds.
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


def test_quiz_validation_caps_at_35():
    node = function_node("validate_bulletin")
    source = ast.get_source_segment(SOURCE, node) or ""
    assert "validated_quiz = validated_quiz[:35]" in source, (
        "validate_bulletin must cap validated quiz questions at 35"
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
        test_quiz_validation_caps_at_35,
        test_telegram_poll_timer_is_15_seconds,
        test_poll_uses_four_options_and_correct_answer,
    ]
    for test in tests:
        test()
        print(f"PASS: {test.__name__}")
    print("All offline quiz configuration checks passed. No Telegram polls were sent.")
