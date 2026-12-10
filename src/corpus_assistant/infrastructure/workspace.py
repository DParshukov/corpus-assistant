from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from time import perf_counter, sleep
from uuid import uuid4

from langgraph.checkpoint.postgres import PostgresSaver
from sqlalchemy import DateTime, ForeignKey, Text, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from corpus_assistant.domain.errors import RecordNotFound
from corpus_assistant.infrastructure.local_models import keywords
from corpus_assistant.infrastructure.postgres_repository import Base


class Chat(Base):
    __tablename__ = "chats"
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    space: Mapped[str] = mapped_column(Text, index=True)
    title: Mapped[str] = mapped_column(Text, default="Новый диалог")
    summary: Mapped[str] = mapped_column(Text, default="")
    updated: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Turn(Base):
    __tablename__ = "turns"
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    chat_id: Mapped[str | None] = mapped_column(
        ForeignKey("chats.id", ondelete="CASCADE"), index=True
    )
    space: Mapped[str] = mapped_column(Text, index=True)
    question: Mapped[str] = mapped_column(Text)
    mode: Mapped[str]
    kind: Mapped[str]
    result: Mapped[dict] = mapped_column(JSONB)
    steps: Mapped[list] = mapped_column(JSONB)
    elapsed_ms: Mapped[int]
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    rating: Mapped[bool | None]
    comment: Mapped[str] = mapped_column(Text, default="")


def turn_data(row):
    return {
        "id": row.id,
        "question": row.question,
        "mode": row.mode,
        "result": {k: v for k, v in row.result.items() if k != "coverage"},
        "steps": row.steps,
        "elapsed_ms": row.elapsed_ms,
        "created": row.created,
        "rating": row.rating,
        "comment": row.comment,
    }


class Workspace:
    def __init__(self, repository, agent):
        self.engine = repository.engine
        self.space = repository.space
        self.agent = agent
        with self.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            deadline = perf_counter() + 30
            while not conn.exec_driver_sql(
                "SELECT pg_try_advisory_lock(761283406223147651)"
            ).scalar():
                if perf_counter() >= deadline:
                    raise TimeoutError("Истекло время ожидания инициализации LangGraph.")
                sleep(0.1)
            try:
                PostgresSaver(conn.connection.driver_connection).setup()
            finally:
                conn.exec_driver_sql("SELECT pg_advisory_unlock(761283406223147651)")

    def create(self):
        with Session(self.engine) as session, session.begin():
            chat = Chat(id=str(uuid4()), space=self.space, updated=datetime.now(UTC))
            session.add(chat)
            session.flush()
            return {"id": chat.id, "title": chat.title}

    def chats(self):
        with Session(self.engine) as session:
            rows = session.scalars(
                select(Chat).filter_by(space=self.space).order_by(Chat.updated.desc())
            )
            return [{"id": c.id, "title": c.title, "updated": c.updated} for c in rows]

    def _chat(self, session, chat_id, lock=False):
        statement = select(Chat).filter_by(space=self.space, id=chat_id)
        chat = session.scalar(statement.with_for_update() if lock else statement)
        if chat is None:
            raise RecordNotFound("Диалог не найден.")
        return chat

    def history(self, chat_id):
        with Session(self.engine) as session:
            chat = self._chat(session, chat_id)
            turns = session.scalars(select(Turn).filter_by(chat_id=chat.id).order_by(Turn.created))
            return {
                "title": chat.title,
                "summary": chat.summary,
                "messages": [turn_data(t) for t in turns],
            }

    def delete(self, chat_id):
        with Session(self.engine) as session, session.begin():
            chat = self._chat(session, chat_id, lock=True)
            PostgresSaver(session.connection().connection.driver_connection).delete_thread(chat.id)
            session.delete(chat)

    def ask(self, question, options, chat_id=None):
        with Session(self.engine) as session, session.begin():
            chat = self._chat(session, chat_id, lock=True) if chat_id else None
            saver = (
                PostgresSaver(session.connection().connection.driver_connection) if chat else None
            )
            start = perf_counter()
            answer, steps, summary = self.agent.run(question, options, saver, chat_id)
            if chat:
                if chat.title == "Новый диалог":
                    chat.title = " ".join(question.split())[:72]
                chat.summary = summary
                chat.updated = datetime.now(UTC)
            turn = self._record(
                session, question, options.mode, "ask", asdict(answer), steps, start, chat_id
            )
            return turn_data(turn)

    def log(self, question, mode, kind, result, start):
        with Session(self.engine) as session, session.begin():
            return self._record(session, question, mode, kind, result, [], start, None).id

    def _record(self, session, question, mode, kind, result, steps, start, chat_id):
        terms = keywords(question)
        source_terms = keywords(" ".join(source["excerpt"] for source in result["sources"]))
        result["coverage"] = len(terms & source_terms) / max(1, len(terms))
        turn = Turn(
            id=str(uuid4()),
            space=self.space,
            chat_id=chat_id,
            question=question,
            mode=mode,
            kind=kind,
            result=result,
            steps=steps,
            elapsed_ms=round((perf_counter() - start) * 1000),
            created=datetime.now(UTC),
        )
        session.add(turn)
        session.flush()
        return turn

    def feedback(self, turn_id, rating, comment):
        with Session(self.engine) as session, session.begin():
            turn = session.scalar(
                select(Turn).filter_by(id=turn_id, space=self.space).with_for_update()
            )
            if turn is None:
                raise RecordNotFound("Ответ не найден.")
            turn.rating = rating
            turn.comment = comment
            return {"rating": rating, "comment": comment}

    def analytics(self):
        with Session(self.engine) as session:
            rows = session.scalars(
                select(Turn).filter_by(space=self.space).order_by(Turn.created.desc())
            )
            modes = {
                key: {"count": 0, "ms": 0, "answered": 0, "coverage": 0}
                for key in ("hybrid", "text", "vector", "graph")
            }
            popular = Counter()
            missing = []
            reviews = []
            positive = rated = total = elapsed = 0
            for row in rows:
                total += 1
                elapsed += row.elapsed_ms
                group = modes[row.mode]
                group["count"] += 1
                group["ms"] += row.elapsed_ms
                data = row.result
                group["coverage"] += data.get("coverage", 0)
                sources = data["sources"]
                popular.update({s["filename"] for s in sources})
                if data["status"] == "answered" and all(step["found"] for step in row.steps):
                    group["answered"] += 1
                elif len(missing) < 20:
                    missing.append(row.question)
                if row.rating is not None:
                    rated += 1
                    positive += int(row.rating)
                if row.comment and len(reviews) < 20:
                    reviews.append({"question": row.question, "comment": row.comment})
            for group in modes.values():
                group["coverage"] = round(100 * group["coverage"] / max(group["count"], 1))
                group["ms"] = round(group["ms"] / max(group["count"], 1))
            return {
                "total": total,
                "average_ms": round(elapsed / max(total, 1)),
                "rated": rated,
                "positive_percent": round(100 * positive / rated) if rated else None,
                "modes": modes,
                "popular": popular.most_common(5),
                "missing": missing,
                "reviews": reviews,
            }
