import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from gemini_chat_exporter.config import AppConfig
from gemini_chat_exporter.export_state import (
    build_legacy_manifest_key,
    check_duplicate,
    compute_content_hash,
    compute_conversation_id,
    find_orphaned_exports,
    handle_duplicate,
    load_export_manifest,
    record_exported_conversation,
    save_export_manifest,
)


class ExportStateTests(unittest.TestCase):
    def test_compute_content_hash_ignores_imported_on_line(self) -> None:
        first = compute_content_hash("imported_on: 2026-01-01\nbody")
        second = compute_content_hash("imported_on: 2026-01-02\nbody")

        self.assertEqual(first, second)

    def test_compute_conversation_id_is_title_independent(self) -> None:
        conversation = [
            {"parsed_time": datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc), "title": "One"},
            {"parsed_time": datetime(2026, 1, 1, 11, 0, tzinfo=timezone.utc), "title": "Two"},
        ]
        renamed = [
            {"parsed_time": datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc), "title": "Renamed"},
            {"parsed_time": datetime(2026, 1, 1, 11, 0, tzinfo=timezone.utc), "title": "Still renamed"},
        ]

        self.assertEqual(compute_conversation_id(conversation), compute_conversation_id(renamed))

    def test_load_and_save_manifest_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            output_path = Path(tmp_dir)
            config = AppConfig(manifest_file="manifest.json")
            manifest = {"exports": {"abc": {"title": "Chat"}}, "duplicates": []}

            save_export_manifest(config, output_path, manifest)
            loaded = load_export_manifest(config, output_path)

        self.assertEqual(manifest, loaded)

    def test_check_duplicate_prefers_stable_id_and_legacy_key(self) -> None:
        config = AppConfig()
        creation_time = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        legacy_key = build_legacy_manifest_key(creation_time, "Chat")

        manifest = {
            "exports": {
                "stable-id": {"content_hash": "hash-a"},
                legacy_key: {"content_hash": "hash-b"},
            }
        }

        duplicate, reason = check_duplicate(config, manifest, "hash-a", creation_time, "Chat", "stable-id")
        self.assertEqual((True, "exact_duplicate"), (duplicate, reason))

        duplicate, reason = check_duplicate(config, manifest, "different", creation_time, "Chat", "missing")
        self.assertEqual((True, "legacy_key_match_content_changed"), (duplicate, reason))

    def test_handle_duplicate_respects_skip_and_changed_content(self) -> None:
        self.assertEqual(
            "skip",
            handle_duplicate(AppConfig(duplicate_handling="skip"), True, "exact_duplicate"),
        )
        self.assertEqual(
            "export",
            handle_duplicate(
                AppConfig(duplicate_handling="skip"),
                True,
                "id_match_content_changed",
            ),
        )

    def test_record_exported_conversation_replaces_legacy_entry(self) -> None:
        creation_time = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        legacy_key = build_legacy_manifest_key(creation_time, "Chat")
        manifest = {"exports": {legacy_key: {"title": "Old"}}, "duplicates": []}

        record_exported_conversation(
            manifest,
            "stable-id",
            "hash-a",
            Path("out/chat.md"),
            "Chat",
            creation_time,
            datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
            {"source": "auto"},
        )

        self.assertNotIn(legacy_key, manifest["exports"])
        self.assertEqual("hash-a", manifest["exports"]["stable-id"]["content_hash"])
        self.assertEqual(str(Path("out/chat.md")), manifest["exports"]["stable-id"]["filepath"])

    def test_find_orphaned_exports_filters_non_stable_keys(self) -> None:
        manifest = {
            "exports": {
                "a" * 64: {"title": "Orphan"},
                "b" * 64: {"title": "Kept"},
                "legacy_key": {"title": "Legacy"},
            }
        }

        orphaned = find_orphaned_exports(manifest, {"b" * 64})

        self.assertEqual({"a" * 64: {"title": "Orphan"}}, orphaned)


if __name__ == "__main__":
    unittest.main()
