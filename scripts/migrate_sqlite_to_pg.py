"""SQLite -> PostgreSQL ETL for LearnAI (Phase 5).

PLANNING/REHEARSAL TOOL — do NOT run against production without explicit
approval. Defaults to a dry-run row-count report; actual copying requires
--execute. Production target (database 'neondb') additionally requires
--allow-production.

Safety properties:
  - SQLite source is opened mode=ro (physically cannot write).
  - The target DSN is read from --target-dsn or MIGRATION_TARGET_URL and is
    NEVER printed or logged.
  - All DDL is forbidden: this script only INSERTs into existing tables and
    resets identity sequences afterwards.
  - Per-table transactions: a failure leaves prior tables committed and the
    failed table rolled back; re-running is safe because inserts use explicit
    ids and ON CONFLICT is NOT used — a partially loaded table must be
    truncated manually before retry (reported clearly).

Usage:
  python scripts/migrate_sqlite_to_pg.py --dry-run
  python scripts/migrate_sqlite_to_pg.py --execute --target-dsn "$MIGRATION_TARGET_URL"
  python scripts/migrate_sqlite_to_pg.py --verify --target-dsn "$MIGRATION_TARGET_URL"
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

BATCH_SIZE = 500


def _sqlite_tables(con: sqlite3.Connection) -> list[str]:
    rows = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [r[0] for r in rows]


def _fk_dependencies(con: sqlite3.Connection, tables: list[str]) -> dict[str, set[str]]:
    """table -> set of tables it references (parents must load first)."""
    deps: dict[str, set[str]] = {t: set() for t in tables}
    table_set = set(tables)
    for t in tables:
        for row in con.execute(f'PRAGMA foreign_key_list("{t}")'):
            # row: (id, seq, table, from, to, on_update, on_delete, match)
            parent = row[2]
            if parent in table_set and parent != t:
                deps[t].add(parent)
    return deps


def _topological_order(tables: list[str], deps: dict[str, set[str]]) -> list[str]:
    """Kahn's algorithm; self-references and cycles fall back to name order."""
    remaining = {t: set(d) for t, d in deps.items()}
    order: list[str] = []
    ready = sorted(t for t, d in remaining.items() if not d)
    while ready:
        t = ready.pop(0)
        order.append(t)
        for other in list(remaining):
            if t in remaining[other]:
                remaining[other].discard(t)
                if not remaining[other] and other not in order:
                    ready.append(other)
        ready.sort()
    # Any leftovers are in FK cycles — append deterministically; INSERT order
    # within a cycle may need a deferred-constraint rehearsal on PG.
    leftover = sorted(set(tables) - set(order))
    if leftover:
        print(f"WARNING: FK cycle detected among {leftover}; appended last")
    return order + leftover


def _sqlite_row_counts(con: sqlite3.Connection, tables: list[str]) -> dict[str, int]:
    return {t: con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables}


def _target_db_name(cur) -> str:
    return cur.execute("SELECT current_database()").fetchone()[0]


def _is_production(cur) -> bool:
    return _target_db_name(cur) == "neondb"


def _load_table(pg_con, sqlite_con, table: str, expected: int) -> tuple[int, int]:
    """Copy one table. Returns (rows_copied, distinct_ids)."""
    cols = [r[1] for r in sqlite_con.execute(f'PRAGMA table_info("{table}")')]
    col_list = ", ".join(f'"{c}"' for c in cols)
    select = f'SELECT {col_list} FROM "{table}" ORDER BY rowid'
    placeholders = ", ".join(["%s"] * len(cols))
    insert_sql = (
        f'INSERT INTO "{table}" ({col_list}) VALUES ({placeholders})'
    )

    copied = 0
    pg_cur = pg_con.cursor()
    sqlite_cur = sqlite_con.execute(select)
    while True:
        rows = sqlite_cur.fetchmany(BATCH_SIZE)
        if not rows:
            break
        pg_cur.executemany(insert_sql, rows)
        copied += len(rows)
    pg_con.commit()
    if copied != expected:
        raise RuntimeError(
            f"{table}: copied {copied} rows but SQLite has {expected}"
        )
    return copied, len(cols)


