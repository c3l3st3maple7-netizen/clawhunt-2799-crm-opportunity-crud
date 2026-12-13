"""Optimistic locking under real concurrency (not just a sequential stale read)."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from crm.core import SessionLocal
from crm.main import app
from tests.conftest import PERMS, create, patch


def _client() -> TestClient:
    return TestClient(app, headers={"X-Permissions": PERMS})


def _race(first: Callable[[], int], second: Callable[[], int]) -> list[int]:
    barrier = threading.Barrier(2, timeout=20)

    def run(action: Callable[[], int]) -> int:
        barrier.wait()
        return action()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run, first), pool.submit(run, second)]
        return [future.result(timeout=60) for future in futures]


def _name_of(opp_id: str) -> str:
    with SessionLocal() as session:
        return session.execute(
            text("SELECT name FROM crm_opportunity WHERE id = :id"), {"id": opp_id}
        ).scalar_one()


def test_two_writers_with_the_same_token_cannot_both_win(company: uuid.UUID) -> None:
    created = create(_client(), company)
    token = created["updated_at"]

    def writer(name: str) -> Callable[[], int]:
        def run() -> int:
            return patch(_client(), created["id"], token, name=name).status_code

        return run

    codes = sorted(_race(writer("쓰레드 A"), writer("쓰레드 B")))
    assert codes == [200, 409], codes
    assert _name_of(created["id"]) in {"쓰레드 A", "쓰레드 B"}


def test_concurrent_writers_on_different_fields_do_not_merge(company: uuid.UUID) -> None:
    created = create(_client(), company)
    token = created["updated_at"]

    def rename() -> int:
        return patch(_client(), created["id"], token, name="并发改名").status_code

    def reamount() -> int:
        return patch(_client(), created["id"], token, expected_first_year_amount_fen=777).status_code

    codes = sorted(_race(rename, reamount))
    assert codes == [200, 409], codes

    with SessionLocal() as session:
        row = session.execute(
            text("SELECT name, expected_first_year_amount_fen FROM crm_opportunity WHERE id = :id"),
            {"id": created["id"]},
        ).one()
    if row.name == "并发改名":
        assert row.expected_first_year_amount_fen == 199950  # the loser's field is untouched
    else:
        assert row.expected_first_year_amount_fen == 777
        assert row.name == "2027 年战略会员续约（虚构）"


def test_a_long_chain_of_writes_stays_strictly_monotonic(company: uuid.UUID) -> None:
    created = create(_client(), company)
    token = created["updated_at"]
    tokens = [token]
    for index in range(25):
        response = patch(_client(), created["id"], token, name=f"第 {index} 次改名")
        assert response.status_code == 200, response.text
        token = response.json()["updated_at"]
        tokens.append(token)
    assert len(set(tokens)) == len(tokens)
    assert tokens == sorted(tokens)


@pytest.mark.parametrize("attempt", [0, 1, 2])
def test_stale_token_never_wins(company: uuid.UUID, attempt: int) -> None:
    created = create(_client(), company)
    stale = created["updated_at"]
    current = stale
    for index in range(attempt + 1):
        response = patch(_client(), created["id"], current, name=f"w{index}")
        assert response.status_code == 200
        current = response.json()["updated_at"]
    conflict = patch(_client(), created["id"], stale, name="stale")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "CRM_OPPORTUNITY_STALE"
    assert "current_updated_at" in conflict.json()


def test_separate_opportunities_do_not_block_each_other(company: uuid.UUID) -> None:
    first = create(_client(), company, name="A")
    second = create(_client(), company, name="B")

    def writer(opp: dict, name: str) -> Callable[[], int]:
        def run() -> int:
            return patch(_client(), opp["id"], opp["updated_at"], name=name).status_code

        return run

    codes = sorted(_race(writer(first, "A2"), writer(second, "B2")))
    assert codes == [200, 200]
    assert _name_of(first["id"]) == "A2"
    assert _name_of(second["id"]) == "B2"
