import re
from dataclasses import dataclass
from typing import Literal, Protocol

from corpus_assistant.domain.errors import DocumentError
from corpus_assistant.domain.models import Citation

type TrainingMode = Literal["practice", "exam"]
type TrainingAction = Literal["answer", "retry", "next"]


@dataclass(frozen=True, slots=True)
class CaseInput:
    title: str
    topic: str
    question: str
    answers: list[str]
    explanation: str
    document_id: str
    chunk: int
    quote: str


@dataclass(frozen=True, slots=True)
class TrainingCase:
    id: str
    title: str
    topic: str
    question: str
    answers: list[str]
    explanation: str
    quote: str
    source: Citation
    active: bool


@dataclass(frozen=True, slots=True)
class CasePrompt:
    title: str
    topic: str
    question: str


@dataclass(frozen=True, slots=True)
class Attempt:
    answer: str
    correct: bool


@dataclass(frozen=True, slots=True)
class ExerciseResult:
    case: TrainingCase
    attempts: list[Attempt]


@dataclass(frozen=True, slots=True)
class TrainingView:
    id: str
    mode: TrainingMode
    status: Literal["answer", "review", "complete"]
    prompt_id: str | None
    current: CasePrompt | None
    position: int
    total: int
    can_retry: bool
    review: ExerciseResult | None
    results: list[ExerciseResult]
    first_try: int | None
    correct: int | None


class Training(Protocol):
    def cases(self) -> list[TrainingCase]: ...
    def save_case(self, data: CaseInput, case_id: str | None = None) -> TrainingCase: ...
    def start(self, mode: TrainingMode, topic: str | None, count: int) -> TrainingView: ...
    def view(self, run_id: str) -> TrainingView: ...
    def respond(
        self, run_id: str, prompt_id: str, action: TrainingAction, answer: str
    ) -> TrainingView: ...


def answer_key(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", text.casefold().replace("ё", "е")))


def check_case(data: CaseInput, source: Citation) -> None:
    if " ".join(data.quote.split()) not in " ".join(source.excerpt.split()):
        raise DocumentError("Цитата должна дословно встречаться в выбранном фрагменте.")
    keys = [answer_key(value) for value in data.answers]
    if any(not key for key in keys) or len(set(keys)) != len(keys):
        raise DocumentError("Укажи уникальные эталоны, содержащие буквы или числа.")


def score_attempt(answer: str, expected: list[str]) -> Attempt:
    return Attempt(answer, answer_key(answer) in {answer_key(value) for value in expected})
