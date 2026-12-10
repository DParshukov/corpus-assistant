from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo


@contextmanager
def isolated_postgres(dsn: str) -> Iterator[str]:
    name = f"corpus_check_{uuid4().hex}"
    schema = sql.Identifier(name)
    options = conninfo_to_dict(dsn).get("options", "")
    isolated_dsn = make_conninfo(dsn, options=f"{options} -c search_path={name},public".strip())
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            yield isolated_dsn
        finally:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
