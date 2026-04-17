import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from gemini_chat_exporter.config import AppConfig
from gemini_chat_exporter.conversation_export import ConversationExportResult
from gemini_chat_exporter import loader as loader_module
from gemini_chat_exporter import split_strategy as split_strategy_module
from gemini_chat_exporter.orchestration import (
    apply_export_result,
    build_conversation_plan,
    build_manual_title_overrides,
    initialize_export_loop_state,
    load_export_environment,
)


class OrchestrationTests(unittest.TestCase):
    def test_load_export_environment_sorts_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            takeout_path = Path(tmp_dir) / "takeout"
            takeout_path.mkdir()
            json_path = takeout_path / "MyActivity.json"
            json_path.write_text("[]", encoding="utf-8")

            env = load_export_environment(
                AppConfig(takeout_root_path=str(takeout_path), obsidian_output_path=str(Path(tmp_dir) / "out")),
                lambda path: json_path,
                lambda config, path: [
                    {"parsed_time": datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)},
                    {"parsed_time": datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)},
                ],
            )

        self.assertEqual(json_path, env.json_path)
        self.assertEqual(datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc), env.valid_records[0]["parsed_time"])

    def test_load_export_environment_accepts_loader_module_callbacks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            takeout_path = Path(tmp_dir) / "takeout"
            takeout_path.mkdir()
            json_path = takeout_path / "MyActivity.json"
            json_path.write_text("[]", encoding="utf-8")

            env = load_export_environment(
                AppConfig(takeout_root_path=str(takeout_path), obsidian_output_path=str(Path(tmp_dir) / "out")),
                loader_module.find_export_json_path,
                lambda config, path: [
                    {"parsed_time": datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)},
                    {"parsed_time": datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)},
                ],
            )

        self.assertEqual(json_path, env.json_path)
        self.assertEqual(datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc), env.valid_records[0]["parsed_time"])

    def test_build_manual_title_overrides_finalizes_titles(self) -> None:
        overrides = build_manual_title_overrides(
            {
                2: {"suggested_title": "  first  "},
                4: {"suggested_title": ""},
            },
            lambda value: value.strip().title(),
        )

        self.assertEqual({2: "First"}, overrides)

    def test_build_conversation_plan_returns_expected_indices_and_overrides(self) -> None:
        records = [
            {"parsed_time": datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)},
            {"parsed_time": datetime(2026, 1, 1, 11, 0, tzinfo=timezone.utc)},
            {"parsed_time": datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)},
        ]

        plan = build_conversation_plan(
            AppConfig(),
            Path("takeout"),
            records,
            lambda config, path: ["One", "Two"],
            lambda config, records, reference_count, reference_titles: [records[:1], records[1:]],
            lambda conversations: {1},
            lambda config, takeout_path, records, cut_indices: {0: "a-0001", 1: "a-0002"},
            lambda config, takeout_path: ({"starts": []}, Path("manual.json")),
            lambda records, manual_config: ({1: {"id": "m-0001", "suggested_title": "second title"}}, set(), []),
            lambda config, takeout_path, errors: None,
            lambda records, cut_indices: [records[:1], records[1:]],
            lambda config, records, conversations, manual_info, auto_ids: [
                {"resolved": {"start_record_index": 0}},
                {"resolved": {"start_record_index": 1}},
            ],
            lambda title: title.title(),
        )

        self.assertEqual(2, plan.reference_count)
        self.assertEqual([0, 1], plan.conversation_start_indices)
        self.assertEqual({1: "Second Title"}, plan.manual_title_overrides_by_start)

    def test_build_conversation_plan_accepts_split_strategy_callbacks(self) -> None:
        records = [
            {
                "title": "first",
                "safeHtmlItem": "reply",
                "parsed_time": datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
            },
            {
                "title": "second",
                "safeHtmlItem": "reply",
                "parsed_time": datetime(2026, 1, 1, 11, 0, tzinfo=timezone.utc),
            },
        ]

        plan = build_conversation_plan(
            AppConfig(),
            Path("takeout"),
            records,
            lambda config, path: ["One", "Two"],
            split_strategy_module.group_records_into_conversations,
            lambda conversations: {1},
            lambda config, takeout_path, records, cut_indices: {0: "a-0001", 1: "a-0002"},
            lambda config, takeout_path: ({"starts": []}, Path("manual.json")),
            lambda records, manual_config: ({}, set(), []),
            lambda config, takeout_path, errors: None,
            lambda records, cut_indices: [records[:1], records[1:]],
            lambda config, records, conversations, manual_info, auto_ids: [
                {"resolved": {"start_record_index": 0}},
                {"resolved": {"start_record_index": 1}},
            ],
            lambda title: title.title(),
        )

        self.assertEqual([0, 1], plan.conversation_start_indices)

    def test_apply_export_result_updates_loop_state(self) -> None:
        state = initialize_export_loop_state()

        apply_export_result(
            state,
            ConversationExportResult(status="exported", conversation_id="a", overwritten=True),
            0,
        )
        apply_export_result(
            state,
            ConversationExportResult(status="skipped", conversation_id="b", skipped_duplicate=True),
            1,
        )
        apply_export_result(
            state,
            ConversationExportResult(status="failed", error="boom"),
            2,
        )

        self.assertEqual({"a", "b"}, state.processed_conversation_ids)
        self.assertEqual(1, state.successful_conversations)
        self.assertEqual(1, state.skipped_duplicates)
        self.assertEqual(1, state.overwrites)
        self.assertEqual(1, state.failed_conversations)
        self.assertEqual(["boom"], state.errors)


if __name__ == "__main__":
    unittest.main()
