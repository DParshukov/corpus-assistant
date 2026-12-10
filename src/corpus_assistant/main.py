from asyncio import to_thread
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from langsmith import tracing_context

from corpus_assistant.bootstrap import build_services
from corpus_assistant.domain.errors import (
    DocumentError,
    ModelUnavailable,
    RecognitionUnavailable,
    RecordNotFound,
)
from corpus_assistant.settings import Settings
from corpus_assistant.web.routes import router

STATIC_DIR = Path(__file__).parent / "web" / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        config = settings or Settings()
        app.state.settings = config
        app.state.services = await to_thread(build_services, config)
        yield

    app = FastAPI(title="Корпус", version="1.0.0", lifespan=lifespan)
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.middleware("http")
    async def disable_external_tracing(request: Request, call_next):
        with tracing_context(enabled=False):
            return await call_next(request)

    @app.get("/training", include_in_schema=False)
    def training() -> FileResponse:
        return FileResponse(STATIC_DIR / "training.html")

    @app.get("/trails", include_in_schema=False)
    def trails() -> FileResponse:
        return FileResponse(STATIC_DIR / "trails.html")

    @app.get("/forms", include_in_schema=False)
    def forms() -> FileResponse:
        return FileResponse(STATIC_DIR / "forms.html")

    @app.get("/screenshots", include_in_schema=False)
    def screenshots() -> FileResponse:
        return FileResponse(STATIC_DIR / "screenshots.html")

    @app.get("/graph", include_in_schema=False)
    def graph() -> FileResponse:
        return FileResponse(STATIC_DIR / "graph.html")

    @app.get("/analytics", include_in_schema=False)
    def dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "analytics.html")

    @app.get("/", include_in_schema=False)
    def home() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.exception_handler(RecordNotFound)
    async def missing(_request: Request, exc: RecordNotFound) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(DocumentError)
    async def document_error(_request: Request, exc: DocumentError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(RecognitionUnavailable)
    @app.exception_handler(ModelUnavailable)
    async def model_error(
        _request: Request, exc: ModelUnavailable | RecognitionUnavailable
    ) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    return app


app = create_app()
