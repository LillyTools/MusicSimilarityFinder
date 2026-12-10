"""Unit tests for duration filtering and one-direction pair generation."""
import unittest

from music_similarity.duration_filter import duration_matches, generate_candidate_pairs


class DurationFilterTests(unittest.TestCase):
    def test_seconds_filter(self):
        settings = {"use_percent": False, "use_seconds": True, "max_seconds": 5, "combine": "AND"}
        self.assertTrue(duration_matches(100, 105, settings))
        self.assertFalse(duration_matches(100, 105.01, settings))

    def test_percent_filter(self):
        settings = {"use_percent": True, "max_percent": 2, "use_seconds": False, "combine": "AND"}
        self.assertTrue(duration_matches(100, 102, settings))
        self.assertFalse(duration_matches(100, 103, settings))

    def test_and_and_or(self):
        settings = {
            "use_percent": True, "max_percent": 1,
            "use_seconds": True, "max_seconds": 5,
            "combine": "AND",
        }
        self.assertFalse(duration_matches(100, 104, settings))
        settings["combine"] = "OR"
        self.assertTrue(duration_matches(100, 104, settings))

    def test_both_disabled(self):
        settings = {"use_percent": False, "use_seconds": False, "combine": "AND"}
        self.assertTrue(duration_matches(10, 1000, settings))

    def test_pairs_are_generated_once(self):
        records = [
            {"file_id": 1, "duration_seconds": 100.0},
            {"file_id": 2, "duration_seconds": 102.0},
            {"file_id": 3, "duration_seconds": 104.0},
        ]
        settings = {
            "use_percent": False, "use_seconds": True,
            "max_seconds": 2.0, "combine": "AND",
        }
        pairs = list(generate_candidate_pairs(records, settings))
        keys = [(a["file_id"], b["file_id"]) for a, b in pairs]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(set(keys), {(1, 2), (2, 3)})

    def test_or_candidate_upper_bound(self):
        records = [
            {"file_id": 1, "duration_seconds": 100.0},
            {"file_id": 2, "duration_seconds": 105.0},
            {"file_id": 3, "duration_seconds": 108.0},
        ]
        settings = {
            "use_percent": True, "max_percent": 10,
            "use_seconds": True, "max_seconds": 2,
            "combine": "OR",
        }
        pairs = list(generate_candidate_pairs(records, settings))
        keys = {(a["file_id"], b["file_id"]) for a, b in pairs}
        self.assertEqual(keys, {(1, 2), (1, 3), (2, 3)})


if __name__ == "__main__":
    unittest.main()
