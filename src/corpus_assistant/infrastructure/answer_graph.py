from collections.abc import Callable
from dataclasses import replace
from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from corpus_assistant.application.use_cases import GroundedAnswer
from corpus_assistant.domain.models import Answer, Citation, SearchOptions
from corpus_assistant.infrastructure.review import LocalCritic


class QuestionInput(TypedDict):
    question: str
    options: SearchOptions


class AnswerOutput(TypedDict):
    answer: Answer


class AnswerState(QuestionInput, total=False):
    sources: list[Citation]
    answer: Answer
    attempts: int
    checked: int
    approved: bool


class LangGraphAnswerer:
    def __init__(
        self,
        search: Callable[[str, SearchOptions], list[Citation]],
        grounded_answer: GroundedAnswer,
        critic=None,
    ):
        self.search = search
        self.grounded_answer = grounded_answer
        self.critic = critic or LocalCritic()
        workflow = StateGraph(AnswerState, input_schema=QuestionInput, output_schema=AnswerOutput)
        workflow.add_node("retrieve", self._retrieve)
        workflow.add_node("assess_relevance", self._grade)
        workflow.add_node("generate", self._generate)
        workflow.add_node("verify_claims", self._verify)
        workflow.add_node("insufficient", self._insufficient)
        workflow.add_edge(START, "retrieve")
        workflow.add_edge("retrieve", "assess_relevance")
        workflow.add_conditional_edges("assess_relevance", self._route)
        workflow.add_edge("generate", "verify_claims")
        workflow.add_conditional_edges("verify_claims", self._decision)
        workflow.add_node("report", self._report)
        workflow.add_edge("insufficient", "report")
        workflow.add_edge("report", END)
        self._workflow = workflow.compile()

    def answer(self, question: str, options: SearchOptions = SearchOptions()) -> Answer:
        return self._workflow.invoke({"question": question, "options": options})["answer"]

    def _retrieve(self, state):
        return {"sources": self.search(state["question"], state["options"])}

    def _grade(self, state):
        sources = state["sources"]
        return {
            "checked": len(sources),
            "sources": self.critic.relevant(state["question"], sources) if sources else [],
        }

    @staticmethod
    def _route(state) -> Literal["generate", "insufficient"]:
        return "generate" if state["sources"] else "insufficient"

    def _generate(self, state):
        attempts = state.get("attempts", 0)
        return {
            "answer": self.grounded_answer.execute(
                state["question"], state["sources"], retry=bool(attempts)
            ),
            "attempts": attempts + 1,
        }

    def _verify(self, state):
        answer = state["answer"]
        return {
            "approved": answer.status == "answered"
            and self.critic.supported(state["question"], answer)
        }

    @staticmethod
    def _decision(state) -> Literal["generate", "insufficient", "report"]:
        if state["approved"]:
            return "report"
        if state["attempts"] < 2:
            return "generate"
        return "insufficient"

    def _insufficient(self, state):
        return {"answer": self.grounded_answer.insufficient()}

    @staticmethod
    def _report(state):
        return {
            "answer": replace(
                state["answer"],
                checked_sources=state["checked"],
                relevant_sources=len(state["sources"]),
                attempts=state.get("attempts", 0),
            )
        }
