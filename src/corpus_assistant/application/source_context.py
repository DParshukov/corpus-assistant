from corpus_assistant.domain.models import DocumentText

CONTEXT_LIMIT = 8000


def original_context(
    document_text: DocumentText, chunk: int, passage: str
) -> tuple[str, str] | None:
    if chunk > len(document_text.anchors):
        return None
    section, start = document_text.anchors[chunk - 1]
    text = document_text.sections[section].text
    end = start + len(passage)
    if start < 0 or text[start:end] != passage:
        return None
    before = text[max(0, start - CONTEXT_LIMIT) : start]
    after = text[end : end + CONTEXT_LIMIT]
    if start > CONTEXT_LIMIT:
        before = "…\n" + before
    if len(text) - end > CONTEXT_LIMIT:
        after += "\n…"
    return before, after


def neighbor_context(previous: str, passage: str, following: str) -> tuple[str, str]:
    def overlap(left: str, right: str) -> int:
        for size in range(min(len(left), len(right)), 0, -1):
            if left.endswith(right[:size]):
                return size
        return 0

    left_overlap = overlap(previous, passage)
    right_overlap = overlap(passage, following)
    before = previous[: len(previous) - left_overlap] if left_overlap else previous
    after = following[right_overlap:]
    return before + ("\n\n" if before and not left_overlap else ""), (
        "\n\n" if after and not right_overlap else ""
    ) + after
