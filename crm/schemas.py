"""Schema: nested space_requirement <-> 4 flat columns, money in fen only."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    StringConstraints,
    field_serializer,
    model_validator,
)

from crm.models.opportunity import OpportunityStage

MONEY_ERROR = "金额字段只接受整数（单位：分）"
BIGINT_MAX = 2**63 - 1
INT4_MAX = 2**31 - 1
AREA_MAX = Decimal("99999999.99")
AREA_QUANTUM = Decimal("0.01")


def _strict_fen(value: Any) -> Any:
    """金额只收整数分：小数、浮点、带单位的字符串、布尔值一律拒绝。"""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(MONEY_ERROR)
    if value < 0:
        raise ValueError("金额不能为负")
    if value > BIGINT_MAX:
        raise ValueError("金额超出 BIGINT 范围")
    return value


Fen = Annotated[int, BeforeValidator(_strict_fen)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
UserId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Tier = Literal["flex", "standard", "premium", "strategic"]


def _seats(value: Any) -> Any:
    """座位数：整数，非负，落在 PostgreSQL INTEGER 范围内。"""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("seats_needed 必须是整数")
    if isinstance(value, float) and not value.is_integer():
        raise ValueError("seats_needed 必须是整数")
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped.lstrip("-").isdigit():
            raise ValueError("seats_needed 必须是整数")
        value = int(stripped)
    if isinstance(value, int) and not (-1 < value <= INT4_MAX):
        raise ValueError("seats_needed 必须为 0 到 2147483647 之间的整数")
    return value


def _area(value: Any) -> Any:
    """面积可传字符串或数字，最多两位小数，非负，落在 NUMERIC(10,2) 范围内。"""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("area_sqm 必须是数字或最多两位小数的字符串")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("area_sqm 必须是数字或最多两位小数的字符串") from exc
    if not number.is_finite():
        raise ValueError("area_sqm 必须是有限数字")
    try:
        quantized = number.quantize(AREA_QUANTUM)
    except InvalidOperation as exc:
        raise ValueError("area_sqm 超出可用范围") from exc
    if quantized != number:
        raise ValueError("area_sqm 最多两位小数")
    if quantized < 0:
        raise ValueError("area_sqm 不能为负")
    if quantized > AREA_MAX:
        raise ValueError("area_sqm 超出 NUMERIC(10,2) 范围")
    return quantized


AreaSqm = Annotated[Decimal, BeforeValidator(_area)]


class SpaceRequirement(BaseModel):
    """嵌套结构 <-> crm_opportunity 的 4 个平铺列。"""

    model_config = ConfigDict(extra="forbid")

    space_type: ShortText | None = None
    seats_needed: Annotated[int, BeforeValidator(_seats)] | None = None
    area_sqm: AreaSqm | None = None
    expected_move_in_date: date | None = None

    @field_serializer("area_sqm")
    def _serialize_area(self, value: Decimal | None) -> str | None:
        # 分/小数精度不丢：面积按两位小数以字符串返回，避免 JSON 数字丢尾零。
        return None if value is None else f"{value:.2f}"


class OpportunityCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_id: uuid.UUID
    lead_id: uuid.UUID | None = None
    name: Name
    owner_user_id: UserId | None = None
    expected_first_year_amount_fen: Fen
    membership_tier: Tier | None = None
    space_requirement: SpaceRequirement | None = None
    expected_close_date: date | None = None
    # 导入用：默认 qualifying；日常阶段推进由阶段推进工单负责。
    stage: OpportunityStage | None = None


class OpportunityPatch(BaseModel):
    """PATCH 본문. updated_at 은 낙관적 잠금 토큰으로 필수다."""

    model_config = ConfigDict(extra="forbid")

    # 乐观锁令牌：建议必带（工作台总是带）；不带时服务端不做令牌比对，但仍受阶段锁约束。
    updated_at: datetime | None = None
    name: Name | None = None
    owner_user_id: UserId | None = None
    expected_first_year_amount_fen: Fen | None = None
    membership_tier: Tier | None = None
    space_requirement: SpaceRequirement | None = None
    expected_close_date: date | None = None
    lead_id: uuid.UUID | None = None
    # 阶段推进工单负责，本单 PATCH 一律 422
    stage: OpportunityStage | None = None
    win_probability: int | None = None
    lost_reason: str | None = None
    closed_at: date | None = None

    @model_validator(mode="after")
    def _reject_explicit_nulls(self) -> OpportunityPatch:
        for field in ("name", "owner_user_id", "expected_first_year_amount_fen", "updated_at"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} must not be null")
        return self


class OpportunityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    company_id: uuid.UUID
    lead_id: uuid.UUID | None
    name: str
    owner_user_id: str
    expected_first_year_amount_fen: int
    membership_tier: str | None
    space_requirement: SpaceRequirement | None = None
    expected_close_date: date | None
    stage: str
    win_probability: int | None
    lost_reason: str | None
    closed_at: date | None
    created_at: datetime
    updated_at: datetime


__all__ = [
    "Fen",
    "MONEY_ERROR",
    "OpportunityCreate",
    "OpportunityOut",
    "OpportunityPatch",
    "SpaceRequirement",
]
