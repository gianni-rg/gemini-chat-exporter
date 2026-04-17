"""Conversation boundary helpers."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

from .config import AppConfig
from .loader import parse_datetime as default_parse_datetime
from .titles import (
    extract_chat_title as default_extract_chat_title,
    extract_prompt_text as default_extract_prompt_text,
    normalize_reference_title,
    title_similarity_score,
)

logger = logging.getLogger(__name__)

Record = Dict[str, Any]
TitleGenerator = Callable[[AppConfig, List[Record]], str]
TimestampParser = Callable[[str], Optional[datetime]]
PromptExtractor = Callable[[Record], str]
ChatTitleExtractor = Callable[[Record], str]


def _default_boundary_base_dir() -> Path:
    """Return the repository root used for boundary artifact fallback paths."""
    return Path(__file__).resolve().parent.parent


def _boundary_artifact_search_dirs(base_dir: Path) -> List[Path]:
    """Return repo-local directories searched for boundary artifacts."""
    return [base_dir, base_dir / "docs"]


def build_conversations_from_cut_indices(
    records: List[Record],
    cut_indices: Set[int],
) -> List[List[Record]]:
    """Build conversation chunks from split indices."""
    if not records:
        return []

    conversations: List[List[Record]] = []
    start = 0
    for index in range(1, len(records)):
        if index in cut_indices:
            conversations.append(records[start:index])
            start = index
    conversations.append(records[start:])
    return conversations


def load_reference_conversation_titles(
    config: AppConfig,
    takeout_path: Path,
    base_dir: Optional[Path] = None,
) -> Optional[List[str]]:
    """Load optional website-exported conversation titles for alignment."""
    if not config.reference_titles_file:
        return None

    resolved_base_dir = base_dir or _default_boundary_base_dir()

    reference_candidates = [Path(config.reference_titles_file)]
    reference_candidates.extend(
        artifact_dir / config.reference_titles_file
        for artifact_dir in _boundary_artifact_search_dirs(resolved_base_dir)
    )
    reference_candidates.append(takeout_path / config.reference_titles_file)

    for reference_path in reference_candidates:
        if not reference_path.exists() or not reference_path.is_file():
            continue

        try:
            lines = reference_path.read_text(encoding="utf-8").splitlines()
        except Exception as exc:
            logger.warning("Could not read reference conversation title list: %s", exc)
            return None

        titles = [
            line.strip()
            for line in lines
            if line.strip() and not line.strip().startswith("--- Total count:")
        ]
        logger.info(
            "Reference conversation titles loaded from %s (%d entries).",
            reference_path,
            len(titles),
        )
        return titles

    return None


def count_reference_conversations(
    config: AppConfig,
    takeout_path: Path,
    base_dir: Optional[Path] = None,
) -> Optional[int]:
    """Read optional reference conversation titles to compare counts."""
    titles = load_reference_conversation_titles(config, takeout_path, base_dir)
    return len(titles) if titles is not None else None


def _compute_reference_alignment_window(
    total_records: int,
    total_references: int,
    ref_idx: int,
    previous_index: int,
    window_size: int,
) -> Optional[tuple[int, int, int]]:
    remaining_refs = total_references - ref_idx - 1
    min_index = previous_index + 1
    max_index = total_records - 1 - remaining_refs
    if min_index > max_index:
        return None

    expected = int(round((ref_idx * (total_records - 1)) / max(total_references - 1, 1)))
    window_min = max(min_index, expected - window_size)
    window_max = min(max_index, expected + window_size)
    if window_min > window_max:
        window_min, window_max = min_index, max_index
    return window_min, window_max, expected


def _select_best_reference_match(
    reference_title: str,
    normalized_records: List[str],
    window_min: int,
    window_max: int,
    expected: int,
) -> tuple[Optional[int], float]:
    best_index: Optional[int] = None
    best_score = -1.0

    for rec_idx in range(window_min, window_max + 1):
        score = title_similarity_score(reference_title, normalized_records[rec_idx])
        score -= 0.002 * abs(rec_idx - expected)
        if score > best_score:
            best_score = score
            best_index = rec_idx

    return best_index, max(best_score, 0.0)


def _greedy_match_reference_titles(
    refs: List[str],
    normalized_records: List[str],
    window_size: int,
) -> Optional[Dict[str, Any]]:
    total_records = len(normalized_records)
    total_references = len(refs)
    matched_indices: List[int] = [0]
    scores: List[float] = []
    previous_index = 0

    for ref_idx in range(1, total_references):
        bounds = _compute_reference_alignment_window(
            total_records,
            total_references,
            ref_idx,
            previous_index,
            window_size,
        )
        if bounds is None:
            return None

        window_min, window_max, expected = bounds
        best_index, best_score = _select_best_reference_match(
            refs[ref_idx],
            normalized_records,
            window_min,
            window_max,
            expected,
        )
        if best_index is None:
            return None

        matched_indices.append(best_index)
        scores.append(best_score)
        previous_index = best_index

    average_score = sum(scores) / len(scores) if scores else 0.0
    return {
        "matched_indices": matched_indices,
        "average_score": average_score,
    }


def align_reference_titles_to_records(
    config: AppConfig,
    records: List[Record],
    reference_titles: List[str],
    title_generator: TitleGenerator,
) -> Optional[Dict[str, Any]]:
    """Greedy monotonic alignment from reference titles to record start indices."""
    if not records or not reference_titles:
        return None

    normalized_references = [normalize_reference_title(title) for title in reference_titles]
    normalized_records = [
        normalize_reference_title(title_generator(config, [record]))
        for record in records
    ]
    total_references = len(normalized_references)
    if total_references > len(normalized_records):
        return None

    forward = _greedy_match_reference_titles(
        normalized_references,
        normalized_records,
        config.reference_alignment_window,
    )
    reversed_match = _greedy_match_reference_titles(
        list(reversed(normalized_references)),
        normalized_records,
        config.reference_alignment_window,
    )

    if forward is None and reversed_match is None:
        return None
    if reversed_match is None:
        forward["orientation"] = "forward"
        return forward
    if forward is None:
        reversed_match["orientation"] = "reversed"
        return reversed_match

    if reversed_match["average_score"] > forward["average_score"]:
        reversed_match["orientation"] = "reversed"
        return reversed_match

    forward["orientation"] = "forward"
    return forward


def get_boundary_artifact_candidates(
    takeout_path: Path,
    filename: str,
    base_dir: Path,
) -> List[Path]:
    """Resolve candidate locations for boundary metadata files."""
    candidates = [Path(filename)]
    candidates.extend(artifact_dir / filename for artifact_dir in _boundary_artifact_search_dirs(base_dir))
    candidates.append(takeout_path / filename)
    return candidates


def resolve_boundary_artifact_path(
    takeout_path: Path,
    filename: str,
    base_dir: Optional[Path] = None,
) -> Path:
    """Pick an existing boundary artifact path or fall back to the base directory."""
    resolved_base_dir = base_dir or _default_boundary_base_dir()
    candidates = get_boundary_artifact_candidates(takeout_path, filename, resolved_base_dir)
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return resolved_base_dir / filename


def parse_boundary_timestamp(
    value: Any,
    timestamp_parser: TimestampParser,
) -> Optional[datetime]:
    """Parse a timestamp for boundary hints using the exporter parser."""
    if value is None:
        return None
    return timestamp_parser(str(value))


def normalize_boundary_hint_text(value: str) -> str:
    """Normalize hint text for stable comparisons."""
    return normalize_reference_title(value or "")


def find_matching_record_indices(
    records: List[Record],
    hint: Dict[str, Any],
    timestamp_parser: TimestampParser,
    prompt_extractor: PromptExtractor,
) -> List[int]:
    """Find record indices matching a manual boundary hint."""
    hint_time = parse_boundary_timestamp(hint.get("time"), timestamp_parser)
    if hint_time is None:
        return []

    candidates = [
        index for index, record in enumerate(records)
        if record.get("parsed_time") == hint_time
    ]

    hint_title = normalize_boundary_hint_text(str(hint.get("title", "")).strip())
    if hint_title:
        candidates = [
            index for index in candidates
            if normalize_boundary_hint_text(prompt_extractor(records[index])) == hint_title
        ]

    hint_url = str(hint.get("titleUrl", "")).strip()
    if hint_url:
        candidates = [
            index for index in candidates
            if str(records[index].get("titleUrl", "")).strip() == hint_url
        ]

    return candidates


def build_hint_lookup_matches(
    records: List[Record],
    prompt_snippet: str,
    prompt_extractor: Optional[PromptExtractor] = None,
) -> List[Dict[str, Any]]:
    """Find records whose normalized prompt contains the provided snippet."""
    normalized_snippet = normalize_boundary_hint_text(prompt_snippet)
    if not normalized_snippet:
        return []

    extractor = prompt_extractor or default_extract_prompt_text

    direct_matches: List[Dict[str, Any]] = []
    fuzzy_matches: List[Dict[str, Any]] = []

    for index, record in enumerate(records):
        prompt = extractor(record)
        normalized_prompt = normalize_boundary_hint_text(prompt)
        if not normalized_prompt:
            continue

        hint_payload = {
            "time": record["parsed_time"].isoformat(),
            "title": prompt,
            "titleUrl": str(record.get("titleUrl", "")).strip(),
        }

        if normalized_snippet in normalized_prompt:
            direct_matches.append({
                "record_index": index,
                "hint": hint_payload,
            })
            continue

        similarity = title_similarity_score(normalized_snippet, normalized_prompt)
        if similarity >= 0.55:
            fuzzy_matches.append({
                "record_index": index,
                "similarity": round(similarity, 3),
                "hint": hint_payload,
            })

    if direct_matches:
        return direct_matches

    fuzzy_matches.sort(key=lambda item: (-item["similarity"], item["record_index"]))
    return fuzzy_matches


def load_manual_boundary_config(
    config: AppConfig,
    takeout_path: Path,
    base_dir: Optional[Path] = None,
) -> tuple[Optional[Dict[str, Any]], Path]:
    """Load an optional manual boundary source file."""
    path = resolve_boundary_artifact_path(takeout_path, config.manual_boundaries_file, base_dir)
    if not path.exists() or not path.is_file():
        return None, path

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.error("Failed to read manual boundary file %s: %s", path, exc)
        return None, path

    if not isinstance(data, dict):
        return None, path
    return data, path


def _build_boundary_error(
    code: str,
    message: str,
    details: Optional[Dict[str, Any]] = None,
    start_id: Optional[str] = None,
) -> Dict[str, Any]:
    error = {
        "code": code,
        "message": message,
        "details": details or {},
    }
    if start_id is not None:
        error["start_id"] = start_id
    return error


def _extract_manual_start_entries(
    manual_config: Optional[Dict[str, Any]],
) -> tuple[Optional[List[Any]], List[Dict[str, Any]]]:
    if manual_config is None:
        return None, []

    starts = manual_config.get("starts")
    if starts is None:
        return None, [
            _build_boundary_error(
                "MISSING_STARTS",
                "Manual boundary file must contain 'starts'.",
            )
        ]

    if not isinstance(starts, list):
        return None, [
            _build_boundary_error(
                "INVALID_STARTS_TYPE",
                "Manual boundary field 'starts' must be a list.",
                {"actual_type": type(starts).__name__},
            )
        ]

    return starts, []


def _validate_manual_start_entry(
    entry_index: int,
    start_entry: Any,
    seen_ids: Set[str],
) -> tuple[Optional[str], Optional[Dict[str, Any]], bool, bool, List[Dict[str, Any]]]:
    errors: List[Dict[str, Any]] = []
    if not isinstance(start_entry, dict):
        return None, None, False, False, [
            _build_boundary_error(
                "INVALID_START_ENTRY",
                "Each manual start entry must be an object.",
                {"entry_index": entry_index},
            )
        ]

    if bool(start_entry.get("skip", False)):
        return None, None, False, True, []

    start_id = str(start_entry.get("id", "")).strip()
    if not start_id:
        errors.append(
            _build_boundary_error(
                "MISSING_START_ID",
                "Manual start entry is missing id.",
                {"entry_index": entry_index},
            )
        )
        return None, None, False, False, errors

    if start_id in seen_ids:
        errors.append(
            _build_boundary_error(
                "DUPLICATE_START_ID",
                "Manual start id must be unique.",
                {"entry_index": entry_index},
                start_id=start_id,
            )
        )
        return None, None, False, False, errors

    seen_ids.add(start_id)
    hint = start_entry.get("hint")
    if not isinstance(hint, dict):
        errors.append(
            _build_boundary_error(
                "MISSING_START_HINT",
                "Manual start entry must include a hint object.",
                {"entry_index": entry_index},
                start_id=start_id,
            )
        )
        return None, None, False, False, errors

    return start_id, hint, bool(start_entry.get("disabled", False)), False, errors


def _resolve_manual_start_index(
    records: List[Record],
    start_id: str,
    hint: Dict[str, Any],
    timestamp_parser: TimestampParser,
    prompt_extractor: PromptExtractor,
) -> tuple[Optional[int], List[Dict[str, Any]]]:
    if parse_boundary_timestamp(hint.get("time"), timestamp_parser) is None:
        return None, [
            _build_boundary_error(
                "INVALID_START_HINT_TIME",
                "Manual start hint.time must be a valid timestamp.",
                {"hint_time": hint.get("time")},
                start_id=start_id,
            )
        ]

    candidates = find_matching_record_indices(records, hint, timestamp_parser, prompt_extractor)
    if not candidates:
        return None, [
            _build_boundary_error(
                "UNRESOLVED_MANUAL_START",
                "Manual start does not match any raw record.",
                {"hint": hint},
                start_id=start_id,
            )
        ]
    if len(candidates) > 1:
        return None, [
            _build_boundary_error(
                "AMBIGUOUS_MANUAL_START",
                "Manual start maps to multiple records; disambiguate with hint fields.",
                {"hint": hint, "candidate_indices": candidates},
                start_id=start_id,
            )
        ]

    return candidates[0], []


def _handle_disabled_manual_start(
    resolved_index: int,
    start_id: str,
    disabled_start_indices: Set[int],
) -> Optional[Dict[str, Any]]:
    if resolved_index == 0:
        return _build_boundary_error(
            "CANNOT_DISABLE_FIRST_START",
            "The first record cannot be disabled as a conversation start.",
            {"effective_start_index": resolved_index},
            start_id=start_id,
        )
    if resolved_index in disabled_start_indices:
        return _build_boundary_error(
            "DUPLICATE_DISABLED_START",
            "Multiple manual entries disable the same automatic start.",
            {"effective_start_index": resolved_index},
            start_id=start_id,
        )

    disabled_start_indices.add(resolved_index)
    return None


def _register_manual_start_resolution(
    resolved: Dict[int, Dict[str, Any]],
    ordered_indices: List[int],
    resolved_index: int,
    start_id: str,
    hint: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    if resolved_index in resolved:
        return _build_boundary_error(
            "DUPLICATE_EFFECTIVE_START",
            "Multiple manual starts resolve to the same record index.",
            {
                "existing_start_id": resolved[resolved_index]["id"],
                "effective_start_index": resolved_index,
            },
            start_id=start_id,
        )

    suggested_title = str(hint.get("suggested_title", "")).strip() or None
    resolved[resolved_index] = {
        "id": start_id,
        "suggested_title": suggested_title,
    }
    ordered_indices.append(resolved_index)
    return None


def _process_manual_start_entry(
    records: List[Record],
    entry_index: int,
    start_entry: Any,
    seen_ids: Set[str],
    resolved: Dict[int, Dict[str, Any]],
    disabled_start_indices: Set[int],
    ordered_indices: List[int],
    timestamp_parser: TimestampParser,
    prompt_extractor: PromptExtractor,
) -> List[Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    start_id, hint, is_disabled, should_skip, entry_errors = _validate_manual_start_entry(
        entry_index,
        start_entry,
        seen_ids,
    )
    errors.extend(entry_errors)
    if should_skip or entry_errors or start_id is None or hint is None:
        return errors

    resolved_index, resolution_errors = _resolve_manual_start_index(
        records,
        start_id,
        hint,
        timestamp_parser,
        prompt_extractor,
    )
    errors.extend(resolution_errors)
    if resolution_errors or resolved_index is None:
        return errors

    if is_disabled:
        disabled_error = _handle_disabled_manual_start(
            resolved_index,
            start_id,
            disabled_start_indices,
        )
        if disabled_error is not None:
            errors.append(disabled_error)
        return errors

    registration_error = _register_manual_start_resolution(
        resolved,
        ordered_indices,
        resolved_index,
        start_id,
        hint,
    )
    if registration_error is not None:
        errors.append(registration_error)
    return errors


def validate_and_resolve_manual_starts(
    records: List[Record],
    manual_config: Optional[Dict[str, Any]],
    timestamp_parser: Optional[TimestampParser] = None,
    prompt_extractor: Optional[PromptExtractor] = None,
) -> tuple[Dict[int, Dict[str, Any]], Set[int], List[Dict[str, Any]]]:
    """Resolve manual start markers to record indices and collect validation errors."""
    resolved: Dict[int, Dict[str, Any]] = {}
    disabled_start_indices: Set[int] = set()
    starts, errors = _extract_manual_start_entries(manual_config)
    if starts is None:
        return resolved, disabled_start_indices, errors

    resolved_timestamp_parser = timestamp_parser or default_parse_datetime
    resolved_prompt_extractor = prompt_extractor or default_extract_prompt_text

    seen_ids: Set[str] = set()
    ordered_indices: List[int] = []

    for entry_index, start_entry in enumerate(starts):
        errors.extend(
            _process_manual_start_entry(
                records,
                entry_index,
                start_entry,
                seen_ids,
                resolved,
                disabled_start_indices,
                ordered_indices,
                resolved_timestamp_parser,
                resolved_prompt_extractor,
            )
        )

    for index in range(1, len(ordered_indices)):
        prev_idx = ordered_indices[index - 1]
        curr_idx = ordered_indices[index]
        if curr_idx <= prev_idx:
            errors.append(
                _build_boundary_error(
                    "NON_MONOTONIC_MANUAL_STARTS",
                    "Manual starts must resolve to strictly increasing record indices.",
                    {"previous_index": prev_idx, "current_index": curr_idx},
                )
            )

    return resolved, disabled_start_indices, errors


def write_boundary_validation_report(
    config: AppConfig,
    takeout_path: Path,
    errors: List[Dict[str, Any]],
    base_dir: Optional[Path] = None,
    warnings: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Write an aggregated boundary validation report."""
    warning_items = warnings or []
    status = "failed"
    if not errors:
        status = "passed_with_warnings" if warning_items else "passed"

    report = {
        "schema_version": 1,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "status": status,
        "error_count": len(errors),
        "warning_count": len(warning_items),
        "errors": errors,
        "warnings": warning_items,
    }

    path = resolve_boundary_artifact_path(takeout_path, config.boundary_validation_file, base_dir)
    if config.dry_run:
        logger.info("[Dry Run] Would write boundary validation report to %s", path)
        return

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.info("Boundary validation report written to %s", path)


