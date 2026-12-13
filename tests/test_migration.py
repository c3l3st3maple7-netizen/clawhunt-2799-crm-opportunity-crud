"""The Alembic migration must go up, down and back up on a real PostgreSQL 16."""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _parts() -> dict[str, str]:
    dsn = os.environ["DATABASE_URL"].replace("postgresql+psycopg", "postgresql")
    parsed = urlsplit(dsn)
    return {
        "host": parsed.hostname or "127.0.0.1",
        "port": str(parsed.port or 5432),
        "user": unquote(parsed.username or "postgres"),
        "password": unquote(parsed.password or ""),
        "database": (parsed.path or "/postgres").lstrip("/"),
    }


def connect(parts: dict[str, str], database: str):  # noqa: ANN201 - psycopg connection
    import psycopg

    return psycopg.connect(
        host=parts["host"],
        port=parts["port"],
        user=parts["user"],
        password=parts["password"] or None,
        dbname=database,
    )


@pytest.fixture()
def scratch_database() -> Iterator[str]:
    parts = _parts()
    name = f"qa_2799_mig_{uuid.uuid4().hex[:8]}"
    try:
        with connect(parts, "postgres") as conn:
            conn.autocommit = True
            conn.execute(f'CREATE DATABASE "{name}"')
    except Exception as exc:  # pragma: no cover - depends on role privileges
        pytest.skip(f"cannot create a scratch database: {exc}")
    url = f"postgresql+psycopg://{parts['user']}:{parts['password']}@{parts['host']}:{parts['port']}/{name}"
    yield url
    with connect(parts, "postgres") as conn:
        conn.autocommit = True
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def run_alembic(url: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": url}
    return subprocess.run(
        ["python3", "-m", "alembic", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def test_migration_round_trip_and_no_drift(scratch_database: str) -> None:
    up = run_alembic(scratch_database, "upgrade", "head")
    assert up.returncode == 0, up.stderr

    check = run_alembic(scratch_database, "check")
    assert check.returncode == 0, check.stderr
    assert "No new upgrade operations detected" in (check.stdout + check.stderr)

    down = run_alembic(scratch_database, "downgrade", "base")
    assert down.returncode == 0, down.stderr

    again = run_alembic(scratch_database, "upgrade", "head")
    assert again.returncode == 0, again.stderr

    parts = _parts()
    name = scratch_database.rsplit("/", 1)[-1]
    with connect(parts, name) as conn:
        tables = conn.execute(
            "select tablename from pg_tables where schemaname = 'public' order by tablename"
        ).fetchall()
        columns = conn.execute(
            "select column_name, data_type, numeric_precision, numeric_scale "
            "from information_schema.columns "
            "where table_name = 'crm_opportunity' and column_name in "
            "('area_sqm','expected_first_year_amount_fen','seats_needed','space_type')"
        ).fetchall()
        checks = conn.execute(
            "select conname from pg_constraint where conrelid = 'crm_opportunity'::regclass "
            "and contype = 'c' order by conname"
        ).fetchall()
    assert [row[0] for row in tables] == ["alembic_version", "crm_company", "crm_opportunity"]

    by_name = {row[0]: row[1:] for row in columns}
    assert by_name["area_sqm"] == ("numeric", 10, 2)
    assert by_name["expected_first_year_amount_fen"][0] == "bigint"
    assert by_name["seats_needed"][0] == "integer"
    assert by_name["space_type"][0] == "character varying"

    names = {row[0] for row in checks}
    assert {
        "ck_crm_opportunity_stage",
        "ck_crm_opportunity_amount",
        "ck_crm_opportunity_tier",
        "ck_crm_opportunity_seats",
        "ck_crm_opportunity_area",
        "ck_crm_opportunity_win_probability",
    } <= names
