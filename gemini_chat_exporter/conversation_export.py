"""Helpers for exporting individual conversations to markdown notes."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .config import AppConfig

logger = logging.getLogger(__name__)

Record = Dict[str, Any]
AttachmentStats = Dict[str, int]


@dataclass(frozen=True)
class ConversationExportRuntime:
    extract_chat_title: Callable[[Record], str]
    clean_html_content: Callable[[str], str]
    extract_attachments: Callable[[Record], List[Dict[str, Any]]]
    process_attachment: Callable[[AppConfig, Dict[str, Any], str, str, AttachmentStats], str]
    extract_keywords: Callable[[AppConfig, str, str], List[str]]
    move_footnotes_to_end: Callable[[str], str]
    create_yaml_frontmatter: Callable[[str, datetime, str, List[str], str], str]
    compute_content_hash: Callable[[str], str]
    compute_conversation_id: Callable[[List[Record]], str]
    check_duplicate: Callable[[AppConfig, Dict[str, Any], str, datetime, str, str], tuple[bool, str]]
    handle_duplicate: Callable[[AppConfig, bool, str], str]
    slugify_filename: Callable[[str], str]
    sanitize_filename: Callable[[str], str]
    build_output_filepath: Callable[[Path, str, str, Optional[Path]], Path]
    record_exported_conversation: Callable[
        [Dict[str, Any], str, str, Path, str, datetime, datetime, Optional[Dict[str, Any]]],
        None,
    ]


@dataclass(frozen=True)
class PreparedConversationExport:
    chat_title: str
    creation_time: datetime
    source_url: str
    conversation_id: str
    full_content: str
    content_hash: str


@dataclass(frozen=True)
class ConversationExportResult:
    status: str
    conversation_id: Optional[str] = None
    chat_title: str = ""
    filepath: Optional[Path] = None
    overwritten: bool = False
    skipped_duplicate: bool = False
    error: Optional[str] = None


def _strip_prompt_prefix(prompt: str) -> str:
    return re.sub(r"^(Prompted|Asked|Hai chiesto:)\s*", "", prompt, flags=re.IGNORECASE)


def _build_message_markdown(
    config: AppConfig,
    message: Record,
    takeout_path: Path,
    attachments_output_path: Path,
    attachment_stats: AttachmentStats,
    runtime: ConversationExportRuntime,
) -> tuple[str, str, str]:
    prompt = _strip_prompt_prefix(str(message.get("title", "")).strip())
    response_raw = str(message.get("safeHtmlItem", ""))

    prompt_md = runtime.clean_html_content(prompt) if prompt else ""
    response_md = runtime.clean_html_content(response_raw) if response_raw else ""

    message_markdown = ""
    if prompt_md:
        message_markdown += f"## You\n\n{prompt_md}\n\n"

    attachments_md = ""
    for attachment in runtime.extract_attachments(message):
        attachment_md = runtime.process_attachment(
            config,
            attachment,
            str(takeout_path),
            str(attachments_output_path),
            attachment_stats,
        )
        attachments_md += f"{attachment_md}\n\n"

    if attachments_md:
        message_markdown += attachments_md
    if response_md or attachments_md:
        message_markdown += f"---\n\n## Gemini\n\n{response_md}\n\n"

    full_text = f"{prompt_md} {response_md} ".strip()
    return message_markdown, full_text, prompt_md


def prepare_conversation_export(
    config: AppConfig,
    conversation: List[Record],
    manual_title_override: Optional[str],
    takeout_path: Path,
    attachments_output_path: Path,
    imported_on: str,
    attachment_stats: AttachmentStats,
    runtime: ConversationExportRuntime,
) -> PreparedConversationExport:
    first_message = conversation[0]
    chat_title = manual_title_override or runtime.extract_chat_title(first_message)
    creation_time = first_message["parsed_time"]
    source_url = str(first_message.get("titleUrl", ""))
    conversation_id = runtime.compute_conversation_id(conversation)

    full_conversation_text = ""
    tag_source_text = ""
    markdown_content = f"# {chat_title}\n\n"

    for message in conversation:
        message_markdown, full_text, prompt_md = _build_message_markdown(
            config,
            message,
            takeout_path,
            attachments_output_path,
            attachment_stats,
            runtime,
        )
        markdown_content += message_markdown
        if full_text:
            full_conversation_text += f"{full_text} "
        if prompt_md:
            tag_source_text += f"{prompt_md} "

    valid_tags = runtime.extract_keywords(config, tag_source_text or full_conversation_text, chat_title)
    all_tags = list(dict.fromkeys(config.default_tags + valid_tags))
    markdown_content = runtime.move_footnotes_to_end(markdown_content)

    yaml_frontmatter = runtime.create_yaml_frontmatter(
        chat_title,
        creation_time,
        source_url,
        all_tags,
        imported_on,
    )
    full_content = yaml_frontmatter + "\n" + markdown_content
    content_hash = runtime.compute_content_hash(full_content)

    return PreparedConversationExport(
        chat_title=chat_title,
        creation_time=creation_time,
        source_url=source_url,
        conversation_id=conversation_id,
        full_content=full_content,
        content_hash=content_hash,
    )


def _resolve_existing_entry(
    manifest: Dict[str, Any],
    conversation_id: str,
) -> tuple[Optional[Dict[str, Any]], str, Optional[Path]]:
    existing_entry = manifest.get("exports", {}).get(conversation_id)
    existing_title = str(existing_entry.get("title", "")).strip() if existing_entry else ""
    existing_filepath = None
    if existing_entry and existing_entry.get("filepath"):
        existing_filepath = Path(str(existing_entry["filepath"]))
    return existing_entry, existing_title, existing_filepath


def _build_output_path(
    config: AppConfig,
    output_path: Path,
    prepared: PreparedConversationExport,
    existing_filepath: Optional[Path],
    day_sequence_counters: Dict[str, int],
    runtime: ConversationExportRuntime,
) -> Path:
    creation_time = prepared.creation_time
    chat_title = prepared.chat_title
    if config.organize_by_date:
        date_dir = (
            output_path
            / creation_time.strftime("%Y")
            / creation_time.strftime("%m")
            / creation_time.strftime("%d")
        )
    else:
        date_dir = output_path

    title_basename = (
        runtime.slugify_filename(chat_title)
        if config.use_slug_filenames
        else runtime.sanitize_filename(chat_title)
    )
    title_filename = title_basename + ".md"
    if config.organize_by_date:
        day_key = creation_time.strftime("%Y-%m-%d")
        day_sequence_counters[day_key] = day_sequence_counters.get(day_key, 0) + 1
        prefix = f"{day_sequence_counters[day_key]:03d}"
        base_filename = (
            f"{prefix}-{title_filename}"
            if config.use_slug_filenames
            else f"{prefix}_{title_filename}"
        )
    else:
        base_filename = title_filename

    return runtime.build_output_filepath(date_dir, base_filename, title_filename, existing_filepath)


def export_conversation(
    config: AppConfig,
    conversation: List[Record],
    conversation_index: int,
    manual_title_override: Optional[str],
    takeout_path: Path,
    output_path: Path,
    attachments_output_path: Path,
    imported_on: str,
    manifest: Dict[str, Any],
    day_sequence_counters: Dict[str, int],
    attachment_stats: AttachmentStats,
    current_boundary: Optional[Dict[str, Any]],
    runtime: ConversationExportRuntime,
) -> ConversationExportResult:
    try:
        prepared = prepare_conversation_export(
            config,
            conversation,
            manual_title_override,
            takeout_path,
            attachments_output_path,
            imported_on,
            attachment_stats,
            runtime,
        )

        existing_entry, existing_title, existing_filepath = _resolve_existing_entry(
            manifest,
            prepared.conversation_id,
        )
        is_duplicate, duplicate_reason = runtime.check_duplicate(
            config,
            manifest,
            prepared.content_hash,
            prepared.creation_time,
            prepared.chat_title,
            prepared.conversation_id,
        )
        action = runtime.handle_duplicate(config, is_duplicate, duplicate_reason)
        if action == "skip":
            if config.debug_mode or duplicate_reason not in {"exact_duplicate", "legacy_exact_duplicate"}:
                logger.info("⏭️  Skipping duplicate: %s (%s)", prepared.chat_title, duplicate_reason)
            return ConversationExportResult(
                status="skipped",
                conversation_id=prepared.conversation_id,
                chat_title=prepared.chat_title,
                skipped_duplicate=True,
            )

        if is_duplicate and action == "export" and config.duplicate_handling == "warn":
            logger.warning("⚠️  Re-exporting duplicate: %s (%s)", prepared.chat_title, duplicate_reason)

        if existing_entry and existing_title and existing_title != prepared.chat_title:
            logger.info(
                "Title changed for conversation %s: '%s' -> '%s'; updating existing note.",
                prepared.conversation_id[:12],
                existing_title,
                prepared.chat_title,
            )

        filepath = _build_output_path(
            config,
            output_path,
            prepared,
            existing_filepath,
            day_sequence_counters,
            runtime,
        )
        overwritten = bool(is_duplicate and existing_filepath and existing_filepath.exists())

        if not config.dry_run:
            filepath.parent.mkdir(parents=True, exist_ok=True)
            filepath.write_text(prepared.full_content, encoding="utf-8")

            if existing_filepath and existing_filepath != filepath and existing_filepath.exists():
                existing_filepath.unlink()

            runtime.record_exported_conversation(
                manifest,
                prepared.conversation_id,
                prepared.content_hash,
                filepath,
                prepared.chat_title,
                prepared.creation_time,
                datetime.now(),
                current_boundary,
            )
        else:
            logger.info("Would create: %s", filepath)

        return ConversationExportResult(
            status="exported",
            conversation_id=prepared.conversation_id,
            chat_title=prepared.chat_title,
            filepath=filepath,
            overwritten=overwritten,
        )
    except Exception as exc:
        error_msg = f"Error processing conversation {conversation_index + 1}: {exc}"
        logger.error(error_msg)
        return ConversationExportResult(status="failed", error=error_msg)
