"""Endpoint matrix: success and failure for every verb, tenant scope, permissions, edges."""

from __future__ import annotations

import uuid
from datetime import UTC

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from crm.core import SessionLocal
from tests.conftest import (
    DELETE_ONLY,
    OTHER_ORG_ID,
    READ_ONLY,
    WRITE_ONLY,
    create,
    headers,
    make_company,
    opp_body,
    patch,
    set_stage,
    token_of,
)


# ---------------------------------------------------------------- POST
def test_post_creates_qualifying_row_with_context(client: TestClient, company: uuid.UUID) -> None:
    response = client.post(
        "/api/crm/opportunities",
        json=opp_body(company),
        headers=headers(user="user-0007"),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["stage"] == "qualifying"
    assert body["owner_user_id"] == "user-0007"  # default = current user
    assert body["created_at"] and body["updated_at"]
    with SessionLocal() as session:
        row = session.execute(
            text("SELECT org_id, site_id, created_by, deleted_at FROM crm_opportunity WHERE id = :id"),
            {"id": body["id"]},
        ).one()
    assert str(row.org_id) == body["org_id"] == "11111111-1111-4111-8111-111111111111"
    assert str(row.site_id) == body["site_id"]
    assert row.created_by == "user-0007"
    assert row.deleted_at is None


def test_post_explicit_owner_and_optional_fields(client: TestClient, company: uuid.UUID) -> None:
    lead_id = uuid.uuid4()
    body = create(
        client,
        company,
        owner_user_id="user-0009",
        lead_id=str(lead_id),
        membership_tier="flex",
        space_requirement=None,
        expected_close_date=None,
    )
    assert body["owner_user_id"] == "user-0009"
    assert body["lead_id"] == str(lead_id)
    assert body["membership_tier"] == "flex"
    assert body["expected_close_date"] is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 201},
        {"expected_first_year_amount_fen": None},
        {"membership_tier": "platinum"},
        {"lead_id": "not-a-uuid"},
        {"company_id": "not-a-uuid"},
        {"space_requirement": {"seats_needed": -1}},
        {"space_requirement": {"seats_needed": 2**31}},
        {"space_requirement": {"seats_needed": True}},
        {"space_requirement": {"space_type": "x" * 41}},
        {"space_requirement": {"unexpected": 1}},
        {"space_requirement": "private_office"},
        {"space_requirement": [1, 2]},
        {"expected_close_date": "2026-13-01"},
        {"stage": "bogus"},
    ],
)
def test_post_validation_failures(
    client: TestClient, company: uuid.UUID, overrides: dict[str, object]
) -> None:
    body = opp_body(company)
    body.update(overrides)
    response = client.post("/api/crm/opportunities", json=body)
    assert response.status_code == 422, (overrides, response.text)
    assert response.json()["code"] == "CRM_OPPORTUNITY_VALIDATION_ERROR"


def test_post_rejects_unknown_and_extra_fields(client: TestClient, company: uuid.UUID) -> None:
    body = opp_body(company)
    body["org_id"] = str(OTHER_ORG_ID)
    assert client.post("/api/crm/opportunities", json=body).status_code == 422


def test_post_unknown_company_is_404_not_500(client: TestClient) -> None:
    unknown = uuid.uuid4()
    response = client.post("/api/crm/opportunities", json=opp_body(unknown))
    assert response.status_code == 404
    assert response.json()["code"] == "CRM_COMPANY_NOT_FOUND"


def test_post_company_of_another_org_is_404(client: TestClient) -> None:
    foreign_company = make_company(org_id=OTHER_ORG_ID)
    response = client.post("/api/crm/opportunities", json=opp_body(foreign_company))
    assert response.status_code == 404
    assert response.json()["code"] == "CRM_COMPANY_NOT_FOUND"


def test_post_requires_write_permission(client: TestClient, company: uuid.UUID) -> None:
    response = client.post(
        "/api/crm/opportunities", json=opp_body(company), headers=headers(permissions=READ_ONLY)
    )
    assert response.status_code == 403
    assert response.json()["code"] == "IAM_PERMISSION_DENIED"
    assert response.json()["required_permission"] == "crm.opportunity.write"


