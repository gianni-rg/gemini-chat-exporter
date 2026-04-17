"""Export manifest and duplicate-handling helpers."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .config import AppConfig

logger = logging.getLogger(__name__)

Manifest = Dict[str, Any]
Record = Dict[str, Any]


def create_empty_manifest() -> Manifest:
    """Create the default manifest payload."""
    return {"exports": {}, "duplicates": []}


def compute_content_hash(content: str) -> str:
    """Compute SHA256 hash of note content for duplicate detection."""
    normalized_content = re.sub(
        r"^imported_on:\s+.*$",
        "imported_on: <ignored-for-hash>",
        content,
        flags=re.MULTILINE,
    )
    return hashlib.sha256(normalized_content.encode("utf-8")).hexdigest()


def compute_conversation_id(conversation: List[Record]) -> str:
    """Compute a stable, title-independent identity for a conversation."""
    fingerprint = "|".join(record["parsed_time"].isoformat() for record in conversation)
    return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()


def load_export_manifest(config: AppConfig, output_path: Path) -> Manifest:
    """Load the export manifest tracking previously exported items."""
    manifest_path = output_path / config.manifest_file
    if not manifest_path.exists():
        return create_empty_manifest()

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Failed to load manifest: %s. Starting with clean manifest.", exc)
        return create_empty_manifest()

    exports_count = len(manifest.get("exports", {}))
    logger.info("Loaded export manifest with %d previously exported items.", exports_count)
    return manifest


def save_export_manifest(config: AppConfig, output_path: Path, manifest: Manifest) -> None:
    """Save the export manifest to track exported items."""
    if config.dry_run:
        logger.info("[Dry Run] Would save export manifest.")
        return

    manifest_path = output_path / config.manifest_file
    try:
        manifest_path.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        logger.info(
            "Saved export manifest with %d exported items.",
            len(manifest.get("exports", {})),
        )
    except Exception as exc:
        logger.error("Failed to save manifest: %s", exc)


def build_legacy_manifest_key(creation_time: datetime, chat_title: str) -> str:
    """Build the old manifest key format used before stable conversation ids."""
    return f"{creation_time.isoformat()}_{chat_title}"


def check_duplicate(
    config: AppConfig,
    manifest: Manifest,
    content_hash: str,
    creation_time: datetime,
    chat_title: str,
    conversation_id: str,
) -> Tuple[bool, str]:
    """Check if an item has already been exported."""
    if config.force_reexport:
        return False, "force_reexport=True"

    exports = manifest.get("exports", {})

    if conversation_id in exports:
        stored_data = exports[conversation_id]
        if stored_data.get("content_hash") != content_hash:
            return True, "id_match_content_changed"
        return True, "exact_duplicate"

    for stored_data in exports.values():
        if stored_data.get("content_hash") == content_hash:
            return True, "content_hash_match"

    legacy_key = build_legacy_manifest_key(creation_time, chat_title)
    if legacy_key in exports:
        stored_data = exports[legacy_key]
        if stored_data.get("content_hash") != content_hash:
            return True, "legacy_key_match_content_changed"
        return True, "legacy_exact_duplicate"

    return False, "new_export"


def handle_duplicate(config: AppConfig, is_duplicate: bool, reason: str) -> str:
    """Determine action based on duplicate status and configuration."""
    if not is_duplicate:
        return "export"
    if reason in {"id_match_content_changed", "legacy_key_match_content_changed"}:
        return "export"
    if config.duplicate_handling in {"overwrite", "warn"}:
        return "export"
    return "skip"


def record_exported_conversation(
    manifest: Manifest,
    conversation_id: str,
    content_hash: str,
    filepath: Path,
    chat_title: str,
    creation_time: datetime,
    exported_on: datetime,
    boundary: Optional[Dict[str, Any]],
) -> None:
    """Update manifest state for a successfully exported conversation."""
    legacy_key = build_legacy_manifest_key(creation_time, chat_title)
    manifest.setdefault("exports", {}).pop(legacy_key, None)
    manifest["exports"][conversation_id] = {
        "conversation_id": conversation_id,
        "content_hash": content_hash,
        "filepath": str(filepath),
        "title": chat_title,
        "created": creation_time.isoformat(),
        "exported_on": exported_on.isoformat(),
        "boundary": boundary,
    }


def find_orphaned_exports(
    manifest: Manifest,
    processed_conversation_ids: Set[str],
) -> Dict[str, Dict[str, Any]]:
    """Return stable-id manifest entries that were not touched in this run."""
    stable_id_re = re.compile(r"^[0-9a-f]{64}$")
    exports = manifest.get("exports", {})
    return {
        key: value
        for key, value in exports.items()
        if stable_id_re.match(key) and key not in processed_conversation_ids
    }
