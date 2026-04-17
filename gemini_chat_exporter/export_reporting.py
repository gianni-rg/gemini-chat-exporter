"""Helpers for orphan cleanup and final export reporting."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Dict, List

from .config import AppConfig

logger = logging.getLogger(__name__)

Manifest = Dict[str, Any]
AttachmentStats = Dict[str, int]
ManifestSaver = Callable[[AppConfig, Path, Manifest], None]


def _orphan_log_verb(config: AppConfig) -> str:
    if config.clean_orphans and config.dry_run:
        return "Would delete"
    if config.clean_orphans:
        return "Deleting"
    return "Found"


def handle_orphaned_exports(
    config: AppConfig,
    manifest: Manifest,
    orphaned_entries: Dict[str, Dict[str, Any]],
) -> int:
    """Log and optionally remove orphaned exported notes."""
    if not orphaned_entries:
        return 0

    verb = _orphan_log_verb(config)
    logger.info(
        "🗑️  Found %d orphaned note(s) (conversations merged, split, or removed).",
        len(orphaned_entries),
    )
    for orphan_entry in orphaned_entries.values():
        orphan_title = orphan_entry.get("title", "(no title)")
        orphan_filepath_str = orphan_entry.get("filepath", "")
        logger.info("   %s: '%s' → %s", verb, orphan_title, orphan_filepath_str or "(no path)")

    if not config.clean_orphans:
        logger.info(
            "   ℹ️  Run with --clean-orphans (or set clean_orphans=true in config.json) to delete them."
        )
        return 0

    if config.dry_run:
        logger.info(
            "   [Dry Run] Would delete %d orphaned file(s) and manifest entries.",
            len(orphaned_entries),
        )
        return 0

    cleaned = 0
    for orphan_id, orphan_entry in orphaned_entries.items():
        orphan_filepath = Path(orphan_entry["filepath"]) if orphan_entry.get("filepath") else None
        if orphan_filepath and orphan_filepath.exists():
            orphan_filepath.unlink()
            cleaned += 1
        manifest.get("exports", {}).pop(orphan_id, None)

    suffix = "y" if len(orphaned_entries) == 1 else "ies"
    logger.info(
        "✅ Cleaned up %d orphaned file(s) and removed %d manifest entr%s.",
        cleaned,
        len(orphaned_entries),
        suffix,
    )
    return cleaned


def _log_warning_items(warnings: List[str]) -> None:
    if not warnings:
        return
    logger.warning("⚠️  %d warnings encountered:", len(warnings))
    for warning in warnings[:5]:
        logger.warning("  - %s", warning)
    if len(warnings) > 5:
        logger.warning("  ... and %d more", len(warnings) - 5)


def _log_error_items(errors: List[str]) -> None:
    if not errors:
        return
    logger.error("❌ %d errors encountered:", len(errors))
    for error in errors[:5]:
        logger.error("  - %s", error)
    if len(errors) > 5:
        logger.error("  ... and %d more", len(errors) - 5)


def finalize_export_run(
    config: AppConfig,
    output_path: Path,
    manifest: Manifest,
    valid_record_count: int,
    conversation_count: int,
    successful_conversations: int,
    skipped_duplicates: int,
    overwrites: int,
    failed_conversations: int,
    attachment_stats: AttachmentStats,
    warnings: List[str],
    errors: List[str],
    save_manifest: ManifestSaver,
) -> None:
    """Emit the final export summary and persist the manifest when applicable."""
    print()
    logger.info("Conversion Complete")
    logger.info("📊 Processed %d total records → %d conversations.", valid_record_count, conversation_count)

    created_msg = "[Dry Run] Would have created" if config.dry_run else "Successfully created"
    logger.info("✅ %s %d conversation files.", created_msg, successful_conversations)

    if skipped_duplicates > 0:
        logger.info(
            "⏭️  Skipped %d already-exported items (duplicate_handling='%s').",
            skipped_duplicates,
            config.duplicate_handling,
        )

    if overwrites > 0:
        logger.info(
            "🔄 Overwrote %d existing files (content changed or duplicate_handling='overwrite').",
            overwrites,
        )

    if failed_conversations:
        logger.warning("⚠️ Failed conversations: %d", failed_conversations)

    copied_label = "would_copy" if config.dry_run else "copied"
    logger.info(
        "📎 Attachments: processed=%d, %s=%d, missing=%d, errors=%d",
        attachment_stats["processed"],
        copied_label,
        attachment_stats["copied"],
        attachment_stats["missing"],
        attachment_stats["errors"],
    )

    if not config.dry_run:
        save_manifest(config, output_path, manifest)

    _log_warning_items(warnings)
    _log_error_items(errors)

    if not warnings and not errors:
        logger.info("🎉 Conversion completed without issues!")
