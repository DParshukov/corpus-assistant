import pytest

from corpus_assistant.application.ranking import fuse_rankings
from corpus_assistant.domain.models import Passage, SearchHit


def test_fusion_combines_ranks_without_comparing_raw_scores():
    passage = Passage("Текст", "Текст")
    vector_only = SearchHit("vector", "vector.md", 1, passage, 0.99)
    overlap_vector = SearchHit("overlap", "overlap.md", 1, passage, 0.15)
    overlap_text = SearchHit("overlap", "overlap.md", 1, passage, 0.2, "text")
    text_only = SearchHit("overlap", "overlap.md", 2, passage, 0.01, "text")

    ranked = fuse_rankings([vector_only, overlap_vector], [overlap_text, text_only])

    assert [(hit.document_id, hit.chunk, hit.match) for hit in ranked] == [
        ("overlap", 1, "hybrid"),
        ("vector", 1, "vector"),
        ("overlap", 2, "text"),
    ]
    assert ranked[0].score == pytest.approx(1 / 61 + 1 / 62)
