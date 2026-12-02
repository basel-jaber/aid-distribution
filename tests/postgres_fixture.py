from contextlib import contextmanager
from functools import partial
from pathlib import Path
from uuid import uuid4


MIGRATIONS = Path(__file__).resolve().parents[1] / "db" / "migrations"


@contextmanager
def isolated_postgres(database_url):
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    schema_name = f"aid_test_{uuid4().hex}"
    schema = sql.Identifier(schema_name)
    with psycopg.connect(database_url) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(schema))

    try:
        schema_url = make_conninfo(database_url, options=f"-c search_path={schema_name}")
        connect = partial(psycopg.connect, schema_url)
        with connect() as connection:
            for migration in sorted(MIGRATIONS.glob("*.sql")):
                connection.execute(migration.read_text(encoding="utf-8"), prepare=False)
        yield connect
    finally:
        with psycopg.connect(database_url) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
