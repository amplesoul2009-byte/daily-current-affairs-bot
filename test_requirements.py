"""Offline regression tests; these never contact Telegram or publish polls."""
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

# The test runner may not have optional feedparser installed; RSS collection is not under test.
if "feedparser" not in sys.modules:
    sys.modules["feedparser"] = SimpleNamespace(parse=lambda _content: SimpleNamespace(entries=[]))

import generator


class RequirementsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = generator.SCORE_DB
        generator.SCORE_DB = str(Path(self.tmp.name) / "scores.sqlite3")
        generator.init_score_db()

    def tearDown(self):
        generator.SCORE_DB = self.old_db
        self.tmp.cleanup()

    def test_batch_merge_caps_stories_and_interleaves_quiz(self):
        articles = [{
            "title": f"Source story {i}", "summary": f"Summary {i}",
            "source": "Test Publisher", "url": f"https://example.com/{i}",
            "published": "22 Oct 2026", "image_url": "",
        } for i in range(25)]
        old_batch = generator._generate_bulletin_batch
        old_sleep = generator.time.sleep
        def fake_batch(batch):
            sections = []
            for i, article in enumerate(batch):
                name = generator.SECTIONS[i % len(generator.SECTIONS)]
                story = {"headline": article["title"], "summary": article["summary"], "url": article["url"], "source": article["source"], "exam_points": ["Fact supported by source."], "detailed_explanation": "A detailed source-backed explanation."}
                found = next((x for x in sections if x["name"] == name), None)
                if found is None:
                    found = {"name": name, "stories": []}
                    sections.append(found)
                found["stories"].append(story)
            questions = []
            for i, article in enumerate(batch[:8]):
                questions.append({"question": f"Question about {article['title']}", "options": ["A", "B", "C", "D"], "correct_option_id": 0, "url": article["url"], "explanation": "Source-backed explanation."})
            return {"sections": sections, "quiz": questions}
        try:
            generator._generate_bulletin_batch = fake_batch
            generator.time.sleep = lambda _seconds: None
            bulletin = generator.generate_bulletin(articles)
        finally:
            generator._generate_bulletin_batch = old_batch
            generator.time.sleep = old_sleep
        count = sum(len(section["stories"]) for section in bulletin["sections"])
        self.assertEqual(count, 25)
        self.assertLessEqual(count, 40)
        self.assertLessEqual(len(bulletin["quiz"]), 35)
        self.assertEqual(len({q["question"] for q in bulletin["quiz"]}), len(bulletin["quiz"]))

    def test_quiz_shuffle_keeps_correct_answer_attached(self):
        original = {
            "question": "Which institution is India's central bank?",
            "options": ["RBI", "SEBI", "NABARD", "IRDAI"],
            "correct_option_id": 0,
            "url": "https://example.com/source",
            "explanation": "The RBI is India's central bank.",
        }
        prepared = generator.prepare_quiz({"quiz": [original]})
        self.assertEqual(len(prepared), 1)
        q = prepared[0]
        self.assertEqual(len(q["options"]), 4)
        self.assertEqual(len(set(q["options"])), 4)
        self.assertEqual(q["options"][q["correct_option_id"]], "RBI")
        self.assertEqual(set(q["options"]), set(original["options"]))

    def test_group_leaderboards_are_separate(self):
        created = generator.datetime.now(generator.IST).isoformat()
        with __import__("sqlite3").connect(generator.SCORE_DB) as db:
            db.execute("INSERT INTO quiz_runs (quiz_id, created_at, expected_questions, group_ids, status, period, label) VALUES (?, ?, ?, ?, 'completed', 'daily', 'DAILY QUIZ')",
                       ("run1", created, 1, json.dumps(["-1001", "-1002"])))
        generator.register_poll({"poll": {"id": "poll-a"}, "message_id": 11}, "run1", "-1001", 1, "Q1", 0, 11)
        generator.register_poll({"poll": {"id": "poll-b"}, "message_id": 22}, "run1", "-1002", 1, "Q1", 0, 22)
        user = SimpleNamespace(id=42, username="ph_test", first_name="Test", last_name="User")
        generator.record_poll_answer(SimpleNamespace(poll_id="poll-a", user=user, option_ids=[0]))
        generator.record_poll_answer(SimpleNamespace(poll_id="poll-b", user=user, option_ids=[2]))
        group_a = generator.leaderboard_text("-1001", period="daily", quiz_id="run1")
        group_b = generator.leaderboard_text("-1002", period="daily", quiz_id="run1")
        self.assertIn("1/1", group_a)
        self.assertIn("0/1", group_b)
        self.assertNotIn("Test User", generator.leaderboard_text("-9999", period="daily", quiz_id="run1"))

    def test_every_story_can_get_a_small_visual(self):
        visual = generator.create_story_thumbnail(
            {"headline": "RBI Announces New Liquidity Operation"},
            "Banking & RBI",
        )
        self.assertIsNotNone(visual)
        self.assertTrue(visual.startswith(b"\xff\xd8"), "fallback visual should be a JPEG")
        rtf_fragment = generator.image_to_rtf(visual)
        self.assertIn("\\pict\\jpegblip", rtf_fragment)


    def test_rtf_contains_visual_and_original_source_link(self):
        bulletin = {
            "title": "DAILY CURRENT AFFAIRS",
            "date": "22 October 2026",
            "sections": [{"name": "Banking & RBI", "stories": [{
                "headline": "RBI Announces Liquidity Operation",
                "summary": "A source-linked banking development.",
                "detailed_explanation": "This is a detailed explanation of the banking development, its background, purpose, policy context and likely relevance to banking examination preparation. " * 4,
                "exam_points": ["RBI is India's central bank."],
                "url": "https://example.com/rbi-source",
                "source": "Official RBI",
                "image_url": "",
            }]}],
            "quiz": [],
        }
        rtf = generator.create_rtf_document(bulletin)
        self.assertIn("\\pict\\jpegblip", rtf)
        self.assertIn("https://example.com/rbi-source", rtf)
        self.assertIn("DETAILED STUDY NOTES", rtf)

    def test_public_access_commands_are_registered(self):
        source = (Path(__file__).with_name("public_runtime.py")).read_text(encoding="utf-8")
        for command in ("today", "yesterday", "news", "quiz", "quiz_weekly", "quiz_monthly", "leaderboard_daily", "leaderboard_weekly", "leaderboard_monthly", "notes_daily", "monthly_notes"):
            self.assertIn(f'CommandHandler("{command}"', source)

    def test_group_access_requires_owner_approval_and_can_be_revoked(self):
        status = generator.request_group_access("-3001", "Test Group", 123, "Group Admin")
        self.assertEqual(status, "pending")
        self.assertNotIn("-3001", generator.approved_quiz_groups())
        self.assertTrue(generator.approve_group_access("-3001"))
        self.assertIn("-3001", generator.approved_quiz_groups())
        generator.revoke_group_access("-3001")
        self.assertNotIn("-3001", generator.approved_quiz_groups())

    def test_required_subject_sections_exist(self):
        for required in ("Insurance & IRDAI", "SEBI & Capital Markets", "NABARD & Rural Development"):
            self.assertIn(required, generator.SECTIONS)

    def test_poll_answer_is_updated_if_user_changes_vote(self):
        created = generator.datetime.now(generator.IST).isoformat()
        with __import__("sqlite3").connect(generator.SCORE_DB) as db:
            db.execute("INSERT INTO quiz_runs (quiz_id, created_at, expected_questions, group_ids, status, period, label) VALUES (?, ?, ?, ?, 'completed', 'daily', 'DAILY QUIZ')",
                       ("run2", created, 1, json.dumps(["-2001"])))
        generator.register_poll({"poll": {"id": "poll-change"}, "message_id": 12}, "run2", "-2001", 1, "Q1", 1, 12)
        user = SimpleNamespace(id=7, username="", first_name="Sam", last_name="")
        generator.record_poll_answer(SimpleNamespace(poll_id="poll-change", user=user, option_ids=[0]))
        generator.record_poll_answer(SimpleNamespace(poll_id="poll-change", user=user, option_ids=[1]))
        text = generator.leaderboard_text("-2001", period="daily", quiz_id="run2")
        self.assertIn("1/1", text)
        self.assertIn("Sam", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
