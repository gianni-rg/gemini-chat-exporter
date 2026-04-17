import json
import logging
import tempfile
import unittest
from pathlib import Path

from gemini_chat_exporter.cli import apply_cli_overrides, parse_cli_args


class CliParsingTests(unittest.TestCase):
    def test_parse_cli_args_accepts_explicit_argv(self) -> None:
        args = parse_cli_args(['--dry-run', '--split-mode', 'time_window', '--hint-limit', '3'])

        self.assertTrue(args.dry_run)
        self.assertEqual('time_window', args.split_mode)
        self.assertEqual(3, args.hint_limit)


class CliOverrideTests(unittest.TestCase):
    def test_apply_cli_overrides_prefers_cli_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            config_path = Path(tmp_dir) / 'config.json'
            config_path.write_text(
                json.dumps(
                    {
                        'dry_run': False,
                        'conversation_split_mode': 'reference_aligned_optimized',
                        'default_tags': ['from-config'],
                    }
                ),
                encoding='utf-8',
            )
            args = parse_cli_args(
                [
                    '--config',
                    str(config_path),
                    '--dry-run',
                    '--split-mode',
                    'time_window',
                    '--default-tags',
                    'from-cli',
                ]
            )

            config = apply_cli_overrides(args, target_logger=logging.getLogger('test.cli'))

        self.assertTrue(config.dry_run)
        self.assertEqual('time_window', config.conversation_split_mode)
        self.assertEqual(['from-cli'], config.default_tags)

    def test_apply_cli_overrides_preserves_config_file_values_when_not_overridden(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            config_path = Path(tmp_dir) / 'config.json'
            config_path.write_text(json.dumps({'session_timeout_minutes': 42}), encoding='utf-8')
            args = parse_cli_args(['--config', str(config_path)])

            config = apply_cli_overrides(args, target_logger=logging.getLogger('test.cli'))

        self.assertEqual(42, config.session_timeout_minutes)


if __name__ == '__main__':
    unittest.main()
