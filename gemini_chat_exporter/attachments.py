"""Attachment and filename helpers."""

from __future__ import annotations

import logging
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any

from .config import AppConfig


logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.gif', '.bmp', '.svg', '.webp', '.tiff', '.tif']
AUDIO_EXTENSIONS = ['.mp3', '.wav', '.ogg', '.m4a', '.aac', '.flac']
VIDEO_EXTENSIONS = ['.mp4', '.avi', '.mov', '.mkv', '.webm', '.flv']


def sanitize_filename(name: str) -> str:
    """Remove characters that are invalid for file names and normalize Unicode."""
    if not name:
        return 'untitled'

    sanitized = unicodedata.normalize('NFKD', name)
    sanitized = sanitized.replace('\n', ' ').replace('\r', ' ').replace('\t', ' ')
    sanitized = re.sub(r'[\\/*?:"<>|]', '', sanitized)
    sanitized = re.sub(r'\.{2,}', '.', sanitized)
    sanitized = re.sub(r'\s+', ' ', sanitized)
    sanitized = sanitized.strip(' .')
    return sanitized[:150] if sanitized else 'untitled'


def get_unique_filename(base_path: str, filename: str) -> str:
    """Generate a unique filename by appending a counter if needed."""
    counter = 1
    base_name, extension = Path(filename).stem, Path(filename).suffix
    output_dir = Path(base_path)
    output_dir.mkdir(parents=True, exist_ok=True)

    candidate = filename
    while (output_dir / candidate).exists():
        candidate = f'{base_name}_{counter}{extension}'
        counter += 1
    return candidate


def find_attachment_file(takeout_root: str, relative_path: str) -> str | None:
    """Find an attachment file with robust search fallback."""
    if not relative_path:
        return None

    source_path = Path(takeout_root) / relative_path
    if source_path.exists():
        return str(source_path)

    filename = Path(relative_path).name
    takeout_path = Path(takeout_root)
    for file_path in takeout_path.rglob(filename):
        if file_path.is_file():
            logger.info('Found attachment via search: %s', file_path)
            return str(file_path)

    logger.warning('Attachment not found: %s', relative_path)
    return None


def _extract_attachment_path(attachment_info: dict[str, Any]) -> str | None:
    """Extract a relative attachment path from a Takeout attachment payload."""
    url = str(attachment_info.get('url', ''))
    if 'takeout-download' in url:
        path_match = re.search(r'takeout-download[^/]*/(.+)', url)
        if path_match:
            return path_match.group(1)

    path_value = attachment_info.get('path')
    if isinstance(path_value, str) and path_value:
        return path_value
    return None


def _build_attachment_markdown(relative_path: str, safe_filename: str, file_ext: str) -> str:
    """Return the correct Obsidian markdown for an exported attachment."""
    if file_ext in IMAGE_EXTENSIONS or file_ext in AUDIO_EXTENSIONS or file_ext in VIDEO_EXTENSIONS:
        return f'![[{relative_path}]]'
    return f'[[{relative_path}|{safe_filename}]]'


def _missing_attachment_message(attachment_info: dict[str, Any], reason: str) -> str:
    """Build a consistent placeholder message for missing attachments."""
    return f"*[Attachment: {attachment_info.get('name', 'Unknown')} - {reason}]*"


def extract_attachments(message: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract attachments from both legacy and localized export schemas."""
    attachments: list[dict[str, Any]] = []

    if isinstance(message.get('attachmentInfo'), list):
        attachments.extend([item for item in message['attachmentInfo'] if isinstance(item, dict)])

    subtitles = message.get('subtitles')
    if isinstance(subtitles, list):
        for subtitle in subtitles:
            if not isinstance(subtitle, dict):
                continue
            subtitle_url = subtitle.get('url')
            if isinstance(subtitle_url, str) and subtitle_url and not subtitle_url.startswith('http'):
                attachments.append({
                    'path': subtitle_url,
                    'name': subtitle.get('name') or Path(subtitle_url).name,
                })

    return attachments


def process_attachment(
    config: AppConfig,
    attachment_info: dict[str, Any],
    takeout_root: str,
    attachments_output_path: str,
    stats: dict[str, int] | None = None,
) -> str:
    """Process a single attachment and return markdown link."""
    try:
        if stats is not None:
            stats['processed'] += 1

        attachment_path = _extract_attachment_path(attachment_info)
        if not attachment_path:
            if stats is not None:
                stats['missing'] += 1
            return _missing_attachment_message(attachment_info, 'Path not found')

        source_file = find_attachment_file(takeout_root, attachment_path)
        if not source_file:
            if stats is not None:
                stats['missing'] += 1
            return _missing_attachment_message(attachment_info, 'File not found')

        source_path = Path(source_file)
        safe_filename = sanitize_filename(source_path.name)
        destination_name = get_unique_filename(attachments_output_path, safe_filename)
        destination_path = Path(attachments_output_path) / destination_name

        if not config.dry_run:
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, destination_path)

        if stats is not None:
            stats['copied'] += 1

        relative_path = f'_attachments/{destination_path.name}'
        return _build_attachment_markdown(relative_path, safe_filename, source_path.suffix.lower())

    except Exception as exc:
        logger.error('Error processing attachment: %s', exc)
        if stats is not None:
            stats['errors'] += 1
        return _missing_attachment_message(attachment_info, 'Error processing')