def derive_cut_indices_from_conversations(conversations: List[List[Record]]) -> Set[int]:
    """Infer cut indices from grouped conversations."""
    cut_indices: Set[int] = set()
    cursor = 0
    for conversation in conversations[:-1]:
        cursor += len(conversation)
        cut_indices.add(cursor)
    return cut_indices


def build_start_index_map(
    records: List[Record],
    cut_indices: Set[int],
    prefix: str,
) -> Dict[int, str]:
    """Build deterministic ids for conversation starts."""
    start_indices = [0] + sorted(index for index in cut_indices if 0 < index < len(records))
    return {
        start_index: f"{prefix}-{ordinal:04d}"
        for ordinal, start_index in enumerate(start_indices, start=1)
    }


def write_boundary_suggestions_artifact(
    config: AppConfig,
    takeout_path: Path,
    records: List[Record],
    cut_indices: Set[int],
    prompt_extractor: Optional[PromptExtractor] = None,
    chat_title_extractor: Optional[ChatTitleExtractor] = None,
    base_dir: Optional[Path] = None,
) -> Dict[int, str]:
    """Write automatic boundary suggestions using overwrite semantics."""
    resolved_prompt_extractor = prompt_extractor or default_extract_prompt_text
    resolved_chat_title_extractor = chat_title_extractor or default_extract_chat_title
    start_index_map = build_start_index_map(records, cut_indices, "a")

    starts_payload: List[Dict[str, Any]] = []
    for start_index in sorted(start_index_map.keys()):
        record = records[start_index]
        starts_payload.append({
            "id": start_index_map[start_index],
            "hint": {
                "time": record["parsed_time"].isoformat(),
                "title": resolved_prompt_extractor(record),
                "titleUrl": str(record.get("titleUrl", "")).strip(),
                "suggested_title": resolved_chat_title_extractor(record),
            },
            "derived": {
                "effective_start_index": start_index,
                "strategy": config.conversation_split_mode,
            },
        })

    suggestions = {
        "schema_version": 1,
        "source": "auto",
        "record_order": "parsed_time_asc",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "generator": {
            "app": "gemini-to-markdown",
            "split_mode": config.conversation_split_mode,
            "config": {
                "SESSION_TIMEOUT_MINUTES": config.session_timeout_minutes,
                "SPLIT_ON_DAY_CHANGE": config.split_on_day_change,
                "REFERENCE_ALIGNMENT_WINDOW": config.reference_alignment_window,
                "REFERENCE_ALIGNMENT_MIN_AVG_SCORE": config.reference_alignment_min_avg_score,
                "ENFORCE_GEMINI_END_BOUNDARY": config.enforce_gemini_end_boundary,
            },
        },
        "starts": starts_payload,
        "summary": {
            "record_count": len(records),
            "suggested_conversation_count": len(starts_payload),
            "suggested_cut_count": len(cut_indices),
        },
    }

    path = resolve_boundary_artifact_path(takeout_path, config.boundary_suggestions_file, base_dir)
    if config.dry_run:
        logger.info("[Dry Run] Would write boundary suggestions to %s", path)
        return start_index_map

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(suggestions, indent=2, ensure_ascii=False), encoding="utf-8")
    logger.info("Boundary suggestions written to %s", path)
    return start_index_map


