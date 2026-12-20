"""Export browser extension snapshots as an OKF and AI-XF Core bundle."""

import argparse
from contextlib import nullcontext
import re
import sys
from dataclasses import dataclass
from datetime import UTC
from os.path import relpath
from pathlib import Path
from tempfile import NamedTemporaryFile
import unicodedata
from urllib.parse import quote

import yaml
from filelock import FileLock, Timeout

from .web_archive import Message, Snapshot, parse_timestamp, read_archive


PRODUCER = "gemini-chat-export/0.1.0"
OKF_VERSION = "0.3"
AI_XF_VERSION = "0.6.2"
DESCRIPTION = "Conversation transcripts exported from Google Gemini."
INDEX_START = "<!-- gemini-chat-export: start -->"
INDEX_END = "<!-- gemini-chat-export: end -->"
MAX_FILENAME_STEM = 80
WINDOWS_RESERVED_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))]
)


@dataclass(frozen=True)
class Note:
    path: Path
    metadata: dict
    body: str

    def render(self, root: Path) -> str:
        return f"{frontmatter(self.metadata)}{self.body}{artifact_section(self, root)}"


def artifact_section(note: Note, root: Path) -> str:
    entries = note.metadata.get("x-gemini-artifacts", [])
    if not entries:
        return ""
    links = []
    for entry in entries:
        title = link_label(entry["title"])
        if path := entry.get("path"):
            target = quote(relpath(root / path, note.path.parent).replace("\\", "/"))
            links.append(f"- [{title}]({target})")
        else:
            links.append(f"- {title} (unavailable)")
    return "\n## Canvas and reports\n\n" + "\n".join(links) + "\n"


def enrich_artifacts(note: Note, snapshot: Snapshot) -> Note:
    if not snapshot.artifacts:
        return note
    entries = {}
    for entry in [*note.metadata.get("x-gemini-artifacts", []), *(item.metadata() for item in snapshot.artifacts)]:
        key = entry.get("path") or (entry["kind"], entry["title"], entry.get("response-id"))
        entries[key] = entry
    captured = {(entry["kind"], entry["title"], entry.get("response-id")) for entry in entries.values()
                if entry.get("path")}
    merged = [entry for key, entry in entries.items() if isinstance(key, str) or key not in captured]
    if merged == note.metadata.get("x-gemini-artifacts"):
        return note
    return Note(note.path, {**note.metadata, "x-gemini-artifacts": merged}, note.body)


def frontmatter(metadata: dict) -> str:
    return f"---\n{yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False)}---\n"


def split_frontmatter(text: str) -> tuple[dict, str]:
    match = re.match(r"\A---\n(.*?)^---(?:\n|\Z)", text, re.MULTILINE | re.DOTALL)
    if not match:
        raise ValueError("expected YAML frontmatter")
    metadata = yaml.safe_load(match[1])
    if not isinstance(metadata, dict):
        raise ValueError("frontmatter must be a mapping")
    return metadata, text[match.end():]


def transcript(messages: tuple[Message, ...]) -> str:
    headings = {"user": "You", "assistant": "Gemini"}
    return "".join(
        f"## {headings[message.role]}\n\n"
        + message.content.replace("\r\n", "\n").replace("\r", "\n")
        + "\n\n"
        for message in messages
    )


def response_model_metadata(message: Message) -> dict[str, str]:
    return {
        key: value
        for key, value in (("model", message.model), ("model-variant-id", message.model_variant_id))
        if value is not None
    }


def enrich_response_models(note: Note, messages: tuple[Message, ...]) -> Note:
    existing = note.metadata.get("x-gemini-messages")
    if not isinstance(existing, list) or len(existing) != len(messages):
        return note
    enriched = [
        {**response_model_metadata(message), **entry} if isinstance(entry, dict) else entry
        for message, entry in zip(messages, existing, strict=True)
    ]
    if enriched == existing:
        return note
    return Note(note.path, {**note.metadata, "x-gemini-messages": enriched}, note.body)


