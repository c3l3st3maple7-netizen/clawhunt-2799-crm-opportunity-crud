"""Fixtures: a real PostgreSQL 16 schema built by Alembic, and API helpers."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

if not os.environ.get("DATABASE_URL"):
    raise RuntimeError(
        "DATABASE_URL must point at a PostgreSQL 16 database; run `sh scripts/test.sh` "
        "or export a DSN such as postgresql+psycopg://user:pass@127.0.0.1:5432/db"
    )

from crm.core import DEFAULT_ORG_ID, DEFAULT_SITE_ID, SessionLocal, engine  # noqa: E402
from crm.main import app  # noqa: E402

PERMS = "crm.opportunity.read,crm.opportunity.write,crm.opportunity.delete"
READ_ONLY = "crm.opportunity.read"
WRITE_ONLY = "crm.opportunity.write"
DELETE_ONLY = "crm.opportunity.delete"
OTHER_ORG_ID = uuid.UUID("99999999-9999-4999-8999-999999999999")
TABLES = "crm_opportunity, crm_company"


@pytest.fixture(scope="session", autouse=True)
def migrated_schema() -> Iterator[None]:
    """The schema comes from `alembic upgrade head`, never from create_all."""
    with engine.connect() as conn:
        revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        tables = set(
            conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")).scalars()
        )
    assert revision is not None, "run `sh scripts/test.sh` (alembic upgrade head first)"
    assert {"crm_company", "crm_opportunity", "alembic_version"} <= tables, tables
    yield


@pytest.fixture(autouse=True)
def clean(migrated_schema: None) -> Iterator[None]:
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app, headers={"X-Permissions": PERMS}) as test_client:
        yield test_client


@pytest.fixture()
def company() -> uuid.UUID:
    return make_company()


def make_company(org_id: uuid.UUID = DEFAULT_ORG_ID, name: str = "虚构企业 A") -> uuid.UUID:
    with SessionLocal() as session:
        row = session.execute(
            text(
                "INSERT INTO crm_company (id, org_id, site_id, name) "
                "VALUES (:id, :org, :site, :name) RETURNING id"
            ),
            {"id": uuid.uuid4(), "org": org_id, "site": DEFAULT_SITE_ID, "name": name},
        ).scalar_one()
        session.commit()
        return row


def opp_body(company_id: uuid.UUID, **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "company_id": str(company_id),
        "name": "2027 年战略会员续约（虚构）",
        "expected_first_year_amount_fen": 199950,
        "membership_tier": "strategic",
        "space_requirement": {
            "space_type": "private_office",
            "seats_needed": 24,
            "area_sqm": "120.50",
            "expected_move_in_date": "2027-03-01",
        },
        "expected_close_date": "2026-12-20",
    }
    body.update(overrides)
    return body


def create(client: TestClient, company_id: uuid.UUID, **overrides: object) -> dict:
    response = client.post("/api/crm/opportunities", json=opp_body(company_id, **overrides))
    assert response.status_code == 201, response.text
    return response.json()


def patch(
    client: TestClient, opp_id: str, token: str, headers: dict[str, str] | None = None, **fields: object
):
    body = {"updated_at": token, **fields}
    return client.patch(f"/api/crm/opportunities/{opp_id}", json=body, headers=headers)


def token_of(client: TestClient, opp_id: str) -> str:
    return client.get(f"/api/crm/opportunities/{opp_id}").json()["updated_at"]


def set_stage(opp_id: str, stage: str) -> None:
    """Stand-in for the stage-advance ticket, which owns stage/win_probability/lost_reason."""
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE crm_opportunity SET stage = :stage, win_probability = NULL, "
                "lost_reason = NULL, closed_at = NULL WHERE id = :id"
            ),
            {"stage": stage, "id": opp_id},
        )


def flat_columns(opp_id: str) -> dict[str, object]:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT space_type, seats_needed, area_sqm, expected_move_in_date "
                "FROM crm_opportunity WHERE id = :id"
            ),
            {"id": opp_id},
        ).one()
    return {
        "space_type": row.space_type,
        "seats_needed": row.seats_needed,
        "area_sqm": None if row.area_sqm is None else str(row.area_sqm),
        "expected_move_in_date": None
        if row.expected_move_in_date is None
        else row.expected_move_in_date.isoformat(),
    }


def headers(*, permissions: str = PERMS, user: str = "user-0001", org: uuid.UUID | None = None):
    return {
        "X-Permissions": permissions,
        "X-User-Id": user,
        "X-Org-Id": str(org or DEFAULT_ORG_ID),
    }
