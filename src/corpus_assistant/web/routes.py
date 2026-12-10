from dataclasses import asdict
from time import perf_counter
from typing import Annotated, Literal, Self
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Path, Request, Response, UploadFile
from pydantic import BaseModel, Field, StringConstraints, model_validator

from corpus_assistant.application.forms import FormDetails, FormTemplate
from corpus_assistant.application.training import (
    CaseInput,
    TrainingAction,
    TrainingCase,
    TrainingMode,
    TrainingView,
)
from corpus_assistant.application.use_cases import MAX_UPLOAD_BYTES, Services
from corpus_assistant.domain.models import (
    Answer,
    Citation,
    Comparison,
    Document,
    IndexedDocument,
    SearchMode,
    SearchOptions,
    SourceView,
    TrailView,
    UploadPreview,
)
from corpus_assistant.infrastructure.tesseract import MAX_IMAGE_BYTES, MAX_RECOGNIZED_CHARS

router = APIRouter(prefix="/api")


class Query(BaseModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=1000)
    ]

    mode: SearchMode = "hybrid"
    rerank: bool = True


class CompareQuestion(Query):
    left_id: UUID
    right_id: UUID

    @model_validator(mode="after")
    def distinct_documents(self) -> Self:
        if self.left_id == self.right_id:
            raise ValueError("Для сравнения выберите два разных документа.")
        return self


class Question(Query):
    document_id: UUID | None = None

    def search_options(self) -> SearchOptions:
        return SearchOptions(
            self.mode, str(self.document_id) if self.document_id else None, self.rerank
        )


class AppStatus(BaseModel):
    status: Literal["ok"] = "ok"
    provider: Literal["local", "openai"]
    storage: Literal["postgres"] = "postgres"


def get_services(request: Request) -> Services:
    return request.app.state.services


ServicesDependency = Annotated[Services, Depends(get_services)]


@router.get("/health")
def health(request: Request) -> AppStatus:
    settings = request.app.state.settings
    return AppStatus(provider=settings.model_provider)


@router.get("/documents")
def list_documents(services: ServicesDependency) -> list[Document]:
    return services.list_documents.execute()


def read_document(file: UploadFile) -> bytes:
    if file.size is not None and file.size > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Файл превышает 10 МБ.")
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Файл превышает 10 МБ.")
    return data


@router.post("/documents/preview")
def preview_document(
    services: ServicesDependency, file: Annotated[UploadFile, File()]
) -> UploadPreview:
    return services.index_document.preview(file.filename or "", read_document(file))


@router.post("/documents", status_code=201, responses={200: {"description": "Already indexed"}})
def upload_document(
    services: ServicesDependency,
    response: Response,
    file: Annotated[UploadFile, File()],
    previous_id: UUID | None = None,
) -> IndexedDocument:
    data = read_document(file)
    result = services.index_document.execute(
        file.filename or "", data, str(previous_id) if previous_id else None
    )
    if not result.created:
        response.status_code = 200
    return result


@router.post("/search")
def search(question: Question, services: ServicesDependency) -> list[Citation]:
    start = perf_counter()
    hits = services.search_documents.execute(
        question.question, question.search_options(), filter_weak_text_matches=True
    )
    services.workspace.log(
        question.question,
        question.mode,
        "search",
        {
            "sources": [asdict(hit) for hit in hits],
            "status": "answered" if hits else "insufficient_context",
        },
        start,
    )
    return hits


@router.post("/ask")
def ask(question: Question, services: ServicesDependency, response: Response) -> Answer:
    turn = services.workspace.ask(question.question, question.search_options())
    response.headers["X-Turn-Id"] = turn["id"]
    return turn["result"]


@router.post("/compare")
def compare(
    question: CompareQuestion, services: ServicesDependency, response: Response
) -> Comparison:
    start = perf_counter()
    result = services.compare_documents.compare(
        question.question,
        str(question.left_id),
        str(question.right_id),
        question.mode,
        question.rerank,
    )

    response.headers["X-Turn-Id"] = services.workspace.log(
        question.question,
        question.mode,
        "compare",
        {
            "status": "answered" if result.status == "complete" else result.status,
            "sources": [asdict(item) for item in result.left.sources + result.right.sources],
        },
        start,
    )
    return result


class Feedback(BaseModel):
    rating: bool | None
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""


@router.get("/documents/{document_id}/analysis")
def profile(document_id: UUID, services: ServicesDependency):
    return services.list_documents.profile(str(document_id))


@router.get("/chats")
def chats(services: ServicesDependency):
    return services.workspace.chats()


@router.post("/chats", status_code=201)
def create_chat(services: ServicesDependency):
    return services.workspace.create()


@router.get("/chats/{chat_id}")
def history(chat_id: UUID, services: ServicesDependency):
    return services.workspace.history(str(chat_id))


@router.delete("/chats/{chat_id}", status_code=204)
def delete_chat(chat_id: UUID, services: ServicesDependency):
    services.workspace.delete(str(chat_id))


@router.post("/chats/{chat_id}/messages")
def message(chat_id: UUID, question: Question, services: ServicesDependency):
    return services.workspace.ask(question.question, question.search_options(), str(chat_id))


@router.put("/turns/{turn_id}/feedback")
def feedback(turn_id: UUID, feedback: Feedback, services: ServicesDependency):
    return services.workspace.feedback(str(turn_id), feedback.rating, feedback.comment)


