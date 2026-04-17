"""Configuration and logging helpers for the Gemini chat exporter."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional


@dataclass(slots=True)
class AppConfig:
    """Runtime configuration loaded from defaults, config.json, and CLI overrides."""

    takeout_root_path: str = 'F:/Downloads/AppGemini'
    obsidian_output_path: str = 'D:/Personal/ObsidianVault/Hikma/v3'
    default_tags: list[str] = field(default_factory=lambda: ['ai/gemini/export'])
    session_timeout_minutes: int = 28
    split_on_day_change: bool = True
    day_boundary_timezone: str = 'local'
    day_boundary_midnight_grace_minutes: int = 20
    day_boundary_continuity_min_similarity: float = 0.08
    conversation_split_mode: str = 'target_global_optimized'
    reference_titles_file: str = 'conversation_titles.txt'
    detect_merged_short_conversations: bool = True
    short_conversation_max_prompt_words: int = 14
    short_conversation_min_response_chars: int = 120
    short_conversation_max_response_chars: int = 1400
    merge_detection_max_prompt_similarity: float = 0.15
    min_gemini_response_chars_for_boundary: int = 80
    enforce_gemini_end_boundary: bool = True
    reference_alignment_window: int = 80
    reference_alignment_min_avg_score: float = 0.18
    max_keywords_per_note: int = 10
    max_tag_ngram_size: int = 2
    tag_analysis_char_limit: int = 20000
    max_single_word_tags: int = 3
    enable_spacy_noun_phrases: bool = True
    spacy_model: str = 'en_core_web_sm'
    max_noun_phrase_words: int = 4
    organize_by_date: bool = True
    use_slug_filenames: bool = True
    dry_run: bool = False
    debug_mode: bool = False
    force_reexport: bool = False
    duplicate_handling: str = 'skip'
    clean_orphans: bool = True
    manifest_file: str = '.gemini_export_manifest.json'
    manual_boundaries_file: str = 'conversation_boundaries.manual.json'
    boundary_suggestions_file: str = 'conversation_boundaries.suggestions.json'
    boundary_validation_file: str = 'conversation_boundaries.validation.json'
    boundary_pair_similarity_weight: float = 0.80
    boundary_prompt_similarity_weight: float = 0.20

    @classmethod
    def from_mapping(cls, data: Optional[dict[str, Any]] = None) -> "AppConfig":
        """Create a config object from a dict of overrides."""
        config = cls()
        if not data:
            return config

        for key, value in data.items():
            if hasattr(config, key):
                setattr(config, key, value)

        if not isinstance(config.default_tags, list):
            config.default_tags = list(cls().default_tags)
        else:
            config.default_tags = list(config.default_tags)
        return config


def load_config(config_path: str) -> dict[str, Any]:
    """Load raw configuration overrides from a JSON file."""
    path = Path(config_path)
    if not path.exists():
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            return json.load(handle)
    except (json.JSONDecodeError, OSError) as exc:
        print(f"Warning: Could not load config file '{config_path}': {exc}", flush=True)
        return {}


def configure_logging(config: AppConfig, logger: logging.Logger) -> None:
    """Apply logging verbosity from runtime config."""
    logger.setLevel(logging.DEBUG if config.debug_mode else logging.INFO)