def prepare_note(snapshot: Snapshot, path: Path, previous: Note | None) -> Note:
    metadata = dict(previous.metadata) if previous else {}
    prior = metadata.get("x-gemini-messages") or []
    model_metadata = [
        {key: entry[key] for key in ("model", "model-variant-id") if key in entry}
        if isinstance(entry, dict) else {}
        for entry in prior
    ]
    metadata.update({
        "type": "Conversation",
        "id": f"gemini-{snapshot.chat_id}",
        "title": snapshot.title,
        "resource": snapshot.url,
        "x-gemini-exported-at": snapshot.captured_at.isoformat(),
        "x-gemini-timestamp-source": snapshot.timestamp_source,
        "x-gemini-messages": [
            {
                "role": message.role, "timestamp": message.timestamp, "index": message.index,
                "timestamp-source": message.timestamp_source,
                **(model_metadata[index] if index < len(model_metadata) else {}),
                **response_model_metadata(message),
            }
            for index, message in enumerate(snapshot.messages)
        ],
    })
    metadata.setdefault("generated", {"by": PRODUCER})
    metadata.setdefault("provenance", {"source": "external"})
    for key, value in (("x-gemini-first-turn-at", snapshot.first_turn_at),
                       ("x-gemini-last-turn-at", snapshot.last_turn_at)):
        if value is not None:
            metadata[key] = value.isoformat()
        else:
            metadata.pop(key, None)
    if snapshot.model:
        metadata["x-gemini-export-model"] = snapshot.model
    return Note(path, metadata, "\n" + transcript(snapshot.messages))


def cut_slug(slug: str, limit: int) -> str:
    """Shorten a slug to at most limit characters at a '-' word boundary, or mid-word if that would drop over half."""
    if len(slug) <= limit:
        return slug
    cut = slug[: limit + 1].rfind("-")
    return (slug[:cut] if cut > limit // 2 else slug[:limit]).rstrip("-")


def title_stem(title: str, limit: int) -> str:
    """Slug a conversation title: ASCII, lowercase, apostrophes dropped, other runs of non-alphanumerics become '-'."""
    slug = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug.replace("'", "")).strip("-")
    return cut_slug(slug, limit) or "untitled"


def new_note_path(root: Path, snapshot: Snapshot, occupied: set[str]) -> Path:
    """Place a new note at conversations/YYYY/MM/DD/HH-MM-SS-<title-slug>.md, using the first server turn in UTC."""
    earliest = snapshot.first_turn_at
    if earliest:
        moment = earliest.astimezone(UTC)
        directory = root / "conversations" / moment.strftime("%Y") / moment.strftime("%m") / moment.strftime("%d")
        prefix = moment.strftime("%H-%M-%S-")
    else:
        directory = root / "conversations" / "undated"
        prefix = ""
    stem = prefix + title_stem(snapshot.title, MAX_FILENAME_STEM - len(prefix))
    if stem.split(".")[0].upper() in WINDOWS_RESERVED_NAMES or stem.casefold() in {"index", "log"}:
        stem = f"conversation-{stem}"
    path = directory / f"{stem}.md"
    counter = 2
    while str(path).casefold() in occupied or path.exists():
        suffix = f"-{counter}"
        path = directory / f"{cut_slug(stem, MAX_FILENAME_STEM - len(suffix))}{suffix}.md"
        counter += 1
    occupied.add(str(path).casefold())
    return path


