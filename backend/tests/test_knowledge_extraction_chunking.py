"""Tests for safe upload streaming, file extraction, validation, and deterministic chunking."""

import io
import json
from typing import Any

from fastapi import UploadFile
from pypdf import PdfWriter
import pytest

from app.modules.knowledge.chunker import (
    ChunkLimitExceededError,
    EmptyChunkableTextError,
    chunk_text_deterministically,
)
from app.modules.knowledge.extractors import (
    DocumentExtractionError,
    PayloadTooLargeError,
    UnsupportedDocumentTypeError,
    extract_document_from_bytes,
    prepare_manual_note_payload,
    read_upload_bytes_bounded,
    sanitize_filename,
)
from app.modules.knowledge.models import DocumentSourceType


def _build_pdf_bytes(pages_text: list[str], *, encrypt_password: str | None = None) -> bytes:
    """Create a valid PDF in memory (optionally with real Helvetica text or encryption)."""
    writer = PdfWriter()
    for text in pages_text:
        page = writer.add_blank_page(width=612, height=792)
        if text:
            # Add minimal valid PDF content stream drawing Helvetica text without external fonts.
            escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream_data = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
            from pypdf.generic import DictionaryObject, NameObject, StreamObject

            font_dict = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
            font_ref = writer._add_object(font_dict)
            resources = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
            )
            page[NameObject("/Resources")] = resources
            content_stream = StreamObject()
            content_stream._data = stream_data
            content_ref = writer._add_object(content_stream)
            page[NameObject("/Contents")] = content_ref

    if encrypt_password:
        writer.encrypt(encrypt_password)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_sanitize_filename_strips_paths_and_controls() -> None:
    """Path traversal components and control characters are safely stripped."""
    assert sanitize_filename("../../etc/passwd.txt") == "passwd.txt"
    assert sanitize_filename(r"C:\secret\docs\notes\x00.md".replace("\\x00", "\x00")) == "notes.md"

    with pytest.raises(DocumentExtractionError):
        sanitize_filename("")
    with pytest.raises(DocumentExtractionError):
        sanitize_filename("..")


async def test_streaming_upload_size_limit_enforces_5mb_without_content_length() -> None:
    """Streaming upload reader aborts cleanly above max_bytes even with unknown length."""
    five_mb = 5 * 1024 * 1024
    ok_upload = UploadFile(file=io.BytesIO(b"a" * 1024), filename="small.txt")
    data = await read_upload_bytes_bounded(ok_upload, max_bytes=five_mb)
    assert len(data) == 1024

    oversized_upload = UploadFile(file=io.BytesIO(b"x" * (five_mb + 1)), filename="big.txt")
    with pytest.raises(PayloadTooLargeError):
        await read_upload_bytes_bounded(oversized_upload, max_bytes=five_mb)

    empty_upload = UploadFile(file=io.BytesIO(b""), filename="empty.txt")
    with pytest.raises(DocumentExtractionError):
        await read_upload_bytes_bounded(empty_upload, max_bytes=five_mb)


