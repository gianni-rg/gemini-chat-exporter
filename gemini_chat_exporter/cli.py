"""CLI parsing and override application for the Gemini chat exporter."""

from __future__ import annotations

import argparse
import logging
from typing import Sequence

from .config import AppConfig, configure_logging, load_config


logger = logging.getLogger(__name__)

VALUE_ARG_OVERRIDES = {
    'takeout_root': 'takeout_root_path',
    'output_path': 'obsidian_output_path',
    'session_timeout': 'session_timeout_minutes',
    'day_boundary_timezone': 'day_boundary_timezone',
    'midnight_grace_minutes': 'day_boundary_midnight_grace_minutes',
    'continuity_min_similarity': 'day_boundary_continuity_min_similarity',
    'split_mode': 'conversation_split_mode',
    'reference_titles_file': 'reference_titles_file',
    'short_conv_max_prompt_words': 'short_conversation_max_prompt_words',
    'short_conv_min_response_chars': 'short_conversation_min_response_chars',
    'short_conv_max_response_chars': 'short_conversation_max_response_chars',
    'merge_max_prompt_similarity': 'merge_detection_max_prompt_similarity',
    'min_gemini_response_chars': 'min_gemini_response_chars_for_boundary',
    'alignment_window': 'reference_alignment_window',
    'alignment_min_avg_score': 'reference_alignment_min_avg_score',
    'max_keywords': 'max_keywords_per_note',
    'max_tag_ngram_size': 'max_tag_ngram_size',
    'tag_analysis_char_limit': 'tag_analysis_char_limit',
    'max_single_word_tags': 'max_single_word_tags',
    'spacy_model': 'spacy_model',
    'max_noun_phrase_words': 'max_noun_phrase_words',
    'duplicate_handling': 'duplicate_handling',
    'manifest_file': 'manifest_file',
    'manual_boundaries_file': 'manual_boundaries_file',
    'boundary_suggestions_file': 'boundary_suggestions_file',
    'boundary_validation_file': 'boundary_validation_file',
    'pair_weight': 'boundary_pair_similarity_weight',
    'prompt_weight': 'boundary_prompt_similarity_weight',
}

TRUE_FLAG_OVERRIDES = {
    'split_on_day_change': 'split_on_day_change',
    'detect_merged_short': 'detect_merged_short_conversations',
    'enforce_gemini_end_boundary': 'enforce_gemini_end_boundary',
    'enable_spacy': 'enable_spacy_noun_phrases',
    'organize_by_date': 'organize_by_date',
    'use_slug_filenames': 'use_slug_filenames',
    'dry_run': 'dry_run',
    'debug': 'debug_mode',
    'force_reexport': 'force_reexport',
    'clean_orphans': 'clean_orphans',
}


def _coerce_override_value(arg_name: str, value: object) -> object:
    """Normalize CLI override values before applying them to the config."""
    if arg_name == 'default_tags':
        return list(value)
    return value


def _apply_value_overrides(config: AppConfig, args: argparse.Namespace) -> None:
    """Apply CLI values that use explicit payloads."""
    default_tags = getattr(args, 'default_tags', None)
    if default_tags:
        config.default_tags = list(default_tags)

    for arg_name, config_attr in VALUE_ARG_OVERRIDES.items():
        value = getattr(args, arg_name)
        if value is not None:
            setattr(config, config_attr, _coerce_override_value(arg_name, value))


def _apply_true_flag_overrides(config: AppConfig, args: argparse.Namespace) -> None:
    """Apply CLI flags that only flip booleans on."""
    for arg_name, config_attr in TRUE_FLAG_OVERRIDES.items():
        if getattr(args, arg_name):
            setattr(config, config_attr, True)


