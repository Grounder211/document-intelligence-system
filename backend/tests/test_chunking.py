import pytest

from app.models import PageRecord
from app.services.chunking import chunk_pages


def pages(*texts):
    return [PageRecord(i + 1, t, "plain") for i, t in enumerate(texts)]


def test_short_page_is_one_chunk_with_metadata():
    [c] = chunk_pages(pages("Invoice INV-1 total 100"), 1000, 100)
    assert (c.chunk_index, c.page_number, c.char_start, c.char_end) == (0, 1, 0, 23)


def test_chunks_respect_size_and_cover_all_text():
    text = " ".join(f"word{i}" for i in range(600))
    chunks = chunk_pages(pages(text), 200, 40)
    assert all(len(c.text) <= 200 for c in chunks) and len(chunks) > 5
    assert chunks[0].char_start == 0 and chunks[-1].char_end == len(text)
    for a, b in zip(chunks, chunks[1:]):  # no gaps; neighbours overlap
        assert b.char_start <= a.char_end


def test_overlap_repeats_text_across_boundary():
    text = " ".join(f"w{i:03d}" for i in range(200))
    a, b = chunk_pages(pages(text), 600, 100)[:2]
    shared = set(a.text.split()) & set(b.text.split())
    assert 5 <= len(shared) <= 30


def test_no_words_are_split():
    text = " ".join(f"token{i}" for i in range(400))
    vocab = set(text.split())
    for c in chunk_pages(pages(text), 150, 30):
        assert set(c.text.split()) <= vocab


def test_prefers_paragraph_and_line_boundaries():
    text = ("Line about alpha. " * 8).strip() + "\n\n" + ("Line about beta. " * 8).strip()
    first = chunk_pages(pages(text), 160, 20)[0]
    assert first.text.endswith("alpha.")  # snapped to the paragraph break, not mid-sentence


def test_chunks_never_cross_pages_and_index_is_global():
    chunks = chunk_pages(pages("a " * 300, "b " * 300), 200, 20)
    assert {c.page_number for c in chunks} == {1, 2}
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert all(set(c.text.split()) == {"a"} for c in chunks if c.page_number == 1)


def test_unbroken_text_still_terminates():
    chunks = chunk_pages(pages("x" * 5000), 500, 100)
    assert len(chunks) >= 10 and chunks[-1].char_end == 5000


def test_blank_pages_produce_no_chunks():
    assert chunk_pages(pages("   \n  "), 200, 20) == []


@pytest.mark.parametrize("size,overlap", [(10, 0), (200, 100), (200, -1)])
def test_invalid_config_rejected(size, overlap):
    with pytest.raises(ValueError):
        chunk_pages(pages("hello"), size, overlap)
