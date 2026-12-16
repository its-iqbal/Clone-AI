"""Safe in-memory upload streaming, validation, and document text extraction."""

import asyncio
from dataclasses import dataclass
import hashlib
import io
import json
from pathlib import PureWindowsPath
from typing import Any

from fastapi import UploadFile
from pypdf import PdfReader

from app.modules.knowledge.models import DocumentSourceType

_READ_CHUNK_BYTES = 65_536
_MAX_FILENAME_CHARS = 200
_MAX_JSON_DEPTH = 32
_MAX_JSON_NODES = 25_000

_EXTENSION_SOURCE_MAP: dict[str, DocumentSourceType] = {
    ".pdf": DocumentSourceType.PDF,
    ".txt": DocumentSourceType.TEXT,
    ".md": DocumentSourceType.MARKDOWN,
    ".markdown": DocumentSourceType.MARKDOWN,
    ".json": DocumentSourceType.JSON,
}

_ALLOWED_CONTENT_TYPES: dict[DocumentSourceType, frozenset[str]] = {
    DocumentSourceType.PDF: frozenset(
        {"application/pdf", "application/x-pdf", "application/octet-stream"}
    ),
    DocumentSourceType.TEXT: frozenset(
        {"text/plain", "application/octet-stream"}
    ),
    DocumentSourceType.MARKDOWN: frozenset(
        {"text/markdown", "text/x-markdown", "text/plain", "application/octet-stream"}
    ),
    DocumentSourceType.JSON: frozenset(
        {"application/json", "text/json", "text/plain", "application/octet-stream"}
    ),
}


class PayloadTooLargeError(Exception):
    """Raised when an upload or note exceeds the configured byte limit (HTTP 413)."""


class UnsupportedDocumentTypeError(Exception):
    """Raised when a file extension or declared MIME type is unsupported (HTTP 415)."""


class DocumentExtractionError(Exception):
    """Raised when a file is malformed, encrypted, empty, or exceeds safety limits."""


@dataclass(frozen=True)
class ExtractedDocumentPayload:
    """Validated in-memory extraction output ready for chunking and hashing."""

    source_type: DocumentSourceType
    original_filename: str | None
    file_size_bytes: int
    file_hash: str
    extracted_text: str


def sanitize_filename(raw_filename: str | None) -> str:
    """Strip path traversal components and unsafe control characters from filename."""
    if not raw_filename or not isinstance(raw_filename, str):
        raise DocumentExtractionError("Uploaded file must include a valid filename.")

    normalized_slashes = raw_filename.replace("/", "\\")
    basename = PureWindowsPath(normalized_slashes).name
    cleaned = "".join(
        ch for ch in basename if ord(ch) >= 32 and ord(ch) != 127 and ch != "\x00"
    ).strip()

    if not cleaned or cleaned in {".", ".."}:
        raise DocumentExtractionError("Uploaded filename is invalid.")

    if len(cleaned) > _MAX_FILENAME_CHARS:
        suffix = PureWindowsPath(cleaned).suffix[:20]
        stem_budget = max(1, _MAX_FILENAME_CHARS - len(suffix))
        cleaned = f"{cleaned[:stem_budget]}{suffix}"
    return cleaned


def detect_source_type(
    sanitized_filename: str,
    content_type: str | None = None,
) -> DocumentSourceType:
    """Resolve and validate supported DocumentSourceType from filename and MIME."""
    suffix = PureWindowsPath(sanitized_filename).suffix.lower()
    source_type = _EXTENSION_SOURCE_MAP.get(suffix)
    if source_type is None:
        raise UnsupportedDocumentTypeError(
            "Unsupported file extension. Allowed formats: .pdf, .txt, .md, .markdown, .json."
        )

    if content_type:
        base_mime = content_type.split(";", 1)[0].strip().lower()
        if base_mime and base_mime not in _ALLOWED_CONTENT_TYPES[source_type]:
            raise UnsupportedDocumentTypeError(
                f"Content-Type '{base_mime}' is incompatible with {source_type.value} uploads."
            )
    return source_type


