"""PostgreSQL -> SQLite reverse ETL (rollback delta tool).

Used ONLY for rollback reconciliation after a PG cutover: copies rows
from the PG database back into a SQLite database that already has the
application schema (e.g. a restored backup or a fresh file built from
sqlite_master DDL). NEVER point --target-sqlite at the live
learning_platform.db — the script refuses that path.

Modes:
  --dry-run (default): print PG row counts + load order only.
  --execute: copy all rows (requires empty target tables or --resume).
  --verify: row-count + PK-tuple + FK-orphan parity check.

The target DSN comes from --source-dsn or MIGRATION_TARGET_URL / DATABASE_URL.
Credentials are never printed.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

LIVE_DB = (PROJECT_ROOT / "learning_platform.db").resolve()
BATCH = 500


def _refuse_live(path: Path) -> None:
    if path.resolve() == LIVE_DB:
        raise SystemExit(
            "REFUSING: target resolves to the live learning_platform.db. "
            "Rollback writes must go to a restored backup or scratch file."
        )


def _pg_tables(cur) -> list[str]:
    return [r[0] for r in cur.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema='public' AND table_type='BASE TABLE' "
        "ORDER BY table_name"
    )]


def _pg_fk_deps(cur, tables: list[str]) -> dict[str, set[str]]:
    """child -> parent tables, via pg_catalog (unambiguous)."""
    tset = set(tables)
    deps = {t: set() for t in tables}
    rows = cur.execute(
        """
        SELECT cl.relname, pl.relname
        FROM pg_constraint c
        JOIN pg_class cl ON cl.oid = c.conrelid
        JOIN pg_class pl ON pl.oid = c.confrelid
        JOIN pg_namespace n ON n.oid = cl.relnamespace
        WHERE c.contype='f' AND n.nspname='public'
        """
    ).fetchall()
    for child, parent in rows:
        if child in tset and parent in tset and child != parent:
            deps[child].add(parent)
    return deps


def _topo(tables, deps):
    remaining = {t: set(d) for t, d in deps.items()}
    order, ready = [], sorted(t for t, d in remaining.items() if not d)
    while ready:
        t = ready.pop(0)
        order.append(t)
        for o in list(remaining):
            if t in remaining[o]:
                remaining[o].discard(t)
                if not remaining[o] and o not in order:
                    ready.append(o)
        ready.sort()
    leftover = sorted(set(tables) - set(order))
    if leftover:
        print(f"WARNING: FK cycle among {leftover}; appended last")
    return order + leftover


def _pg_columns(cur, table):
    return [r[0] for r in cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name=%s "
        "ORDER BY ordinal_position", (table,))]


def _sqlite_columns(sq, table):
    return [r[1] for r in sq.execute(f'PRAGMA table_info("{table}")')]


def _convert(v):
    if isinstance(v, memoryview):
        return bytes(v)
    if isinstance(v, (datetime, date)):
        return v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, datetime) else v.isoformat()
    return v


def _load_table(pg_cur, sq, table, cols):
    col_list = ", ".join(f'"{c}"' for c in cols)
    rows = pg_cur.execute(f'SELECT {col_list} FROM "{table}"').fetchall()
    if not rows:
        return 0
    ph = ", ".join("?" * len(cols))
    ins = f'INSERT INTO "{table}" ({col_list}) VALUES ({ph})'
    data = [tuple(_convert(v) for v in r) for r in rows]
    sq.executemany(ins, data)
    return len(rows)


def _pk_columns_info(cur, table):
    """PG PK columns in PK order."""
    rows = cur.execute(
        """
        SELECT kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
         AND tc.table_name = kcu.table_name
        WHERE tc.constraint_type = 'PRIMARY KEY'
          AND tc.table_schema = 'public' AND tc.table_name = %s
        ORDER BY kcu.ordinal_position
        """,
        (table,),
    ).fetchall()
    return [r[0] for r in rows]


def _pk_columns_sqlite(sq, table):
    cols = sq.execute(f'PRAGMA table_info("{table}")').fetchall()
    return [c[1] for c in sorted((c for c in cols if c[5] > 0),
                                 key=lambda c: c[5])]


def _verify_full(pg_cur, sq, tables):
    """Row counts + full PK-tuple parity + BLOB byte parity per table."""
    problems = []
    for t in tables:
        try:
            pg_n = pg_cur.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
            sq_n = sq.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
        except sqlite3.OperationalError:
            problems.append(f"{t}: missing in target")
            continue
        if pg_n != sq_n:
            problems.append(f"{t}: row count pg={pg_n} sqlite={sq_n}")
            continue
        if pg_n == 0:
            continue
        pk_pg = _pk_columns_info(pg_cur, t)
        pk_sq = _pk_columns_sqlite(sq, t)
        if sorted(pk_pg) != sorted(pk_sq):
            problems.append(f"{t}: PK cols pg={pk_pg} sqlite={pk_sq}")
            continue
        col_list = ", ".join(f'"{c}"' for c in pk_pg)
        pg_pks = sorted(tuple(r) for r in pg_cur.execute(
            f'SELECT {col_list} FROM "{t}"'))
        sq_pks = sorted(tuple(r) for r in sq.execute(
            f'SELECT {col_list} FROM "{t}"'))
        # normalize datetime->str for comparison safety
        pg_pks = [tuple(_convert(v) for v in r) for r in pg_pks]
        sq_pks = [tuple(_convert(v) for v in r) for r in sq_pks]
        if pg_pks != sq_pks:
            problems.append(
                f"{t}: PK tuple mismatch "
                f"(only-pg={len(set(pg_pks)-set(sq_pks))}, "
                f"only-sqlite={len(set(sq_pks)-set(pg_pks))})")
            continue
        # BLOB parity for bytea columns
        for col in _bytea_columns(pg_cur, t):
            pg_b = pg_cur.execute(
                f'SELECT coalesce(sum(octet_length("{col}")),0) FROM "{t}" '
                f'WHERE "{col}" IS NOT NULL').fetchone()[0]
            sq_b = sq.execute(
                f'SELECT coalesce(sum(length(CAST("{col}" AS BLOB))),0) '
                f'FROM "{t}" WHERE "{col}" IS NOT NULL').fetchone()[0]
            if pg_b != sq_b:
                problems.append(f"{t}.{col}: blob bytes pg={pg_b} sqlite={sq_b}")
    return problems


def _bytea_columns(cur, table):
    return [r[0] for r in cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name=%s "
        "AND data_type='bytea'", (table,))]


def _counts(table_list, fetch):
    return {t: fetch(t) for t in table_list}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source-dsn", default=None)
    ap.add_argument("--target-sqlite", required=True)
    ap.add_argument("--execute", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--resume", action="store_true",
                    help="wipe all target tables and reload")
    args = ap.parse_args()

    target = Path(args.target_sqlite)
    _refuse_live(target)

    import os
    dsn = args.source_dsn or os.environ.get("MIGRATION_TARGET_URL") or os.environ.get("DATABASE_URL")
    if (args.execute or args.verify) and not dsn:
        print("ERROR: --source-dsn or MIGRATION_TARGET_URL/DATABASE_URL required",
              file=sys.stderr)
        return 2

    sq = sqlite3.connect(str(target))
    sq.execute("PRAGMA foreign_keys = ON")

    if args.execute or args.verify:
        import psycopg
        pg_con = psycopg.connect(dsn)
        cur = pg_con.cursor()
        tables = _pg_tables(cur)
        order = _topo(tables, _pg_fk_deps(cur, tables))

        if args.execute:
            non_empty = []
            for t in order:
                n = sq.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] \
                    if sq.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                        (t,)).fetchone() else -1
                if n:
                    non_empty.append((t, n))
            if non_empty and not args.resume:
                print("ERROR: target tables non-empty; use --resume",
                      file=sys.stderr)
                for t, n in non_empty[:10]:
                    print(f"  {t}: {n}", file=sys.stderr)
                return 2
            if args.resume and non_empty:
                for t in reversed(order):
                    sq.execute(f'DELETE FROM "{t}"')
                sq.commit()
                print("resume: target tables cleared")
            total = 0
            for t in order:
                cols = _pg_columns(cur, t)
                try:
                    sq_cols = set(_sqlite_columns(sq, t))
                except sqlite3.OperationalError:
                    print(f"  SKIP {t}: no such table in target")
                    continue
                cols = [c for c in cols if c in sq_cols]
                n = _load_table(cur, sq, t, cols)
                sq.commit()
                total += n
                if n:
                    print(f"  {t}: {n} rows")
            print(f"total copied: {total}")

        if args.verify or args.execute:
            problems = _verify_full(cur, sq, order)
            fk_violations = sq.execute("PRAGMA foreign_key_check").fetchall()
            for fv in fk_violations[:20]:
                problems.append(f"FK violation: {fv}")
            if problems:
                print("VERIFY FAILED:")
                for p in problems[:50]:
                    print("  -", p)
                if len(problems) > 50:
                    print(f"  ... and {len(problems)-50} more")
                pg_con.close(); sq.close()
                return 1
            print("VERIFY PASSED: row counts, PK tuples (incl. composite "
                  "+ TEXT), BLOB bytes, FK integrity")
        pg_con.close()
    else:
        if not dsn:
            print("ERROR: dry-run needs --source-dsn or env DSN", file=sys.stderr)
            return 2
        import psycopg
        pg_con = psycopg.connect(dsn)
        cur = pg_con.cursor()
        tables = _pg_tables(cur)
        order = _topo(tables, _pg_fk_deps(cur, tables))
        total = 0
        print(f"DRY RUN — {len(tables)} tables")
        for t in order:
            n = cur.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
            total += n
            print(f"  {n:>6}  {t}")
        print(f"  TOTAL {total}")
        pg_con.close()
    sq.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
