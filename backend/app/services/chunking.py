"""Configurable chunking with overlap. Chunks never cross page boundaries, so every chunk has one exact page for citations."""
from dataclasses import dataclass

from app.models import PageRecord

# Preferred split points, strongest first. We snap a chunk end to the best one found near the window end.
_SEPARATORS = ("\n\n", "\n", ". ", "; ", ", ", " ")


@dataclass(frozen=True)
class Chunk:
    chunk_index: int  # position within the whole document
    page_number: int
    text: str
    char_start: int  # offsets within the page text
    char_end: int


def chunk_pages(pages: list[PageRecord], chunk_size: int = 1000, overlap: int = 150) -> list[Chunk]:
    if chunk_size < 50:
        raise ValueError("chunk_size must be >= 50")
    if not 0 <= overlap < chunk_size // 2:
        raise ValueError("overlap must be >= 0 and less than half of chunk_size")
    chunks: list[Chunk] = []
    for page in pages:
        for start, end in _spans(page.text, chunk_size, overlap):
            text = page.text[start:end].strip()
            if text:
                chunks.append(Chunk(len(chunks), page.page_number, text, start, end))
    return chunks


def _spans(text: str, size: int, overlap: int) -> list[tuple[int, int]]:
    n = len(text)
    spans: list[tuple[int, int]] = []
    start = 0
    while start < n:
        end = min(start + size, n)
        if end < n:
            end = _snap(text, start, end, size)
        spans.append((start, end))
        if end >= n:
            break
        nxt = end - overlap
        # start the next chunk at a word boundary and always make forward progress
        while nxt < end and nxt > start and not text[nxt - 1].isspace():
            nxt += 1
        start = nxt if nxt > start else end
    return spans


def _snap(text: str, start: int, end: int, size: int) -> int:
    """Move `end` back to the nicest separator within the last 25% of the window."""
    floor = start + int(size * 0.75)
    for sep in _SEPARATORS:
        idx = text.rfind(sep, floor, end)
        if idx != -1:
            return idx + len(sep)
    return end
