"""S2-CRM-014 opportunity logic with nested space_requirement mapping."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from crm.core import Principal, api_error, now_utc
from crm.models.company import Company
from crm.models.opportunity import CLOSED_STAGES, Opportunity, OpportunityStage
from crm.schemas import OpportunityCreate, OpportunityPatch, SpaceRequirement

CLOSED_MUTABLE_FIELDS = frozenset({"name", "owner_user_id"})
IMMUTABLE_PATCH_FIELDS = ("stage", "win_probability", "lost_reason", "closed_at")
FLAT_FIELDS = ("space_type", "seats_needed", "area_sqm", "expected_move_in_date")


def flat(payload: SpaceRequirement | None) -> dict[str, Any]:
    """space_requirement → 4 个平铺列（整体替换语义：缺省字段写 NULL）。"""
    if payload is None:
        return dict.fromkeys(FLAT_FIELDS)
    return {
        "space_type": payload.space_type,
        "seats_needed": payload.seats_needed,
        "area_sqm": payload.area_sqm,
        "expected_move_in_date": payload.expected_move_in_date,
    }


def nested(row: Opportunity) -> SpaceRequirement | None:
    """4 个平铺列 → space_requirement；全空时返回 None。"""
    if all(getattr(row, field) is None for field in FLAT_FIELDS):
        return None
    return SpaceRequirement(
        space_type=row.space_type,
        seats_needed=row.seats_needed,
        area_sqm=row.area_sqm,
        expected_move_in_date=row.expected_move_in_date,
    )


def to_out(row: Opportunity) -> dict[str, Any]:
    return {
        "id": row.id,
        "org_id": row.org_id,
        "site_id": row.site_id,
        "company_id": row.company_id,
        "lead_id": row.lead_id,
        "name": row.name,
        "owner_user_id": row.owner_user_id,
        "expected_first_year_amount_fen": int(row.expected_first_year_amount_fen),
        "membership_tier": row.membership_tier,
        "space_requirement": nested(row),
        "expected_close_date": row.expected_close_date,
        "stage": row.stage,
        "win_probability": row.win_probability,
        "lost_reason": row.lost_reason,
        "closed_at": row.closed_at,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def get_opportunity(session: Session, principal: Principal, opp_id: uuid.UUID) -> Opportunity:
    row = session.scalar(
        select(Opportunity).where(
            Opportunity.id == opp_id,
            Opportunity.org_id == principal.org_id,
            Opportunity.deleted_at.is_(None),
        )
    )
    if row is None:
        raise api_error(404, "CRM_OPPORTUNITY_NOT_FOUND", "商机不存在")
    return row


def _require_company(session: Session, principal: Principal, company_id: uuid.UUID) -> None:
    found = session.scalar(
        select(Company.id).where(
            Company.id == company_id,
            Company.org_id == principal.org_id,
            Company.deleted_at.is_(None),
        )
    )
    if found is None:
        raise api_error(404, "CRM_COMPANY_NOT_FOUND", "企业不存在或不属于当前组织")


def create_opportunity(session: Session, principal: Principal, payload: OpportunityCreate) -> Opportunity:
    _require_company(session, principal, payload.company_id)
    row = Opportunity(
        org_id=principal.org_id,
        site_id=principal.site_id,
        company_id=payload.company_id,
        lead_id=payload.lead_id,
        name=payload.name,
        owner_user_id=payload.owner_user_id or principal.user_id,
        expected_first_year_amount_fen=payload.expected_first_year_amount_fen,
        membership_tier=payload.membership_tier,
        expected_close_date=payload.expected_close_date,
        stage=(payload.stage or OpportunityStage.QUALIFYING).value,
        created_by=principal.user_id,
        **flat(payload.space_requirement),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _check_patch_allowed(row: Opportunity, patch: OpportunityPatch) -> None:
    """Body legality first (422), then the closed-state rule (409).

    A request that asks for something the contract forbids is a 422 even when its
    lock token is also stale: the token has no bearing on an illegal field.
    """
    for field in IMMUTABLE_PATCH_FIELDS:
        if field in patch.model_fields_set:
            raise api_error(
                422,
                "CRM_OPPORTUNITY_FIELD_IMMUTABLE",
                f"{field} 不可经 PATCH 修改",
                fields=[field],
            )
    if row.stage not in CLOSED_STAGES:
        return
    changed = set(patch.model_fields_set) - {"updated_at"}
    illegal = changed - CLOSED_MUTABLE_FIELDS
    if illegal:
        raise api_error(
            409,
            "CRM_OPPORTUNITY_CLOSED",
            "won / lost 商机只允许修改 name 与 owner_user_id",
            fields=sorted(illegal),
        )


def update_opportunity(
    session: Session, principal: Principal, opp_id: uuid.UUID, patch: OpportunityPatch
) -> Opportunity:
    row = get_opportunity(session, principal, opp_id)
    _check_patch_allowed(row, patch)

    values = patch.model_dump(
        exclude_unset=True,
        exclude={"updated_at", "space_requirement", "stage", "win_probability", "lost_reason", "closed_at"},
    )
    if "space_requirement" in patch.model_fields_set:
        values.update(flat(patch.space_requirement))

    expected = None if patch.updated_at is None else _as_utc(patch.updated_at)
    # Strictly monotonic: a row's token never repeats, even if the client clock or the
    # server clock stands still between two writes in the same microsecond.
    new_token = max(now_utc(), row.updated_at + timedelta(microseconds=1))

    if not values:
        if expected is not None and row.updated_at != expected:
            raise _stale(row)
        return row

    # Compare-and-swap: the UPDATE itself carries the token, so two concurrent writers
    # holding the same updated_at cannot both win (no read-then-write window).
    conditions = [
        Opportunity.id == opp_id,
        Opportunity.org_id == principal.org_id,
        Opportunity.deleted_at.is_(None),
    ]
    if expected is not None:
        conditions.append(Opportunity.updated_at == expected)
    result = cast(
        CursorResult[Any],
        session.execute(
            update(Opportunity)
            .where(*conditions)
            .values(**values, updated_at=new_token)
            .execution_options(synchronize_session=False)
        ),
    )
    if result.rowcount != 1:
        session.rollback()
        current = session.scalar(
            select(Opportunity).where(
                Opportunity.id == opp_id,
                Opportunity.org_id == principal.org_id,
                Opportunity.deleted_at.is_(None),
            )
        )
        if current is None:
            raise api_error(404, "CRM_OPPORTUNITY_NOT_FOUND", "商机不存在")
        raise _stale(current)
    session.commit()
    session.refresh(row)
    return row


def _stale(row: Opportunity) -> Exception:
    return api_error(
        409,
        "CRM_OPPORTUNITY_STALE",
        "updated_at 与当前值不一致（乐观锁冲突）",
        current_updated_at=row.updated_at.isoformat(),
    )


def delete_opportunity(session: Session, principal: Principal, opp_id: uuid.UUID) -> None:
    row = get_opportunity(session, principal, opp_id)
    if row.stage == OpportunityStage.WON.value:
        raise api_error(409, "CRM_OPPORTUNITY_WON_LOCKED", "won 商机不可删除")
    result = cast(
        CursorResult[Any],
        session.execute(
            update(Opportunity)
            .where(
                Opportunity.id == opp_id,
                Opportunity.org_id == principal.org_id,
                Opportunity.deleted_at.is_(None),
                Opportunity.stage != OpportunityStage.WON.value,
            )
            .values(deleted_at=now_utc())
            .execution_options(synchronize_session=False)
        ),
    )
    if result.rowcount != 1:
        session.rollback()
        current = session.scalar(
            select(Opportunity).where(
                Opportunity.id == opp_id,
                Opportunity.org_id == principal.org_id,
                Opportunity.deleted_at.is_(None),
            )
        )
        if current is None:
            raise api_error(404, "CRM_OPPORTUNITY_NOT_FOUND", "商机不存在")
        raise api_error(409, "CRM_OPPORTUNITY_WON_LOCKED", "won 商机不可删除")
    session.commit()
