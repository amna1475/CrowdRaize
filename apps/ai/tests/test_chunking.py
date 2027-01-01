"""ADVS-F02: the chunker (ADVS-T16..T19)."""

import pytest
from pydantic import ValidationError

from app.rag.chunking import _encoding, chunk_text
from tests.advs import advs_settings


def text_of(tokens: int) -> str:
    """Exactly `tokens` tokens: numbered words are not all one token, so cut the encoded text."""
    encoding = _encoding()
    text = encoding.decode(encoding.encode(" ".join(f"word{i}" for i in range(tokens)))[:tokens])
    assert len(encoding.encode(text)) == tokens
    return text


def ids(text: str) -> list[int]:
    return _encoding().encode(text)


@pytest.mark.parametrize(("tokens", "chunks"), [(500, 1), (800, 1), (801, 2)])
def test_advs_t16_number_of_chunks(tokens: int, chunks: int) -> None:
    assert len(chunk_text(text_of(tokens))) == chunks


def test_advs_t17_windows_overlap_by_100_tokens() -> None:
    text = text_of(2500)
    all_ids = ids(text)
    chunks = [ids(chunk) for chunk in chunk_text(text)]
    assert chunks == [all_ids[start : start + 800] for start in (0, 700, 1400, 2100)]
    for left, right in zip(chunks, chunks[1:], strict=False):
        assert left[-100:] == right[:100]
    assert chunks[-1][-1] == all_ids[-1]


def test_advs_t18_empty_text_and_short_tails() -> None:
    assert chunk_text("") == []
    assert chunk_text(" \n\t ") == []
    for tokens in (801, 850, 1499, 1500, 1501, 1550):
        chunks = [ids(chunk) for chunk in chunk_text(text_of(tokens))]
        assert min(map(len, chunks)) >= 100
        assert len(chunks) == (2 if tokens <= 1500 else 3)


def test_advs_t19_deterministic_and_validated_settings() -> None:
    text = text_of(1700)
    assert chunk_text(text) == chunk_text(text)
    for overlap in (800, 900):
        with pytest.raises(ValidationError, match="RAG_CHUNK_OVERLAP must be smaller"):
            advs_settings(rag_chunk_tokens=800, rag_chunk_overlap=overlap)
