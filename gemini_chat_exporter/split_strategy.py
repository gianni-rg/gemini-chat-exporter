"""Conversation grouping and split-strategy helpers."""

from __future__ import annotations

import logging
import re
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

from . import boundaries as _boundaries
from .config import AppConfig
from .markdown_utils import clean_html_content
from .text_utils import normalize_tag_candidate, prompt_token_set
from .titles import extract_prompt_text

logger = logging.getLogger(__name__)

Record = Dict[str, Any]


def get_record_day_key(config: AppConfig, parsed_time: datetime) -> datetime.date:
    """Return day key used for hard day-boundary splitting."""
    if config.day_boundary_timezone == 'utc':
        if parsed_time.tzinfo is None:
            return parsed_time.date()
        return parsed_time.astimezone(timezone.utc).date()

    if parsed_time.tzinfo is None:
        return parsed_time.date()
    return parsed_time.astimezone().date()


def get_day_boundary_reference_time(config: AppConfig, parsed_time: datetime) -> datetime:
    """Return timestamp normalized to the configured day-boundary timezone."""
    if parsed_time.tzinfo is None:
        return parsed_time
    if config.day_boundary_timezone == 'utc':
        return parsed_time.astimezone(timezone.utc)
    return parsed_time.astimezone()


def extract_response_text(record: Record) -> str:
    """Extract normalized response text from safeHtmlItem."""
    response_raw = record.get('safeHtmlItem', '')
    response_md = clean_html_content(response_raw) if response_raw else ''
    return re.sub(r'\s+', ' ', response_md).strip()


def build_user_gemini_pair_text(record: Record, max_response_chars: int = 280) -> str:
    """Build a compact text representation of a raw user/Gemini pair for boundary evaluation."""
    prompt = extract_prompt_text(record)
    response = extract_response_text(record)
    if max_response_chars > 0 and len(response) > max_response_chars:
        response = response[:max_response_chars]

    parts: List[str] = []
    if prompt:
        parts.append(f"user {prompt}")
    if response:
        parts.append(f"gemini {response}")
    return ' '.join(parts).strip()


def has_meaningful_gemini_response(config: AppConfig, record: Record) -> bool:
    """Check whether a record contains a sufficiently complete Gemini answer."""
    response = extract_response_text(record)
    return len(response) >= config.min_gemini_response_chars_for_boundary


def prompt_similarity(prompt_a: str, prompt_b: str) -> float:
    """Compute Jaccard similarity between two prompts."""
    tokens_a = prompt_token_set(prompt_a)
    tokens_b = prompt_token_set(prompt_b)
    if not tokens_a or not tokens_b:
        return 0.0
    union = tokens_a | tokens_b
    if not union:
        return 0.0
    return len(tokens_a & tokens_b) / len(union)


def is_follow_up_prompt(prompt: str) -> bool:
    """Heuristic check for prompts that likely continue prior context."""
    if not prompt:
        return False

    continuation_patterns = (
        r'^(and|also|then|continue|ok|great|thanks|now)\b',
        r'^(e|poi|allora|ok|grazie|ora)\b',
        r'^(in each chapter|based on this|can you also)\b',
    )
    lowered = prompt.lower().strip()
    return any(re.match(pattern, lowered) for pattern in continuation_patterns)


