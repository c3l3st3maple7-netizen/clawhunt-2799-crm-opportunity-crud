"""S2-CRM-014 acceptance tests (one block per acceptance criterion)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.conftest import (
    create,
    flat_columns,
    opp_body,
    patch,
    set_stage,
    token_of,
)


# ---------------------------------------------------------------- AC3: nested <-> flat
def test_ac3_space_requirement_writes_four_columns_and_reads_back(
    client: TestClient, company: uuid.UUID
) -> None:
    """AC3: space_requirement 写入后 4 个数据库列取值正确，读取时还原为同一嵌套结构。"""
    created = create(client, company)
    assert created["space_requirement"] == {
        "space_type": "private_office",
        "seats_needed": 24,
        "area_sqm": "120.50",
        "expected_move_in_date": "2027-03-01",
    }

    # 4 flat columns hold the values (raw SQL, not the ORM).
    assert flat_columns(created["id"]) == {
        "space_type": "private_office",
        "seats_needed": 24,
        "area_sqm": "120.50",
        "expected_move_in_date": "2027-03-01",
    }

    fetched = client.get(f"/api/crm/opportunities/{created['id']}")
    assert fetched.status_code == 200
    assert fetched.json()["space_requirement"] == created["space_requirement"]


def test_ac3_all_null_space_requirement_round_trips_as_null(client: TestClient, company: uuid.UUID) -> None:
    created = client.post("/api/crm/opportunities", json=opp_body(company, space_requirement=None)).json()
    assert created["space_requirement"] is None
    assert flat_columns(created["id"]) == {
        "space_type": None,
        "seats_needed": None,
        "area_sqm": None,
        "expected_move_in_date": None,
    }


def test_ac3_partial_space_requirement_leaves_other_columns_null(
    client: TestClient, company: uuid.UUID
) -> None:
    created = create(client, company, space_requirement={"seats_needed": 6})
    assert created["space_requirement"] == {
        "space_type": None,
        "seats_needed": 6,
        "area_sqm": None,
        "expected_move_in_date": None,
    }
    assert flat_columns(created["id"])["seats_needed"] == 6


def test_ac3_patch_replaces_all_four_columns(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    response = patch(
        client,
        created["id"],
        created["updated_at"],
        space_requirement={"space_type": "event_hall", "seats_needed": 60, "area_sqm": "300.25"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["space_requirement"] == {
        "space_type": "event_hall",
        "seats_needed": 60,
        "area_sqm": "300.25",
        "expected_move_in_date": None,
    }
    # object-valued PATCH is a full replacement: the date that was set is cleared.
    assert flat_columns(created["id"])["expected_move_in_date"] is None


def test_ac3_patch_null_clears_all_four_columns(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    response = patch(client, created["id"], created["updated_at"], space_requirement=None)
    assert response.status_code == 200, response.text
    assert response.json()["space_requirement"] is None
    assert flat_columns(created["id"]) == {
        "space_type": None,
        "seats_needed": None,
        "area_sqm": None,
        "expected_move_in_date": None,
    }


def test_ac3_area_accepts_number_and_string_with_two_decimals(client: TestClient, company: uuid.UUID) -> None:
    numeric = create(client, company, space_requirement={"area_sqm": 88})
    assert numeric["space_requirement"]["area_sqm"] == "88.00"
    assert flat_columns(numeric["id"])["area_sqm"] == "88.00"

    as_string = create(client, company, space_requirement={"area_sqm": "120.5"})
    assert as_string["space_requirement"]["area_sqm"] == "120.50"

    padded = create(client, company, space_requirement={"area_sqm": "120.500"})
    assert padded["space_requirement"]["area_sqm"] == "120.50"


@pytest.mark.parametrize(
    "area",
    ["88.555", 88.555, "120,50", "120㎡", "", "abc", -1, "-0.01", "NaN", "Infinity", True, 1e12],
)
def test_ac3_area_rejects_bad_values(client: TestClient, company: uuid.UUID, area: object) -> None:
    response = client.post(
        "/api/crm/opportunities", json=opp_body(company, space_requirement={"area_sqm": area})
    )
    assert response.status_code == 422, (area, response.text)


# ---------------------------------------------------------------- AC2: money in fen
def test_ac2_decimal_fen_is_rejected(client: TestClient, company: uuid.UUID) -> None:
    response = client.post(
        "/api/crm/opportunities", json=opp_body(company, expected_first_year_amount_fen=1999.5)
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "CRM_OPPORTUNITY_VALIDATION_ERROR"


def test_ac2_integer_fen_round_trips_unchanged(client: TestClient, company: uuid.UUID) -> None:
    created = client.post(
        "/api/crm/opportunities", json=opp_body(company, expected_first_year_amount_fen=199950)
    )
    assert created.status_code == 201
    body = created.json()
    assert body["expected_first_year_amount_fen"] == 199950
    assert isinstance(body["expected_first_year_amount_fen"], int)
    assert (
        client.get(f"/api/crm/opportunities/{body['id']}").json()["expected_first_year_amount_fen"] == 199950
    )


@pytest.mark.parametrize("amount", ["199950", "1999.5元", "￥199950", 1999.5, True, False, None])
def test_ac2_non_integer_fen_is_rejected(client: TestClient, company: uuid.UUID, amount: object) -> None:
    response = client.post(
        "/api/crm/opportunities", json=opp_body(company, expected_first_year_amount_fen=amount)
    )
    assert response.status_code == 422, (amount, response.text)


@pytest.mark.parametrize("amount", [-1, 2**63, 10**30])
def test_ac2_out_of_range_fen_is_rejected(client: TestClient, company: uuid.UUID, amount: int) -> None:
    response = client.post(
        "/api/crm/opportunities", json=opp_body(company, expected_first_year_amount_fen=amount)
    )
    assert response.status_code == 422, (amount, response.text)


def test_ac2_patch_also_only_accepts_integer_fen(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    bad = patch(client, created["id"], created["updated_at"], expected_first_year_amount_fen="199950")
    assert bad.status_code == 422
    good = patch(client, created["id"], created["updated_at"], expected_first_year_amount_fen=250000)
    assert good.status_code == 200
    assert good.json()["expected_first_year_amount_fen"] == 250000


# ---------------------------------------------------------------- AC4: closed-stage lock
def test_ac4_lost_opportunity_rejects_expected_close_date(client: TestClient, company: uuid.UUID) -> None:
    """AC4: 对 stage=lost 的商机 PATCH expected_close_date 返回 409。"""
    created = create(client, company)
    set_stage(created["id"], "lost")
    response = patch(client, created["id"], token_of(client, created["id"]), expected_close_date="2027-01-31")
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "CRM_OPPORTUNITY_CLOSED"
    assert response.json()["fields"] == ["expected_close_date"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("expected_first_year_amount_fen", 1),
        ("membership_tier", "flex"),
        ("expected_close_date", "2027-01-31"),
        ("lead_id", str(uuid.uuid4())),
        ("space_requirement", {"seats_needed": 3}),
    ],
)
def test_ac4_closed_opportunity_locks_every_field_but_name_and_owner(
    client: TestClient, company: uuid.UUID, field: str, value: object
) -> None:
    created = create(client, company)
    set_stage(created["id"], "lost")
    response = client.patch(
        f"/api/crm/opportunities/{created['id']}",
        json={"updated_at": token_of(client, created["id"]), field: value},
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "CRM_OPPORTUNITY_CLOSED"


def test_ac4_closed_state_is_enforced_without_a_lock_token(client: TestClient, company: uuid.UUID) -> None:
    """A client that omits updated_at still cannot write a closed opportunity."""
    created = create(client, company, stage="lost")
    assert created["stage"] == "lost"
    response = client.patch(
        f"/api/crm/opportunities/{created['id']}", json={"expected_close_date": "2027-01-31"}
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "CRM_OPPORTUNITY_CLOSED"


def test_ac4_closed_opportunity_allows_name_and_owner(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    set_stage(created["id"], "won")
    renamed = patch(
        client, created["id"], token_of(client, created["id"]), name="成交后改名", owner_user_id="user-0042"
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "成交后改名"
    assert renamed.json()["owner_user_id"] == "user-0042"