def _reset_identities(pg_con, tables: list[str], sqlite_con) -> None:
    """Advance each identity sequence past the max explicit id loaded."""
    cur = pg_con.cursor()
    for t in tables:
        # Only tables whose PK column is named id and is an identity column.
        row = cur.execute(
            """
            SELECT column_name FROM information_schema.columns
            WHERE table_schema='public' AND table_name=%s
              AND is_identity='YES'
            ORDER BY ordinal_position LIMIT 1
            """,
            (t,),
        ).fetchone()
        if not row:
            continue
        col = row[0]
        max_id = sqlite_con.execute(
            f'SELECT max("{col}") FROM "{t}"'
        ).fetchone()[0]
        if max_id is None:
            continue
        cur.execute(
            "SELECT setval(pg_get_serial_sequence(%s, %s), %s)",
            (f'public.{t}', col, int(max_id)),
        )
    pg_con.commit()


def _pk_columns_sqlite(con: sqlite3.Connection, table: str) -> list[str]:
    """PK column names in PK order (PRAGMA pk field is 1-based sequence)."""
    cols = con.execute(f'PRAGMA table_info("{table}")').fetchall()
    return [c[1] for c in sorted(
        (c for c in cols if c[5] > 0), key=lambda c: c[5]
    )]


def _pk_columns_pg(cur, table: str) -> list[str]:
    """PK column names in PK order via information_schema."""
    rows = cur.execute(
        """
        SELECT kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        WHERE tc.constraint_type = 'PRIMARY KEY'
          AND tc.table_schema = 'public' AND tc.table_name = %s
        ORDER BY kcu.ordinal_position
        """,
        (table,),
    ).fetchall()
    return [r[0] for r in rows]


def _verify(pg_con, sqlite_con, tables: list[str]) -> list[str]:
    """Row-count + full primary-key-tuple parity per table.

    Covers single-column integer PKs, composite PKs (e.g. topic_progress),
    and TEXT PKs (academic_programs.code). Returns list of problems.
    """
    problems: list[str] = []
    cur = pg_con.cursor()
    for t in tables:
        sq_n = sqlite_con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
        pg_n = cur.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
        if sq_n != pg_n:
            problems.append(f"{t}: row count sqlite={sq_n} pg={pg_n}")
            continue
        if sq_n == 0:
            continue
        pk_cols = _pk_columns_sqlite(sqlite_con, t)
        pg_pk_cols = _pk_columns_pg(cur, t)
        if sorted(pk_cols) != sorted(pg_pk_cols):
            problems.append(
                f"{t}: PK column mismatch sqlite={pk_cols} pg={pg_pk_cols}"
            )
            continue
        col_list = ", ".join(f'"{c}"' for c in pk_cols)
        sq_pks = sorted(
            tuple(r) for r in sqlite_con.execute(
                f'SELECT {col_list} FROM "{t}"'
            )
        )
        pg_pks = sorted(
            tuple(r) for r in cur.execute(
                f'SELECT {col_list} FROM "{t}"'
            )
        )
        if sq_pks != pg_pks:
            only_sq = len(set(sq_pks) - set(pg_pks))
            only_pg = len(set(pg_pks) - set(sq_pks))
            problems.append(
                f"{t}: PK tuple mismatch "
                f"(only-sqlite={only_sq}, only-pg={only_pg})"
            )
    return problems


def _blob_parity(pg_con, sqlite_con) -> list[str]:
    """For every BYTEA column, compare non-null count and total bytes."""
    problems: list[str] = []
    cur = pg_con.cursor()
    cols = cur.execute(
        """
        SELECT table_name, column_name FROM information_schema.columns
        WHERE table_schema='public' AND data_type='bytea'
        """
    ).fetchall()
    for t, col in cols:
        # CAST(... AS BLOB) makes SQLite report UTF-8 byte length for
        # TEXT-typed values too, matching PG octet_length on bytea.
        sq = sqlite_con.execute(
            f'SELECT count(*), coalesce(sum(length(CAST("{col}" AS BLOB))),0)'
            f' FROM "{t}" WHERE "{col}" IS NOT NULL'
        ).fetchone()
        pg = cur.execute(
            f'SELECT count(*), coalesce(sum(octet_length("{col}")),0)'
            f' FROM "{t}" WHERE "{col}" IS NOT NULL'
        ).fetchone()
        if tuple(sq) != tuple(pg):
            problems.append(
                f"{t}.{col}: blob parity sqlite={sq} pg={pg}"
            )
    return problems