# ---------------------------------------------------------------- GET
def test_get_unknown_invalid_and_cross_org(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    assert client.get(f"/api/crm/opportunities/{uuid.uuid4()}").status_code == 404
    assert client.get(f"/api/crm/opportunities/{created['id']}").status_code == 200

    invalid = client.get("/api/crm/opportunities/not-a-uuid")
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "CRM_OPPORTUNITY_VALIDATION_ERROR"

    foreign = client.get(
        f"/api/crm/opportunities/{created['id']}",
        headers={"X-Permissions": "crm.opportunity.read", "X-Org-Id": str(OTHER_ORG_ID)},
    )
    assert foreign.status_code == 404
    assert foreign.json()["code"] == "CRM_OPPORTUNITY_NOT_FOUND"


@pytest.mark.parametrize("permissions", [READ_ONLY, "", "crm.opportunity.write"])
def test_get_requires_read_permission(client: TestClient, company: uuid.UUID, permissions: str) -> None:
    created = create(client, company)
    response = client.get(f"/api/crm/opportunities/{created['id']}", headers=headers(permissions=permissions))
    if permissions == READ_ONLY:
        assert response.status_code == 200
    else:
        assert response.status_code == 403


def test_wildcard_permission_is_enough(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    response = client.get(f"/api/crm/opportunities/{created['id']}", headers=headers(permissions="*"))
    assert response.status_code == 200


# ---------------------------------------------------------------- PATCH
def test_patch_requires_write_permission(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    response = patch(
        client,
        created["id"],
        created["updated_at"],
        headers=headers(permissions=READ_ONLY),
        name="改名",
    )
    assert response.status_code == 403


def test_patch_of_another_org_is_404(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    response = patch(
        client,
        created["id"],
        created["updated_at"],
        headers={"X-Permissions": "crm.opportunity.write", "X-Org-Id": str(OTHER_ORG_ID)},
        name="改名",
    )
    assert response.status_code == 404


@pytest.mark.parametrize(
    "field,value",
    [
        ("stage", "won"),
        ("win_probability", 80),
        ("lost_reason", "价格原因"),
        ("closed_at", "2026-12-31"),
    ],
)
def test_patch_stage_owned_fields_are_422(
    client: TestClient, company: uuid.UUID, field: str, value: object
) -> None:
    created = create(client, company)
    response = client.patch(
        f"/api/crm/opportunities/{created['id']}",
        json={"updated_at": created["updated_at"], field: value},
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "CRM_OPPORTUNITY_FIELD_IMMUTABLE"
    assert response.json()["fields"] == [field]


def test_patch_immutable_422_wins_over_a_stale_token(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    first = patch(client, created["id"], created["updated_at"], name="第一次改名")
    assert first.status_code == 200
    # The old token is now stale; the illegal field still answers 422, not 409.
    response = patch(client, created["id"], created["updated_at"], stage="won")
    assert response.status_code == 422
    assert response.json()["code"] == "CRM_OPPORTUNITY_FIELD_IMMUTABLE"


def test_patch_token_forms(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    # 令牌可选：批量脚本不带令牌也能改，但带了就必须对得上（工作台总是带）。
    without = client.patch(f"/api/crm/opportunities/{created['id']}", json={"name": "无令牌改名"})
    assert without.status_code == 200, without.text

    malformed = client.patch(
        f"/api/crm/opportunities/{created['id']}",
        json={"name": "改名", "updated_at": "yesterday"},
    )
    assert malformed.status_code == 422
    assert malformed.json()["code"] == "CRM_OPPORTUNITY_VALIDATION_ERROR"

    nulled = client.patch(
        f"/api/crm/opportunities/{created['id']}", json={"name": "改名", "updated_at": None}
    )
    assert nulled.status_code == 422


def test_patch_accepts_z_suffix_and_naive_utc(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    zulu = created["updated_at"].replace("+00:00", "Z")
    assert patch(client, created["id"], zulu, name="Z 后缀改名").status_code == 200

    naive = token_of(client, created["id"]).replace("+00:00", "")
    assert patch(client, created["id"], naive, name="无时区改名").status_code == 200


def test_patch_rejects_explicit_null_on_required_columns(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    for field in ("name", "owner_user_id", "expected_first_year_amount_fen"):
        response = client.patch(
            f"/api/crm/opportunities/{created['id']}",
            json={"updated_at": created["updated_at"], field: None},
        )
        assert response.status_code == 422, (field, response.text)
        assert response.json()["code"] == "CRM_OPPORTUNITY_VALIDATION_ERROR"


def test_patch_nullable_fields_can_be_cleared(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    response = patch(
        client,
        created["id"],
        created["updated_at"],
        membership_tier=None,
        expected_close_date=None,
        lead_id=None,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["membership_tier"] is None
    assert body["expected_close_date"] is None
    assert body["lead_id"] is None


def test_patch_no_op_keeps_the_row_unchanged(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    response = patch(client, created["id"], created["updated_at"])
    assert response.status_code == 200
    assert response.json()["updated_at"] == created["updated_at"]


def test_patch_extra_field_is_422(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    response = client.patch(
        f"/api/crm/opportunities/{created['id']}",
        json={"updated_at": created["updated_at"], "org_id": str(OTHER_ORG_ID)},
    )
    assert response.status_code == 422


def test_patch_unknown_id_is_404(client: TestClient) -> None:
    response = client.patch(
        f"/api/crm/opportunities/{uuid.uuid4()}",
        json={"updated_at": "2026-12-13T00:00:00+00:00", "name": "x"},
    )
    assert response.status_code == 404


# ---------------------------------------------------------------- DELETE
def test_delete_is_soft_and_scoped(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    assert client.delete(f"/api/crm/opportunities/{created['id']}").status_code == 204

    with SessionLocal() as session:
        deleted_at = session.execute(
            text("SELECT deleted_at FROM crm_opportunity WHERE id = :id"), {"id": created["id"]}
        ).scalar_one()
    assert deleted_at is not None
    assert client.get(f"/api/crm/opportunities/{created['id']}").status_code == 404
    assert client.delete(f"/api/crm/opportunities/{created['id']}").status_code == 404
    assert patch(client, created["id"], created["updated_at"], name="x").status_code == 404


def test_create_can_import_a_closed_stage(client: TestClient, company: uuid.UUID) -> None:
    """stage 可在创建时导入（默认 qualifying）；导入的 won 商机同样不可删除。"""
    won = create(client, company, name="导入的成交商机", stage="won")
    assert won["stage"] == "won"
    blocked = client.delete(f"/api/crm/opportunities/{won['id']}")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "CRM_OPPORTUNITY_WON_LOCKED"


def test_delete_rules_for_won_and_lost(client: TestClient, company: uuid.UUID) -> None:
    won = create(client, company, name="已成交商机")
    set_stage(won["id"], "won")
    blocked = client.delete(f"/api/crm/opportunities/{won['id']}")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "CRM_OPPORTUNITY_WON_LOCKED"

    lost = create(client, company, name="已丢单商机")
    set_stage(lost["id"], "lost")
    assert client.delete(f"/api/crm/opportunities/{lost['id']}").status_code == 204


def test_delete_permission_and_tenant_scope(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    assert (
        client.delete(
            f"/api/crm/opportunities/{created['id']}", headers=headers(permissions=WRITE_ONLY)
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/crm/opportunities/{created['id']}",
            headers={"X-Permissions": DELETE_ONLY, "X-Org-Id": str(OTHER_ORG_ID)},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/crm/opportunities/{created['id']}", headers=headers(permissions=DELETE_ONLY)
        ).status_code
        == 204
    )


# ---------------------------------------------------------------- platform edges
def test_unknown_route_uses_the_same_envelope(client: TestClient) -> None:
    response = client.get("/api/crm/nope")
    assert response.status_code == 404
    assert response.json()["code"] == "ERROR"


def test_malformed_tenant_header_is_422_not_500(client: TestClient) -> None:
    response = client.get(
        f"/api/crm/opportunities/{uuid.uuid4()}",
        headers={"X-Permissions": "crm.opportunity.read", "X-Org-Id": "not-a-uuid"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "IAM_CONTEXT_INVALID"


def test_healthz(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}


def test_openapi_documents_the_four_endpoints(client: TestClient) -> None:
    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    paths = schema.json()["paths"]
    assert set(paths) == {
        "/api/crm/opportunities",
        "/api/crm/opportunities/{opp_id}",
        "/healthz",
    }
    assert set(paths["/api/crm/opportunities/{opp_id}"]) == {"get", "patch", "delete"}


def test_token_with_another_offset_is_the_same_instant(client: TestClient, company: uuid.UUID) -> None:
    from datetime import datetime, timedelta

    created = create(client, company)
    moment = datetime.fromisoformat(created["updated_at"])
    utc = moment.astimezone(UTC).isoformat()
    if moment.utcoffset() != timedelta(0):
        assert utc != created["updated_at"]  # same instant, different offset spelling
    response = patch(client, created["id"], utc, name="UTC 令牌改名")
    assert response.status_code == 200, response.text


def test_no_request_leaks_a_500(client: TestClient, company: uuid.UUID) -> None:
    created = create(client, company)
    probes = [
        ("post", "/api/crm/opportunities", {"company_id": str(company)}),
        (
            "post",
            "/api/crm/opportunities",
            {"company_id": str(company), "name": "x", "expected_first_year_amount_fen": 10**40},
        ),
        ("post", "/api/crm/opportunities", opp_body(company, space_requirement={"area_sqm": "1e400"})),
        (
            "patch",
            f"/api/crm/opportunities/{created['id']}",
            {"updated_at": created["updated_at"], "name": None},
        ),
        (
            "patch",
            f"/api/crm/opportunities/{created['id']}",
            {"updated_at": created["updated_at"], "space_requirement": {"area_sqm": "NaN"}},
        ),
        ("get", f"/api/crm/opportunities/{created['id']}", None),
        ("delete", f"/api/crm/opportunities/{created['id']}", None),
    ]
    for method, path, payload in probes:
        response = getattr(client, method)(path, **({"json": payload} if payload is not None else {}))
        assert response.status_code < 500, (method, path, response.status_code, response.text)
