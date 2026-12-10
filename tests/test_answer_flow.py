from dataclasses import dataclass, field

from corpus_assistant.application.use_cases import GroundedAnswer
from corpus_assistant.domain.models import Citation, DraftClaim
from corpus_assistant.infrastructure.answer_graph import LangGraphAnswerer

QUOTE = "Портал принимает заявки на отпуск за 14 дней."
SOURCE = Citation(1, "doc-1", "отпуск.md", 3, "Текст", QUOTE, 0.9)


@dataclass
class FakeModel:
    claims: list[DraftClaim]
    calls: list[str] = field(default_factory=list)

    def draft(self, question: str, _sources: list[Citation]) -> list[DraftClaim]:
        self.calls.append(question)
        return self.claims


def test_graph_skips_model_when_no_context():
    model = FakeModel([])
    answerer = LangGraphAnswerer(lambda _question, _options: [], GroundedAnswer(model))

    assert answerer.answer("Как оформить отпуск?").status == "insufficient_context"
    assert model.calls == []


def test_unknown_source_and_fabricated_quote_are_removed():
    model = FakeModel(
        [
            DraftClaim("Неизвестный источник.", 5, QUOTE),
            DraftClaim("Неверная цифра.", 1, "Портал принимает заявки за 42 дня."),
            DraftClaim("Подайте заявку за 14 дней.", 1, QUOTE),
        ]
    )
    answerer = LangGraphAnswerer(lambda _question, _options: [SOURCE], GroundedAnswer(model))
    result = answerer.answer("Как оформить отпуск?")

    assert result.status == "answered"
    assert result.text == "Подайте заявку за 14 дней. [1]"
    assert result.sources == [SOURCE]


def test_model_without_supported_claims_triggers_insufficient_context():
    model = FakeModel([DraftClaim("Неверный ответ.", 3, QUOTE)])
    result = LangGraphAnswerer(lambda _question, _options: [SOURCE], GroundedAnswer(model)).answer(
        "Отпуск?"
    )
    assert result.status == "insufficient_context"
    assert result.sources == []
