import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from gemini_chat_exporter.web_export import cut_slug, main, split_frontmatter
from gemini_chat_exporter.web_artifacts import REPORT_HEADER


class WebExportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = self.root / "output"
        self.prompt = "```python\n# comment\n```\n\n| a |\n| - |\n| [link](https://example.com) |"

    def archive(self, day, chats, missing=False, server=False, model=False, report_body=None):
        path = self.root / f"{day}.zip"
        timestamp = f"2026-03-{day:02d}T12:00:00Z"
        entries = []
        with ZipFile(path, "w") as archive:
            for chat_id, title, contents in chats:
                filename = f"{chat_id}.json"
                entries.append({"conversation_id": chat_id, "filename": filename})
                messages = [
                    {"role": ("user", "assistant")[i % 2], "content": value, "timestamp": timestamp, "index": i}
                    for i, value in enumerate(contents)
                ]
                timing = {}
                artifact_metadata = {}
                if report_body is not None:
                    report = f"{REPORT_HEADER}Research</title></head><body>{report_body}</body></html>\n"
                    digest = hashlib.sha256(report.encode()).hexdigest()
                    artifact_path = f"assets/artifacts/{chat_id}/{digest}.html"
                    archive.writestr(artifact_path, report)
                    artifact_metadata = {"artifacts": [{
                        "id": digest, "title": "Research", "kind": "deep_research", "path": artifact_path,
                        "status": "captured", "media_type": "text/html",
                    }]}
                if model:
                    messages[1].update(model="gemini-3.1-pro", model_variant_id="e6fa609c3fa255c0")
                if server:
                    for message in messages:
                        message.update(timestamp="2025-08-03T11:00:00Z", timestamp_source="gemini_server")
                    timing = {
                        "timestamp_source": "gemini_server",
                        "first_turn_at": messages[0]["timestamp"],
                        "last_turn_at": messages[-1]["timestamp"],
                    }
                archive.writestr(filename, json.dumps({
                    "conversation_id": chat_id, "title": title, "exported_at": timestamp,
                    "message_count": len(messages), "messages": messages, **timing, **artifact_metadata,
                }))
            if missing:
                entries.append({"conversation_id": "missing", "filename": "absent.json"})
            archive.writestr("export-manifest.json", json.dumps({
                "version": 1, "format": "json", "exported_at": timestamp, "chats": entries,
            }))
        return path

    def export(self, *archives, dry_run=False):
        stdout, stderr = io.StringIO(), io.StringIO()
        args = [*(str(path) for path in archives), "--output-path", str(self.output)]
        if dry_run:
            args.append("--dry-run")
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = main(args)
        return status, stdout.getvalue(), stderr.getvalue()

    def notes(self):
        return sorted(path for path in self.output.rglob("*.md") if path.name != "index.md")

    def test_batch_dry_run_fidelity_and_idempotence(self):
        first = self.archive(1, [("abc", "CON", [self.prompt, "Answer"])])
        second = self.archive(2, [("def", "CON", ["Another"])])
        self.assertEqual(self.export(first, second, dry_run=True)[0], 0)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.export(first, second)[0], 0)
        paths = self.notes()
        self.assertEqual([path.name for path in paths], ["conversation-con-2.md", "conversation-con.md"])
        metadata, body = split_frontmatter(paths[1].read_text(encoding="utf-8"))
        self.assertEqual(metadata["id"], "gemini-abc")
        self.assertEqual(body, f"\n## You\n\n{self.prompt}\n\n## Gemini\n\nAnswer\n\n")
        timestamps = [path.stat().st_mtime_ns for path in paths]
        self.assertIn("Wrote 0 conversation notes", self.export(first, second)[1])
        self.assertEqual([path.stat().st_mtime_ns for path in paths], timestamps)

    def test_only_bundle_root_has_index_and_rerun_keeps_hand_written_text(self):
        archive = self.archive(1, [("abc", "CON", ["Prompt"])], server=True)
        self.assertEqual(self.export(archive)[0], 0)
        self.assertEqual(list(self.output.rglob("index.md")), [self.output / "index.md"])
        index = self.output / "index.md"
        metadata, body = split_frontmatter(index.read_text(encoding="utf-8"))
        self.assertEqual(metadata["okf_version"], "0.3")
        self.assertIn("* [conversations](conversations/)", body)
        index.write_text(index.read_text(encoding="utf-8") + "\nMy notes.\n", encoding="utf-8")
        self.assertEqual(self.export(archive)[0], 0)
        self.assertTrue(index.read_text(encoding="utf-8").endswith("\nMy notes.\n"))

    def test_cut_slug_keeps_whole_words_unless_that_drops_over_half(self):
        self.assertEqual(cut_slug("alpha-beta-gamma", 16), "alpha-beta-gamma")
        self.assertEqual(cut_slug("alpha-beta-gamma", 13), "alpha-beta")
        self.assertEqual(cut_slug("alpha-beta-gamma", 10), "alpha-beta")
        self.assertEqual(cut_slug("a-bbbbbbbbbbbb", 8), "a-bbbbbb")

    def test_dated_notes_use_day_folders_time_prefix_and_unique_suffix(self):
        title = 'Cos\'e\u0301 "AI": a/b? C# & co ' + "x" * 200
        archive = self.archive(1, [("abc", title, ["One"]), ("def", title, ["Two"])], server=True)
        self.assertEqual(self.export(archive)[0], 0)
        directory = self.output / "conversations" / "2025" / "08" / "03"
        names = sorted(path.name for path in directory.glob("*.md"))
        stem = ("11-00-00-cose-ai-a-b-c-co-" + "x" * 200)[:80]
        self.assertEqual(names, [f"{stem[:78]}-2.md", f"{stem}.md"])

    def test_append_keeps_path_and_conflict_keeps_previous_note(self):
        first = self.archive(1, [("abc", "Initial", ["Prompt", "Answer"]), ("other", "Other", ["Text"])])
        later = self.archive(2, [("abc", "Renamed", ["Prompt", "Answer", "Follow-up"])])
        conflict = self.archive(3, [("abc", "Renamed", ["Prompt"])])
        self.assertEqual(self.export(first)[0], 0)
        before = self.notes()
        self.assertEqual(self.export(later)[0], 0)
        self.assertEqual(self.notes(), before)
        content = before[0].read_text(encoding="utf-8")
        self.assertIn("Follow-up", content)
        status, _, error = self.export(conflict)
        self.assertEqual(status, 1)
        self.assertIn("conflicting snapshot", error)
        self.assertEqual(content, before[0].read_text(encoding="utf-8"))

    def test_missing_manifest_member_reports_error_and_imports_valid_chat(self):
        archive = self.archive(1, [("abc", "Valid", ["Text"])], missing=True)
        status, _, error = self.export(archive)
        self.assertEqual(status, 1)
        self.assertIn("absent.json", error)
        self.assertEqual(len(self.notes()), 1)

    def test_server_dates_set_new_paths_and_enrich_existing_notes(self):
        first = self.archive(1, [("abc", "Existing", ["Text"])])
        later = self.archive(2, [("abc", "Existing", ["Text"]), ("def", "New", ["Text"])], server=True)
        self.assertEqual(self.export(first)[0], 0)
        existing = self.notes()[0]
        self.assertEqual(existing.parent.name, "undated")
        self.assertEqual(self.export(later)[0], 0)
        self.assertTrue(existing.exists())
        dated = self.output / "conversations" / "2025" / "08" / "03" / "11-00-00-new.md"
        for path in (existing, dated):
            metadata, _ = split_frontmatter(path.read_text(encoding="utf-8"))
            self.assertEqual(metadata["x-gemini-first-turn-at"], "2025-08-03T11:00:00+00:00")
            self.assertEqual(metadata["x-gemini-last-turn-at"], "2025-08-03T11:00:00+00:00")
        self.assertIn("Wrote 0 conversation notes", self.export(later)[1])

    def test_model_metadata_enriches_an_existing_reply_without_rewriting_its_transcript(self):
        chats = [("abc", "Chat", ["Prompt", "Reply"])]
        first = self.archive(1, chats, server=True)
        later = self.archive(2, chats, model=True)
        self.assertEqual(self.export(first)[0], 0)
        note = self.notes()[0]
        original, original_body = split_frontmatter(note.read_text(encoding="utf-8"))
        self.assertEqual(self.export(later)[0], 0)
        metadata, body = split_frontmatter(note.read_text(encoding="utf-8"))
        self.assertEqual(body, original_body)
        self.assertEqual(metadata["x-gemini-first-turn-at"], original["x-gemini-first-turn-at"])
        self.assertNotIn("model", metadata["x-gemini-messages"][0])
        self.assertEqual(metadata["x-gemini-messages"][1]["model"], "gemini-3.1-pro")
        self.assertEqual(metadata["x-gemini-messages"][1]["model-variant-id"], "e6fa609c3fa255c0")
        self.assertIn("Wrote 0 conversation notes", self.export(later)[1])

    def test_artifact_snapshot_adopts_a_report_without_changing_the_transcript(self):
        chats = [("abc", "Chat", ["Prompt", "Reply"])]
        first = self.archive(1, chats)
        later = self.archive(2, chats, report_body='<main><h1>Research</h1><a href="https://example.com/">Source</a></main>')
        self.assertEqual(self.export(first)[0], 0)
        self.assertEqual(self.export(later)[0], 0)
        metadata, body = split_frontmatter(self.notes()[0].read_text(encoding="utf-8"))
        path = metadata["x-gemini-artifacts"][0]["path"]
        self.assertIn(f"[Research](../../{path})", body)
        self.assertTrue((self.output / path).exists())
        self.assertIn("Wrote 0 conversation notes", self.export(later)[1])

    def test_active_html_report_is_rejected_without_discarding_the_chat(self):
        archive = self.archive(1, [("abc", "Chat", ["Prompt"])], report_body='<main><script>1</script></main>')
        status, _, error = self.export(archive)
        self.assertEqual(status, 1)
        self.assertIn("unexpected report element script", error)
        self.assertEqual(len(self.notes()), 1)
        self.assertFalse(any(self.output.rglob("*.html")))
