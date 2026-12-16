"""DuckDB connection management and SQL migrations (framework-independent)."""

import os
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

import duckdb

from website.migrations import m0035, m0036

DEFAULT_DB_PATH = Path("data") / "app.duckdb"
DEFAULT_MIGRATIONS_DIR = Path("migrations")

Connection = duckdb.DuckDBPyConnection

_DATA_MIGRATIONS = {
    "0035_standardise_result_names.sql": m0035.apply,
    "0036_alchester_rc_alias.sql": m0036.apply,
}


@contextmanager
def transaction(db: Connection) -> Iterator[None]:
    """Commit a set of writes together and roll back on failure."""
    db.begin()
    try:
        yield
        db.commit()
    except BaseException:
        with suppress(duckdb.TransactionException):
            db.rollback()
        raise


def get_db_path() -> str:
    """Return the database path from ``DATABASE_URL`` or the default location."""
    return os.environ.get("DATABASE_URL", str(DEFAULT_DB_PATH))


def connect(db_path: str) -> Connection:
    """Open a DuckDB connection, creating the parent directory when needed."""
    if db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(db_path)


def run_migrations(
    con: Connection, migrations_dir: Path = DEFAULT_MIGRATIONS_DIR
) -> None:
    """Apply any unapplied SQL migrations from *migrations_dir* in order."""
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS _migrations (
            filename  VARCHAR PRIMARY KEY,
            applied_at TIMESTAMP DEFAULT current_timestamp
        )
        """
    )
    if not migrations_dir.exists():
        return

    applied = {
        row[0] for row in con.execute("SELECT filename FROM _migrations").fetchall()
    }

    for migration_file in sorted(migrations_dir.glob("*.sql")):
        if migration_file.name not in applied:
            sql = migration_file.read_text(encoding="utf-8")
            migration = _DATA_MIGRATIONS.get(migration_file.name)
            if migration is None:
                con.execute(sql)
                con.execute(
                    "INSERT INTO _migrations (filename) VALUES (?)",
                    [migration_file.name],
                )
                continue
            con.execute("BEGIN")
            try:
                migration(con, sql)
                con.execute(
                    "INSERT INTO _migrations (filename) VALUES (?)",
                    [migration_file.name],
                )
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise
