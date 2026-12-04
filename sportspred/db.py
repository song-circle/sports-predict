"""PostgreSQL 연결과 마이그레이션(번호 붙은 SQL 파일을 순서대로 한 번씩)."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import psycopg
from psycopg.rows import dict_row

from sportspred import config

MIGRATIONS = Path(__file__).resolve().parent / "migrations"


def connect(url: str | None = None) -> psycopg.Connection:
    return psycopg.connect(url or config.database_url(), row_factory=dict_row, autocommit=False)


@contextmanager
def session(url: str | None = None) -> Iterator[psycopg.Connection]:
    conn = connect(url)
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate(conn: psycopg.Connection) -> list[str]:
    """아직 적용하지 않은 마이그레이션을 적용하고 이름 목록을 돌려준다."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
    )
    done = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
    applied = []
    for path in sorted(MIGRATIONS.glob("*.sql")):
        if path.stem in done:
            continue
        conn.execute(path.read_text(encoding="utf-8"))
        conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (path.stem,))
        applied.append(path.stem)
    conn.commit()
    return applied


def reset(conn: psycopg.Connection) -> None:
    """테스트용: public 스키마를 비우고 다시 만든다."""
    conn.execute("DROP SCHEMA public CASCADE")
    conn.execute("CREATE SCHEMA public")
    conn.commit()
