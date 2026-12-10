import json
from argparse import ArgumentParser
from statistics import median
from time import perf_counter

from langsmith import tracing_context

from corpus_assistant.bootstrap import build_services
from corpus_assistant.domain.models import SearchOptions
from corpus_assistant.settings import Settings
from scripts.isolated_postgres import isolated_postgres
from scripts.load_examples import EXAMPLES, load_examples


def main() -> None:
    parser = ArgumentParser(description="Проверка поиска и ответов на учебных документах.")
    parser.add_argument("--mode", choices=("hybrid", "vector", "text"), default="hybrid")
    parser.add_argument("--no-rerank", action="store_true")
    args = parser.parse_args()
    options = SearchOptions(mode=args.mode, rerank=not args.no_rerank)
    print(f"Повторное ранжирование: {options.rerank}")
    print(f"Способ поиска: {options.mode}")
    cases = json.loads((EXAMPLES / "evaluation.json").read_text(encoding="utf-8"))
    positive = sum("filename" in case for case in cases)
    retrieved = correct = declined = 0
    durations = []
    dsn = Settings(model_provider="local").postgres_dsn.get_secret_value()
    with isolated_postgres(dsn) as evaluation_dsn, tracing_context(enabled=False):
        settings = Settings(
            _env_file=None,
            postgres_dsn=evaluation_dsn,
            model_provider="local",
            cohere_api_key=None,
            search_limit=5,
            min_score=0.14,
            chunk_size=800,
            chunk_overlap=100,
        )
        services = build_services(settings)
        load_examples(services.index_document)
        for case in cases:
            question = case["question"]
            started = perf_counter()
            answer = services.answer_question.answer(question, options)
            durations.append((perf_counter() - started) * 1000)
            filename = case.get("filename")
            if filename:
                hits = services.search_documents.execute(question, options)
                retrieved += any(source.filename == filename for source in hits)
                passed = answer.status == "answered" and any(
                    source.filename == filename
                    and line.endswith(f" [{source.number}]")
                    and case["answer_contains"].casefold() in line.casefold()
                    for source in answer.sources
                    for line in answer.text.splitlines()
                )
                correct += passed
            else:
                passed = answer.status == "insufficient_context"
                declined += passed
            print(f"{'OK' if passed else 'FAIL':4} {question}")

    print(f"Recall@5 по файлу:          {retrieved}/{positive}")
    print(f"Ответы с фактом и ссылкой:  {correct}/{positive}")
    print(f"Отказы вне базы знаний:     {declined}/{len(cases) - positive}")
    print(f"Медиана времени ответа:    {median(durations):.1f} мс")
    if correct != positive or declined != len(cases) - positive:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
