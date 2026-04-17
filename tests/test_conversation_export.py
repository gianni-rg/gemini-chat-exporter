import importlib.util
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from gemini_chat_exporter import tagging as tagging_module
from gemini_chat_exporter.config import AppConfig
from gemini_chat_exporter.conversation_export import (
    ConversationExportRuntime,
    export_conversation,
    prepare_conversation_export,
)


def build_runtime(
    check_duplicate_result=(False, "new_export"),
    duplicate_action="export",
    clean_html_content_override=None,
):
    def extract_chat_title(record):
        return f"Chat {record.get('title', '').strip()}"

    def clean_html_content(value):
        return value.replace("<br>", " ").strip()

    clean_html_content_fn = clean_html_content_override or clean_html_content

    def extract_attachments(message):
        return message.get("attachments", [])

    def process_attachment(config, attachment, takeout_root, attachments_output_path, attachment_stats):
        attachment_stats["processed"] += 1
        attachment_stats["copied"] += 1
        return f"[[{attachment['name']}]]"

    def extract_keywords(config, text, title=""):
        return ["derived"] if text.strip() else []

    def move_footnotes_to_end(markdown):
        return markdown.strip() + "\n"

    def create_yaml_frontmatter(title, creation_time, source_url, tags, imported_on):
        return f"title: {title}\ntags: {', '.join(tags)}\nimported_on: {imported_on}"

    def compute_content_hash(content):
        return f"hash:{len(content)}"

    def compute_conversation_id(conversation):
        return "conv-id"

    def check_duplicate(config, manifest, content_hash, creation_time, chat_title, conversation_id):
        return check_duplicate_result

    def handle_duplicate(config, is_duplicate, reason):
        return duplicate_action

    def slugify_filename(name):
        return name.lower().replace(" ", "-")

    def sanitize_filename(name):
        return name.replace(" ", "_")

    def build_output_filepath(date_dir, base_filename, title_filename, existing_filepath=None):
        return date_dir / base_filename

    def record_exported_conversation(
        manifest,
        conversation_id,
        content_hash,
        filepath,
        chat_title,
        creation_time,
        exported_on,
        boundary,
    ):
        manifest.setdefault("exports", {})[conversation_id] = {
            "filepath": str(filepath),
            "title": chat_title,
            "content_hash": content_hash,
            "boundary": boundary,
        }

    return ConversationExportRuntime(
        extract_chat_title=extract_chat_title,
        clean_html_content=clean_html_content_fn,
        extract_attachments=extract_attachments,
        process_attachment=process_attachment,
        extract_keywords=extract_keywords,
        move_footnotes_to_end=move_footnotes_to_end,
        create_yaml_frontmatter=create_yaml_frontmatter,
        compute_content_hash=compute_content_hash,
        compute_conversation_id=compute_conversation_id,
        check_duplicate=check_duplicate,
        handle_duplicate=handle_duplicate,
        slugify_filename=slugify_filename,
        sanitize_filename=sanitize_filename,
        build_output_filepath=build_output_filepath,
        record_exported_conversation=record_exported_conversation,
    )


class ConversationExportTests(unittest.TestCase):
    def test_main_script_runtime_uses_tagging_module_functions(self) -> None:
        script_path = Path(__file__).resolve().parent.parent / "gemini-chat-export.py"
        spec = importlib.util.spec_from_file_location("gemini_chat_export_main", script_path)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        self.assertIs(module._conversation_export_runtime.extract_keywords, tagging_module.extract_keywords)
        self.assertIs(module._conversation_export_runtime.slugify_filename, tagging_module.slugify_filename)

    def test_prepare_conversation_export_builds_expected_content(self) -> None:
        conversation = [
            {
                "title": "Prompted First question",
                "safeHtmlItem": "Answer text",
                "attachments": [{"name": "image.png"}],
                "parsed_time": datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
                "titleUrl": "https://example.test/chat",
            }
        ]
        attachment_stats = {"processed": 0, "copied": 0, "missing": 0, "errors": 0}

        prepared = prepare_conversation_export(
            AppConfig(default_tags=["gemini"]),
            conversation,
            "Manual Title",
            Path("takeout"),
            Path("out/_attachments"),
            "2026-01-02T12:00:00+00:00",
            attachment_stats,
            build_runtime(),
        )

        self.assertEqual("Manual Title", prepared.chat_title)
        self.assertEqual("conv-id", prepared.conversation_id)
        self.assertIn("## You", prepared.full_content)
        self.assertIn("## Gemini", prepared.full_content)
        self.assertIn("[[image.png]]", prepared.full_content)
        self.assertEqual({"processed": 1, "copied": 1, "missing": 0, "errors": 0}, attachment_stats)

    def test_prepare_conversation_export_preserves_structured_safe_html_items(self) -> None:
        clean_calls = []

        def spy_clean_html_content(value):
            clean_calls.append(value)
            if isinstance(value, list):
                return "Normalized response"
            return str(value).replace("<br>", " ").strip()

        runtime = build_runtime(clean_html_content_override=spy_clean_html_content)
        conversation = [
            {
                "title": "Prompted First question",
                "safeHtmlItem": [{"html": "<p>Answer text</p>"}],
                "parsed_time": datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
            }
        ]

        prepared = prepare_conversation_export(
            AppConfig(default_tags=["gemini"]),
            conversation,
            None,
            Path("takeout"),
            Path("out/_attachments"),
            "2026-01-02T12:00:00+00:00",
            {"processed": 0, "copied": 0, "missing": 0, "errors": 0},
            runtime,
        )

        self.assertEqual(["First question", [{"html": "<p>Answer text</p>"}]], clean_calls)
        self.assertIn("Normalized response", prepared.full_content)

    def test_export_conversation_skips_duplicate(self) -> None:
        conversation = [
            {
                "title": "First question",
                "safeHtmlItem": "Answer",
                "parsed_time": datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
            }
        ]
        result = export_conversation(
            AppConfig(),
            conversation,
            0,
            None,
            Path("takeout"),
            Path("out"),
            Path("out/_attachments"),
            "2026-01-02T12:00:00+00:00",
            {"exports": {}},
            {},
            {"processed": 0, "copied": 0, "missing": 0, "errors": 0},
            None,
            build_runtime(check_duplicate_result=(True, "exact_duplicate"), duplicate_action="skip"),
        )

        self.assertEqual("skipped", result.status)
        self.assertTrue(result.skipped_duplicate)
        self.assertEqual("conv-id", result.conversation_id)

    def test_export_conversation_writes_file_and_updates_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            output_path = Path(tmp_dir) / "out"
            attachments_output_path = output_path / "_attachments"
            manifest = {"exports": {}}
            result = export_conversation(
                AppConfig(),
                [
                    {
                        "title": "First question",
                        "safeHtmlItem": "Answer",
                        "parsed_time": datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
                    }
                ],
                0,
                None,
                Path(tmp_dir) / "takeout",
                output_path,
                attachments_output_path,
                "2026-01-02T12:00:00+00:00",
                manifest,
                {},
                {"processed": 0, "copied": 0, "missing": 0, "errors": 0},
                {"source": "auto"},
                build_runtime(),
            )

            self.assertEqual("exported", result.status)
            self.assertIsNotNone(result.filepath)
            self.assertTrue(result.filepath.exists())
            self.assertIn("conv-id", manifest["exports"])


if __name__ == "__main__":
    unittest.main()
