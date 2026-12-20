"""Read conversation snapshots from Gemini browser extension ZIPs."""

import json
import re
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

from .web_artifacts import Artifact, read_artifacts


CHAT_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


@dataclass(frozen=True)
class Message:
    role: str
    content: str
    timestamp: str | None
    index: int
    timestamp_source: str
    model: str | None
    model_variant_id: str | None


@dataclass(frozen=True)
class Snapshot:
    chat_id: str
    title: str
    url: str
    captured_at: datetime
    model: str
    messages: tuple[Message, ...]
    source: str
    timestamp_source: str
    first_turn_at: datetime | None
    last_turn_at: datetime | None
    artifacts: tuple[Artifact, ...] = ()


TIMESTAMP_SOURCES = ("gemini_server", "capture", "mixed", "unknown")


def parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return timestamp if timestamp.tzinfo is not None else None


def read_snapshot(data: object, chat_id: str, captured_at: datetime, source: str) -> Snapshot:
    if not isinstance(data, dict) or data.get("conversation_id") != chat_id:
        raise ValueError("conversation_id does not match the manifest")
    messages = data.get("messages")
    if not isinstance(messages, list) or not messages or data.get("message_count") != len(messages):
        raise ValueError("missing messages or incorrect message_count")
    parsed = []
    for position, message in enumerate(messages):
        if not isinstance(message, dict):
            raise ValueError(f"message {position + 1} must be an object")
        role = message.get("role")
        content = message.get("content")
        index = message.get("index")
        timestamp = message.get("timestamp")
        if role not in ("user", "assistant") or not isinstance(content, str) or type(index) is not int:
            raise ValueError(f"invalid role, content, or index in message {position + 1}")
        if timestamp is not None and not isinstance(timestamp, str):
            raise ValueError(f"invalid timestamp field in message {position + 1}")
        origin = message.get("timestamp_source")
        message_model = message.get("model")
        variant = message.get("model_variant_id")
        parsed.append(Message(
            role, content, timestamp, index, origin if origin in TIMESTAMP_SOURCES else "unknown",
            message_model if role == "assistant" and isinstance(message_model, str) and message_model else None,
            variant if role == "assistant" and isinstance(variant, str) and variant else None,
        ))
    title, url, model = (data.get(key) or "" for key in ("title", "url", "model"))
    if not all(isinstance(value, str) for value in (title, url, model)):
        raise ValueError("title, url, and model must be strings")
    origin = data.get("timestamp_source")
    first = parse_timestamp(data.get("first_turn_at"))
    last = parse_timestamp(data.get("last_turn_at"))
    actual = [parse_timestamp(message.timestamp) for message in parsed if message.timestamp_source == "gemini_server"]
    if (
        origin != "gemini_server" or len(actual) != len(parsed) or None in actual
        or first != min(actual) or last != max(actual)
    ):
        first = last = None
    return Snapshot(
        chat_id, title or "Gemini conversation", url or f"https://gemini.google.com/app/{chat_id}",
        parse_timestamp(data.get("exported_at")) or captured_at, model, tuple(parsed), source,
        origin if origin in TIMESTAMP_SOURCES else "unknown", first, last,
    )


def read_archive(path: Path) -> tuple[list[Snapshot], list[str]]:
    snapshots = []
    errors = []
    try:
        with ZipFile(path) as archive:
            names = archive.namelist()
            if len(set(names)) != len(names):
                raise ValueError("archive contains duplicate member names")
            manifest = json.loads(archive.read("export-manifest.json"))
            if not isinstance(manifest, dict) or manifest.get("version") != 1 or manifest.get("format") != "json":
                raise ValueError("expected a version 1 browser extension JSON manifest")
            captured_at = parse_timestamp(manifest.get("exported_at"))
            if captured_at is None or not isinstance(manifest.get("chats"), list):
                raise ValueError("manifest is missing its export timestamp or chat list")
            seen = set()
            for entry in manifest["chats"]:
                filename = entry.get("filename") if isinstance(entry, dict) else None
                source = f"{path.name}/{filename or '<manifest entry>'}"
                try:
                    chat_id = entry.get("conversation_id") if isinstance(entry, dict) else None
                    if not isinstance(chat_id, str) or not CHAT_ID.fullmatch(chat_id) or chat_id == "unknown":
                        raise ValueError("invalid conversation ID")
                    if (
                        not isinstance(filename, str)
                        or PurePosixPath(filename).name != filename
                        or "\\" in filename
                        or not filename.endswith(".json")
                        or filename == "export-manifest.json"
                    ):
                        raise ValueError("invalid conversation filename")
                    if chat_id in seen:
                        raise ValueError("duplicate conversation ID in manifest")
                    data = json.loads(archive.read(filename))
                    snapshot = read_snapshot(data, chat_id, captured_at, source)
                    artifacts, artifact_errors = read_artifacts(archive, data.get("artifacts"), chat_id, source)
                    snapshots.append(replace(snapshot, artifacts=artifacts))
                    errors.extend(artifact_errors)
                    seen.add(chat_id)
                except (KeyError, ValueError, BadZipFile, RuntimeError) as error:
                    errors.append(f"{source}: {error}")
    except (OSError, KeyError, ValueError, BadZipFile, RuntimeError) as error:
        errors.append(f"{path}: {error}")
    return snapshots, errors
