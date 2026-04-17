"""Markdown formatting helpers for exported notes."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

import html2text


logger = logging.getLogger(__name__)


def normalize_obsidian_footnotes(markdown: str) -> str:
    """Normalize references and footnotes into Obsidian-compatible syntax."""
    if not markdown:
        return markdown

    normalized_lines: list[str] = []
    for line in markdown.split('\n'):
        bullet_footnote = re.match(r'^\s*[*-]\s+(\d+)\s*\\?\.\s+(.*)$', line)
        if bullet_footnote:
            footnote_id = bullet_footnote.group(1)
            footnote_text = bullet_footnote.group(2).strip()
            normalized_lines.append(f'[^{footnote_id}]: {footnote_text}')
            continue
        normalized_lines.append(line)

    normalized = '\n'.join(normalized_lines)

    def grouped_refs_to_obsidian(match: re.Match[str]) -> str:
        refs = [part.strip() for part in match.group(1).split(',')]
        return ', '.join(f'[^{ref}]' for ref in refs if ref)

    normalized = re.sub(r'\\\[((?:\d+\s*,\s*)+\d+)\\\]', grouped_refs_to_obsidian, normalized)
    normalized = re.sub(r'(?<![\w\]\^])\[((?:\d+\s*,\s*)+\d+)\](?!\()', grouped_refs_to_obsidian, normalized)
    normalized = re.sub(r'\\\[(\d+)\\\]', r'[^\1]', normalized)
    normalized = re.sub(r'(?<![\w\]\^])\[(\d+)\](?!\()', r'[^\1]', normalized)
    return normalized


def _is_footnote_continuation(line: str) -> bool:
    """Return True when the line continues an Obsidian footnote definition."""
    return line.startswith('  ') or line.startswith('\t') or not line.strip()


def move_footnotes_to_end(markdown: str) -> str:
    """Move all footnote definitions to the end of a markdown document."""
    if not markdown:
        return markdown

    lines = markdown.split('\n')
    body_lines: list[str] = []
    footnote_lines: list[str] = []
    index = 0

    while index < len(lines):
        line = lines[index]
        if re.match(r'^\[\^[^\]]+\]:\s*', line):
            footnote_lines.append(line)
            index += 1
            while index < len(lines) and _is_footnote_continuation(lines[index]):
                footnote_lines.append(lines[index])
                index += 1
            continue

        body_lines.append(line)
        index += 1

    body = '\n'.join(body_lines).strip()
    if not footnote_lines:
        return body

    footnotes = '\n'.join(footnote_lines).strip()
    return f'{body}\n\n{footnotes}' if body else footnotes


def _restore_table_line(line: str) -> list[str] | None:
    """Restore a flattened markdown table line into separate rows when possible."""
    if not line.lstrip().startswith('|') or not re.search(r'\|\s*\|\s*[:\-]', line):
        return None

    parts = [part.strip() for part in re.split(r'\s+\|\s+\|\s+', line) if part.strip()]
    if len(parts) <= 1:
        return None

    rows: list[str] = []
    for part in parts:
        row = part
        if not row.startswith('|'):
            row = '| ' + row
        if not row.endswith('|'):
            row = row + ' |'
        rows.append(row)
    return rows


def restore_flattened_markdown_tables(markdown: str) -> str:
    """Restore markdown tables flattened into a single line during HTML conversion."""
    if not markdown:
        return markdown

    restored_lines: list[str] = []
    for line in markdown.split('\n'):
        restored_rows = _restore_table_line(line)
        if restored_rows is None:
            restored_lines.append(line)
            continue
        restored_lines.extend(restored_rows)
    return '\n'.join(restored_lines)


def _coerce_html_content(value: Any) -> str:
    """Flatten structured HTML payloads from Takeout into a text/html string."""
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        if 'html' in value:
            return _coerce_html_content(value['html'])
        return '\n'.join(part for part in (_coerce_html_content(item) for item in value.values()) if part)
    if isinstance(value, list):
        return '\n'.join(part for part in (_coerce_html_content(item) for item in value) if part)
    return str(value)


def clean_html_content(html_content: Any) -> str:
    """Clean and convert HTML content to markdown with better formatting."""
    if not html_content:
        return ''

    try:
        html_content = _coerce_html_content(html_content)
        html_content = re.sub(r"^\{'html':\s*'", '', html_content)
        html_content = re.sub(r"'\}$", '', html_content)
        html_content = html_content.replace('\\n', '\n')
        html_content = html_content.replace("\\'", "'")
        html_content = html_content.replace('\\"', '"')
        html_content = re.sub(r'[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]', '', html_content)

        if len(html_content.strip()) < 3:
            return html_content.strip()

        converter = html2text.HTML2Text()
        converter.body_width = 0
        converter.protect_links = True
        converter.wrap_links = False
        converter.unicode_snob = True
        converter.escape_snob = True
        converter.ignore_emphasis = False
        converter.ignore_links = False
        converter.ignore_images = False
        converter.default_image_alt = ''

        html_content = html_content.replace('</p><p>', '</p>\n\n<p>')
        html_content = html_content.replace('<br>', '\n')
        html_content = html_content.replace('<br/>', '\n')
        html_content = html_content.replace('<br />', '\n')

        markdown = converter.handle(html_content)
        markdown = re.sub(r'\n{3,}', '\n\n', markdown)
        markdown = re.sub(r'[ \t]{3,}\n', '  \n', markdown)
        markdown = re.sub(r'^\s*\n', '', markdown)
        markdown = markdown.strip()
        markdown = restore_flattened_markdown_tables(markdown)
        markdown = normalize_obsidian_footnotes(markdown)
        return markdown

    except Exception as exc:
        logger.warning('HTML parsing failed, returning raw content: %s', exc)
        clean_content = re.sub(r'<[^>]+>', '', str(html_content))
        clean_content = re.sub(r'\s+', ' ', clean_content)
        return clean_content.strip()


def create_yaml_frontmatter(
    title: str,
    creation_time: datetime,
    source_url: str,
    tags: list[str],
    imported_on: str,
) -> str:
    """Create properly formatted YAML frontmatter."""
    safe_title = title.replace('"', '""').replace('\n', ' ').replace('\r', ' ').strip()
    if len(safe_title) > 100:
        safe_title = safe_title[:97] + '...'

    yaml_lines = [
        '---',
        f'title: "{safe_title}"',
        f'created: {creation_time.strftime("%Y-%m-%d %H:%M:%S")}',
        f'imported_on: {imported_on}',
        'imported_from: Google Takeout',
        f'source: {source_url}' if source_url else "source: ''",
        'tags:',
    ]

    for tag in tags:
        if tag:
            yaml_lines.append(f'  - {tag}')

    yaml_lines.append('---')
    return '\n'.join(yaml_lines)
