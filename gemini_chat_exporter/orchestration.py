"""Top-level export orchestration helpers."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .config import AppConfig
from .conversation_export import ConversationExportResult

logger = logging.getLogger(__name__)

Record = Dict[str, Any]
ReferenceTitleLoader = Callable[[AppConfig, Path], Optional[List[str]]]
ConversationGrouper = Callable[[AppConfig, List[Record], Optional[int], Optional[List[str]]], List[List[Record]]]
CutIndexDeriver = Callable[[List[List[Record]]], Set[int]]
BoundarySuggestionWriter = Callable[[AppConfig, Path, List[Record], Set[int]], Dict[int, str]]
ManualBoundaryLoader = Callable[[AppConfig, Path], Tuple[Optional[Dict[str, Any]], Path]]
ManualStartResolver = Callable[
    [List[Record], Optional[Dict[str, Any]]],
    Tuple[Dict[int, Dict[str, Any]], Set[int], List[Dict[str, Any]]],
]
BoundaryReportWriter = Callable[[AppConfig, Path, List[Dict[str, Any]]], None]
ConversationBuilder = Callable[[List[Record], Set[int]], List[List[Record]]]
BoundaryMetadataBuilder = Callable[
    [AppConfig, List[Record], List[List[Record]], Dict[int, Dict[str, Any]], Dict[int, str]],
    List[Dict[str, Any]],
]
TitleFinalizer = Callable[[str], str]
MergedConversationDetector = Callable[[AppConfig, List[List[Record]]], List[Dict[str, Any]]]
ExportJsonFinder = Callable[[Path], Optional[Path]]
RecordLoader = Callable[[AppConfig, str], List[Record]]


@dataclass(frozen=True)
class ExportEnvironment:
    takeout_path: Path
    json_path: Path
    output_path: Path
    attachments_output_path: Path
    valid_records: List[Record]


@dataclass(frozen=True)
class ConversationPlan:
    reference_titles: Optional[List[str]]
    reference_count: Optional[int]
    conversations: List[List[Record]]
    boundary_metadata: List[Dict[str, Any]]
    manual_title_overrides_by_start: Dict[int, str]
    conversation_start_indices: List[int]


@dataclass
class ExportLoopState:
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    successful_conversations: int = 0
    failed_conversations: int = 0
    skipped_duplicates: int = 0
    overwrites: int = 0
    processed_conversation_ids: Set[str] = field(default_factory=set)
    day_sequence_counters: Dict[str, int] = field(default_factory=dict)
    attachment_stats: Dict[str, int] = field(
        default_factory=lambda: {
            "processed": 0,
            "copied": 0,
            "missing": 0,
            "errors": 0,
        }
    )


def load_export_environment(
    config: AppConfig,
    find_export_json_path: ExportJsonFinder,
    load_records_from_stream: RecordLoader,
) -> Optional[ExportEnvironment]:
    """Validate paths and load sorted raw records for export."""
    takeout_path = Path(config.takeout_root_path)
    if not takeout_path.exists():
        logger.error("Takeout root path does not exist: %s", takeout_path)
        return None

    json_path = find_export_json_path(takeout_path)
    if not json_path:
        logger.error("Gemini activity file not found. Checked common locations and recursive JSON scan.")
        return None
    logger.info("Using export file: %s", json_path)

    output_path = Path(config.obsidian_output_path)
    attachments_output_path = output_path / "_attachments"
    valid_records = load_records_from_stream(config, str(json_path))
    if not valid_records:
        logger.warning("No valid Gemini records found. Exiting.")
        return None

    valid_records.sort(key=lambda record: record["parsed_time"])
    return ExportEnvironment(
        takeout_path=takeout_path,
        json_path=json_path,
        output_path=output_path,
        attachments_output_path=attachments_output_path,
        valid_records=valid_records,
    )


def build_manual_title_overrides(
    manual_start_index_to_info: Dict[int, Dict[str, Any]],
    finalize_chat_title: TitleFinalizer,
) -> Dict[int, str]:
    """Build title overrides keyed by conversation start index."""
    return {
        start_index: finalize_chat_title(str(entry.get("suggested_title")))
        for start_index, entry in manual_start_index_to_info.items()
        if entry.get("suggested_title")
    }


def build_conversation_plan(
    config: AppConfig,
    takeout_path: Path,
    valid_records: List[Record],
    load_reference_conversation_titles: ReferenceTitleLoader,
    group_records_into_conversations: ConversationGrouper,
    derive_cut_indices_from_conversations: CutIndexDeriver,
    write_boundary_suggestions_artifact: BoundarySuggestionWriter,
    load_manual_boundary_config: ManualBoundaryLoader,
    validate_and_resolve_manual_starts: ManualStartResolver,
    write_boundary_validation_report: BoundaryReportWriter,
    build_conversations_from_cut_indices: ConversationBuilder,
    build_boundary_metadata_for_conversations: BoundaryMetadataBuilder,
    finalize_chat_title: TitleFinalizer,
) -> Optional[ConversationPlan]:
    """Build the final conversation plan, including manual boundary overrides."""
    reference_titles = load_reference_conversation_titles(config, takeout_path)
    reference_count = len(reference_titles) if reference_titles is not None else None

    automatic_conversations = group_records_into_conversations(
        config,
        valid_records,
        reference_count,
        reference_titles,
    )
    automatic_cut_indices = derive_cut_indices_from_conversations(automatic_conversations)
    auto_start_index_to_id = write_boundary_suggestions_artifact(
        config,
        takeout_path,
        valid_records,
        automatic_cut_indices,
    )

    manual_config, manual_config_path = load_manual_boundary_config(config, takeout_path)
    (
        manual_start_index_to_info,
        disabled_auto_start_indices,
        boundary_validation_errors,
    ) = validate_and_resolve_manual_starts(valid_records, manual_config)

    if boundary_validation_errors:
        logger.error(
            "Manual boundary validation failed with %d issue(s).",
            len(boundary_validation_errors),
        )
        for issue in boundary_validation_errors:
            logger.error("  [%s] %s", issue.get("code", "UNKNOWN"), issue.get("message", ""))
        write_boundary_validation_report(config, takeout_path, boundary_validation_errors)
        return None

    manual_cut_indices = {index for index in manual_start_index_to_info.keys() if index > 0}
    final_cut_indices = (automatic_cut_indices - disabled_auto_start_indices) | manual_cut_indices
    conversations = build_conversations_from_cut_indices(valid_records, final_cut_indices)

    logger.info(
        "manual overrides applied: %d added, %d disabled / total starts: %d",
        len(manual_start_index_to_info),
        len(disabled_auto_start_indices),
        len(conversations),
    )
    if manual_config is not None:
        logger.info(
            "Applied %d manual start marker(s) from %s.",
            len(manual_start_index_to_info),
            manual_config_path,
        )

    boundary_metadata = build_boundary_metadata_for_conversations(
        config,
        valid_records,
        conversations,
        manual_start_index_to_info,
        auto_start_index_to_id,
    )
    manual_title_overrides_by_start = build_manual_title_overrides(
        manual_start_index_to_info,
        finalize_chat_title,
    )
    conversation_start_indices = [
        item["resolved"]["start_record_index"]
        for item in boundary_metadata
    ]
    return ConversationPlan(
        reference_titles=reference_titles,
        reference_count=reference_count,
        conversations=conversations,
        boundary_metadata=boundary_metadata,
        manual_title_overrides_by_start=manual_title_overrides_by_start,
        conversation_start_indices=conversation_start_indices,
    )


def log_conversation_plan_summary(
    config: AppConfig,
    valid_records: List[Record],
    plan: ConversationPlan,
    detect_potential_merged_short_conversations: MergedConversationDetector,
) -> None:
    """Log grouped conversation counts and optional merged-conversation diagnostics."""
    logger.info(
        "Grouped %d records into %d conversations using mode='%s'.",
        len(valid_records),
        len(plan.conversations),
        config.conversation_split_mode,
    )

    if plan.reference_count is not None:
        delta = len(plan.conversations) - plan.reference_count
        logger.info(
            "Conversation count check: generated=%d, reference=%d, delta=%+d.",
            len(plan.conversations),
            plan.reference_count,
            delta,
        )

    if (
        config.conversation_split_mode in {"time_window", "target_global_optimized"}
        and config.detect_merged_short_conversations
    ):
        suspect_boundaries = detect_potential_merged_short_conversations(config, plan.conversations)
        logger.info(
            "Potential merged short-conversation boundaries detected: %d",
            len(suspect_boundaries),
        )
        for suspect in suspect_boundaries[:15]:
            logger.info(
                "  [conv %d, boundary %d, gap=%.2f min, sim=%.3f] '%s' -> '%s'",
                suspect["conversation_index"] + 1,
                suspect["boundary_at_message"],
                suspect["time_gap_minutes"],
                suspect["similarity"],
                suspect["prev_prompt"][:80],
                suspect["curr_prompt"][:80],
            )


def ensure_output_directories(config: AppConfig, output_path: Path, attachments_output_path: Path) -> None:
    """Create output directories when not running in dry-run mode."""
    if config.dry_run:
        return
    output_path.mkdir(parents=True, exist_ok=True)
    attachments_output_path.mkdir(parents=True, exist_ok=True)


def initialize_export_loop_state() -> ExportLoopState:
    """Create default counters and collections for the export loop."""
    return ExportLoopState()


def apply_export_result(
    state: ExportLoopState,
    result: ConversationExportResult,
    conversation_index: int,
) -> None:
    """Fold a single conversation export result into aggregate loop state."""
    if result.conversation_id:
        state.processed_conversation_ids.add(result.conversation_id)
    if result.overwritten:
        state.overwrites += 1
    if result.status == "exported":
        state.successful_conversations += 1
        return
    if result.status == "skipped":
        state.skipped_duplicates += 1
        return

    state.errors.append(result.error or f"Error processing conversation {conversation_index + 1}")
    state.failed_conversations += 1
