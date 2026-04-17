import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from gemini_chat_exporter import boundaries, split_strategy
from gemini_chat_exporter.boundaries import (
    align_reference_titles_to_records,
    build_boundary_metadata_for_conversations,
    build_conversations_from_cut_indices,
    build_hint_lookup_matches,
    load_reference_conversation_titles,
    validate_and_resolve_manual_starts,
    write_boundary_suggestions_artifact,
)
from gemini_chat_exporter.config import AppConfig


def _parse_timestamp(value: str):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _extract_prompt(record):
    return str(record.get("title", "")).strip()


def _extract_chat_title(record):
    return f"Chat: {_extract_prompt(record)}"


class BoundaryTests(unittest.TestCase):
    def test_build_conversations_from_cut_indices_splits_in_order(self) -> None:
        records = [{"id": idx} for idx in range(5)]

        conversations = build_conversations_from_cut_indices(records, {2, 4})

        self.assertEqual([[{"id": 0}, {"id": 1}], [{"id": 2}, {"id": 3}], [{"id": 4}]], conversations)

    def test_align_reference_titles_to_records_prefers_forward_orientation(self) -> None:
        config = AppConfig(reference_alignment_window=2)
        records = [
            {"title": "Setup packaging", "parsed_time": datetime.now(timezone.utc)},
            {"title": "Ignore filler", "parsed_time": datetime.now(timezone.utc)},
            {"title": "Release process", "parsed_time": datetime.now(timezone.utc)},
        ]

        alignment = align_reference_titles_to_records(
            config,
            records,
            ["Setup Packaging", "Release Process"],
            lambda cfg, batch: batch[0]["title"],
        )

        self.assertEqual([0, 2], alignment["matched_indices"])
        self.assertEqual("forward", alignment["orientation"])

    def test_validate_and_resolve_manual_starts_returns_resolved_and_disabled_indices(self) -> None:
        records = [
            {
                "title": "First prompt",
                "parsed_time": _parse_timestamp("2026-01-01T10:00:00+00:00"),
                "titleUrl": "https://example.test/1",
            },
            {
                "title": "Second prompt",
                "parsed_time": _parse_timestamp("2026-01-01T11:00:00+00:00"),
                "titleUrl": "https://example.test/2",
            },
            {
                "title": "Third prompt",
                "parsed_time": _parse_timestamp("2026-01-01T12:00:00+00:00"),
                "titleUrl": "https://example.test/3",
            },
        ]
        manual_config = {
            "starts": [
                {
                    "id": "m-0001",
                    "hint": {
                        "time": "2026-01-01T11:00:00+00:00",
                        "title": "Second prompt",
                        "titleUrl": "https://example.test/2",
                        "suggested_title": "Second chat",
                    },
                },
                {
                    "id": "m-0002",
                    "disabled": True,
                    "hint": {
                        "time": "2026-01-01T12:00:00+00:00",
                        "title": "Third prompt",
                        "titleUrl": "https://example.test/3",
                    },
                },
            ]
        }

        resolved, disabled, errors = validate_and_resolve_manual_starts(records, manual_config)

        self.assertEqual([], errors)
        self.assertEqual({1: {"id": "m-0001", "suggested_title": "Second chat"}}, resolved)
        self.assertEqual({2}, disabled)

    def test_build_hint_lookup_matches_falls_back_to_fuzzy_results(self) -> None:
        records = [
            {
                "title": "Setup python packaging workflow",
                "parsed_time": _parse_timestamp("2026-01-01T10:00:00+00:00"),
                "titleUrl": "https://example.test/1",
            }
        ]

        matches = build_hint_lookup_matches(records, "python packaging setup", _extract_prompt)

        self.assertEqual(1, len(matches))
        self.assertEqual(0, matches[0]["record_index"])
        self.assertIn("similarity", matches[0])

    def test_write_boundary_suggestions_artifact_returns_ids_in_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            takeout_path = Path(tmp_dir) / "takeout"
            takeout_path.mkdir()
            records = [
                {"title": "First prompt", "parsed_time": _parse_timestamp("2026-01-01T10:00:00+00:00")},
                {"title": "Second prompt", "parsed_time": _parse_timestamp("2026-01-01T11:00:00+00:00")},
            ]
            config = AppConfig(dry_run=True)

            start_ids = write_boundary_suggestions_artifact(
                config,
                takeout_path,
                records,
                {1},
                base_dir=Path(tmp_dir),
            )

        self.assertEqual({0: "a-0001", 1: "a-0002"}, start_ids)

    def test_build_boundary_metadata_for_conversations_marks_manual_and_auto_sources(self) -> None:
        records = [
            {"parsed_time": _parse_timestamp("2026-01-01T10:00:00+00:00")},
            {"parsed_time": _parse_timestamp("2026-01-01T11:00:00+00:00")},
            {"parsed_time": _parse_timestamp("2026-01-01T12:00:00+00:00")},
        ]
        conversations = [[records[0]], [records[1], records[2]]]

        metadata = build_boundary_metadata_for_conversations(
            AppConfig(conversation_split_mode="time_window"),
            records,
            conversations,
            {1: {"id": "m-0001", "suggested_title": "Second chat"}},
            {0: "a-0001", 1: "a-0002"},
        )

        self.assertEqual("auto", metadata[0]["source"])
        self.assertEqual("mixed", metadata[1]["source"])
        self.assertEqual("m-0001", metadata[1]["provenance"]["manual_start_id"])

    def test_load_reference_conversation_titles_checks_base_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            base_dir = Path(tmp_dir)
            reference_file = base_dir / "reference-titles.txt"
            reference_file.write_text("First chat\n--- Total count: 1\nSecond chat\n", encoding="utf-8")

            titles = load_reference_conversation_titles(
                AppConfig(reference_titles_file="reference-titles.txt"),
                base_dir / "takeout",
                base_dir,
            )

        self.assertEqual(["First chat", "Second chat"], titles)

    def test_load_reference_conversation_titles_uses_repo_root_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            takeout_path = Path(tmp_dir) / "takeout"
            takeout_path.mkdir()
            repo_root = Path(boundaries.__file__).resolve().parent.parent
            reference_file = repo_root / "reference-titles-default-test.txt"
            reference_file.write_text("First chat\nSecond chat\n", encoding="utf-8")
            self.addCleanup(reference_file.unlink)

            titles = load_reference_conversation_titles(
                AppConfig(reference_titles_file=reference_file.name),
                takeout_path,
            )

        self.assertEqual(["First chat", "Second chat"], titles)

    def test_load_reference_conversation_titles_checks_docs_dir_under_base_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            base_dir = Path(tmp_dir)
            docs_dir = base_dir / "docs"
            docs_dir.mkdir()
            reference_file = docs_dir / "reference-titles.txt"
            reference_file.write_text("First chat\nSecond chat\n", encoding="utf-8")

            titles = load_reference_conversation_titles(
                AppConfig(reference_titles_file="reference-titles.txt"),
                base_dir / "takeout",
                base_dir,
            )

        self.assertEqual(["First chat", "Second chat"], titles)

    def test_reference_alignment_output_drives_split_strategy_boundaries(self) -> None:
        records = [
            {
                "title": "Setup packaging",
                "safeHtmlItem": "Reply with enough characters to pass the boundary threshold.",
                "parsed_time": datetime.now(timezone.utc),
            },
            {
                "title": "Ignore filler",
                "safeHtmlItem": "Reply with enough characters to pass the boundary threshold.",
                "parsed_time": datetime.now(timezone.utc),
            },
            {
                "title": "Release process",
                "safeHtmlItem": "Reply with enough characters to pass the boundary threshold.",
                "parsed_time": datetime.now(timezone.utc),
            },
        ]

        conversations = split_strategy.apply_reference_aligned_optimization(
            AppConfig(reference_alignment_min_avg_score=0.1, min_gemini_response_chars_for_boundary=10),
            records,
            2,
            ["Setup Packaging", "Release Process"],
        )

        self.assertEqual(2, len(conversations))


if __name__ == "__main__":
    unittest.main()
