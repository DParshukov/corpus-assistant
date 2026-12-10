from dataclasses import replace

from corpus_assistant.domain.models import SearchHit

RRF_RANK_OFFSET = 60


def fuse_rankings(vector_hits: list[SearchHit], text_hits: list[SearchHit]) -> list[SearchHit]:
    fused: dict[tuple[str, int], SearchHit] = {}
    for ranking in (vector_hits, text_hits):
        for rank, hit in enumerate(ranking, start=1):
            key = (hit.document_id, hit.chunk)
            score = 1 / (RRF_RANK_OFFSET + rank)
            existing = fused.get(key)
            if existing is None:
                fused[key] = replace(hit, score=score)
            else:
                fused[key] = replace(existing, score=existing.score + score, match="hybrid")

    return sorted(fused.values(), key=lambda hit: (-hit.score, hit.document_id, hit.chunk))
