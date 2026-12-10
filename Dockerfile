FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.11.28 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-cache --no-dev --extra openai --no-install-project

COPY src ./src
RUN uv sync --locked --no-cache --no-dev --extra openai --no-editable

COPY scripts ./scripts
COPY examples ./examples

USER 10001:10001
CMD ["uvicorn", "corpus_assistant.main:app", "--host", "0.0.0.0", "--port", "8000"]
