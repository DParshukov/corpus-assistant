import json
import re
from dataclasses import replace
from math import ceil
from urllib.error import URLError
from urllib.request import Request, urlopen

from corpus_assistant.domain.errors import ModelUnavailable
from corpus_assistant.domain.models import Answer, Citation, SearchHit
from corpus_assistant.infrastructure.local_models import SENTENCE_BOUNDARY, keywords


def filter_weak_text_hits(query: str, hits: list[SearchHit]) -> list[SearchHit]:
    terms = keywords(query)
    matches = [len(terms & keywords(hit.passage.text)) for hit in hits]
    best = max(matches, default=0)
    if best < 2:
        return hits
    minimum = ceil(0.75 * best)
    return [hit for hit, count in zip(hits, matches, strict=True) if count >= minimum]


def rank_locally(query: str, hits: list[SearchHit]) -> list[SearchHit]:
    terms = keywords(query)

    def score(hit):
        best = 0.0
        for line in SENTENCE_BOUNDARY.split(hit.passage.text):
            words = keywords(line)
            overlap = len(terms & words)
            best = max(best, overlap / max(1, len(terms)) + 0.2 * overlap / max(1, len(words)))
        return best

    return sorted(hits, key=score, reverse=True)


class CohereReranker:
    def __init__(self, key, model):
        self.key = key
        self.model = model

    def __call__(self, query, hits):
        body = {
            "model": self.model,
            "query": query,
            "documents": [h.passage.text for h in hits],
            "top_n": len(hits),
        }
        request = Request(
            "https://api.cohere.com/v2/rerank",
            data=json.dumps(body).encode(),
            headers={
                "Authorization": "Bearer " + self.key.get_secret_value(),
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=20) as response:
                indices = [row["index"] for row in json.load(response)["results"]]
            if sorted(indices) != list(range(len(hits))):
                raise ValueError("Invalid ranking")
            return [hits[i] for i in indices]
        except (URLError, TimeoutError, KeyError, ValueError, TypeError) as error:
            raise ModelUnavailable(
                "Ошибка повторного ранжирования. Попробуйте отключить его."
            ) from error


def rank_candidates(query, hits, ranker):
    numbered = [replace(hit, initial_rank=i) for i, hit in enumerate(hits, 1)]
    return ranker(query, numbered) if len(numbered) > 1 else numbered


class LocalCritic:
    def relevant(self, question: str, sources: list[Citation]) -> list[Citation]:
        terms = keywords(question)
        return [s for s in sources if len(terms & keywords(s.excerpt)) / max(1, len(terms)) >= 0.3]

    def supported(self, question: str, answer: Answer) -> bool:
        sources = {s.number: s.excerpt for s in answer.sources}
        for line in answer.text.splitlines():
            match = re.fullmatch(r"(.+) \[(\d+)\]", line)
            if not match or int(match[2]) not in sources:
                return False
            claim = match[1]
            terms = keywords(claim)
            query = keywords(question)

            def fits(sentence):
                if not query & keywords(sentence):
                    return False
                numbers = re.findall(r"\d+(?:[.,]\d+)?", claim)
                evidence = re.findall(r"\d+(?:[.,]\d+)?", sentence)
                if not set(numbers).issubset(evidence):
                    return False
                if bool(re.search(r"\bне\b", claim, re.I)) != bool(
                    re.search(r"\bне\b", sentence, re.I)
                ):
                    return False
                return len(terms & keywords(sentence)) / max(1, len(terms)) >= 0.6

            if not any(
                fits(sentence) for sentence in SENTENCE_BOUNDARY.split(sources[int(match[2])])
            ):
                return False
        return bool(answer.text)