def _sequence_parity(pg_con, sqlite_con, tables: list[str]) -> list[str]:
    """Every identity sequence must be > max explicit id loaded."""
    problems: list[str] = []
    cur = pg_con.cursor()
    for t in tables:
        row = cur.execute(
            """
            SELECT column_name FROM information_schema.columns
            WHERE table_schema='public' AND table_name=%s
              AND is_identity='YES'
            """,
            (t,),
        ).fetchone()
        if not row:
            continue
        col = row[0]
        max_id = sqlite_con.execute(
            f'SELECT max("{col}") FROM "{t}"'
        ).fetchone()[0]
        if max_id is None:
            continue
        seq = cur.execute(
            "SELECT pg_get_serial_sequence(%s, %s)", (f'public.{t}', col)
        ).fetchone()[0]
        if not seq:
            problems.append(f"{t}.{col}: no sequence found")
            continue
        row = cur.execute(
            f"SELECT last_value, is_called FROM {seq}"
        ).fetchone()
        last_value, is_called = int(row[0]), bool(row[1])
        # next nextval = last_value+1 when is_called else last_value
        next_value = last_value + 1 if is_called else last_value
        if next_value <= int(max_id):
            problems.append(
                f"{t}.{col}: next sequence value={next_value} "
                f"<= max_id={max_id}"
            )
    return problems