async def read_upload_bytes_bounded(
    upload_file: UploadFile,
    *,
    max_bytes: int,
) -> bytes:
    """Stream uploaded file bytes enforcing `max_bytes` strictly without disk writes."""
    if max_bytes < 1:
        raise ValueError("max_bytes must be positive.")

    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await upload_file.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            raise PayloadTooLargeError(
                f"Uploaded file exceeds the maximum allowed size of {max_bytes} bytes."
            )
        chunks.append(chunk)

    raw_bytes = b"".join(chunks)
    if not raw_bytes:
        raise DocumentExtractionError("Uploaded file is empty.")
    return raw_bytes


def _normalize_extracted_text(raw_text: str, *, max_chars: int) -> str:
    """Normalize line endings, strip disallowed control chars, and enforce ceiling."""
    if "\x00" in raw_text:
        raise DocumentExtractionError("Text content contains invalid NUL bytes.")

    normalized_newlines = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    filtered = "".join(
        ch
        for ch in normalized_newlines
        if ch in {"\n", "\t"} or (ord(ch) >= 32 and ord(ch) != 127)
    )
    cleaned = filtered.strip()
    if not cleaned:
        raise DocumentExtractionError(
            "Document contains no usable text after normalization."
        )
    if len(cleaned) > max_chars:
        raise DocumentExtractionError(
            f"Extracted text exceeds maximum limit of {max_chars} characters."
        )
    return cleaned


def _decode_strict_utf8(raw_bytes: bytes) -> str:
    """Decode bytes strictly as UTF-8 (allowing optional UTF-8 BOM)."""
    try:
        return raw_bytes.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise DocumentExtractionError(
            "Text document must be valid UTF-8 encoded text."
        ) from exc


def _reject_nonstandard_json_constant(token: str) -> Any:
    """Reject non-standard JSON literals such as NaN and Infinity."""
    raise DocumentExtractionError(
        f"Invalid JSON numeric constant '{token}' is not permitted."
    )


def _validate_json_complexity(root: Any) -> None:
    """Bound JSON nesting depth and total node count iteratively."""
    stack: list[tuple[Any, int]] = [(root, 1)]
    node_count = 0

    while stack:
        current, depth = stack.pop()
        if depth > _MAX_JSON_DEPTH:
            raise DocumentExtractionError(
                f"JSON nesting depth exceeds maximum allowed limit ({_MAX_JSON_DEPTH})."
            )
        node_count += 1
        if node_count > _MAX_JSON_NODES:
            raise DocumentExtractionError(
                f"JSON structure exceeds maximum allowed node limit ({_MAX_JSON_NODES})."
            )
        if isinstance(current, dict):
            for val in current.values():
                stack.append((val, depth + 1))
        elif isinstance(current, list):
            for item in current:
                stack.append((item, depth + 1))


def _extract_pdf_text_sync(
    raw_bytes: bytes,
    *,
    max_pdf_pages: int,
    max_extracted_chars: int,
) -> str:
    """Extract PDF text in-memory via pypdf with page, encryption, and char bounds."""
    if b"%PDF-" not in raw_bytes[:1024]:
        raise DocumentExtractionError("File does not start with a valid PDF header.")

    try:
        reader = PdfReader(io.BytesIO(raw_bytes), strict=False)
    except Exception as exc:  # noqa: BLE001
        raise DocumentExtractionError("Unable to parse malformed PDF file.") from exc

    if getattr(reader, "is_encrypted", False):
        raise DocumentExtractionError(
            "Encrypted or password-protected PDF files are not supported."
        )

    try:
        page_count = len(reader.pages)
    except Exception as exc:  # noqa: BLE001
        raise DocumentExtractionError("Unable to read PDF page structure.") from exc

    if page_count == 0:
        raise DocumentExtractionError("PDF file contains no pages.")
    if page_count > max_pdf_pages:
        raise DocumentExtractionError(
            f"PDF exceeds maximum allowed page count of {max_pdf_pages} pages."
        )

    page_texts: list[str] = []
    cumulative_chars = 0
    for page in reader.pages:
        try:
            page_raw = page.extract_text() or ""
        except Exception as exc:  # noqa: BLE001
            raise DocumentExtractionError("Failed to extract text from PDF page.") from exc
        cleaned_page = page_raw.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not cleaned_page:
            continue
        cumulative_chars += len(cleaned_page) + 2
        if cumulative_chars > max_extracted_chars + 1000:
            raise DocumentExtractionError(
                f"Extracted PDF text exceeds maximum limit of {max_extracted_chars} characters."
            )
        page_texts.append(cleaned_page)

    if not page_texts:
        raise DocumentExtractionError(
            "PDF contains no extractable text (scanned or image-only PDFs are unsupported)."
        )

    return _normalize_extracted_text(
        "\n\n".join(page_texts),
        max_chars=max_extracted_chars,
    )


