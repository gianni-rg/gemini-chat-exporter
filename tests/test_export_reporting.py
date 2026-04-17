import tempfile
import unittest
from pathlib import Path

from gemini_chat_exporter.config import AppConfig
from gemini_chat_exporter.export_reporting import finalize_export_run, handle_orphaned_exports


class ExportReportingTests(unittest.TestCase):
    def test_handle_orphaned_exports_deletes_files_and_manifest_entries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            orphan_path = Path(tmp_dir) / "orphan.md"
            orphan_path.write_text("content", encoding="utf-8")
            manifest = {"exports": {"a" * 64: {"title": "Old", "filepath": str(orphan_path)}}}
            orphaned_entries = {"a" * 64: manifest["exports"]["a" * 64]}

            cleaned = handle_orphaned_exports(AppConfig(clean_orphans=True), manifest, orphaned_entries)

        self.assertEqual(1, cleaned)
        self.assertFalse(orphan_path.exists())
        self.assertEqual({}, manifest["exports"])

    def test_handle_orphaned_exports_respects_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            orphan_path = Path(tmp_dir) / "orphan.md"
            orphan_path.write_text("content", encoding="utf-8")
            manifest = {"exports": {"a" * 64: {"title": "Old", "filepath": str(orphan_path)}}}
            orphaned_entries = {"a" * 64: manifest["exports"]["a" * 64]}

            cleaned = handle_orphaned_exports(
                AppConfig(clean_orphans=True, dry_run=True),
                manifest,
                orphaned_entries,
            )

            self.assertEqual(0, cleaned)
            self.assertTrue(orphan_path.exists())
            self.assertIn("a" * 64, manifest["exports"])

    def test_finalize_export_run_saves_manifest_and_logs_summary(self) -> None:
        calls = []

        def save_manifest(config, output_path, manifest):
            calls.append((config, output_path, manifest))

        with self.assertLogs("gemini_chat_exporter.export_reporting", level="INFO") as captured:
            finalize_export_run(
                AppConfig(),
                Path("out"),
                {"exports": {}},
                valid_record_count=10,
                conversation_count=3,
                successful_conversations=2,
                skipped_duplicates=1,
                overwrites=0,
                failed_conversations=0,
                attachment_stats={"processed": 4, "copied": 4, "missing": 0, "errors": 0},
                warnings=[],
                errors=[],
                save_manifest=save_manifest,
            )

        self.assertEqual(1, len(calls))
        combined = "\n".join(captured.output)
        self.assertIn("Conversion Complete", combined)
        self.assertIn("Processed 10 total records → 3 conversations.", combined)
        self.assertIn("Skipped 1 already-exported items", combined)
        self.assertIn("Conversion completed without issues", combined)


if __name__ == "__main__":
    unittest.main()
