from uuid import uuid4

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from pydantic import TypeAdapter
from sqlalchemy import Text, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from corpus_assistant.domain.errors import DocumentError, RecordNotFound
from corpus_assistant.domain.models import TrailView
from corpus_assistant.infrastructure.document_trail import DocumentTrailGraph
from corpus_assistant.infrastructure.postgres_repository import Base, PostgresDocumentRepository

view_adapter = TypeAdapter(TrailView)


class TrailRun(Base):
    __tablename__ = "trail_runs"
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    space: Mapped[str] = mapped_column(Text)


class TrailStore:
    def __init__(
        self, repository: PostgresDocumentRepository, workflow: DocumentTrailGraph
    ) -> None:
        self.engine = repository.engine
        self.space = repository.space
        self.workflow = workflow

    def _graph(self, session: Session):
        connection = session.connection().connection.driver_connection
        return self.workflow.graph.compile(checkpointer=PostgresSaver(connection))

    def _load(self, session: Session, trail_id: str, *, lock: bool = False):
        stmt = select(TrailRun).filter_by(id=trail_id, space=self.space)
        if session.scalar(stmt.with_for_update() if lock else stmt) is None:
            raise RecordNotFound("Цепочка поиска не найдена.")
        return self._graph(session)

    @staticmethod
    def _config(trail_id: str):
        return {"configurable": {"thread_id": "trail:" + trail_id}}

    @staticmethod
    def _view(trail_id, snapshot) -> TrailView:
        state = snapshot.values
        pending = snapshot.interrupts[0] if snapshot.interrupts else None
        return view_adapter.validate_python(
            {
                "id": trail_id,
                "question": state["question"],
                "status": "waiting" if pending else state["status"],
                "steps": state.get("steps", []),
                "message": state.get("message", ""),
                "clarification": {"id": pending.id, **pending.value} if pending else None,
            }
        )

    def start(self, question: str, document_id: str | None) -> TrailView:
        trail_id = str(uuid4())
        config = self._config(trail_id)
        with Session(self.engine) as session, session.begin():
            session.add(TrailRun(id=trail_id, space=self.space))
            graph = self._graph(session)
            graph.invoke(
                {"question": question, "document_id": document_id}, config, durability="sync"
            )
            return self._view(trail_id, graph.get_state(config))

    def view(self, trail_id: str) -> TrailView:
        with Session(self.engine) as session:
            graph = self._load(session, trail_id)
            return self._view(trail_id, graph.get_state(self._config(trail_id)))

    def resume(self, trail_id: str, prompt_id: str, filename: str) -> TrailView:
        config = self._config(trail_id)
        with Session(self.engine) as session, session.begin():
            graph = self._load(session, trail_id, lock=True)
            current = self._view(trail_id, graph.get_state(config))
            prompt = current.clarification
            if prompt is None or prompt.id != prompt_id:
                raise DocumentError("Этот вопрос уже закрыт. Обновите результаты.")
            if filename not in {option.filename for option in prompt.options}:
                raise DocumentError("Выберите один из предложенных вариантов.")
            graph.invoke(Command(resume={prompt_id: filename}), config, durability="sync")
            return self._view(trail_id, graph.get_state(config))
