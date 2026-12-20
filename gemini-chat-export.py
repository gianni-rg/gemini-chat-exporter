"""Convert Google Takeout exports of Gemini chat history into Obsidian-ready
Markdown files with proper YAML frontmatter.
"""
import json
import importlib.util
import re
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from gemini_chat_exporter import AppConfig
from gemini_chat_exporter import attachments as _attachments
from gemini_chat_exporter import boundaries as _boundaries
from gemini_chat_exporter.cli import apply_cli_overrides, parse_cli_args
from gemini_chat_exporter import conversation_export as _conversation_export
from gemini_chat_exporter import export_state as _export_state
from gemini_chat_exporter import export_reporting as _export_reporting
from gemini_chat_exporter import loader as _loader
from gemini_chat_exporter import orchestration as _orchestration
from gemini_chat_exporter import markdown_utils as _markdown_utils
from gemini_chat_exporter import split_strategy as _split_strategy
from gemini_chat_exporter import tagging as _tagging
from gemini_chat_exporter import titles as _titles

try:
    from tqdm import tqdm
    if importlib.util.find_spec("ijson") is None:
        raise ImportError()
except ImportError:
    print("Required libraries not found.")
    print("Please install them by running: uv sync")
    exit()

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)

logger = logging.getLogger(__name__)

def build_output_filepath(
    date_dir: Path,
    base_filename: str,
    title_filename: str,
    existing_filepath: Optional[Path] = None,
) -> Path:
    """Resolve the output path, preserving an existing ordering prefix when possible."""
    if existing_filepath is None:
        return date_dir / _attachments.get_unique_filename(str(date_dir), base_filename)

    preferred_filename = base_filename
    prefix_match = re.match(r'^(\d{3}[-_]).+$', existing_filepath.name)
    if prefix_match:
        preferred_filename = f"{prefix_match.group(1)}{title_filename}"

    candidate = date_dir / preferred_filename
    if candidate == existing_filepath:
        return candidate
    if candidate.exists():
        candidate = date_dir / _attachments.get_unique_filename(str(date_dir), preferred_filename)
    return candidate

def run_hint_lookup(config: AppConfig, prompt_snippet: str, limit: int = 10) -> int:
    """Resolve a prompt snippet to ready-to-copy manual boundary hint values."""
    takeout_path = Path(config.takeout_root_path)
    if not takeout_path.exists():
        logger.error("Takeout root path does not exist: %s", takeout_path)
        return 1

    json_path = _loader.find_export_json_path(takeout_path)
    if not json_path:
        logger.error("Gemini activity file not found. Checked common locations and recursive JSON scan.")
        return 1

    valid_records = _loader.load_records_from_stream(config, str(json_path))
    if not valid_records:
        logger.warning("No valid Gemini records found. Exiting.")
        return 1

    valid_records.sort(key=lambda x: x['parsed_time'])
    matches = _boundaries.build_hint_lookup_matches(valid_records, prompt_snippet)
    if not matches:
        logger.warning("No hint candidates found for prompt snippet: %s", prompt_snippet)
        return 1

    limited_matches = matches[:max(1, limit)]
    payload = {
        'query': prompt_snippet,
        'match_count': len(matches),
        'showing': len(limited_matches),
        'matches': limited_matches,
    }
    print(json.dumps(payload, indent=2, ensure_ascii=False))

    if len(matches) > len(limited_matches):
        logger.info(
            "Hint lookup truncated to %d result(s); rerun with --hint-limit to show more.",
            len(limited_matches),
        )

    if 'similarity' in limited_matches[0]:
        logger.info("No direct substring matches found; showing closest fuzzy matches instead.")

    return 0

