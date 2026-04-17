import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ijson

from gemini_chat_exporter.config import AppConfig
from gemini_chat_exporter.loader import (
    find_export_json_path,
    load_records_from_stream,
    parse_datetime,
)


class LoaderTests(unittest.TestCase):
    def test_parse_datetime_accepts_z_suffix_and_offset_forms(self) -> None:
        self.assertIsNotNone(parse_datetime("2026-01-01T10:00:00Z"))
        self.assertIsNotNone(parse_datetime("2026-01-01T10:00:00+00:00"))

    def test_parse_datetime_returns_none_for_invalid_value(self) -> None:
        self.assertIsNone(parse_datetime("not-a-timestamp"))

    def test_find_export_json_path_prefers_gemini_apps_default_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            takeout_path = Path(tmp_dir)
            candidate = takeout_path / "My Activity" / "Gemini Apps" / "MyActivity.json"
            candidate.parent.mkdir(parents=True)
            candidate.write_text("[]", encoding="utf-8")

            self.assertEqual(candidate, find_export_json_path(takeout_path))

    def test_find_export_json_path_accepts_localized_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            takeout_path = Path(tmp_dir)
            candidate = takeout_path / "My Activity" / "Bard" / "LeMieAttivita.json"
            candidate.parent.mkdir(parents=True)
            candidate.write_text("[]", encoding="utf-8")

            self.assertEqual(candidate, find_export_json_path(takeout_path))

    def test_find_export_json_path_falls_back_to_recursive_json_scan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            takeout_path = Path(tmp_dir)
            candidate = takeout_path / "other" / "nested" / "myactivity-export.json"
            candidate.parent.mkdir(parents=True)
            candidate.write_text("[]", encoding="utf-8")

            self.assertEqual(candidate, find_export_json_path(takeout_path))

    def test_load_records_from_stream_filters_non_gemini_records(self) -> None:
        items = [
            {
                "header": "Gemini Apps activity",
                "products": [],
                "titleUrl": "",
                "time": "2026-01-01T10:00:00Z",
            },
            {
                "header": "Other activity",
                "products": ["Maps"],
                "titleUrl": "",
                "time": "2026-01-01T11:00:00Z",
            },
        ]

        with mock.patch("ijson.items", return_value=iter(items)), mock.patch(
            "builtins.open",
            mock.mock_open(read_data=b"[]"),
        ):
            records = load_records_from_stream(AppConfig(), "fake.json")

        self.assertEqual(1, len(records))
        self.assertEqual("Gemini Apps activity", records[0]["header"])

    def test_load_records_from_stream_attaches_parsed_time_and_skips_invalid_timestamps(self) -> None:
        items = [
            {
                "header": "Gemini Apps activity",
                "products": [],
                "titleUrl": "",
                "time": "2026-01-01T10:00:00Z",
            },
            {
                "header": "Gemini Apps activity",
                "products": [],
                "titleUrl": "",
                "time": "bad-value",
            },
        ]

        with mock.patch("ijson.items", return_value=iter(items)), mock.patch(
            "builtins.open",
            mock.mock_open(read_data=b"[]"),
        ):
            records = load_records_from_stream(AppConfig(debug_mode=True), "fake.json")

        self.assertEqual(1, len(records))
        self.assertIn("parsed_time", records[0])

    def test_load_records_from_stream_returns_empty_list_on_json_error(self) -> None:
        with mock.patch("ijson.items", side_effect=ijson.JSONError("boom")), mock.patch(
            "builtins.open",
            mock.mock_open(read_data=b"[]"),
        ):
            records = load_records_from_stream(AppConfig(), "fake.json")

        self.assertEqual([], records)


if __name__ == "__main__":
    unittest.main()