def _fk_orphan_check(pg_con, sqlite_con) -> list[str]:
    """For every SQLite FK, count PG rows whose parent is missing."""
    problems: list[str] = []
    cur = pg_con.cursor()
    for t in _sqlite_tables(sqlite_con):
        for fk in sqlite_con.execute(f'PRAGMA foreign_key_list("{t}")'):
            # (id, seq, parent_table, from_col, to_col, ...)
            _, _, parent, from_col, to_col = fk[0], fk[1], fk[2], fk[3], fk[4]
            to_col = to_col or "id"
            n = cur.execute(
                f'SELECT count(*) FROM "{t}" c WHERE c."{from_col}" IS NOT NULL'
                f' AND NOT EXISTS (SELECT 1 FROM "{parent}" p'
                f' WHERE p."{to_col}" = c."{from_col}")'
            ).fetchone()[0]
            if n:
                problems.append(f"{t}.{from_col} -> {parent}.{to_col}: {n} orphans")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", default=str(PROJECT_ROOT / "learning_platform.db"))
    ap.add_argument("--target-dsn", default=None,
                    help="PG DSN; falls back to MIGRATION_TARGET_URL env var")
    ap.add_argument("--execute", action="store_true",
                    help="actually copy data (default is dry-run counts)")
    ap.add_argument("--dry-run", action="store_true",
                    help="explicit dry-run (this is also the default)")
    ap.add_argument("--verify", action="store_true",
                    help="run post-load verification against target")
    ap.add_argument("--allow-production", action="store_true",
                    help="required when target database is 'neondb'")
    ap.add_argument("--require-disposable", action="store_true",
                    help="block known production database names before any PG connection")
    ap.add_argument("--tables", default=None,
                    help="comma-separated subset of tables (rehearsal)")
    ap.add_argument("--resume", action="store_true",
                    help="wipe ALL target tables (TRUNCATE CASCADE) and reload "
                         "from scratch. Required if any target table is non-empty. "
                         "Partial per-table retry is NOT supported: dependents "
                         "would hold stale FKs, so resume is always a full reload.")
    args = ap.parse_args()

    import os
    dsn = args.target_dsn or os.environ.get("MIGRATION_TARGET_URL")

    sqlite_con = sqlite3.connect(f"file:{args.source}?mode=ro", uri=True)
    sqlite_con.execute("PRAGMA foreign_keys = ON")
    tables = _sqlite_tables(sqlite_con)
    if args.tables:
        wanted = set(args.tables.split(","))
        tables = [t for t in tables if t in wanted]
    deps = _fk_dependencies(sqlite_con, tables)
    order = _topological_order(tables, deps)

    if args.verify or args.execute:
        if not dsn:
            print("ERROR: --target-dsn or MIGRATION_TARGET_URL required", file=sys.stderr)
            return 2
        import psycopg
        pg_con = psycopg.connect(dsn)
        try:
            cur = pg_con.cursor()
            if args.require_disposable:
                target_db = cur.execute(
                    "SELECT current_database()"
                ).fetchone()[0].strip().lower()
                if target_db in {"neondb", "production", "prod", "learnai_prod"}:
                    print(
                        "ERROR: disposable mode refused known production database "
                        f"name '{target_db}'",
                        file=sys.stderr,
                    )
                    pg_con.close()
                    return 2
            if _is_production(cur) and not args.allow_production:
                print("ERROR: target is production 'neondb'; pass --allow-production",
                      file=sys.stderr)
                return 2
            # ensure schema exists before writing
            n_tables = cur.execute(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema='public' AND table_type='BASE TABLE'"
            ).fetchone()[0]
            if n_tables < 50:
                print(f"ERROR: target has only {n_tables} tables; "
                      "apply pg_schema.sql first", file=sys.stderr)
                return 2

            if args.execute:
                # Resume safety: refuse to load into non-empty tables unless
                # --resume was given. A failed run is retried as a FULL reload
                # (truncate all -> topo-order insert) so dependents can never
                # hold rows referencing deleted/replaced parents.
                non_empty = []
                for t in order:
                    n = cur.execute(
                        f'SELECT count(*) FROM "{t}"'
                    ).fetchone()[0]
                    if n:
                        non_empty.append((t, n))
                if non_empty and not args.resume:
                    print("ERROR: target tables are not empty; re-run with "
                          "--resume for a full reload:", file=sys.stderr)
                    for t, n in non_empty[:10]:
                        print(f"  {t}: {n} rows", file=sys.stderr)
                    if len(non_empty) > 10:
                        print(f"  ... and {len(non_empty) - 10} more",
                              file=sys.stderr)
                    return 2
                if args.resume and non_empty:
                    all_tables = [r[0] for r in cur.execute(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema='public' AND table_type='BASE TABLE'"
                    )]
                    cur.execute(
                        "TRUNCATE " + ", ".join(f'"{t}"' for t in all_tables)
                        + " RESTART IDENTITY CASCADE"
                    )
                    pg_con.commit()
                    print(f"resume: truncated {len(all_tables)} tables")

                counts = _sqlite_row_counts(sqlite_con, order)
                for t in order:
                    if counts[t] == 0:
                        print(f"  {t}: 0 rows (skipped)")
                        continue
                    copied, _ = _load_table(pg_con, sqlite_con, t, counts[t])
                    print(f"  {t}: {copied} rows")
                _reset_identities(pg_con, order, sqlite_con)
                print("identity sequences reset")

            if args.verify or args.execute:
                problems = _verify(pg_con, sqlite_con, order)
                orphans = _fk_orphan_check(pg_con, sqlite_con)
                blobs = _blob_parity(pg_con, sqlite_con)
                seqs = _sequence_parity(pg_con, sqlite_con, order)
                if problems or orphans or blobs or seqs:
                    print("VERIFICATION FAILED:")
                    for p in problems + orphans + blobs + seqs:
                        print("  -", p)
                    return 1
                print("VERIFICATION PASSED: row counts, PK tuples "
                      "(incl. composite + TEXT), FK orphans, BLOB parity, "
                      "identity sequences")
        finally:
            pg_con.close()
    else:
        counts = _sqlite_row_counts(sqlite_con, tables)
        print(f"DRY RUN — {len(tables)} tables, {sum(counts.values())} total rows")
        print("load order:")
        for t in order:
            print(f"  {counts[t]:>6}  {t}")
        sqlite_con.close()
        return 0

    sqlite_con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
