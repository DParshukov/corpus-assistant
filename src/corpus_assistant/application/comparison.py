import re

from corpus_assistant.domain.models import Answer, Comparison

NUMBER = re.compile(r"\b\d+(?:[.,]\d+)?\b")
UNIT = re.compile(r"\s+(?:час(?:а|ов)?|минут(?:а|ы)?|день|дня|дней|рублей|рубля|рубль)\b")


def compare_answers(left: Answer, right: Answer) -> Comparison:
    if left.status != "answered" or right.status != "answered":
        if left.status == right.status:
            return Comparison(
                left,
                right,
                "insufficient_context",
                "Ни в одном документе не найдено достаточно сведений.",
            )
        missing = "В первом" if left.status != "answered" else "Во втором"
        return Comparison(
            left, right, "partial", f"{missing} документе недостаточно сведений для сравнения."
        )

    first, second = [
        re.sub(r" \[\d+\]$", "", answer.text, flags=re.MULTILINE) for answer in (left, right)
    ]
    summary = "Формулировки ответов различаются. Сверьте условия по источникам."
    if first == second:
        summary = "Тексты ответов совпадают."
    elif NUMBER.sub("#", first) == NUMBER.sub("#", second):
        a, b = list(NUMBER.finditer(first)), list(NUMBER.finditer(second))
        if len(a) == len(b) == 1:
            unit = UNIT.match(first, a[0].end())
            suffix = unit.group() if unit else ""
            summary = (
                f"В первом документе — {a[0].group()}{suffix}, во втором — {b[0].group()}{suffix}."
            )
    return Comparison(left, right, "complete", summary)
