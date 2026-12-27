"""Uploaded files and generated reports on disk, plus text extraction."""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from ..config import Settings

MAX_TEXT = 400_000
MAX_DOCX_XML = 20_000_000
_TEXT_TYPES = (
    "text/",
    "application/json",
    "application/xml",
    "application/x-yaml",
    "application/javascript",
)


def path_for(settings: Settings, attachment_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", attachment_id):
        raise ValueError("invalid attachment id")
    return settings.uploads_dir / attachment_id


def store_bytes(settings: Settings, attachment_id: str, data: bytes) -> None:
    path_for(settings, attachment_id).write_bytes(data)


def clean_filename(name: str) -> str:
    name = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "", name.replace("\\", "/").rsplit("/", 1)[-1]).strip(
        ". "
    )
    return name[-200:] or "file"


def extract_text(data: bytes, filename: str) -> tuple[str, str]:
    """Return ``(media type, text)`` judged from the content, not from the name.

    Runs in a thread. Parsers are bounded: PDFs by page count, Word files by unpacked size.
    """
    if data.startswith(b"%PDF-"):
        return "application/pdf", _pdf(data)
    if data.startswith(b"PK\x03\x04"):
        text = _docx(data)
        kind = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        return (kind, text) if text else ("application/zip", "")
    for magic, kind in (
        (b"\x89PNG\r\n", "image/png"),
        (b"\xff\xd8\xff", "image/jpeg"),
        (b"GIF8", "image/gif"),
    ):
        if data.startswith(magic):
            return kind, ""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", ""
    if b"\x00" in data[:8000]:
        return "application/octet-stream", ""
    text = data.decode("utf-8", errors="replace")
    suffix = filename.rsplit(".", 1)[-1].lower()
    kinds = {"md": "text/markdown", "csv": "text/csv", "json": "application/json"}
    return kinds.get(suffix, "text/plain"), text[:MAX_TEXT]


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        parts: list[str] = []
        size = 0
        for page in PdfReader(io.BytesIO(data)).pages[:300]:
            text = page.extract_text() or ""
            parts.append(text)
            size += len(text)
            if size > MAX_TEXT:
                break
        return "\n\n".join(parts)[:MAX_TEXT]
    except (PyPdfError, ValueError, KeyError, RecursionError, AttributeError, TypeError):
        return ""


def _docx(data: bytes) -> str:
    space = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML:
                return ""
            with archive.open(info) as handle:
                xml = handle.read(MAX_DOCX_XML + 1)
        # A DTD is never valid here and is how entity-expansion attacks start.
        if len(xml) > MAX_DOCX_XML or b"<!DOCTYPE" in xml[:2000]:
            return ""
        root = ElementTree.fromstring(xml)  # noqa: S314 - size-capped, DTDs refused above
    except (KeyError, zipfile.BadZipFile, ElementTree.ParseError, RuntimeError, OSError):
        return ""
    paragraphs = (
        "".join(t.text or "" for t in p.iter(f"{space}t")) for p in root.iter(f"{space}p")
    )
    return "\n".join(paragraphs)[:MAX_TEXT]


def is_text(media_type: str) -> bool:
    return media_type.startswith(_TEXT_TYPES)