def build_parser() -> argparse.ArgumentParser:
    """Create the command-line parser for runtime overrides."""
    parser = argparse.ArgumentParser(
        description="Convert Gemini Google Takeout data to Obsidian markdown notes.",
    )

    parser.add_argument('--config', type=str, default='config.json',
                        help='Path to JSON configuration file (default: config.json)')

    parser.add_argument('--takeout-root', type=str, help='Override takeout_root_path')
    parser.add_argument('--output-path', type=str, help='Override obsidian_output_path')

    parser.add_argument('--default-tags', nargs='+', type=str, help='Override default_tags')

    parser.add_argument('--session-timeout', type=int, help='Override session_timeout_minutes')
    parser.add_argument('--split-on-day-change', action='store_true', default=False,
                        help='Override split_on_day_change to True')
    parser.add_argument('--day-boundary-timezone', type=str, choices=['local', 'utc'],
                        help='Override day_boundary_timezone')
    parser.add_argument('--midnight-grace-minutes', type=int,
                        help='Override day_boundary_midnight_grace_minutes')
    parser.add_argument('--continuity-min-similarity', type=float,
                        help='Override day_boundary_continuity_min_similarity')
    parser.add_argument('--split-mode', type=str,
                        choices=['time_window', 'target_global_optimized', 'reference_aligned_optimized'],
                        help='Override conversation_split_mode')
    parser.add_argument('--reference-titles-file', type=str, help='Override reference_titles_file')

    parser.add_argument('--detect-merged-short', action='store_true', default=False,
                        help='Override detect_merged_short_conversations to True')
    parser.add_argument('--short-conv-max-prompt-words', type=int,
                        help='Override short_conversation_max_prompt_words')
    parser.add_argument('--short-conv-min-response-chars', type=int,
                        help='Override short_conversation_min_response_chars')
    parser.add_argument('--short-conv-max-response-chars', type=int,
                        help='Override short_conversation_max_response_chars')
    parser.add_argument('--merge-max-prompt-similarity', type=float,
                        help='Override merge_detection_max_prompt_similarity')
    parser.add_argument('--min-gemini-response-chars', type=int,
                        help='Override min_gemini_response_chars_for_boundary')
    parser.add_argument('--enforce-gemini-end-boundary', action='store_true', default=False,
                        help='Override enforce_gemini_end_boundary to True')

    parser.add_argument('--alignment-window', type=int, help='Override reference_alignment_window')
    parser.add_argument('--alignment-min-avg-score', type=float,
                        help='Override reference_alignment_min_avg_score')

    parser.add_argument('--max-keywords', type=int, help='Override max_keywords_per_note')
    parser.add_argument('--max-tag-ngram-size', type=int, help='Override max_tag_ngram_size')
    parser.add_argument('--tag-analysis-char-limit', type=int, help='Override tag_analysis_char_limit')
    parser.add_argument('--max-single-word-tags', type=int, help='Override max_single_word_tags')
    parser.add_argument('--enable-spacy', action='store_true', default=False,
                        help='Override enable_spacy_noun_phrases to True')
    parser.add_argument('--spacy-model', type=str, help='Override spacy_model')
    parser.add_argument('--max-noun-phrase-words', type=int, help='Override max_noun_phrase_words')

    parser.add_argument('--organize-by-date', action='store_true', default=False,
                        help='Override organize_by_date to True')
    parser.add_argument('--use-slug-filenames', action='store_true', default=False,
                        help='Override use_slug_filenames to True')

    parser.add_argument('--dry-run', action='store_true', default=False,
                        help='Override dry_run to True')
    parser.add_argument('--debug', action='store_true', default=False,
                        help='Override debug_mode to True')
    parser.add_argument('--force-reexport', action='store_true', default=False,
                        help='Override force_reexport to True')
    parser.add_argument('--duplicate-handling', type=str, choices=['skip', 'overwrite', 'warn'],
                        help='Override duplicate_handling')
    parser.add_argument('--clean-orphans', action='store_true', default=False,
                        help='Override clean_orphans to True')

    parser.add_argument('--manifest-file', type=str, help='Override manifest_file')
    parser.add_argument('--manual-boundaries-file', type=str, help='Override manual_boundaries_file')
    parser.add_argument('--boundary-suggestions-file', type=str, help='Override boundary_suggestions_file')
    parser.add_argument('--boundary-validation-file', type=str, help='Override boundary_validation_file')

    parser.add_argument('--pair-weight', type=float, help='Override boundary_pair_similarity_weight')
    parser.add_argument('--prompt-weight', type=float, help='Override boundary_prompt_similarity_weight')

    parser.add_argument('--find-hint', type=str,
                        help='Search records by prompt snippet and print ready-to-copy hint values')
    parser.add_argument('--hint-limit', type=int, default=10,
                        help='Maximum number of hint lookup matches to print')

    return parser


def parse_cli_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command-line overrides. CLI args take priority over config.json."""
    return build_parser().parse_args(argv)


def apply_cli_overrides(args: argparse.Namespace, target_logger: logging.Logger | None = None) -> AppConfig:
    """Load config.json, then apply CLI overrides on top (CLI wins over config.json)."""
    raw_config = load_config(args.config)
    config = AppConfig.from_mapping(raw_config)

    active_logger = target_logger or logger

    if raw_config:
        active_logger.info("Loaded configuration from '%s'.", args.config)

    _apply_value_overrides(config, args)
    _apply_true_flag_overrides(config, args)

    configure_logging(config, active_logger)

    active_logger.info(
        "Configuration: mode=%s, dry_run=%s, pair_weight=%.3f, prompt_weight=%.3f",
        config.conversation_split_mode,
        config.dry_run,
        config.boundary_pair_similarity_weight,
        config.boundary_prompt_similarity_weight,
    )
    return config