def should_avoid_midnight_day_split(
    config: AppConfig,
    prev_record: Record,
    current_record: Record,
) -> bool:
    """Keep adjacent cross-midnight messages together when continuity looks strong."""
    grace_minutes = max(0, int(config.day_boundary_midnight_grace_minutes))
    if grace_minutes <= 0:
        return False

    prev_time = get_day_boundary_reference_time(config, prev_record['parsed_time'])
    current_time = get_day_boundary_reference_time(config, current_record['parsed_time'])
    if prev_time.date() == current_time.date():
        return False

    next_midnight = (prev_time + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    current_midnight = current_time.replace(hour=0, minute=0, second=0, microsecond=0)
    minutes_before_midnight = (next_midnight - prev_time).total_seconds() / 60
    minutes_after_midnight = (current_time - current_midnight).total_seconds() / 60
    if minutes_before_midnight > grace_minutes or minutes_after_midnight > grace_minutes:
        return False

    time_gap_minutes = (current_record['parsed_time'] - prev_record['parsed_time']).total_seconds() / 60
    max_allowed_gap = max(float(config.session_timeout_minutes), grace_minutes * 2.0)
    if time_gap_minutes > max_allowed_gap:
        return False

    prev_pair_text = build_user_gemini_pair_text(prev_record)
    current_pair_text = build_user_gemini_pair_text(current_record)
    continuity_similarity = prompt_similarity(prev_pair_text, current_pair_text)
    return continuity_similarity >= config.day_boundary_continuity_min_similarity or is_follow_up_prompt(
        extract_prompt_text(current_record)
    )


def is_day_boundary(config: AppConfig, prev_record: Record, current_record: Record) -> bool:
    """Check whether two adjacent records cross a calendar-day boundary."""
    if not config.split_on_day_change:
        return False
    day_changed = (
        get_record_day_key(config, prev_record['parsed_time'])
        != get_record_day_key(config, current_record['parsed_time'])
    )
    if not day_changed:
        return False
    return not should_avoid_midnight_day_split(config, prev_record, current_record)


def get_forced_day_cut_indices(config: AppConfig, records: List[Record]) -> Set[int]:
    """Build forced cut indices to prevent cross-day merged conversations."""
    forced: Set[int] = set()
    if not config.split_on_day_change:
        return forced

    skipped_midnight_continuations = 0
    for index in range(1, len(records)):
        prev_record = records[index - 1]
        current_record = records[index]
        day_changed = (
            get_record_day_key(config, prev_record['parsed_time'])
            != get_record_day_key(config, current_record['parsed_time'])
        )
        if not day_changed:
            continue
        if should_avoid_midnight_day_split(config, prev_record, current_record):
            skipped_midnight_continuations += 1
            continue
        if is_day_boundary(config, prev_record, current_record):
            forced.add(index)

    if skipped_midnight_continuations:
        logger.info(
            "Day-boundary mode: kept %d cross-midnight boundary candidate(s) unsplit within %d-minute grace.",
            skipped_midnight_continuations,
            max(0, int(config.day_boundary_midnight_grace_minutes)),
        )
    return forced


def merge_with_forced_day_cuts(
    config: AppConfig,
    records: List[Record],
    cut_indices: Set[int],
    mode_name: str,
) -> Set[int]:
    """Ensure hard day-boundary cuts are always present."""
    forced_cuts = get_forced_day_cut_indices(config, records)
    missing_forced = forced_cuts - cut_indices
    if missing_forced:
        logger.info("%s: enforcing %d additional hard day-boundary cut(s).", mode_name, len(missing_forced))
    return cut_indices | forced_cuts


def filter_cut_indices_by_gemini_end(
    config: AppConfig,
    records: List[Record],
    cut_indices: Set[int],
    protected_indices: Optional[Set[int]] = None,
    mode_name: str = "",
) -> Set[int]:
    """Drop non-protected cuts that end on records without meaningful Gemini response."""
    if not config.enforce_gemini_end_boundary:
        return cut_indices

    protected = protected_indices or set()
    filtered: Set[int] = set()
    removed = 0
    for index in cut_indices:
        if index in protected:
            filtered.add(index)
            continue
        prev_record = records[index - 1]
        if has_meaningful_gemini_response(config, prev_record):
            filtered.add(index)
        else:
            removed += 1

    if removed:
        logger.info(
            "%s: removed %d cut(s) that ended without a meaningful Gemini response.",
            mode_name or "Boundary filter",
            removed,
        )
    return filtered


def group_records_into_conversations(
    config: AppConfig,
    records: List[Record],
    reference_count: Optional[int] = None,
    reference_titles: Optional[List[str]] = None,
) -> List[List[Record]]:
    """Group records according to the selected split strategy."""
    if not records:
        return []

    if config.conversation_split_mode == 'target_global_optimized':
        return apply_global_target_optimization(config, records, reference_count)

    if config.conversation_split_mode == 'reference_aligned_optimized':
        return apply_reference_aligned_optimization(config, records, reference_count, reference_titles)

    if config.conversation_split_mode != 'time_window':
        logger.warning(
            "Unknown CONVERSATION_SPLIT_MODE='%s'. Falling back to 'time_window'.",
            config.conversation_split_mode,
        )

    conversations = []
    current_conversation = [records[0]]
    for index in range(1, len(records)):
        prev_record = records[index - 1]
        current_record = records[index]
        time_diff = current_record['parsed_time'] - prev_record['parsed_time']

        should_split_by_time = time_diff > timedelta(minutes=config.session_timeout_minutes)
        if (
            config.enforce_gemini_end_boundary
            and should_split_by_time
            and not has_meaningful_gemini_response(config, prev_record)
        ):
            should_split_by_time = False

        if is_day_boundary(config, prev_record, current_record) or should_split_by_time:
            conversations.append(current_conversation)
            current_conversation = [current_record]
        else:
            current_conversation.append(current_record)

    conversations.append(current_conversation)
    return conversations


def detect_potential_merged_short_conversations(
    config: AppConfig,
    conversations: List[List[Record]],
) -> List[Dict[str, Any]]:
    """Detect likely merged short conversations within grouped conversations."""
    suspects: List[Dict[str, Any]] = []

    for conv_index, conversation in enumerate(conversations):
        if len(conversation) < 2:
            continue

        for msg_index in range(1, len(conversation)):
            prev_msg = conversation[msg_index - 1]
            curr_msg = conversation[msg_index]

            prev_prompt = extract_prompt_text(prev_msg)
            curr_prompt = extract_prompt_text(curr_msg)
            prev_response = extract_response_text(prev_msg)
            curr_response = extract_response_text(curr_msg)
            prev_pair_text = build_user_gemini_pair_text(prev_msg)
            curr_pair_text = build_user_gemini_pair_text(curr_msg)

            prev_is_short_full = (
                0 < len(prev_prompt.split()) <= config.short_conversation_max_prompt_words
                and len(prev_response) >= config.short_conversation_min_response_chars
                and len(prev_response) <= config.short_conversation_max_response_chars
            )
            curr_is_short_full = (
                0 < len(curr_prompt.split()) <= config.short_conversation_max_prompt_words
                and len(curr_response) >= config.short_conversation_min_response_chars
                and len(curr_response) <= config.short_conversation_max_response_chars
            )

            similarity = prompt_similarity(prev_pair_text, curr_pair_text)
            time_gap_minutes = (curr_msg['parsed_time'] - prev_msg['parsed_time']).total_seconds() / 60

            if (
                prev_is_short_full
                and curr_is_short_full
                and not is_follow_up_prompt(curr_prompt)
                and similarity <= config.merge_detection_max_prompt_similarity
            ):
                suspects.append(
                    {
                        'conversation_index': conv_index,
                        'boundary_at_message': msg_index,
                        'time_gap_minutes': round(time_gap_minutes, 2),
                        'similarity': round(similarity, 3),
                        'prev_prompt': prev_prompt,
                        'curr_prompt': curr_prompt,
                    }
                )

    return suspects


def should_split_refined_boundary(config: AppConfig, prev_msg: Record, curr_msg: Record) -> bool:
    """Return True when a boundary likely contains two short full conversations."""
    prev_prompt = extract_prompt_text(prev_msg)
    curr_prompt = extract_prompt_text(curr_msg)
    prev_response = extract_response_text(prev_msg)
    curr_response = extract_response_text(curr_msg)
    prev_pair_text = build_user_gemini_pair_text(prev_msg)
    curr_pair_text = build_user_gemini_pair_text(curr_msg)

    prev_is_short_full = (
        0 < len(prev_prompt.split()) <= config.short_conversation_max_prompt_words
        and len(prev_response) >= config.short_conversation_min_response_chars
    )
    curr_is_short_full = (
        0 < len(curr_prompt.split()) <= config.short_conversation_max_prompt_words
        and len(curr_response) >= config.short_conversation_min_response_chars
    )

    similarity = prompt_similarity(prev_pair_text, curr_pair_text)
    return (
        prev_is_short_full
        and curr_is_short_full
        and not is_follow_up_prompt(curr_prompt)
        and similarity <= config.merge_detection_max_prompt_similarity
    )


def guess_prompt_language(prompt: str) -> str:
    """Very light heuristic language guess for prompt text."""
    tokens = normalize_tag_candidate(prompt).split()
    if not tokens:
        return 'unknown'

    it_markers = {'che', 'quando', 'dove', 'quali', 'sono', 'grazie', 'ciao', 'perche', 'come', 'chi'}
    en_markers = {'what', 'when', 'where', 'which', 'how', 'thanks', 'please', 'can', 'could', 'the', 'and'}
    it_score = sum(1 for token in tokens if token in it_markers)
    en_score = sum(1 for token in tokens if token in en_markers)

    if it_score > en_score:
        return 'it'
    if en_score > it_score:
        return 'en'
    return 'unknown'


def build_record_features(config: AppConfig, records: List[Record]) -> List[Dict[str, Any]]:
    """Precompute prompt/response features used for boundary optimization."""
    features: List[Dict[str, Any]] = []
    for record in records:
        prompt = extract_prompt_text(record)
        response = extract_response_text(record)
        pair_text = build_user_gemini_pair_text(record)
        features.append(
            {
                'prompt': prompt,
                'pair_text': pair_text,
                'response_len': len(response),
                'has_gemini_response': len(response) >= config.min_gemini_response_chars_for_boundary,
                'is_short_full': (
                    0 < len(prompt.split()) <= config.short_conversation_max_prompt_words
                    and len(response) >= config.short_conversation_min_response_chars
                    and len(response) <= config.short_conversation_max_response_chars
                ),
                'is_follow_up': is_follow_up_prompt(prompt),
                'language': guess_prompt_language(pair_text or prompt),
            }
        )
    return features


def score_global_boundary(
    config: AppConfig,
    prev_msg: Record,
    curr_msg: Record,
    prev_feat: Dict[str, Any],
    curr_feat: Dict[str, Any],
) -> Dict[str, Any]:
    """Score a possible split boundary between two adjacent records."""
    pair_similarity = prompt_similarity(prev_feat['pair_text'], curr_feat['pair_text'])
    prompt_only_similarity = prompt_similarity(prev_feat['prompt'], curr_feat['prompt'])
    pair_weight = max(0.0, float(config.boundary_pair_similarity_weight))
    prompt_weight = max(0.0, float(config.boundary_prompt_similarity_weight))
    weight_total = pair_weight + prompt_weight
    if weight_total <= 1e-12:
        pair_weight, prompt_weight = 1.0, 0.0
        weight_total = 1.0
    pair_weight /= weight_total
    prompt_weight /= weight_total
    similarity = (pair_weight * pair_similarity) + (prompt_weight * prompt_only_similarity)
    topic_drift = 1.0 - similarity
    time_gap_minutes = (curr_msg['parsed_time'] - prev_msg['parsed_time']).total_seconds() / 60
    gap_factor = min(time_gap_minutes / max(config.session_timeout_minutes, 1), 1.0)
    response_factor = min((prev_feat['response_len'] + curr_feat['response_len']) / 1000, 1.0)
    short_full_factor = 1.0 if prev_feat['is_short_full'] and curr_feat['is_short_full'] else 0.0
    short_pair_factor = (
        1.0
        if short_full_factor > 0
        and not curr_feat['is_follow_up']
        and similarity <= config.merge_detection_max_prompt_similarity
        and time_gap_minutes <= config.session_timeout_minutes
        else 0.0
    )
    gemini_end_factor = 1.0 if prev_feat['has_gemini_response'] else 0.0
    lang_switch_factor = (
        1.0
        if prev_feat['language'] != 'unknown'
        and curr_feat['language'] != 'unknown'
        and prev_feat['language'] != curr_feat['language']
        else 0.0
    )

    score = (
        (0.50 * topic_drift)
        + (0.20 * gap_factor)
        + (0.15 * short_full_factor)
        + (0.20 * short_pair_factor)
        + (0.12 * gemini_end_factor)
        + (0.10 * response_factor)
        + (0.10 * lang_switch_factor)
    )

    if curr_feat['is_follow_up']:
        score -= 0.35
    if not prev_feat['has_gemini_response']:
        score -= 0.20
    if similarity >= 0.60:
        score -= 0.20
    if should_split_refined_boundary(config, prev_msg, curr_msg):
        score += 0.20

    return {
        'score': round(score, 4),
        'similarity': round(similarity, 3),
        'pair_similarity': round(pair_similarity, 3),
        'time_gap_minutes': round(time_gap_minutes, 2),
        'prev_prompt': prev_feat['prompt'],
        'curr_prompt': curr_feat['prompt'],
    }


def apply_global_target_optimization(
    config: AppConfig,
    records: List[Record],
    reference_count: Optional[int],
) -> List[List[Record]]:
    """Globally optimize split boundaries to match target count with highest-quality cuts."""
    if not records:
        return []

    if reference_count is None:
        logger.info("Global target mode: no reference count available; falling back to time-window grouping.")
        fallback_config = AppConfig.from_mapping(asdict(config))
        fallback_config.conversation_split_mode = 'time_window'
        return group_records_into_conversations(fallback_config, records, reference_count)

    target_count = max(1, min(reference_count, len(records)))
    required_cuts = target_count - 1
    forced_cut_indices = get_forced_day_cut_indices(config, records)
    if len(forced_cut_indices) > required_cuts:
        logger.info(
            "Global target mode: forcing %d day-boundary cuts exceeds target cuts %d; using forced minimum.",
            len(forced_cut_indices),
            required_cuts,
        )
        required_cuts = len(forced_cut_indices)
        target_count = required_cuts + 1

    features = build_record_features(config, records)
    boundary_candidates: List[Dict[str, Any]] = []
    for index in range(1, len(records)):
        if index in forced_cut_indices:
            continue
        if config.enforce_gemini_end_boundary and not has_meaningful_gemini_response(config, records[index - 1]):
            continue
        scored = score_global_boundary(config, records[index - 1], records[index], features[index - 1], features[index])
        scored['index'] = index
        boundary_candidates.append(scored)

    boundary_candidates.sort(key=lambda item: (-item['score'], -item['time_gap_minutes'], item['index']))

    extra_cuts_needed = max(required_cuts - len(forced_cut_indices), 0)
    selected_candidates = boundary_candidates[:extra_cuts_needed]
    cut_indices = {candidate['index'] for candidate in selected_candidates} | forced_cut_indices
    logger.info(
        "Global target mode: selected %d cut boundaries from %d candidates to target %d conversations.",
        len(cut_indices),
        len(boundary_candidates),
        target_count,
    )
    for candidate in selected_candidates[:12]:
        logger.info(
            "  [cut@%d score=%.3f gap=%.2f sim=%.3f] '%s' -> '%s'",
            candidate['index'],
            candidate['score'],
            candidate['time_gap_minutes'],
            candidate['similarity'],
            candidate['prev_prompt'][:80],
            candidate['curr_prompt'][:80],
        )

    cut_indices = merge_with_forced_day_cuts(config, records, cut_indices, "Global target mode")
    cut_indices = filter_cut_indices_by_gemini_end(
        config,
        records,
        cut_indices,
        protected_indices=forced_cut_indices,
        mode_name="Global target mode",
    )
    return _boundaries.build_conversations_from_cut_indices(records, cut_indices)


def apply_reference_aligned_optimization(
    config: AppConfig,
    records: List[Record],
    reference_count: Optional[int],
    reference_titles: Optional[List[str]] = None,
) -> List[List[Record]]:
    """Optimize boundaries by aligning reference titles to record sequence."""
    if not records:
        return []

    if not reference_titles:
        logger.info(
            "Reference-aligned mode: no title list available; falling back to global target optimization."
        )
        return apply_global_target_optimization(config, records, reference_count)

    alignment = _boundaries.align_reference_titles_to_records(
        config,
        records,
        reference_titles,
        lambda cfg, batch: _titles_candidate_title(cfg, batch),
    )
    if alignment is None:
        logger.info("Reference-aligned mode: alignment failed; falling back to global target optimization.")
        return apply_global_target_optimization(config, records, reference_count)

    average_score = alignment['average_score']
    if average_score < config.reference_alignment_min_avg_score:
        logger.info(
            "Reference-aligned mode: low alignment confidence (avg=%.3f < %.3f); "
            "falling back to global target optimization.",
            average_score,
            config.reference_alignment_min_avg_score,
        )
        return apply_global_target_optimization(config, records, reference_count)

    matched_indices = alignment['matched_indices']
    cut_indices = set(matched_indices[1:])
    cut_indices = merge_with_forced_day_cuts(config, records, cut_indices, "Reference-aligned mode")
    cut_indices = filter_cut_indices_by_gemini_end(
        config,
        records,
        cut_indices,
        protected_indices=get_forced_day_cut_indices(config, records),
        mode_name="Reference-aligned mode",
    )
    logger.info(
        "Reference-aligned mode: applied %d boundaries (orientation=%s, avg_score=%.3f).",
        len(cut_indices),
        alignment.get('orientation', 'forward'),
        average_score,
    )
    return _boundaries.build_conversations_from_cut_indices(records, cut_indices)


def _titles_candidate_title(config: AppConfig, records: List[Record]) -> str:
    from . import tagging as _tagging
    from .titles import generate_candidate_conversation_title

    return generate_candidate_conversation_title(
        config,
        records,
        _tagging.extract_noun_phrases_with_spacy,
        _tagging.extract_keyphrases_with_yake,
    )