def build_boundary_metadata_for_conversations(
    config: AppConfig,
    records: List[Record],
    conversations: List[List[Record]],
    manual_start_index_to_info: Dict[int, Dict[str, Any]],
    auto_start_index_to_id: Dict[int, str],
) -> List[Dict[str, Any]]:
    """Create per-conversation resolved boundary metadata for manifest persistence."""
    metadata: List[Dict[str, Any]] = []
    auto_start_indices = set(auto_start_index_to_id.keys())
    manual_start_indices = set(manual_start_index_to_info.keys())

    cursor = 0
    for conversation_index, conversation in enumerate(conversations, start=1):
        start_index = cursor
        end_index = cursor + len(conversation) - 1
        cursor = end_index + 1

        has_manual = start_index in manual_start_indices
        has_auto = start_index in auto_start_indices
        if has_manual and has_auto:
            source = "mixed"
        elif has_manual:
            source = "manual"
        else:
            source = "auto"

        metadata.append({
            "schema_version": 1,
            "source": source,
            "resolved": {
                "conversation_index": conversation_index,
                "start_record_index": start_index,
                "end_record_index": end_index,
                "start_time": records[start_index]["parsed_time"].isoformat(),
                "end_time": records[end_index]["parsed_time"].isoformat(),
            },
            "provenance": {
                "resolution_policy": "manual_wins",
                "split_mode": config.conversation_split_mode,
                "manual_start_id": manual_start_index_to_info.get(start_index, {}).get("id"),
                "manual_suggested_title": manual_start_index_to_info.get(start_index, {}).get("suggested_title"),
                "auto_suggestion_id": auto_start_index_to_id.get(start_index),
            },
        })

    return metadata