async def extract_document_from_bytes(
    *,
    raw_bytes: bytes,
    filename: str,
    content_type: str | None,
    max_pdf_pages: int,
    max_extracted_chars: int,
    extraction_timeout_seconds: float,
) -> ExtractedDocumentPayload:
    """Validate and extract normalized UTF-8 text from uploaded file bytes."""
    if not raw_bytes:
        raise DocumentExtractionError("Uploaded file is empty.")

    sanitized_name = sanitize_filename(filename)
    source_type = detect_source_type(sanitized_name, content_type=content_type)
    file_hash = hashlib.sha256(raw_bytes).hexdigest()

    if source_type == DocumentSourceType.PDF:
        try:
            extracted_text = await asyncio.wait_for(
                asyncio.to_thread(
                    _extract_pdf_text_sync,
                    raw_bytes,
                    max_pdf_pages=max_pdf_pages,
                    max_extracted_chars=max_extracted_chars,
                ),
                timeout=extraction_timeout_seconds,
            )
        except TimeoutError as exc:
            raise DocumentExtractionError(
                "PDF text extraction timed out while processing document."
            ) from exc
    elif source_type in {DocumentSourceType.TEXT, DocumentSourceType.MARKDOWN}:
        decoded = _decode_strict_utf8(raw_bytes)
        extracted_text = _normalize_extracted_text(
            decoded, max_chars=max_extracted_chars
        )
    elif source_type == DocumentSourceType.JSON:
        decoded = _decode_strict_utf8(raw_bytes)
        if "\x00" in decoded:
            raise DocumentExtractionError("JSON content contains invalid NUL bytes.")
        try:
            parsed = json.loads(
                decoded, parse_constant=_reject_nonstandard_json_constant
            )
        except DocumentExtractionError:
            raise
        except json.JSONDecodeError as exc:
            raise DocumentExtractionError("Uploaded file is not valid JSON.") from exc
        _validate_json_complexity(parsed)
        canonical_json = json.dumps(parsed, indent=2, sort_keys=True, ensure_ascii=False)
        extracted_text = _normalize_extracted_text(
            canonical_json, max_chars=max_extracted_chars
        )
    else:
        raise UnsupportedDocumentTypeError("Unsupported uploaded document type.")

    return ExtractedDocumentPayload(
        source_type=source_type,
        original_filename=sanitized_name,
        file_size_bytes=len(raw_bytes),
        file_hash=file_hash,
        extracted_text=extracted_text,
    )


def prepare_manual_note_payload(
    *,
    content: str,
    max_bytes: int,
    max_chars: int,
) -> ExtractedDocumentPayload:
    """Validate and hash manual note text into an ExtractedDocumentPayload."""
    encoded = content.encode("utf-8")
    if len(encoded) > max_bytes:
        raise PayloadTooLargeError(
            f"Manual note exceeds maximum allowed size of {max_bytes} bytes."
        )
    extracted_text = _normalize_extracted_text(content, max_chars=max_chars)
    note_hash = hashlib.sha256(
        f"manual_note:{extracted_text}".encode("utf-8")
    ).hexdigest()
    return ExtractedDocumentPayload(
        source_type=DocumentSourceType.MANUAL_NOTE,
        original_filename=None,
        file_size_bytes=len(extracted_text.encode("utf-8")),
        file_hash=note_hash,
        extracted_text=extracted_text,
    )
