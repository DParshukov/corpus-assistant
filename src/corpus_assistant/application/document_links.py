import re
from dataclasses import dataclass
from urllib.parse import unquote

from corpus_assistant.domain.models import DocumentLink

LINK = re.compile(r"\[([^\]\n]+)\]\((<[^>\n]+>|[^()\n]+)\)")
PROMPT = re.compile(r"^(?:Уточните|Выберите)\s+[^:\n]{2,130}:\s*$", re.I)


@dataclass(frozen=True, slots=True)
class LinkedPassage:
    quote: str
    links: list[DocumentLink]
    question: str = ""


def extract_links(text: str) -> LinkedPassage | None:
    def links_on(line: str) -> list[DocumentLink]:
        links = []
        for match in LINK.finditer(line):
            filename = unquote(match[2].strip().strip("<>"))
            if re.fullmatch(r"[^:/\\?#%\x00-\x1f]+\.(?:md|txt|docx|pdf)", filename, re.I):
                links.append(DocumentLink(match[1].strip(), filename))
        return links

    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not PROMPT.match(line.strip()):
            continue
        options = {}
        evidence = [line]
        for item in lines[index + 1 :]:
            if not item.strip():
                continue
            if not re.match(r"^\s*[-*]\s+\[", item):
                break
            for link in links_on(item):
                options.setdefault(link.filename.casefold(), link)
            evidence.append(item)
        if len(options) >= 2:
            return LinkedPassage(
                "\n".join(evidence), list(options.values())[:8], line.strip().rstrip(":") + "."
            )
    for line in lines:
        links = links_on(line)
        if links:
            return LinkedPassage(line.strip(), links)
    return None
