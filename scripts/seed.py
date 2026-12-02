from pathlib import Path

from common.database import connect


MIGRATIONS = Path(__file__).resolve().parents[1] / "db" / "migrations"


def main() -> None:
    with connect() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(4321)")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                filename text PRIMARY KEY,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        applied = {
            filename for (filename,) in connection.execute(
                "SELECT filename FROM schema_migrations"
            )
        }
        for migration in sorted(MIGRATIONS.glob("*.sql")):
            if migration.name in applied:
                continue

            connection.execute(migration.read_text(encoding="utf-8"), prepare=False)
            connection.execute(
                "INSERT INTO schema_migrations (filename) VALUES (%s)",
                (migration.name,),
            )
            print(f"Applied {migration.name}")


if __name__ == "__main__":
    main()