@router.get("/analytics")
def analytics(services: ServicesDependency):
    return services.workspace.analytics()


@router.get("/documents/{document_id}/versions")
def versions(document_id: UUID, services: ServicesDependency):
    return services.list_documents.history(str(document_id))


@router.get("/documents/{document_id}/versions/{target_id}/diff")
def version_diff(document_id: UUID, target_id: UUID, services: ServicesDependency):
    return services.list_documents.difference(str(document_id), str(target_id))


@router.post("/documents/{document_id}/versions/{target_id}/restore")
def restore_version(document_id: UUID, target_id: UUID, services: ServicesDependency) -> Document:
    return services.list_documents.restore(str(document_id), str(target_id))


@router.get("/graph")
def knowledge_graph(services: ServicesDependency):
    return services.list_documents.graph()


class RecognizedScreenshot(BaseModel):
    text: str


class ScreenshotQuestion(BaseModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=1000)
    ]
    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_RECOGNIZED_CHARS)
    ]


@router.post("/screenshots/recognize")
def recognize_image(
    services: ServicesDependency, file: Annotated[UploadFile, File()]
) -> RecognizedScreenshot:
    data = file.file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "Скриншот превышает 8 МБ.")
    return RecognizedScreenshot(text=services.recognize_screenshot(data))


@router.post("/screenshots/ask")
def answer_from_screenshot(payload: ScreenshotQuestion, services: ServicesDependency) -> Answer:
    return services.answer_screenshot.answer(payload.question, payload.text)


class FormValues(BaseModel):
    values: dict[str, str] = Field(max_length=8)


@router.get("/forms")
def form_templates(services: ServicesDependency) -> list[FormTemplate]:
    return services.forms.templates()


@router.get("/forms/{template_id}")
def form_details(template_id: str, services: ServicesDependency) -> FormDetails:
    return services.forms.details(template_id)


@router.post("/forms/{template_id}/download")
def download_form(template_id: str, form: FormValues, services: ServicesDependency) -> Response:
    content = services.forms.download(template_id, form.values)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{template_id}-request.docx"'},
    )


@router.get("/documents/{document_id}/sources/{chunk}")
def view_source(
    document_id: UUID, chunk: Annotated[int, Path(ge=1)], services: ServicesDependency
) -> SourceView:
    return services.list_documents.source(str(document_id), chunk)


@router.get("/documents/{document_id}/original")
def download_original(document_id: UUID, services: ServicesDependency) -> Response:
    filename, content = services.list_documents.original(str(document_id))
    return Response(
        content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename, safe=""),
            "X-Content-Type-Options": "nosniff",
        },
    )


class TrailQuestion(BaseModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=1000)
    ]
    document_id: UUID | None = None


class TrailChoice(BaseModel):
    prompt_id: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    filename: Annotated[str, StringConstraints(min_length=1, max_length=255)]


@router.post("/trails", status_code=201)
def start_trail(payload: TrailQuestion, services: ServicesDependency) -> TrailView:
    document_id = str(payload.document_id) if payload.document_id else None
    return services.trails.start(payload.question, document_id)


@router.get("/trails/{trail_id}")
def trail_view(trail_id: UUID, services: ServicesDependency) -> TrailView:
    return services.trails.view(str(trail_id))


@router.post("/trails/{trail_id}/resume")
def resume_trail(trail_id: UUID, payload: TrailChoice, services: ServicesDependency) -> TrailView:
    return services.trails.resume(str(trail_id), payload.prompt_id, payload.filename)


type ExpectedAnswer = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]


class ExerciseFields(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]
    topic: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=60)]
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=600)]
    answers: Annotated[list[ExpectedAnswer], Field(min_length=1, max_length=8)]
    explanation: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=1000)
    ]
    document_id: UUID
    chunk: Annotated[int, Field(ge=1)]
    quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=12, max_length=1000)]

    def to_case(self) -> CaseInput:
        return CaseInput(**self.model_dump(mode="json"))


class StartTraining(BaseModel):
    mode: TrainingMode
    topic: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] | None = None
    count: Annotated[int, Field(ge=1, le=10)] = 5


class TrainingReply(BaseModel):
    prompt_id: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    action: TrainingAction
    answer: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""


@router.get("/training/cases")
def training_cases(services: ServicesDependency) -> list[TrainingCase]:
    return services.training.cases()


@router.post("/training/cases", status_code=201)
def create_case(fields: ExerciseFields, services: ServicesDependency) -> TrainingCase:
    return services.training.save_case(fields.to_case())


@router.put("/training/cases/{case_id}")
def edit_case(case_id: UUID, fields: ExerciseFields, services: ServicesDependency) -> TrainingCase:
    return services.training.save_case(fields.to_case(), str(case_id))


@router.post("/training/runs", status_code=201)
def start_training(payload: StartTraining, services: ServicesDependency) -> TrainingView:
    return services.training.start(payload.mode, payload.topic, payload.count)


@router.get("/training/runs/{run_id}")
def training_view(run_id: UUID, services: ServicesDependency) -> TrainingView:
    return services.training.view(str(run_id))


@router.post("/training/runs/{run_id}/resume")
def resume_training(
    run_id: UUID, payload: TrainingReply, services: ServicesDependency
) -> TrainingView:
    return services.training.respond(str(run_id), payload.prompt_id, payload.action, payload.answer)
