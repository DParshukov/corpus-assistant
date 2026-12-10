import re
from dataclasses import asdict
from typing import TypedDict

from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph
from pydantic import TypeAdapter

from corpus_assistant.application.ports import QuestionAnswerer
from corpus_assistant.domain.models import Answer, SearchOptions

ANSWER = TypeAdapter(Answer)
SPLIT = re.compile(
    r"[?;\n]+|(?:,\s*|\s+и\s+)(?=(?:как|где|кто|когда|сколько|что|какие|получить|"
    r"оформить|подключиться|отменить|подать|пройти|сдать|заказать|настроить)\b)",
    re.I,
)
TOPICS = re.compile(
    r"отпуск\w*|vpn|ноутбук\w*|пропуск\w*|лицензи\w*|переговорн\w*|"
    r"командировк\w*|договор\w*|инцидент\w*",
    re.I,
)


def local_plan(question: str, previous: str) -> list[dict]:
    question = re.sub(r"^Верно ли, что ", "", question, flags=re.I)
    question = re.sub(r"^я [^.?!]{1,60}\.\s*(?=как\b)", "", question, flags=re.I)
    quoted = re.fullmatch(r"Какой срок указан в правиле «(.*)»[?]?", question)
    if quoted:
        question = quoted[1].replace("…", "")
    parts = [part.strip(" ,.") for part in SPLIT.split(question) if part.strip(" ,.")]
    if len(parts) > 5:
        parts = parts[:4] + [" ".join(parts[4:])]
    plan = []
    for part in parts or [question]:
        topic = TOPICS.search(previous)
        if (
            topic
            and not TOPICS.search(part)
            and re.search(r"^(?:а |и )|\b(?:его|её|ее|это|него|ней|их|ему)\b", part, re.I)
        ):
            part = re.sub(r"\b(?:его|её|ее|это|него|ней|их|ему)\b", "", part, flags=re.I)
            part = " ".join(part.split()) + " " + topic.group()
        retry = re.sub(r"\bполучить\b", "выдаёт", part, flags=re.I)
        retry = re.sub(r"\bоформить\s+отпуск\b", "подать заявку на отпуск", retry, flags=re.I)
        retry = re.sub(r"подключиться к vpn", "подключения к VPN", retry, flags=re.I)
        retry = re.sub(r"\bзарплат\w*", "заработная плата", retry, flags=re.I)
        retry = re.sub(r"\bлэптоп\w*", "ноутбук", retry, flags=re.I)
        retry = re.sub(r"\bзабронировать\b", "бронируют", retry, flags=re.I)
        if retry == part:
            retry = re.sub(
                r"^(?:а |и )?(?:подскажите|расскажи|пожалуйста|как мне)\s+", "", part, flags=re.I
            )
        plan.append({"query": part, "alternative": retry})
    return plan


class AgentState(TypedDict, total=False):
    question: str
    mode: str
    rerank: bool
    document_id: str | None
    recent: list[dict]
    summary: str
    tasks: list[dict]
    result: dict


