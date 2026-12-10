import re
from collections import Counter

from langchain_core.runnables import RunnableLambda

from corpus_assistant.infrastructure.local_models import (
    SENTENCE_BOUNDARY,
    STOP_WORDS,
    TOKEN_PATTERN,
)

CATEGORIES = [
    ("Кадровые процессы", "Отдел кадров", r"отпуск|наставник|кадров|адаптац"),
    ("Поддержка и доступ", "IT-служба", r"инцидент|vpn|ноутбук|поддержк"),
    ("Закупки", "Отдел закупок", r"закуп|лиценз"),
    ("Финансы", "Бухгалтерия", r"бухгалтер|командиров|расход"),
    ("Архив", "Архив", r"архив|хранени"),
    ("Офис", "Администрация офиса", r"пропуск|переговорн|бронирован"),
]
DEADLINE = re.compile(
    r"\b(?:\d{1,2}[./]\d{1,2}[./]\d{2,4}|\d{1,2}:\d{2}|"
    r"\d{4}-\d{2}-\d{2}|(?:\d+|один|два|двух|три|четыре|пять|пяти|десять)"
    r"(?:\s+(?:рабоч\w*|календарн\w*))?\s+(?:минут\w*|час\w*|день|дня|дней|лет|месяц\w*))\b",
    re.I,
)


def analyze(text: str) -> dict:
    sentences = list(
        dict.fromkeys(
            line.strip()
            for line in SENTENCE_BOUNDARY.split(text)
            if len(line.strip()) >= 12 and not line.startswith("#")
        )
    )
    sample = text[:30000].casefold()
    category, department = "Общие документы", "Не определено"
    scores = [(len(re.findall(pattern, sample)), name, team) for name, team, pattern in CATEGORIES]
    count, name, team = max(scores)
    if count:
        category, department = name, team
    words = Counter(
        word
        for word in TOKEN_PATTERN.findall(sample)
        if len(word) >= 3 and word not in STOP_WORDS and not word.isdecimal()
    )
    deadlines = list(dict.fromkeys(match.group() for match in DEADLINE.finditer(text)))[:12]
    questions = []
    for line in sentences:
        if len(line) > 180:
            continue
        if DEADLINE.search(line):
            question = (
                "Какой срок указан в правиле «" + DEADLINE.sub("…", line.rstrip(".!?")) + "»?"
            )
            if " за " in line and "дней" in line:
                question = "За сколько дней " + line.split(" за ")[0].lower() + "?"
            elif " за " in line and "час" in line:
                question = "За сколько часов " + line.split(" за ")[0].lower() + "?"
        else:
            question = "Верно ли, что " + line[0].lower() + line[1:].rstrip(".?!") + "?"
        questions.append(question)
        if len(questions) == 3:
            break
    return {
        "category": category,
        "department": department,
        "summary": " ".join(sentences[:2])[:500] or text[:500],
        "keywords": [word for word, _ in words.most_common(7)],
        "deadlines": deadlines,
        "questions": questions,
    }


analysis_chain = RunnableLambda(analyze)
