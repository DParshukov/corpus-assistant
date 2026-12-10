import re
from collections import Counter


def changes(old: str, new: str) -> dict:
    def sentences(text):
        return Counter(s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip())

    before, after = sentences(old), sentences(new)
    removed = list((before - after).elements())
    added = list((after - before).elements())
    summary = f"Добавлено фрагментов — {len(added)}, удалено — {len(removed)}."
    if added:
        summary += " В новой редакции — " + added[0][:240]
    return {"removed": removed, "added": added, "summary": summary}