def existing_notes(root: Path) -> tuple[dict[str, Note], set[str]]:
    notes = {}
    occupied = set()
    for path in (root / "conversations").rglob("*.md"):
        occupied.add(str(path).casefold())
        if path.name in {"index.md", "log.md"}:
            continue
        text = path.read_text(encoding="utf-8")
        if not text.startswith("---\n"):
            continue
        try:
            metadata, body = split_frontmatter(text)
        except (ValueError, yaml.YAMLError) as error:
            raise ValueError(f"{path}: {error}") from error
        note_id = metadata.get("id")
        if metadata.get("type") == "Conversation" and isinstance(note_id, str) and note_id.startswith("gemini-"):
            if note_id in notes:
                raise ValueError(f"duplicate note ID {note_id}: {path} and {notes[note_id].path}")
            note = Note(path, metadata, body)
            artifacts = artifact_section(note, root)
            if artifacts and body.endswith(artifacts):
                note = Note(path, metadata, body.removesuffix(artifacts))
            notes[note_id] = note
    return notes, occupied


def plan_notes(root: Path, snapshots: list[Snapshot], errors: list[str]) -> tuple[dict[str, Note], set[str]]:
    notes, occupied = existing_notes(root)
    changed = set()
    for snapshot in sorted(snapshots, key=lambda item: (item.captured_at, item.source)):
        note_id = f"gemini-{snapshot.chat_id}"
        previous = notes.get(note_id)
        if previous is not None:
            body = "\n" + transcript(snapshot.messages)
            previous_capture = parse_timestamp(previous.metadata.get("x-gemini-exported-at"))
            previous_messages = previous.metadata.get("x-gemini-messages")
            if previous.body == body:
                # Upgrade legacy notes even when the new snapshot contains exactly the same transcript.
                old_first = parse_timestamp(previous.metadata.get("x-gemini-first-turn-at"))
                old_last = parse_timestamp(previous.metadata.get("x-gemini-last-turn-at"))
                old_server_count = sum(
                    isinstance(message, dict) and message.get("timestamp-source") == "gemini_server"
                    for message in (previous_messages or [])
                )
                new_server_count = sum(message.timestamp_source == "gemini_server" for message in snapshot.messages)
                if snapshot.first_turn_at is not None:
                    same_dates = (snapshot.first_turn_at, snapshot.last_turn_at) == (old_first, old_last)
                    update_dates = not same_dates and (
                        not old_first or not previous_capture or snapshot.captured_at > previous_capture
                    )
                else:
                    update_dates = not old_first and new_server_count > old_server_count
                if not update_dates:
                    enriched = enrich_artifacts(enrich_response_models(previous, snapshot.messages), snapshot)
                    if enriched is not previous:
                        notes[note_id] = enriched
                        changed.add(note_id)
                    continue
            else:
                if previous_capture and snapshot.captured_at < previous_capture and previous.body.startswith(body):
                    continue
                count = len(previous_messages) if isinstance(previous_messages, list) else 0
                extends = 0 < count < len(snapshot.messages) and previous.body == (
                    "\n" + transcript(snapshot.messages[:count])
                )
                if not extends or (previous_capture and snapshot.captured_at <= previous_capture):
                    errors.append(f"{snapshot.source}: conflicting snapshot for {note_id}; kept {previous.path.name}")
                    continue
        path = previous.path if previous else new_note_path(root, snapshot, occupied)
        notes[note_id] = enrich_artifacts(prepare_note(snapshot, path, previous), snapshot)
        changed.add(note_id)
    return notes, changed


def link_label(title: str) -> str:
    return re.sub(r"([\\`*{}\[\]<>_])", r"\\\1", " ".join(title.split()))


def render_index(path: Path, lines: list[str]) -> str:
    """Render the bundle-root index, keeping its frontmatter and text outside the generated section."""
    block = f"{INDEX_START}\n\n" + "\n".join(lines) + f"\n\n{INDEX_END}"
    if path.exists():
        text = path.read_text(encoding="utf-8")
        if text.startswith("---\n"):
            metadata, _ = split_frontmatter(text)
            if str(metadata.get("okf_version", OKF_VERSION)) != OKF_VERSION:
                raise ValueError(f"{path}: incompatible OKF version")
        if INDEX_START in text or INDEX_END in text:
            if text.count(INDEX_START) != 1 or text.count(INDEX_END) != 1 or text.index(
                INDEX_END
            ) < text.index(INDEX_START):
                raise ValueError(f"{path}: malformed generated index section")
            start = text.index(INDEX_START)
            end = text.index(INDEX_END) + len(INDEX_END)
            return text[:start] + block + text[end:]
        return f"{text.rstrip()}\n\n{block}\n"
    header = frontmatter({
        "okf_version": OKF_VERSION,
        "title": "Gemini conversations",
        "description": DESCRIPTION,
    })
    return f"{header}\n{block}\n"


