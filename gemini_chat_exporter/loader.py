"""Takeout discovery and record loading helpers."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import AppConfig

logger = logging.getLogger(__name__)

TAKEOUT_ACTIVITY_DIR = 'My Activity'
TAKEOUT_GEMINI_DIR = 'Gemini Apps'
TAKEOUT_BARD_DIR = 'Bard'
TAKEOUT_ACTIVITY_JSON = 'MyActivity.json'
TAKEOUT_ACTIVITY_JSON_IT = 'LeMieAttivita.json'


def parse_datetime(timestamp_str: str) -> Optional[datetime]:
    """Safely parse an ISO timestamp string with multiple format support."""
    if not timestamp_str:
        return None

    formats = [
        '%Y-%m-%dT%H:%M:%S.%fZ',
        '%Y-%m-%dT%H:%M:%SZ',
        '%Y-%m-%dT%H:%M:%S.%f%z',
        '%Y-%m-%dT%H:%M:%S%z',
        '%Y-%m-%d %H:%M:%S',
    ]

    timestamp_str = timestamp_str.replace('Z', '+00:00')

    for fmt in formats:
        try:
            if '+' in timestamp_str:
                return datetime.fromisoformat(timestamp_str)
            return datetime.strptime(timestamp_str, fmt)
        except (ValueError, TypeError):
            continue

    logger.warning("Could not parse timestamp: %s", timestamp_str)
    return None


def find_export_json_path(takeout_path: Path) -> Optional[Path]:
    """Find the activity JSON file in both classic and localized export layouts."""
    candidates = [
        takeout_path / TAKEOUT_ACTIVITY_DIR / TAKEOUT_GEMINI_DIR / TAKEOUT_ACTIVITY_JSON,
        takeout_path / TAKEOUT_ACTIVITY_DIR / TAKEOUT_GEMINI_DIR / TAKEOUT_ACTIVITY_JSON_IT,
        takeout_path / TAKEOUT_ACTIVITY_DIR / TAKEOUT_BARD_DIR / TAKEOUT_ACTIVITY_JSON,
        takeout_path / TAKEOUT_ACTIVITY_DIR / TAKEOUT_BARD_DIR / TAKEOUT_ACTIVITY_JSON_IT,
        takeout_path / TAKEOUT_ACTIVITY_JSON,
        takeout_path / TAKEOUT_ACTIVITY_JSON_IT,
    ]

    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return candidate

    for candidate in takeout_path.rglob('*.json'):
        if candidate.is_file() and ('myactivity' in candidate.name.lower() or 'attivit' in candidate.name.lower()):
            return candidate

    return None


def load_records_from_stream(config: AppConfig, json_path: str) -> List[Dict[str, Any]]:
    """Load and filter Gemini records from a large JSON file using streaming."""
    import ijson
    from tqdm import tqdm

    records: List[Dict[str, Any]] = []

    try:
        with open(json_path, 'rb') as file_handle:
            parser = ijson.items(file_handle, 'item')
            for item in tqdm(parser, desc="Loading and parsing JSON records"):
                header = item.get('header', '')
                products = item.get('products', [])
                normalized_header = str(header).lower()
                normalized_products = ' '.join(str(product).lower() for product in products)
                title_url = str(item.get('titleUrl', '')).lower()

                is_gemini_record = (
                    'gemini apps' in normalized_header
                    or 'app gemini' in normalized_header
                    or 'gemini' in normalized_products
                    or 'bard' in normalized_products
                    or 'gemini.google.com' in title_url
                )

                if is_gemini_record:
                    timestamp = parse_datetime(item.get('time'))
                    if timestamp:
                        item['parsed_time'] = timestamp
                        records.append(item)
                    elif config.debug_mode:
                        logger.debug("Skipped record with invalid timestamp: %s", item.get('time'))

        logger.info("Loaded %d valid Gemini records from stream.", len(records))
        return records

    except ijson.JSONError as exc:
        logger.error("Error parsing JSON file: %s", exc)
        return []
    except FileNotFoundError:
        logger.error("JSON file not found at '%s'", json_path)
        return []
    except Exception as exc:
        logger.error("Unexpected error loading records: %s", exc)
        return []
