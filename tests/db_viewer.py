"""Interactive SQLite DB viewer (testing utility)."""

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence
from urllib.parse import quote


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = ROOT / "data" / "portfolios.db"

# Safety/performance: set to `None` to print every row.
MAX_ROWS_TO_DISPLAY: int | None = None


@dataclass(frozen=True)
class TableInfo:
    name: str
    row_count: int | None = None


def _open_readonly_sqlite(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        raise FileNotFoundError(f"Database file not found: {db_path}")

    absolute_posix = db_path.resolve().as_posix()
    db_uri = f"file:{quote(absolute_posix)}?mode=ro"
    conn = sqlite3.connect(db_uri, uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _list_tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name "
        "FROM sqlite_master "
        "WHERE type='table' AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name;"
    ).fetchall()
    return [row[0] for row in rows]

def _quote_ident(identifier: str) -> str:
    # SQLite identifier quoting: double quotes, with internal quotes doubled.
    return '"' + identifier.replace('"', '""') + '"'


def _row_count(conn: sqlite3.Connection, table_name: str) -> int:
    # Table names can't be parameterised; we only ever call this using names
    # obtained from sqlite_master (trusted within the database).
    ident = _quote_ident(table_name)
    row = conn.execute(f"SELECT COUNT(*) AS n FROM {ident};").fetchone()
    return int(row[0]) if row is not None else 0


def _get_columns(conn: sqlite3.Connection, table_name: str) -> list[str]:
    ident = _quote_ident(table_name)
    cols = conn.execute(f"PRAGMA table_info({ident});").fetchall()
    # PRAGMA table_info columns: cid, name, type, notnull, dflt_value, pk
    return [c[1] for c in cols]


def _fetch_rows(
    conn: sqlite3.Connection, table_name: str, limit: int | None
) -> list[sqlite3.Row]:
    ident = _quote_ident(table_name)
    if limit is None:
        return conn.execute(f"SELECT * FROM {ident};").fetchall()
    return conn.execute(f"SELECT * FROM {ident} LIMIT ?;", (limit,)).fetchall()


def _render_table_with_pandas(columns: Sequence[str], rows: Sequence[sqlite3.Row]) -> str:
    import pandas as pd

    records = [dict(r) for r in rows]
    df = pd.DataFrame.from_records(records, columns=list(columns))
    with pd.option_context(
        "display.max_rows",
        None,
        "display.max_columns",
        None,
        "display.width",
        0,
        "display.max_colwidth",
        None,
    ):
        return df.to_string(index=False)


def _render_table(columns: Sequence[str], rows: Sequence[sqlite3.Row]) -> str:
    if not rows:
        return "(no rows)"

    return _render_table_with_pandas(columns, rows)


def _prompt_table_choice(tables: Sequence[TableInfo]) -> str | None:
    print("\nAvailable tables:")
    for idx, info in enumerate(tables, start=1):
        suffix = "" if info.row_count is None else f" ({info.row_count} rows)"
        print(f"  {idx}. {info.name}{suffix}")
    print("  0. Exit")

    while True:
        choice = input("Select a table (number or name): ").strip()
        if choice.lower() in {"0", "q", "quit", "exit"}:
            return None

        if choice.isdigit():
            index = int(choice) - 1
            if 0 <= index < len(tables):
                return tables[index].name
            print("Invalid selection. Try again.")
            continue

        # Allow entering a table name directly.
        for info in tables:
            if info.name.lower() == choice.lower():
                return info.name
        print("Unknown table name. Try again.")


def _run_integrity_checks(conn: sqlite3.Connection) -> None:
    # integrity_check returns a single row with 'ok' for healthy DBs.
    try:
        integrity = conn.execute("PRAGMA integrity_check;").fetchone()
        integrity_msg = integrity[0] if integrity else "unknown"
        print(f"Integrity check: {integrity_msg}")
    except sqlite3.DatabaseError as exc:
        print(f"Integrity check: failed ({exc})")

    try:
        fk_rows = conn.execute("PRAGMA foreign_key_check;").fetchall()
        if not fk_rows:
            print("Foreign key check: ok")
        else:
            print(f"Foreign key check: {len(fk_rows)} issue(s)")
            for r in fk_rows[:10]:
                print(" ", tuple(r))
            if len(fk_rows) > 10:
                print("  ... (truncated)")
    except sqlite3.DatabaseError as exc:
        print(f"Foreign key check: failed ({exc})")


def main(db_path: Path = DEFAULT_DB_PATH) -> int:
    print("Fundsim DB Viewer")
    print("DB:", db_path)

    try:
        conn = _open_readonly_sqlite(db_path)
    except Exception as exc:
        print(f"Failed to open database: {exc}")
        return 1

    with conn:
        _run_integrity_checks(conn)

        table_names = _list_tables(conn)
        if not table_names:
            print("No tables found in the database.")
            return 0

        tables: list[TableInfo] = []
        for name in table_names:
            try:
                tables.append(TableInfo(name=name, row_count=_row_count(conn, name)))
            except sqlite3.DatabaseError:
                tables.append(TableInfo(name=name, row_count=None))

        while True:
            selected = _prompt_table_choice(tables)
            if selected is None:
                print("Goodbye.")
                return 0

            try:
                columns = _get_columns(conn, selected)
                rows = _fetch_rows(conn, selected, MAX_ROWS_TO_DISPLAY)
            except sqlite3.DatabaseError as exc:
                print(f"\nFailed to read table '{selected}': {exc}")
                continue

            print(f"\n=== {selected} ===")
            if MAX_ROWS_TO_DISPLAY is not None:
                print(f"(showing up to {MAX_ROWS_TO_DISPLAY} rows)")
            print(_render_table(columns, rows))


if __name__ == "__main__":
    main()
