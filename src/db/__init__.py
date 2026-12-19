"""SQL files and the helper that applies the schema."""

from pathlib import Path

SQL_DIR = Path(__file__).resolve().parent
SCHEMA_SQL = (SQL_DIR / "schema.sql").read_text()
SEARCH_SQL = (SQL_DIR / "search.sql").read_text()


def apply_schema(conn) -> None:
    """Create the extension and tables if they do not exist yet."""
    conn.execute(SCHEMA_SQL)
