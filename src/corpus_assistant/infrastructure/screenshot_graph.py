from collections.abc import Callable
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from corpus_assistant.application.use_cases import GroundedAnswer
from corpus_assistant.domain.models import Answer, Citation, DraftClaim, SearchOptions
from corpus_assistant.infrastructure.local_models import SENTENCE_BOUNDARY, keywords


class ScreenshotState(TypedDict, total=False):
    question: str
    screenshot_text: str
    sources: list[Citation]
    answer: Answer


class ScreenshotGraph:
    def __init__(self, search: Callable[[str, SearchOptions], list[Citation]]) -> None:
        self.search = search
        graph = StateGraph(ScreenshotState)
        graph.add_node("retrieve", self._retrieve)
        graph.add_node("ground", self._ground)
        graph.add_edge(START, "retrieve")
        graph.add_edge("retrieve", "ground")
        graph.add_edge("ground", END)
        self.workflow = graph.compile()

    def answer(self, question: str, screenshot_text: str) -> Answer:
        return self.workflow.invoke({"question": question, "screenshot_text": screenshot_text})[
            "answer"
        ]

    def _retrieve(self, state: ScreenshotState) -> dict[str, list[Citation]]:
        query = state["question"] + " " + state["screenshot_text"]
        return {"sources": self.search(query, SearchOptions(mode="text"))}

    @staticmethod
    def _ground(state: ScreenshotState) -> dict[str, Answer]:
        question_terms = keywords(state["question"])
        screen_terms = keywords(state["screenshot_text"])
        context_terms = screen_terms - question_terms or screen_terms
        best_score = (0, 0, 0)
        claims = []
        for source in state["sources"]:
            context_matches = len(context_terms & keywords(source.excerpt))
            if not context_matches:
                continue
            for sentence in SENTENCE_BOUNDARY.split(source.excerpt):
                quote = sentence.strip()
                if len(quote) < 12 or quote.startswith("#"):
                    continue
                terms = keywords(quote)
                matches = len(question_terms & terms)
                score = (matches, len(context_terms & terms), context_matches)
                if matches and score > best_score:
                    best_score = score
                    claims = [DraftClaim(quote, source.number, quote)]
        return {"answer": GroundedAnswer.from_claims(claims, state["sources"])}
