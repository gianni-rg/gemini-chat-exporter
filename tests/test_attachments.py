import tempfile
import unittest
from pathlib import Path

from gemini_chat_exporter.attachments import extract_attachments, process_attachment
from gemini_chat_exporter.config import AppConfig


class AttachmentTests(unittest.TestCase):
    def test_extract_attachments_supports_subtitles_schema(self) -> None:
        message = {
            'subtitles': [
                {'url': 'files/photo.png', 'name': 'photo.png'},
                {'url': 'https://example.com/ignored.png', 'name': 'ignored.png'},
            ]
        }

        attachments = extract_attachments(message)

        self.assertEqual([{'path': 'files/photo.png', 'name': 'photo.png'}], attachments)

    def test_process_attachment_in_dry_run_returns_obsidian_embed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            takeout_root = Path(tmp_dir) / 'takeout'
            source_dir = takeout_root / 'files'
            source_dir.mkdir(parents=True)
            source_file = source_dir / 'photo.png'
            source_file.write_bytes(b'png-data')

            stats = {'processed': 0, 'copied': 0, 'missing': 0, 'errors': 0}
            config = AppConfig(dry_run=True)

            markdown = process_attachment(
                config,
                {'path': 'files/photo.png', 'name': 'photo.png'},
                str(takeout_root),
                str(Path(tmp_dir) / 'out'),
                stats,
            )

        self.assertEqual('![[_attachments/photo.png]]', markdown)
        self.assertEqual({'processed': 1, 'copied': 1, 'missing': 0, 'errors': 0}, stats)


if __name__ == '__main__':
    unittest.main()
