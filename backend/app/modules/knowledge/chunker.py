"""Deterministic text chunking for personal knowledge ingestion."""

from pydantic import BaseModel, ConfigDict, Field


class ChunkingError(Exception):
    """Base error raised during deterministic document chunking."""


class EmptyChunkableTextError(ChunkingError):
    """Raised when normalized input produces zero non-empty text chunks."""


class ChunkLimitExceededError(ChunkingError):
    """Raised when a document produces more than the allowed chunk ceiling."""


class TextChunk(BaseModel):
    """Single deterministic chunk produced prior to embedding generation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    chunk_index: int = Field(ge=0)
    content: str = Field(min_length=1)
    token_count: int = Field(ge=1)
    char_count: int = Field(ge=1)


_SEPARATORS: tuple[str, ...] = ("\n\n", "\n", ". ", "? ", "! ", " ", "")


def estimate_token_count(text: str) -> int:
    """Deterministic lightweight token estimate without external tokenizer binaries."""
    return max(1, (len(text) + 3) // 4)


def _split_segment_recursively(
    text: str,
    *,
    chunk_size: int,
    separators: tuple[str, ...],
) -> list[str]:
    """Recursively split oversized text along natural structural boundaries."""
    stripped = text.strip()
    if not stripped:
        return []
    if len(stripped) <= chunk_size:
        return [stripped]

    separator = separators[0]
    remaining_seps = separators[1:]

    if separator == "":
        return [
            stripped[i : i + chunk_size].strip()
            for i in range(0, len(stripped), chunk_size)
            if stripped[i : i + chunk_size].strip()
        ]

    parts = stripped.split(separator)
    if len(parts) == 1:
        return _split_segment_recursively(
            stripped, chunk_size=chunk_size, separators=remaining_seps
        )

    keep_sep = separator if separator in {". ", "? ", "! "} else separator
    segments: list[str] = []
    current = ""

    for idx, part in enumerate(parts):
        piece = part
        if idx < len(parts) - 1 and keep_sep.strip():
            piece = f"{part}{keep_sep.rstrip()}"
        candidate = piece if not current else f"{current}{separator if not keep_sep.strip() else ' '}{piece}".strip()

        if len(candidate) <= chunk_size:
            current = candidate
            continue

        if current:
            segments.append(current)
            current = ""

        if len(piece) <= chunk_size:
            current = piece.strip()
        else:
            sub_pieces = _split_segment_recursively(
                piece, chunk_size=chunk_size, separators=remaining_seps
            )
            segments.extend(sub_pieces)

    if current.strip():
        segments.append(current.strip())
    return [seg for seg in segments if seg]


def _extract_overlap_tail(chunk_text: str, overlap_chars: int) -> str:
    """Take up to `overlap_chars` from the tail of `chunk_text`, aligned at whitespace."""
    if overlap_chars <= 0 or not chunk_text:
        return ""
    if len(chunk_text) <= overlap_chars:
        return chunk_text

    tail = chunk_text[-overlap_chars:]
    first_space = tail.find(" ")
    if 0 < first_space < len(tail) - 1:
        trimmed = tail[first_space + 1 :].strip()
        if trimmed:
            return trimmed
    return tail.strip()


def chunk_text_deterministically(
    text: str,
    *,
    chunk_size_chars: int = 1000,
    chunk_overlap_chars: int = 150,
    max_chunks: int = 500,
) -> list[TextChunk]:
    """Split normalized UTF-8 text deterministically with bounded overlap and count."""
    if chunk_size_chars < 50:
        raise ValueError("chunk_size_chars must be >= 50.")
    if chunk_overlap_chars < 0 or chunk_overlap_chars >= chunk_size_chars:
        raise ValueError(
            "chunk_overlap_chars must be >= 0 and strictly < chunk_size_chars."
        )
    if max_chunks < 1:
        raise ValueError("max_chunks must be >= 1.")

    cleaned = text.strip()
    if not cleaned:
        raise EmptyChunkableTextError("Cannot chunk empty document text.")

    base_segments = _split_segment_recursively(
        cleaned, chunk_size=chunk_size_chars, separators=_SEPARATORS
    )
    if not base_segments:
        raise EmptyChunkableTextError("Document produced zero non-empty text chunks.")

    merged_strings: list[str] = []
    current = ""

    for segment in base_segments:
        seg = segment.strip()
        if not seg:
            continue
        if not current:
            current = seg
            continue

        joiner = "\n\n" if "\n" in seg else " "
        candidate = f"{current}{joiner}{seg}"
        if len(candidate) <= chunk_size_chars:
            current = candidate
            continue

        merged_strings.append(current)
        if len(merged_strings) > max_chunks:
            raise ChunkLimitExceededError(
                f"Document exceeds maximum allowed limit of {max_chunks} chunks."
            )

        overlap = _extract_overlap_tail(current, chunk_overlap_chars)
        if overlap:
            overlapped = f"{overlap} {seg}".strip()
            if len(overlapped) <= chunk_size_chars:
                current = overlapped
            else:
                current = seg
        else:
            current = seg

    if current.strip():
        merged_strings.append(current.strip())

    if not merged_strings:
        raise EmptyChunkableTextError("Document produced zero non-empty text chunks.")
    if len(merged_strings) > max_chunks:
        raise ChunkLimitExceededError(
            f"Document exceeds maximum allowed limit of {max_chunks} chunks."
        )

    return [
        TextChunk(
            chunk_index=idx,
            content=chunk_content,
            token_count=estimate_token_count(chunk_content),
            char_count=len(chunk_content),
        )
        for idx, chunk_content in enumerate(merged_strings)
    ]
