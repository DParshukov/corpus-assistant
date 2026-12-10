from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_POSTGRES_DSN = "postgresql://corpus:corpus_local@127.0.0.1:54329/corpus"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CORPUS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    postgres_dsn: SecretStr = SecretStr(LOCAL_POSTGRES_DSN)

    model_provider: Literal["local", "openai"] = "local"
    openai_api_key: SecretStr | None = None
    openai_chat_model: str = "gpt-4.1-mini"
    openai_embedding_model: str = "text-embedding-3-small"
    openai_embedding_dimensions: int = Field(default=1536, ge=256, le=3072)

    cohere_api_key: SecretStr | None = None
    cohere_model: str = "rerank-v5.0-pro"

    chunk_size: int = Field(default=800, ge=250, le=1500)
    chunk_overlap: int = Field(default=100, ge=0, le=300)
    search_limit: int = Field(default=5, ge=1, le=10)
    min_score: float | None = Field(default=None, gt=0, le=1)

    @model_validator(mode="after")
    def validate_dependencies(self) -> Self:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("CORPUS_CHUNK_OVERLAP должен быть меньше CORPUS_CHUNK_SIZE.")
        if not self.postgres_dsn:
            raise ValueError("Для PostgreSQL задайте CORPUS_POSTGRES_DSN.")
        if self.model_provider == "openai" and not self.openai_api_key:
            raise ValueError("Для OpenAI задайте CORPUS_OPENAI_API_KEY.")
        return self

    @property
    def search_threshold(self) -> float:
        if self.min_score is not None:
            return self.min_score
        return 0.14 if self.model_provider == "local" else 0.25
