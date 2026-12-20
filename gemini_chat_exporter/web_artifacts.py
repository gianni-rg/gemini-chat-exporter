"""Validate inert rendered reports embedded in browser extension archives."""

import hashlib
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urlsplit
from zipfile import ZipFile


SAFE_TAGS = frozenset(
    "a b blockquote br caption code dd del div dl dt em h1 h2 h3 h4 h5 h6 hr i li main ol p pre s span "
    "strong sub sup table tbody td th thead tr ul".split()
)
REPORT_HEADER = (
    '<!doctype html>\n<html><head><meta charset="utf-8">'
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; base-uri \'none\'; '
    'form-action \'none\'"><title>'
)


class ReportBodyValidator(HTMLParser):
    def handle_starttag(self, tag, attrs):
        if tag not in SAFE_TAGS:
            raise ValueError(f"unexpected report element {tag}")
        if attrs and (
            tag != "a" or len(attrs) != 1 or attrs[0][0] != "href"
            or urlsplit(attrs[0][1] or "").scheme not in {"https", "http"}
        ):
            raise ValueError(f"unexpected report attribute on {tag}")

    def handle_endtag(self, tag):
        if tag not in SAFE_TAGS:
            raise ValueError(f"unexpected closing report element {tag}")

    def handle_decl(self, decl):
        raise ValueError("unexpected declaration in report")


@dataclass(frozen=True)
class Artifact:
    title: str
    kind: str
    response_id: str | None
    path: str | None = None
    content: str | None = None

    def metadata(self) -> dict:
        entry = {"title": self.title, "kind": self.kind, "status": "captured" if self.path else "unavailable"}
        if self.path:
            entry["path"] = self.path
        if self.response_id:
            entry["response-id"] = self.response_id
        return entry


def read_artifacts(archive: ZipFile, data: object, chat_id: str, source: str) -> tuple[tuple[Artifact, ...], list[str]]:
    if data is None:
        return (), []
    if not isinstance(data, list):
        return (), [f"{source}: expected an artifact list"]
    artifacts = []
    errors = []
    for entry in data:
        if not isinstance(entry, dict) or not isinstance(entry.get("title"), str) or not entry["title"].strip():
            errors.append(f"{source}: invalid artifact metadata")
            continue
        title = entry["title"]
        kind = entry.get("kind") if entry.get("kind") in ("canvas", "deep_research") else "canvas"
        response_id = entry.get("response_id")
        artifact = Artifact(title, kind, response_id if isinstance(response_id, str) else None)
        if entry.get("status") == "captured":
            try:
                report_id = entry.get("id")
                if not isinstance(report_id, str) or not re.fullmatch(r"[a-f0-9]{64}", report_id):
                    raise ValueError("invalid report digest")
                path = f"assets/artifacts/{chat_id}/{report_id}.html"
                if entry.get("path") != path or entry.get("media_type") != "text/html":
                    raise ValueError("invalid report path or media type")
                if archive.getinfo(path).file_size > 12_000_000:
                    raise ValueError("report exceeds the supported size")
                content = archive.read(path)
                if hashlib.sha256(content).hexdigest() != report_id:
                    raise ValueError("report digest does not match")
                html = content.decode("utf-8")
                preamble, separator, body = html.partition("</title></head><body>")
                if (
                    not separator or not preamble.startswith(REPORT_HEADER) or "<" in preamble[len(REPORT_HEADER):]
                    or not body.endswith("</body></html>\n")
                ):
                    raise ValueError("invalid report HTML envelope")
                validator = ReportBodyValidator()
                validator.feed(body.removesuffix("</body></html>\n"))
                validator.close()
                artifact = Artifact(artifact.title, artifact.kind, artifact.response_id, path, html)
            except (KeyError, OSError, ValueError) as error:
                errors.append(f"{source}: {title}: {error}")
        artifacts.append(artifact)
    return tuple(artifacts), errors
