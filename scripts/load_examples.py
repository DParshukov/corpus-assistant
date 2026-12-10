from pathlib import Path

from langsmith import tracing_context

from corpus_assistant.application.use_cases import IndexDocument
from corpus_assistant.bootstrap import build_services
from corpus_assistant.infrastructure.document_parser import SUPPORTED_EXTENSIONS
from corpus_assistant.settings import Settings

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def load_examples(index_document: IndexDocument) -> None:
    for path in sorted(EXAMPLES.iterdir()):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        result = index_document.execute(path.name, path.read_bytes())
        status = "добавлен" if result.created else "уже в индексе"
        print(f"{path.name} — {status}")


if __name__ == "__main__":
    with tracing_context(enabled=False):
        load_examples(build_services(Settings()).index_document)
