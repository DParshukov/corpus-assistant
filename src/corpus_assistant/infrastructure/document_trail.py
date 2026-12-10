from collections.abc import Callable
from dataclasses import asdict, replace
from typing import Literal, TypedDict

from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from corpus_assistant.application.document_links import extract_links
from corpus_assistant.application.ports import DocumentRepository
from corpus_assistant.domain.models import Citation, SearchOptions
from corpus_assistant.infrastructure.local_models import keywords

MAX_DOCUMENTS = 5


class TrailState(TypedDict, total=False):
    question: str
    document_id: str | None
    target: str
    entered_via: str
    steps: list[dict]
    next_link: dict
    prompt: dict
    status: Literal["complete", "stopped"]
    message: str


class DocumentTrailGraph:
    def __init__(
        self,
        repository: DocumentRepository,
        search: Callable[[str, SearchOptions], list[Citation]],
    ) -> None:
        self.repository = repository
        self.search = search
        self.pipeline = RunnableLambda(self._retrieve) | RunnableLambda(self._read)
        graph = StateGraph(TrailState)
        graph.add_node("find_evidence", self.pipeline)
        graph.add_node("clarify", self._clarify)
        graph.add_node("follow_link", self._follow)
        graph.add_edge(START, "find_evidence")
        graph.add_conditional_edges("find_evidence", self._decision)
        graph.add_edge("clarify", "follow_link")
        graph.add_edge("follow_link", "find_evidence")
        self.graph = graph

    def _retrieve(self, state: TrailState) -> tuple[TrailState, list[Citation], str]:
        target = state.get("target", "")
        document_id = state.get("document_id")
        if target:
            documents = self.repository.resolve_link(target)
            if not documents:
                return state, [], f"Связанный документ «{target}» отсутствует среди действующих."
            if len(documents) != 1:
                return state, [], f"Имя «{target}» совпадает у нескольких действующих документов."
            document_id = documents[0].id
        if any(step["source"]["document_id"] == document_id for step in state.get("steps", [])):
            return state, [], f"Ссылка на «{target}» возвращает к уже просмотренному документу."
        query = state["question"] + " " + state.get("entered_via", "")
        hits = self.search(query, SearchOptions(mode="text", document_id=document_id))
        if not hits and document_id:
            hits = self.repository.trail_start(document_id)
        if hits:
            first = hits[0].document_id
            return state, [hit for hit in hits if hit.document_id == first], ""
        return state, [], "По вопросу не найдено действующего регламента."

    @staticmethod
    def _read(request: tuple[TrailState, list[Citation], str]) -> TrailState:
        state, hits, problem = request
        if problem:
            return {"status": "stopped", "message": problem}
        source = hits[0]
        linked = None
        for hit in hits:
            linked = extract_links(hit.excerpt)
            if linked:
                source = hit
                break
        quote = linked.quote if linked else source.excerpt
        steps = [
            *state.get("steps", []),
            {
                "source": asdict(replace(source, number=len(state.get("steps", [])) + 1)),
                "quote": quote,
                "entered_via": state.get("entered_via", "Начальный поиск"),
            },
        ]
        if not linked:
            return {"steps": steps, "status": "complete", "message": quote}
        if len(steps) >= MAX_DOCUMENTS:
            return {
                "steps": steps,
                "status": "stopped",
                "message": "Достигнут предел в пять документов.",
            }
        terms = keywords(state["question"])
        named = [
            link for link in linked.links if keywords(link.label) and keywords(link.label) <= terms
        ]
        if len(linked.links) > 1 and len(named) != 1:
            return {
                "steps": steps,
                "next_link": {},
                "prompt": {
                    "question": linked.question or "Какую инструкцию открыть?",
                    "options": [asdict(link) for link in linked.links],
                },
            }
        return {"steps": steps, "prompt": {}, "next_link": asdict((named or linked.links)[0])}

    @staticmethod
    def _decision(state: TrailState) -> Literal["__end__", "clarify", "follow_link"]:
        if state.get("status"):
            return END
        return "clarify" if state.get("prompt") else "follow_link"

    @staticmethod
    def _clarify(state: TrailState) -> TrailState:
        selected = interrupt(state["prompt"])
        link = next(
            option for option in state["prompt"]["options"] if option["filename"] == selected
        )
        return {"next_link": link}

    @staticmethod
    def _follow(state: TrailState) -> TrailState:
        link = state["next_link"]
        return {"target": link["filename"], "entered_via": link["label"], "prompt": {}}
