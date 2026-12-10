import re
from collections import Counter

from corpus_assistant.infrastructure.local_models import SENTENCE_BOUNDARY, keywords

ENTITIES = {
    "Отпуск": r"отпуск\w*",
    "Руководитель": r"руководител\w*",
    "Отдел кадров": r"отдел\w* кадров",
    "Сотрудник": r"сотрудник\w*",
    "Наставник": r"наставник\w*",
    "Ноутбук": r"ноутбук\w*",
    "IT-служба": r"(?:it|ит)[- ]служб\w*",
    "Служба поддержки": r"поддержк\w*",
    "VPN": r"vpn",
    "Двухфакторная аутентификация": r"двухфакторн\w+ аутентификац\w*",
    "Переговорная": r"переговорн\w*",
    "Офис": r"офис\w*",
    "Пропуск": r"пропуск\w*",
    "Администратор": r"администратор\w*",
    "Командировка": r"командировк\w*",
    "Бухгалтерия": r"бухгалтер\w*",
    "Отчёт": r"отч[её]т\w*",
    "Заявка": r"заявк\w*",
    "Архив": r"архив\w*",
    "Договор": r"договор\w*",
    "Лицензия": r"лицензи\w*",
    "Отдел закупок": r"отдел\w* закупок",
    "Инцидент": r"инцидент\w*",
}
PATTERNS = {
    name: re.compile(r"\b(?:" + pattern + r")\b", re.I) for name, pattern in ENTITIES.items()
}
PROPER = re.compile(r"«([^»\n]{2,55})»|\b[A-ZА-Я]{2,12}\d*\b|\b[A-ZА-Я]\d+\b")


def entities(text):
    names = [name for name, pattern in PATTERNS.items() if pattern.search(text)]
    for match in PROPER.finditer(text):
        value = match[1] or match[0]
        if value not in names and value not in ("IT", "ИТ"):
            names.append(value)
    return names


def extract_edges(passages, facts=()):
    edges = {}
    for ordinal, text in enumerate(passages, 1):
        for fact in facts[:12]:
            fields = [fact[key].strip() for key in ("subject", "relation", "object")]
            quote = fact["quote"].strip()
            if (
                12 <= len(quote) <= 500
                and quote in text
                and all(0 < len(field) <= 60 for field in fields)
                and all(fields[i].casefold() in quote.casefold() for i in (0, 2))
            ):
                edges.setdefault(tuple(fields), {"chunk": ordinal, "quote": quote})
        for sentence in SENTENCE_BOUNDARY.split(text):
            sentence = sentence.strip().strip("# ")
            names = entities(sentence)[:8]
            if not names:
                words = re.findall(r"\b[а-яa-z]{5,}\b", sentence.lower())
                names = list(dict.fromkeys(word for word in words if keywords(word)))[:2]
            positive = not re.search(r"\b(?:не|нельзя|запрещено)\b", sentence, re.I)
            for name in names:
                edges.setdefault(
                    ("", "упоминает", name), {"chunk": ordinal, "quote": sentence[:500]}
                )
            for i, first in enumerate(names):
                for second in names[i + 1 :]:
                    left, right = sorted((first, second))
                    relation = "упомянуты вместе"
                    if (
                        positive
                        and "Отпуск" in (left, right)
                        and re.search(r"\bсогласу(?:ет|ют)\b", sentence, re.I)
                    ):
                        actor = next(
                            (n for n in (left, right) if n in ("Руководитель", "Отдел кадров")),
                            None,
                        )
                        if actor:
                            left, relation, right = actor, "согласует", "Отпуск"
                    if (
                        positive
                        and {left, right} == {"IT-служба", "Ноутбук"}
                        and re.search("выда[её]т", sentence, re.I)
                    ):
                        left, relation, right = "IT-служба", "выдаёт", "Ноутбук"
                    edges.setdefault(
                        (left, relation, right), {"chunk": ordinal, "quote": sentence[:500]}
                    )
            if len(edges) >= 500:
                break
        if len(edges) >= 500:
            break
    return [{"from": a, "relation": rel, "to": b, **proof} for (a, rel, b), proof in edges.items()]


def graph_scores(query, edges):
    terms = keywords(query)
    matches = {
        node
        for edge in edges
        for node in (edge["from"], edge["to"])
        if node and (terms & keywords(node))
    }
    neighbors = set()
    for edge in edges:
        if edge["from"] and {edge["from"], edge["to"]} & matches:
            neighbors.update([edge["from"], edge["to"]])
    scores = Counter()
    for edge in edges:
        nodes = {edge["from"], edge["to"]} - {""}
        direct = len(nodes & matches)
        if direct or nodes & neighbors:
            score = 3 * direct + len(terms & keywords(edge["quote"])) + bool(edge["from"])
            key = (edge["document_id"], edge["chunk"])
            scores[key] = max(scores[key], score)
    return scores
