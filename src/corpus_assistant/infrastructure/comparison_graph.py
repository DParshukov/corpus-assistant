from typing import TypedDict

from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph

from corpus_assistant.application.comparison import compare_answers
from corpus_assistant.application.ports import QuestionAnswerer
from corpus_assistant.domain.models import Answer, Comparison, SearchMode, SearchOptions


class ComparisonInput(TypedDict):
    question: str
    left_id: str
    right_id: str
    mode: SearchMode
    rerank: bool


class ComparisonState(ComparisonInput, total=False):
    left: Answer
    right: Answer
    result: Comparison


class LangGraphComparer:
    def __init__(self, answerer: QuestionAnswerer) -> None:
        def answer_for_document(request: tuple[str, SearchOptions]) -> Answer:
            return answerer.answer(*request)

        answer = RunnableLambda(answer_for_document)

        def branch(side: str):
            def select_document(state: ComparisonInput) -> tuple[str, SearchOptions]:
                return state["question"], SearchOptions(
                    state["mode"], state[f"{side}_id"], state["rerank"]
                )

            return RunnableLambda(select_document) | answer | (lambda result: {side: result})

        graph = StateGraph(ComparisonState, input_schema=ComparisonInput)
        graph.add_node("first_document", branch("left"))
        graph.add_node("second_document", branch("right"))
        graph.add_node("compare", self._combine)
        graph.add_edge(START, "first_document")
        graph.add_edge(START, "second_document")
        graph.add_edge(["first_document", "second_document"], "compare")
        graph.add_edge("compare", END)
        self.workflow = graph.compile()

    @staticmethod
    def _combine(state: ComparisonState) -> dict[str, Comparison]:
        return {"result": compare_answers(state["left"], state["right"])}

    def compare(
        self, question: str, left_id: str, right_id: str, mode: SearchMode, rerank: bool = True
    ) -> Comparison:
        return self.workflow.invoke(
            {
                "question": question,
                "left_id": left_id,
                "right_id": right_id,
                "mode": mode,
                "rerank": rerank,
            }
        )["result"]