def bundle_files(root: Path, notes: dict[str, Note]) -> dict[Path, str]:
    # OKF and AI-XF make index files optional; only the bundle root carries one, to declare okf_version.
    directories = sorted({note.path.relative_to(root).parts[0] for note in notes.values()})
    lines = ["# Gemini conversations", "", *(f"* [{name}]({quote(name)}/)" for name in directories)]
    index = root / "index.md"
    files = {index: render_index(index, lines)}
    manifest = root / "manifest.ai-xf.yaml"
    if manifest.exists():
        metadata = yaml.safe_load(manifest.read_text(encoding="utf-8"))
        if not isinstance(metadata, dict) or metadata.get("ai-xf") != AI_XF_VERSION or not metadata.get("name"):
            raise ValueError(f"{manifest}: expected a named AI-XF {AI_XF_VERSION} bundle")
    else:
        files[manifest] = yaml.safe_dump({
            "ai-xf": AI_XF_VERSION,
            "name": "gemini-conversations",
            "description": DESCRIPTION,
            "producer": PRODUCER,
            "conformance": 1,
        }, sort_keys=False)
    return files


def write_atomic(path: Path, contents: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", newline="\n", delete=False) as file:
            temporary = Path(file.name)
            file.write(contents)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gemini-chat-export.py web-export", description=__doc__)
    parser.add_argument("archives", type=Path, nargs="+", help="Gemini browser extension JSON ZIPs")
    parser.add_argument("--output-path", type=Path, required=True, help="Destination bundle directory")
    parser.add_argument("--dry-run", action="store_true", help="Validate inputs and report changes without writing")
    args = parser.parse_args(argv)
    snapshots = []
    errors = []
    for archive in args.archives:
        chats, archive_errors = read_archive(archive)
        snapshots.extend(chats)
        errors.extend(archive_errors)

    root = args.output_path.resolve()
    if snapshots:
        try:
            lock = nullcontext() if args.dry_run else FileLock(root / ".gemini-web-export.lock", timeout=10)
            with lock:
                notes, changed = plan_notes(root, snapshots, errors)
                linked_reports = {
                    entry.get("path") for note in notes.values()
                    for entry in note.metadata.get("x-gemini-artifacts", [])
                }
                files = {
                    root / artifact.path: artifact.content for snapshot in snapshots for artifact in snapshot.artifacts
                    if artifact.path and artifact.path in linked_reports and artifact.content is not None
                }
                files.update({notes[note_id].path: notes[note_id].render(root) for note_id in sorted(changed)})
                files.update(bundle_files(root, notes))
                for path, contents in files.items():
                    if path.resolve() != path:
                        raise ValueError(f"{path}: refusing to write through a link")
                    if not args.dry_run and (not path.exists() or path.read_text(encoding="utf-8") != contents):
                        write_atomic(path, contents)
            messages = sum(len(note.metadata.get("x-gemini-messages", [])) for note in notes.values())
            print(f"{'Would write' if args.dry_run else 'Wrote'} {len(changed)} conversation notes. "
                  f"Bundle total: {len(notes)} conversations, {messages} messages.")
        except (OSError, ValueError, yaml.YAMLError, Timeout) as error:
            errors.append(str(error))
    elif not errors:
        errors.append("No conversations found in the supplied archives.")
    for error in errors:
        print(error, file=sys.stderr)
    return int(bool(errors))