def convert_takeout_to_markdown(config: AppConfig):
    """Main conversion function with improved error handling and formatting."""
    logger.info("Starting Gemini to Markdown Exporter")

    if config.dry_run:
        logger.info("*** DRY RUN MODE ENABLED: No files will be written. ***")

    export_environment = _orchestration.load_export_environment(
        config,
        _loader.find_export_json_path,
        _loader.load_records_from_stream,
    )
    if export_environment is None:
        return

    conversation_plan = _orchestration.build_conversation_plan(
        config,
        export_environment.takeout_path,
        export_environment.valid_records,
        _boundaries.load_reference_conversation_titles,
        _split_strategy.group_records_into_conversations,
        _boundaries.derive_cut_indices_from_conversations,
        _boundaries.write_boundary_suggestions_artifact,
        _boundaries.load_manual_boundary_config,
        _boundaries.validate_and_resolve_manual_starts,
        _boundaries.write_boundary_validation_report,
        _boundaries.build_conversations_from_cut_indices,
        _boundaries.build_boundary_metadata_for_conversations,
        _titles.finalize_chat_title,
    )
    if conversation_plan is None:
        return

    _orchestration.log_conversation_plan_summary(
        config,
        export_environment.valid_records,
        conversation_plan,
        _split_strategy.detect_potential_merged_short_conversations,
    )
    _orchestration.ensure_output_directories(
        config,
        export_environment.output_path,
        export_environment.attachments_output_path,
    )

    imported_on = datetime.now().astimezone().isoformat(timespec='seconds')

    manifest = _export_state.load_export_manifest(config, export_environment.output_path)
    loop_state = _orchestration.initialize_export_loop_state()

    for i, conversation in enumerate(
        tqdm(conversation_plan.conversations, desc="Converting conversations to Markdown")
    ):
        start_index = (
            conversation_plan.conversation_start_indices[i]
            if i < len(conversation_plan.conversation_start_indices)
            else 0
        )
        manual_title_override = conversation_plan.manual_title_overrides_by_start.get(start_index)
        current_boundary = (
            conversation_plan.boundary_metadata[i]
            if i < len(conversation_plan.boundary_metadata)
            else None
        )
        result = _conversation_export.export_conversation(
            config,
            conversation,
            i,
            manual_title_override,
            export_environment.takeout_path,
            export_environment.output_path,
            export_environment.attachments_output_path,
            imported_on,
            manifest,
            loop_state.day_sequence_counters,
            loop_state.attachment_stats,
            current_boundary,
            _conversation_export_runtime,
        )

        _orchestration.apply_export_result(loop_state, result, i)

    # Detect manifest entries that were not touched in this run (orphaned by merges, splits, or removals).
    orphaned_entries = _export_state.find_orphaned_exports(
        manifest,
        loop_state.processed_conversation_ids,
    )
    _export_reporting.handle_orphaned_exports(config, manifest, orphaned_entries)

    _export_reporting.finalize_export_run(
        config,
        export_environment.output_path,
        manifest,
        len(export_environment.valid_records),
        len(conversation_plan.conversations),
        loop_state.successful_conversations,
        loop_state.skipped_duplicates,
        loop_state.overwrites,
        loop_state.failed_conversations,
        loop_state.attachment_stats,
        loop_state.warnings,
        loop_state.errors,
        _export_state.save_export_manifest,
    )

_conversation_export_runtime = _conversation_export.ConversationExportRuntime(
    extract_chat_title=_titles.extract_chat_title,
    clean_html_content=_markdown_utils.clean_html_content,
    extract_attachments=_attachments.extract_attachments,
    process_attachment=_attachments.process_attachment,
    extract_keywords=_tagging.extract_keywords,
    move_footnotes_to_end=_markdown_utils.move_footnotes_to_end,
    create_yaml_frontmatter=_markdown_utils.create_yaml_frontmatter,
    compute_content_hash=_export_state.compute_content_hash,
    compute_conversation_id=_export_state.compute_conversation_id,
    check_duplicate=_export_state.check_duplicate,
    handle_duplicate=_export_state.handle_duplicate,
    slugify_filename=_tagging.slugify_filename,
    sanitize_filename=_attachments.sanitize_filename,
    build_output_filepath=build_output_filepath,
    record_exported_conversation=_export_state.record_exported_conversation,
)

if __name__ == "__main__":
    if sys.argv[1:2] == ["web-export"]:
        from gemini_chat_exporter.web_export import main

        raise SystemExit(main(sys.argv[2:]))
    cli_args = parse_cli_args()
    config = apply_cli_overrides(cli_args, target_logger=logger)
    if cli_args.find_hint:
        raise SystemExit(run_hint_lookup(config, cli_args.find_hint, cli_args.hint_limit))
    convert_takeout_to_markdown(config)