class Agent:
    def __init__(self, answerer: QuestionAnswerer, planner=None):
        self.answerer = answerer
        self.planner = planner
        self.worker = RunnableLambda(self._solve)
        graph = StateGraph(AgentState)
        graph.add_node("plan", self.plan)
        graph.add_node("parallel_search", self.search)
        graph.add_node("rewrite_and_retry", self.retry)
        graph.add_node("synthesize", self.combine)
        graph.add_edge(START, "plan")
        graph.add_edge("plan", "parallel_search")
        graph.add_conditional_edges("parallel_search", self.route)
        graph.add_edge("rewrite_and_retry", "synthesize")
        graph.add_edge("synthesize", END)
        self.graph = graph
        self.stateless = graph.compile()

    def plan(self, state):
        recent = state.get("recent", [])
        previous = recent[-1]["topic"] if recent else ""
        if self.planner:
            tasks = self.planner(state["question"], recent, state.get("summary", ""))
        else:
            tasks = local_plan(state["question"], previous)
        return {"tasks": tasks}

    def _solve(self, task):
        options = SearchOptions(task["mode"], task["document_id"], task["rerank"])
        answer = self.answerer.answer(task["used_query"], options)
        return {**task, "answer": asdict(answer)}

    def search(self, state):
        jobs = [
            {
                **task,
                "used_query": task["query"],
                "mode": state["mode"],
                "rerank": state["rerank"],
                "document_id": state["document_id"],
            }
            for task in state["tasks"]
        ]
        return {"tasks": self.worker.batch(jobs, config={"max_concurrency": 4})}

    @staticmethod
    def needs_retry(task):
        return task["answer"]["status"] != "answered" and task["alternative"] != task["query"]

    def route(self, state):
        return "rewrite_and_retry" if any(map(self.needs_retry, state["tasks"])) else "synthesize"

    def retry(self, state):
        tasks = list(state["tasks"])
        indices = [i for i, task in enumerate(tasks) if self.needs_retry(task)]
        jobs = [{**tasks[i], "used_query": tasks[i]["alternative"]} for i in indices]
        for i, result in zip(
            indices, self.worker.batch(jobs, config={"max_concurrency": 4}), strict=True
        ):
            tasks[i] = result
        return {"tasks": tasks}

    @staticmethod
    def combine(state):
        tasks = state["tasks"]
        recent = list(state.get("recent", []))
        recent.append(
            {
                "topic": tasks[-1]["query"],
                "question": state["question"],
                "answer": " ".join(task["answer"]["text"] for task in tasks)[:450],
            }
        )
        summary = state.get("summary", "")
        if len(recent) > 4:
            old = recent.pop(0)
            summary = (summary + "\n" + old["topic"][:100] + " — " + old["answer"][:140]).strip()[
                -1000:
            ]
        if len(tasks) == 1:
            result = tasks[0]["answer"]
        else:
            sources = {}
            evidence = {}
            lines = []
            for task in tasks:
                answer = task["answer"]
                mapping = {}
                for source in answer["sources"]:
                    key = (source["document_id"], source["chunk"])
                    if key not in sources:
                        sources[key] = {**source, "number": len(sources) + 1}
                    mapping[source["number"]] = sources[key]["number"]
                for citation in answer.get("evidence", []):
                    number = mapping[citation["number"]]
                    evidence[number, citation["quote"]] = {**citation, "number": number}
                text = (
                    re.sub(
                        r"\[(\d+)\]$",
                        lambda m: f"[{mapping[int(m[1])]}]" if int(m[1]) in mapping else m[0],
                        answer["text"],
                        flags=re.MULTILINE,
                    )
                    if mapping
                    else answer["text"]
                )
                lines.append(task["query"] + "\n" + text)
            result = {
                "status": "answered" if sources else "insufficient_context",
                "text": "\n\n".join(lines),
                "sources": list(sources.values()),
                "evidence": list(evidence.values()),
                **{
                    field: sum(task["answer"][field] for task in tasks)
                    for field in ("checked_sources", "relevant_sources", "attempts")
                },
            }
        return {"result": result, "recent": recent, "summary": summary}

    def run(self, question, options, saver=None, thread_id=None):
        graph = self.graph.compile(checkpointer=saver) if saver else self.stateless
        config = {"configurable": {"thread_id": thread_id}} if saver else {}
        state = graph.invoke(
            {"question": question, **asdict(options)}, config, durability="sync" if saver else None
        )
        steps = [
            {
                "query": t["query"],
                "used_query": t["used_query"],
                "found": t["answer"]["status"] == "answered",
                "checked": t["answer"]["checked_sources"],
                "relevant": t["answer"]["relevant_sources"],
                "attempts": t["answer"]["attempts"],
            }
            for t in state["tasks"]
        ]
        return ANSWER.validate_python(state["result"]), steps, state["summary"]

    def answer(self, question: str, options: SearchOptions = SearchOptions()) -> Answer:
        return self.run(question, options)[0]
