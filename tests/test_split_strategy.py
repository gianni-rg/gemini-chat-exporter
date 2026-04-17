import unittest
from datetime import datetime

from gemini_chat_exporter.config import AppConfig
from gemini_chat_exporter import split_strategy


def _record(title: str, response: str, timestamp: str) -> dict:
    return {
        "title": title,
        "safeHtmlItem": response,
        "parsed_time": datetime.fromisoformat(timestamp.replace("Z", "+00:00")),
    }


class SplitStrategyTests(unittest.TestCase):
    def test_prompt_similarity_returns_jaccard_overlap(self) -> None:
        similarity = split_strategy.prompt_similarity("python packaging workflow", "python packaging release")

        self.assertGreater(similarity, 0.0)
        self.assertLess(similarity, 1.0)

    def test_is_follow_up_prompt_detects_english_and_italian_continuations(self) -> None:
        self.assertTrue(split_strategy.is_follow_up_prompt("and then continue"))
        self.assertTrue(split_strategy.is_follow_up_prompt("e poi aggiungi"))
        self.assertFalse(split_strategy.is_follow_up_prompt("new topic entirely"))

    def test_extract_response_text_normalizes_safe_html_item(self) -> None:
        record = {"safeHtmlItem": "Hello<br>world"}

        self.assertEqual("Hello world", split_strategy.extract_response_text(record))

    def test_has_meaningful_gemini_response_uses_config_threshold(self) -> None:
        config = AppConfig(min_gemini_response_chars_for_boundary=10)

        self.assertTrue(split_strategy.has_meaningful_gemini_response(config, {"safeHtmlItem": "1234567890"}))
        self.assertFalse(split_strategy.has_meaningful_gemini_response(config, {"safeHtmlItem": "short"}))

    def test_is_day_boundary_respects_timezone_mode(self) -> None:
        config = AppConfig(
            split_on_day_change=True,
            day_boundary_timezone="utc",
            day_boundary_midnight_grace_minutes=0,
        )
        prev_record = _record("first", "reply", "2026-01-01T23:55:00+00:00")
        current_record = _record("second", "reply", "2026-01-02T00:05:00+00:00")

        self.assertTrue(split_strategy.is_day_boundary(config, prev_record, current_record))

    def test_should_avoid_midnight_day_split_keeps_continuations_within_grace_window(self) -> None:
        config = AppConfig(
            day_boundary_timezone="utc",
            day_boundary_midnight_grace_minutes=10,
            day_boundary_continuity_min_similarity=0.1,
        )
        prev_record = _record(
            "python packaging",
            "same topic answer with enough context to maintain continuity",
            "2026-01-01T23:58:00+00:00",
        )
        current_record = _record(
            "python packaging",
            "same topic answer with enough context to maintain continuity",
            "2026-01-02T00:03:00+00:00",
        )

        self.assertTrue(split_strategy.should_avoid_midnight_day_split(config, prev_record, current_record))

    def test_get_forced_day_cut_indices_adds_cross_day_cuts(self) -> None:
        config = AppConfig(
            split_on_day_change=True,
            day_boundary_timezone="utc",
            day_boundary_midnight_grace_minutes=0,
        )
        records = [
            _record(
                "first",
                "reply long enough to count as meaningful output",
                "2026-01-01T23:50:00+00:00",
            ),
            _record(
                "second",
                "reply long enough to count as meaningful output",
                "2026-01-02T00:10:00+00:00",
            ),
        ]

        self.assertEqual({1}, split_strategy.get_forced_day_cut_indices(config, records))

    def test_filter_cut_indices_by_gemini_end_preserves_protected_indices(self) -> None:
        config = AppConfig(enforce_gemini_end_boundary=True, min_gemini_response_chars_for_boundary=20)
        records = [
            _record("first", "short", "2026-01-01T10:00:00+00:00"),
            _record("second", "reply", "2026-01-01T11:00:00+00:00"),
        ]

        result = split_strategy.filter_cut_indices_by_gemini_end(config, records, {1}, protected_indices={1})

        self.assertEqual({1}, result)

    def test_group_records_into_conversations_splits_on_timeout(self) -> None:
        config = AppConfig(
            session_timeout_minutes=30,
            conversation_split_mode="time_window",
            enforce_gemini_end_boundary=False,
        )
        records = [
            _record("first", "reply", "2026-01-01T10:00:00+00:00"),
            _record("second", "reply", "2026-01-01T11:00:00+00:00"),
        ]

        conversations = split_strategy.group_records_into_conversations(config, records)

        self.assertEqual(2, len(conversations))

    def test_group_records_into_conversations_splits_on_day_boundary(self) -> None:
        config = AppConfig(
            split_on_day_change=True,
            day_boundary_timezone="utc",
            day_boundary_midnight_grace_minutes=0,
            conversation_split_mode="time_window",
        )
        records = [
            _record("first", "reply long enough", "2026-01-01T23:50:00+00:00"),
            _record("second", "reply long enough", "2026-01-02T00:10:00+00:00"),
        ]

        conversations = split_strategy.group_records_into_conversations(config, records)

        self.assertEqual(2, len(conversations))

    def test_detect_potential_merged_short_conversations_reports_low_similarity_pairs(self) -> None:
        config = AppConfig(short_conversation_min_response_chars=20)
        conversations = [[
            _record(
                "fix python build",
                "Update setuptools, pin wheel, and rebuild the package artifact.",
                "2026-01-01T10:00:00+00:00",
            ),
            _record(
                "plan vacation",
                "Book flights, compare hotels, and prepare the beach itinerary.",
                "2026-01-01T10:05:00+00:00",
            ),
        ]]

        suspects = split_strategy.detect_potential_merged_short_conversations(config, conversations)

        self.assertEqual(1, len(suspects))

    def test_score_global_boundary_penalizes_follow_up_and_missing_response(self) -> None:
        config = AppConfig(min_gemini_response_chars_for_boundary=10)
        prev_msg = _record("first prompt", "short", "2026-01-01T10:00:00+00:00")
        curr_msg = _record("and continue", "reply", "2026-01-01T10:05:00+00:00")
        prev_feat = {
            "prompt": "first prompt",
            "pair_text": "user first prompt",
            "response_len": 5,
            "has_gemini_response": False,
            "is_short_full": False,
            "is_follow_up": False,
            "language": "en",
        }
        curr_feat = {
            "prompt": "and continue",
            "pair_text": "user and continue",
            "response_len": 20,
            "has_gemini_response": True,
            "is_short_full": False,
            "is_follow_up": True,
            "language": "en",
        }

        scored = split_strategy.score_global_boundary(config, prev_msg, curr_msg, prev_feat, curr_feat)

        self.assertLess(scored["score"], 0.2)

    def test_apply_global_target_optimization_honors_reference_count(self) -> None:
        config = AppConfig(min_gemini_response_chars_for_boundary=10)
        records = [
            _record(
                "python packaging",
                "This answer has enough chars to pass the boundary threshold.",
                "2026-01-01T10:00:00+00:00",
            ),
            _record(
                "gardening basics",
                "This answer has enough chars to pass the boundary threshold.",
                "2026-01-01T11:00:00+00:00",
            ),
            _record(
                "travel plans",
                "This answer has enough chars to pass the boundary threshold.",
                "2026-01-01T12:00:00+00:00",
            ),
        ]

        conversations = split_strategy.apply_global_target_optimization(config, records, 2)

        self.assertEqual(2, len(conversations))

    def test_apply_global_target_optimization_preserves_forced_day_cuts(self) -> None:
        config = AppConfig(
            split_on_day_change=True,
            day_boundary_timezone="utc",
            day_boundary_midnight_grace_minutes=0,
            min_gemini_response_chars_for_boundary=10,
        )
        records = [
            _record(
                "python packaging",
                "This answer has enough chars to pass the boundary threshold.",
                "2026-01-01T23:50:00+00:00",
            ),
            _record(
                "python packaging",
                "This answer has enough chars to pass the boundary threshold.",
                "2026-01-02T00:10:00+00:00",
            ),
        ]

        conversations = split_strategy.apply_global_target_optimization(config, records, 1)

        self.assertEqual(2, len(conversations))

    def test_apply_reference_aligned_optimization_falls_back_when_alignment_missing(self) -> None:
        config = AppConfig()
        records = [
            _record(
                "python packaging",
                "This answer has enough chars to pass the boundary threshold.",
                "2026-01-01T10:00:00+00:00",
            )
        ]

        conversations = split_strategy.apply_reference_aligned_optimization(config, records, 1, None)

        self.assertEqual(1, len(conversations))

    def test_apply_reference_aligned_optimization_uses_matched_indices_when_alignment_confident(self) -> None:
        config = AppConfig(
            reference_alignment_min_avg_score=0.1,
            min_gemini_response_chars_for_boundary=10,
        )
        records = [
            _record(
                "setup packaging",
                "This answer has enough chars to pass the boundary threshold.",
                "2026-01-01T10:00:00+00:00",
            ),
            _record(
                "ignore filler",
                "This answer has enough chars to pass the boundary threshold.",
                "2026-01-01T11:00:00+00:00",
            ),
            _record(
                "release process",
                "This answer has enough chars to pass the boundary threshold.",
                "2026-01-01T12:00:00+00:00",
            ),
        ]

        conversations = split_strategy.apply_reference_aligned_optimization(
            config,
            records,
            2,
            ["Setup Packaging", "Release Process"],
        )

        self.assertEqual(2, len(conversations))


if __name__ == "__main__":
    unittest.main()
