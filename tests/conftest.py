import os

import pytest

from corpus_assistant.settings import LOCAL_POSTGRES_DSN
from scripts.isolated_postgres import isolated_postgres


@pytest.fixture
def postgres_dsn():
    with isolated_postgres(os.getenv("TEST_POSTGRES_DSN", LOCAL_POSTGRES_DSN)) as dsn:
        yield dsn