async def test_extract_txt_markdown_json_and_pdf_success() -> None:
    """TXT, Markdown, JSON, and PDF inputs extract deterministically into normalized UTF-8."""
    txt = await extract_document_from_bytes(
        raw_bytes="\ufeffHello IQBAL AI\r\nLine 2".encode("utf-8"),
        filename="readme.txt",
        content_type="text/plain",
        max_pdf_pages=200,
        max_extracted_chars=1_000_000,
        extraction_timeout_seconds=15.0,
    )
    assert txt.source_type == DocumentSourceType.TEXT
    assert txt.extracted_text == "Hello IQBAL AI\nLine 2"

    md = await extract_document_from_bytes(
        raw_bytes=b"# Heading\n\n- Point A\n- Point B",
        filename="arch.md",
        content_type="text/markdown",
        max_pdf_pages=200,
        max_extracted_chars=1_000_000,
        extraction_timeout_seconds=15.0,
    )
    assert md.source_type == DocumentSourceType.MARKDOWN
    assert "# Heading" in md.extracted_text

    parsed_json = await extract_document_from_bytes(
        raw_bytes=json.dumps({"z": 1, "a": {"nested": "value"}}).encode("utf-8"),
        filename="profile.json",
        content_type="application/json",
        max_pdf_pages=200,
        max_extracted_chars=1_000_000,
        extraction_timeout_seconds=15.0,
    )
    assert parsed_json.source_type == DocumentSourceType.JSON
    assert parsed_json.extracted_text.index('"a"') < parsed_json.extracted_text.index('"z"')

    pdf_bytes = _build_pdf_bytes(["Iqbal Phase 2 RAG Summary", "Page Two Content"])
    pdf_res = await extract_document_from_bytes(
        raw_bytes=pdf_bytes,
        filename="summary.pdf",
        content_type="application/pdf",
        max_pdf_pages=200,
        max_extracted_chars=1_000_000,
        extraction_timeout_seconds=15.0,
    )
    assert pdf_res.source_type == DocumentSourceType.PDF
    assert "Iqbal Phase 2 RAG Summary" in pdf_res.extracted_text
    assert "Page Two Content" in pdf_res.extracted_text


async def test_rejects_unsupported_malformed_encrypted_and_oversized_extractions() -> None:
    """Unsupported formats, invalid UTF-8, deep JSON, encrypted/blank/large PDFs are rejected."""
    with pytest.raises(UnsupportedDocumentTypeError):
        await extract_document_from_bytes(
            raw_bytes=b"<script>alert(1)</script>",
            filename="evil.html",
            content_type="text/html",
            max_pdf_pages=200,
            max_extracted_chars=1_000_000,
            extraction_timeout_seconds=15.0,
        )

    with pytest.raises(UnsupportedDocumentTypeError):
        await extract_document_from_bytes(
            raw_bytes=b"plain text",
            filename="notes.txt",
            content_type="image/png",
            max_pdf_pages=200,
            max_extracted_chars=1_000_000,
            extraction_timeout_seconds=15.0,
        )

    # Invalid UTF-8 bytes
    with pytest.raises(DocumentExtractionError):
        await extract_document_from_bytes(
            raw_bytes=b"\xff\xfe\xfd",
            filename="bad.txt",
            content_type="text/plain",
            max_pdf_pages=200,
            max_extracted_chars=1_000_000,
            extraction_timeout_seconds=15.0,
        )

    # NUL byte injection in TXT
    with pytest.raises(DocumentExtractionError):
        await extract_document_from_bytes(
            raw_bytes=b"hello\x00world",
            filename="nul.txt",
            content_type="text/plain",
            max_pdf_pages=200,
            max_extracted_chars=1_000_000,
            extraction_timeout_seconds=15.0,
        )

    # Invalid JSON & NaN rejection & excessive depth
    with pytest.raises(DocumentExtractionError):
        await extract_document_from_bytes(
            raw_bytes=b"{not-json",
            filename="bad.json",
            content_type="application/json",
            max_pdf_pages=200,
            max_extracted_chars=1_000_000,
            extraction_timeout_seconds=15.0,
        )
    with pytest.raises(DocumentExtractionError):
        await extract_document_from_bytes(
            raw_bytes=b'{"x": NaN}',
            filename="nan.json",
            content_type="application/json",
            max_pdf_pages=200,
            max_extracted_chars=1_000_000,
            extraction_timeout_seconds=15.0,
        )
    deep: Any = "leaf"
    for _ in range(40):
        deep = [deep]
    with pytest.raises(DocumentExtractionError):
        await extract_document_from_bytes(
            raw_bytes=json.dumps(deep).encode("utf-8"),
            filename="deep.json",
            content_type="application/json",
            max_pdf_pages=200,
            max_extracted_chars=1_000_000,
            extraction_timeout_seconds=15.0,
        )

    # Fake PDF header
    with pytest.raises(DocumentExtractionError):
        await extract_document_from_bytes(
            raw_bytes=b"Not a real PDF file",
            filename="spoof.pdf",
            content_type="application/pdf",
            max_pdf_pages=200,
            max_extracted_chars=1_000_000,
            extraction_timeout_seconds=15.0,
        )

    # Encrypted PDF
    encrypted_pdf = _build_pdf_bytes(["Secret"], encrypt_password="secret-password")
    with pytest.raises(DocumentExtractionError, match="Encrypted"):
        await extract_document_from_bytes(
            raw_bytes=encrypted_pdf,
            filename="locked.pdf",
            content_type="application/pdf",
            max_pdf_pages=200,
            max_extracted_chars=1_000_000,
            extraction_timeout_seconds=15.0,
        )

    # Empty / scanned PDF (blank page with no text)
    blank_pdf = _build_pdf_bytes([""])
    with pytest.raises(DocumentExtractionError, match="no extractable text"):
        await extract_document_from_bytes(
            raw_bytes=blank_pdf,
            filename="scan.pdf",
            content_type="application/pdf",
            max_pdf_pages=200,
            max_extracted_chars=1_000_000,
            extraction_timeout_seconds=15.0,
        )

    # Max PDF page limit exceeded
    many_pages_pdf = _build_pdf_bytes(["p1", "p2", "p3"])
    with pytest.raises(DocumentExtractionError, match="page count"):
        await extract_document_from_bytes(
            raw_bytes=many_pages_pdf,
            filename="three.pdf",
            content_type="application/pdf",
            max_pdf_pages=2,
            max_extracted_chars=1_000_000,
            extraction_timeout_seconds=15.0,
        )

    # Extracted character ceiling
    with pytest.raises(DocumentExtractionError, match="maximum limit"):
        await extract_document_from_bytes(
            raw_bytes=b"A" * 500,
            filename="long.txt",
            content_type="text/plain",
            max_pdf_pages=200,
            max_extracted_chars=100,
            extraction_timeout_seconds=15.0,
        )


