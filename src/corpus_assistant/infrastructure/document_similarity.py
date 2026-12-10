from collections import Counter

from corpus_assistant.application.ports import DocumentRepository
from corpus_assistant.domain.models import Passage, SimilarDocument
from corpus_assistant.infrastructure.local_models import STOP_WORDS, TOKEN_PATTERN, keywords


class DocumentSimilarity:
    def __init__(self, repository: DocumentRepository) -> None:
        self.repository = repository

    def find(self, passages: list[Passage]) -> list[SimilarDocument]:
        # Sample across long documents so boilerplate at the top doesn't dominate the comparison.
        indices = sorted({part * (len(passages) - 1) // 3 for part in range(4)})
        best: dict[str, SimilarDocument] = {}
        for index in indices:
            excerpt = passages[index].text
            terms = keywords(excerpt)
            if len(terms) < 3:
                continue
            words = Counter(
                word
                for word in TOKEN_PATTERN.findall(excerpt.casefold())
                if word not in STOP_WORDS and len(word) >= 3
            )
            query = " ".join(word for word, _ in words.most_common(24))
            for hit in self.repository.search_text(query, limit=24):
                other_terms = keywords(hit.passage.text)
                shared = len(terms & other_terms)
                score = shared / len(terms | other_terms)
                if shared < 3 or score < 0.30:
                    continue
                previous = best.get(hit.document_id)
                if previous is None or score > previous.score:
                    best[hit.document_id] = SimilarDocument(
                        hit.document_id,
                        hit.filename,
                        hit.revision,
                        score,
                        excerpt[:750],
                        hit.passage.text[:750],
                    )
        return sorted(
            best.values(), key=lambda item: (-item.score, item.filename, item.document_id)
        )[:3]
