from functools import partial

from corpus_assistant.application.forms import FormWizard
from corpus_assistant.application.ports import AnswerModel, Embedder
from corpus_assistant.application.use_cases import (
    GroundedAnswer,
    IndexDocument,
    ListDocuments,
    SearchDocuments,
    Services,
)
from corpus_assistant.infrastructure.agent import Agent
from corpus_assistant.infrastructure.answer_graph import LangGraphAnswerer
from corpus_assistant.infrastructure.comparison_graph import LangGraphComparer
from corpus_assistant.infrastructure.document_analysis import analysis_chain
from corpus_assistant.infrastructure.document_parser import LangChainDocumentParser
from corpus_assistant.infrastructure.document_similarity import DocumentSimilarity
from corpus_assistant.infrastructure.document_trail import DocumentTrailGraph
from corpus_assistant.infrastructure.form_docx import render_form
from corpus_assistant.infrastructure.local_models import ExtractiveAnswerModel, LexicalEmbeddings
from corpus_assistant.infrastructure.postgres_repository import PostgresDocumentRepository
from corpus_assistant.infrastructure.review import CohereReranker, rank_candidates, rank_locally
from corpus_assistant.infrastructure.screenshot_graph import ScreenshotGraph
from corpus_assistant.infrastructure.tesseract import recognize
from corpus_assistant.infrastructure.trail_store import TrailStore
from corpus_assistant.infrastructure.training_graph import TrainingGraph
from corpus_assistant.infrastructure.training_store import TrainingStore
from corpus_assistant.infrastructure.workspace import Workspace
from corpus_assistant.settings import Settings


def build_services(settings: Settings) -> Services:
    embedder: Embedder
    model: AnswerModel
    planner = None
    critic = None
    describe_changes = None
    analyze = analysis_chain.invoke
    if settings.model_provider == "openai":
        from corpus_assistant.infrastructure.openai_models import OpenAIAnswerModel, OpenAIEmbedder

        key = settings.openai_api_key
        assert key is not None
        embedder = OpenAIEmbedder(
            key, settings.openai_embedding_model, settings.openai_embedding_dimensions
        )
        model = OpenAIAnswerModel(key, settings.openai_chat_model)
        planner = model.plan
        critic = model
        describe_changes = model.describe_changes
        analyze = model.analyze
        model_id = (
            f"openai:{settings.openai_embedding_model}:{settings.openai_embedding_dimensions}"
        )
    else:
        embedder = LexicalEmbeddings()
        model = ExtractiveAnswerModel()
        model_id = f"lexical-v1:{LexicalEmbeddings.dimensions}"

    space = f"parser-v1:{settings.chunk_size}:{settings.chunk_overlap}:{model_id}"
    repository = PostgresDocumentRepository(settings.postgres_dsn.get_secret_value(), space)
    repository.initialize()
    parser = LangChainDocumentParser(settings.chunk_size, settings.chunk_overlap)
    ranker = (
        CohereReranker(settings.cohere_api_key, settings.cohere_model)
        if settings.cohere_api_key
        else rank_locally
    )
    search = SearchDocuments(
        embedder,
        repository,
        settings.search_limit,
        settings.search_threshold,
        partial(rank_candidates, ranker=ranker),
    )
    answerer = LangGraphAnswerer(search.execute, GroundedAnswer(model), critic)
    agent = Agent(answerer, planner)
    local_search = SearchDocuments(
        LexicalEmbeddings(),
        repository,
        settings.search_limit,
        settings.search_threshold,
        partial(rank_candidates, ranker=rank_locally),
    )
    return Services(
        recognize_screenshot=recognize,
        answer_screenshot=ScreenshotGraph(local_search.execute),
        forms=FormWizard(local_search.execute, render_form),
        list_documents=ListDocuments(repository, describe_changes),
        index_document=IndexDocument(
            parser, embedder, repository, analyze, DocumentSimilarity(repository).find
        ),
        search_documents=search,
        answer_question=agent,
        workspace=Workspace(repository, agent),
        training=TrainingStore(repository, TrainingGraph()),
        trails=TrailStore(repository, DocumentTrailGraph(repository, local_search.execute)),
        compare_documents=LangGraphComparer(answerer),
    )
