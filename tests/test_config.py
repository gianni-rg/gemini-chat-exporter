import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from gemini_chat_exporter.config import AppConfig, load_config


class AppConfigTests(unittest.TestCase):
    def test_from_mapping_copies_default_tags(self) -> None:
        config = AppConfig.from_mapping({'default_tags': ['alpha', 'beta']})

        self.assertEqual(['alpha', 'beta'], config.default_tags)
        self.assertIsNot(config.default_tags, AppConfig.from_mapping({'default_tags': ['alpha', 'beta']}).default_tags)

    def test_from_mapping_falls_back_when_default_tags_is_not_a_list(self) -> None:
        config = AppConfig.from_mapping({'default_tags': 'not-a-list'})

        self.assertEqual(['ai/gemini/export'], config.default_tags)


class LoadConfigTests(unittest.TestCase):
    def test_load_config_returns_empty_mapping_for_missing_file(self) -> None:
        self.assertEqual({}, load_config('does-not-exist.json'))

    def test_load_config_reads_json_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            config_path = Path(tmp_dir) / 'config.json'
            config_path.write_text(json.dumps({'dry_run': True}), encoding='utf-8')

            loaded = load_config(str(config_path))

        self.assertEqual({'dry_run': True}, loaded)

    def test_load_config_warns_and_returns_empty_mapping_for_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            config_path = Path(tmp_dir) / 'config.json'
            config_path.write_text('{invalid', encoding='utf-8')
            output = io.StringIO()

            with redirect_stdout(output):
                loaded = load_config(str(config_path))

        self.assertEqual({}, loaded)
        self.assertIn("Could not load config file", output.getvalue())


if __name__ == '__main__':
    unittest.main()
