from dataclasses import asdict
from typing import Literal, TypedDict

from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from corpus_assistant.application.training import TrainingMode, score_attempt


class TrainingState(TypedDict, total=False):
    mode: TrainingMode
    pool: list[dict]
    total: int
    case: dict
    attempts: list[dict]
    results: list[dict]
    submitted: str
    choice: str


class TrainingGraph:
    def __init__(self) -> None:
        graph = StateGraph(TrainingState)
        graph.add_node("pick_case", self._pick_case)
        graph.add_node("wait_for_answer", self._wait_for_answer)
        graph.add_node("grade", RunnableLambda(self._score) | RunnableLambda(self._record_score))
        graph.add_node("practice_review", self._review)
        graph.add_node("save_result", self._save_result)
        graph.add_edge(START, "pick_case")
        graph.add_edge("pick_case", "wait_for_answer")
        graph.add_edge("wait_for_answer", "grade")
        graph.add_conditional_edges("grade", self._after_grade)
        graph.add_conditional_edges("practice_review", self._after_review)
        graph.add_conditional_edges("save_result", self._after_save)
        self.graph = graph

    @staticmethod
    def _pick_case(state: TrainingState) -> TrainingState:
        results = state.get("results", [])
        seen = {result["case"]["id"] for result in results}
        available = [case for case in state["pool"] if case["id"] not in seen]
        if state["mode"] == "practice" and results and not results[-1]["attempts"][0]["correct"]:
            topic = results[-1]["case"]["topic"]
            case = next((case for case in available if case["topic"] == topic), available[0])
        else:
            case = available[0]
        return {"case": case, "attempts": []}

    @staticmethod
    def _wait_for_answer(state: TrainingState) -> TrainingState:
        answer = interrupt({"kind": "answer"})
        return {"submitted": answer}

    @staticmethod
    def _score(state: TrainingState) -> dict:
        return {
            "previous": state["attempts"],
            "new": asdict(score_attempt(state["submitted"], state["case"]["answers"])),
        }

    @staticmethod
    def _record_score(data: dict) -> TrainingState:
        return {"attempts": [*data["previous"], data["new"]]}

    @staticmethod
    def _after_grade(state: TrainingState) -> Literal["practice_review", "save_result"]:
        return "practice_review" if state["mode"] == "practice" else "save_result"

    @staticmethod
    def _review(state: TrainingState) -> TrainingState:
        choice = interrupt({"kind": "review"})
        return {"choice": choice}

    @staticmethod
    def _after_review(state: TrainingState) -> Literal["wait_for_answer", "save_result"]:
        return "wait_for_answer" if state["choice"] == "retry" else "save_result"

    @staticmethod
    def _save_result(state: TrainingState) -> TrainingState:
        completed = {"case": state["case"], "attempts": state["attempts"]}
        return {"results": [*state.get("results", []), completed]}

    @staticmethod
    def _after_save(state: TrainingState) -> Literal["__end__", "pick_case"]:
        return END if len(state["results"]) == state["total"] else "pick_case"
