import unittest
from english_quiz_config import GRAMMAR_SECTION, PRELIMS_SECTION, grammar_timer, prelims_timer, expected_question_count, summary

class Tests(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(sum(x["count"] for x in GRAMMAR_SECTION["levels"]), 30)
        self.assertEqual(sum(GRAMMAR_SECTION["formats"].values()), 30)
        self.assertEqual(sum(x["count"] for x in PRELIMS_SECTION["formats"]), 30)
        self.assertEqual(expected_question_count("grammar"), 30)
        self.assertEqual(expected_question_count("prelims"), 30)
    def test_timers(self):
        self.assertEqual([grammar_timer(x) for x in ("Basic", "Moderate", "Difficult")], [20, 35, 50])
        self.assertEqual(prelims_timer("fillers"), 25)
        self.assertEqual(prelims_timer("para_jumble"), 45)
        self.assertEqual(prelims_timer("cloze_test"), 20)
    def test_total_time(self):
        self.assertEqual(GRAMMAR_SECTION["estimated_seconds"] + PRELIMS_SECTION["estimated_seconds"], 1695)
        self.assertIn("28m 15s", summary())

if __name__ == "__main__":
    unittest.main()