def test_prepare_manual_note_payload_bounds_and_hash() -> None:
    """Manual note validation enforces byte/char ceilings and deterministic hash."""
    note = prepare_manual_note_payload(
        content="Line 1\r\nLine 2  ",
        max_bytes=1024,
        max_chars=1000,
    )
    assert note.source_type == DocumentSourceType.MANUAL_NOTE
    assert note.original_filename is None
    assert note.extracted_text == "Line 1\nLine 2"

    with pytest.raises(PayloadTooLargeError):
        prepare_manual_note_payload(content="x" * 200, max_bytes=100, max_chars=1000)


def test_deterministic_chunking_overlap_and_max_chunk_limits() -> None:
    """Chunking is deterministic, preserves overlap, respects chunk size, and caps total count."""
    paragraphs = [
        " ".join(f"word{p}_{i}" for i in range(60))
        for p in range(12)
    ]
    sample_text = "\n\n".join(paragraphs)

    first = chunk_text_deterministically(
        sample_text, chunk_size_chars=1000, chunk_overlap_chars=150, max_chunks=500
    )
    second = chunk_text_deterministically(
        sample_text, chunk_size_chars=1000, chunk_overlap_chars=150, max_chunks=500
    )
    assert first == second
    assert len(first) >= 3
    assert [c.chunk_index for c in first] == list(range(len(first)))
    assert all(1 <= c.char_count <= 1000 for c in first)
    assert all(c.token_count >= 1 for c in first)

    # Verify non-empty overlap exists across adjacent chunks
    tail_words = first[0].content.split()[-5:]
    assert any(w in first[1].content for w in tail_words)

    with pytest.raises(EmptyChunkableTextError):
        chunk_text_deterministically("   \n\n  ")

    with pytest.raises(ChunkLimitExceededError):
        chunk_text_deterministically(
            sample_text, chunk_size_chars=200, chunk_overlap_chars=20, max_chunks=2
        )
