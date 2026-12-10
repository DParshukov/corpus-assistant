from dataclasses import asdict
from datetime import UTC, datetime
from uuid import uuid4

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from pydantic import TypeAdapter
from sqlalchemy import DateTime, ForeignKey, Text, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from corpus_assistant.application.training import (
    CaseInput,
    TrainingAction,
    TrainingCase,
    TrainingMode,
    TrainingView,
    answer_key,
    check_case,
)
from corpus_assistant.domain.errors import DocumentError, RecordNotFound
from corpus_assistant.domain.models import Citation
from corpus_assistant.infrastructure.postgres_repository import (
    Base,
    ChunkRow,
    DocumentRow,
    PostgresDocumentRepository,
)
from corpus_assistant.infrastructure.training_graph import TrainingGraph

view_adapter = TypeAdapter(TrainingView)


class Exercise(Base):
    __tablename__ = "training_exercises"
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    space: Mapped[str] = mapped_column(Text, index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    chunk: Mapped[int]
    content: Mapped[dict] = mapped_column(JSONB)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ExerciseRun(Base):
    __tablename__ = "training_runs"
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    space: Mapped[str] = mapped_column(Text)


class TrainingStore:
    def __init__(self, repository: PostgresDocumentRepository, workflow: TrainingGraph) -> None:
        self.engine = repository.engine
        self.space = repository.space
        self.workflow = workflow

    @staticmethod
    def _case(exercise: Exercise, document: DocumentRow, chunk: ChunkRow) -> TrainingCase:
        return TrainingCase(
            exercise.id,
            **exercise.content,
            source=Citation(
                1,
                document.id,
                document.filename,
                chunk.ordinal,
                chunk.location,
                chunk.content,
                0,
                match="text",
                revision=document.revision,
            ),
            active=document.active,
        )

    def cases(self) -> list[TrainingCase]:
        with Session(self.engine) as session:
            rows = session.execute(
                select(Exercise, DocumentRow, ChunkRow)
                .join(DocumentRow, DocumentRow.id == Exercise.document_id)
                .join(
                    ChunkRow,
                    (ChunkRow.document_id == Exercise.document_id)
                    & (ChunkRow.ordinal == Exercise.chunk),
                )
                .where(Exercise.space == self.space, DocumentRow.space == self.space)
                .order_by(Exercise.created, Exercise.id)
            )
            return [self._case(*row) for row in rows]

    def save_case(self, data: CaseInput, case_id: str | None = None) -> TrainingCase:
        with Session(self.engine) as session, session.begin():
            row = session.execute(
                select(DocumentRow, ChunkRow)
                .join(ChunkRow, ChunkRow.document_id == DocumentRow.id)
                .where(
                    DocumentRow.space == self.space,
                    DocumentRow.id == data.document_id,
                    DocumentRow.active,
                    ChunkRow.ordinal == data.chunk,
                )
                .with_for_update(of=DocumentRow)
            ).one_or_none()
            if row is None:
                raise DocumentError("Выбери фрагмент действующей редакции.")
            document, chunk = row
            if case_id is None:
                exercise = Exercise(id=str(uuid4()), space=self.space, created=datetime.now(UTC))
                session.add(exercise)
            else:
                exercise = session.scalar(
                    select(Exercise).filter_by(space=self.space, id=case_id).with_for_update()
                )
                if exercise is None:
                    raise RecordNotFound("Задание не найдено.")
            exercise.document_id, exercise.chunk = data.document_id, data.chunk
            exercise.content = {
                name: value
                for name, value in asdict(data).items()
                if name not in ("document_id", "chunk")
            }
            result = self._case(exercise, document, chunk)
            check_case(data, result.source)
            return result

    def _graph(self, session: Session):
        connection = session.connection().connection.driver_connection
        return self.workflow.graph.compile(checkpointer=PostgresSaver(connection))

    def _existing(self, session: Session, run_id: str, *, lock: bool = False):
        stmt = select(ExerciseRun).filter_by(id=run_id, space=self.space)
        if session.scalar(stmt.with_for_update() if lock else stmt) is None:
            raise RecordNotFound("Прохождение не найдено.")
        return self._graph(session)

    @staticmethod
    def _config(run_id: str):
        return {"configurable": {"thread_id": "training:" + run_id}}

    @staticmethod
    def _view(run_id, snapshot) -> TrainingView:
        state = snapshot.values
        pending = snapshot.interrupts[0] if snapshot.interrupts else None
        stage = pending.value["kind"] if pending else "complete"
        attempts = state["attempts"]
        finished = state["results"] if stage == "complete" else []
        case = state["case"]
        current = (
            None
            if stage == "complete"
            else {key: case[key] for key in ("title", "topic", "question")}
        )
        return view_adapter.validate_python(
            {
                "id": run_id,
                "mode": state["mode"],
                "status": stage,
                "prompt_id": pending.id if pending else None,
                "current": current,
                "total": state["total"],
                "position": state["total"] if not pending else len(state["results"]) + 1,
                "can_retry": stage == "review"
                and len(attempts) == 1
                and not attempts[0]["correct"],
                "review": {"case": case, "attempts": attempts} if stage == "review" else None,
                "results": finished,
                "first_try": sum(r["attempts"][0]["correct"] for r in finished)
                if finished
                else None,
                "correct": sum(r["attempts"][-1]["correct"] for r in finished)
                if finished
                else None,
            }
        )

    def start(self, mode: TrainingMode, topic: str | None, count: int) -> TrainingView:
        eligible = [
            case for case in self.cases() if case.active and (not topic or case.topic == topic)
        ]
        pool = [asdict(case) for case in eligible[: count * 3]]
        if not pool:
            raise DocumentError("Для выбранной темы нет заданий с действующими источниками.")
        run_id = str(uuid4())
        config = self._config(run_id)
        with Session(self.engine) as session, session.begin():
            session.add(ExerciseRun(id=run_id, space=self.space))
            graph = self._graph(session)
            graph.invoke(
                {"mode": mode, "pool": pool, "total": min(count, len(pool)), "results": []},
                config,
                durability="sync",
            )
            return self._view(run_id, graph.get_state(config))

    def view(self, run_id: str) -> TrainingView:
        with Session(self.engine) as session:
            graph = self._existing(session, run_id)
            return self._view(run_id, graph.get_state(self._config(run_id)))

    def respond(
        self, run_id: str, prompt_id: str, action: TrainingAction, answer: str
    ) -> TrainingView:
        config = self._config(run_id)
        with Session(self.engine) as session, session.begin():
            graph = self._existing(session, run_id, lock=True)
            current = self._view(run_id, graph.get_state(config))
            if current.prompt_id != prompt_id:
                raise DocumentError("Этот шаг уже пройден. Обнови страницу.")
            if current.status == "answer":
                if action != "answer" or not answer_key(answer):
                    raise DocumentError("Введи ответ.")
                value = answer
            elif current.status == "review" and (
                action == "next" or (action == "retry" and current.can_retry)
            ):
                value = action
            else:
                raise DocumentError("Это действие недоступно на текущем шаге.")
            graph.invoke(Command(resume={prompt_id: value}), config, durability="sync")
            return self._view(run_id, graph.get_state(config))
