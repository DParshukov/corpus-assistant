import re
from collections import Counter
from hashlib import blake2b
from math import ceil

from snowballstemmer import stemmer

from corpus_assistant.domain.models import Citation, DraftClaim

TOKEN_PATTERN = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)
SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+|\n+")
STOP_WORDS = set(
    """
а без был была были было бы в вам все где да для до его если еще есть же за и из
или им их к как какая какие какой кем когда кого которая который кто ли мне можно
мы на надо нам нас не него нет ни но о об один она они оно от по под при про с
со свой так такая такой там те тем то того тоже только том у уже что чтобы чья
это этой этот я сколько нужно куда могу можете расскажи узнать
a an and are as at be by can do for from how i in is it of on or that the to what
when where which who with you
""".split()
)


def keywords(text: str) -> set[str]:
    tokens = {
        token
        for token in TOKEN_PATTERN.findall(text.casefold().replace("ё", "е"))
        if token not in STOP_WORDS and (len(token) > 1 or token.isdecimal())
    }
    russian = [token for token in tokens if "а" <= token[0] <= "я"]
    english = [token for token in tokens if "a" <= token[0] <= "z"]
    numbers = {token for token in tokens if token[0].isdecimal()}
    return (
        numbers
        | set(stemmer("russian").stemWords(russian))
        | set(stemmer("english").stemWords(english))
    )


class LexicalEmbeddings:
    dimensions = 1024

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]

    def embed_query(self, query: str) -> list[float]:
        buckets = Counter(
            int.from_bytes(blake2b(token.encode(), digest_size=8).digest()) % self.dimensions
            for token in keywords(query)
        )
        return [float(buckets[index]) for index in range(self.dimensions)]


class ExtractiveAnswerModel:
    def draft(self, question: str, sources: list[Citation]) -> list[DraftClaim]:
        terms = keywords(question)
        minimum_matches = max(1, ceil(len(terms) * 0.6))
        candidates: list[tuple[int, float, DraftClaim]] = []
        seen: set[str] = set()
        for source in sources:
            for part in SENTENCE_BOUNDARY.split(source.excerpt):
                quote = part.strip()
                if len(quote) < 12 or quote.startswith("#") or quote in seen:
                    continue
                sentence_terms = keywords(quote)
                matches = len(terms & sentence_terms)
                if matches >= minimum_matches:
                    candidates.append(
                        (
                            matches,
                            matches / len(sentence_terms),
                            DraftClaim(quote, source.number, quote),
                        )
                    )
                    seen.add(quote)

        candidates.sort(key=lambda candidate: candidate[:2], reverse=True)
        if not candidates:
            return []
        best_overlap = candidates[0][0]
        return [claim for matches, _, claim in candidates[:3] if matches == best_overlap]
