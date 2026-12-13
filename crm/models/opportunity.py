"""S2-CRM-014: crm_opportunity 招商商机（空间需求 4 个平铺列）。"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from crm.core import Base, Timestamps


class OpportunityStage(StrEnum):
    QUALIFYING = "qualifying"
    PROPOSAL = "proposal"
    NEGOTIATION = "negotiation"
    WON = "won"
    LOST = "lost"


CLOSED_STAGES = frozenset({OpportunityStage.WON.value, OpportunityStage.LOST.value})
_STAGE_IN = ", ".join(f"'{s.value}'" for s in OpportunityStage)


class Opportunity(Timestamps, Base):
    __tablename__ = "crm_opportunity"
    __table_args__ = (
        CheckConstraint(f"stage IN ({_STAGE_IN})", name="ck_crm_opportunity_stage"),
        CheckConstraint("expected_first_year_amount_fen >= 0", name="ck_crm_opportunity_amount"),
        CheckConstraint(
            "membership_tier IS NULL OR membership_tier IN ('flex','standard','premium','strategic')",
            name="ck_crm_opportunity_tier",
        ),
        CheckConstraint("seats_needed IS NULL OR seats_needed >= 0", name="ck_crm_opportunity_seats"),
        CheckConstraint("area_sqm IS NULL OR area_sqm >= 0", name="ck_crm_opportunity_area"),
        CheckConstraint(
            "win_probability IS NULL OR (win_probability >= 0 AND win_probability <= 100)",
            name="ck_crm_opportunity_win_probability",
        ),
        Index("ix_crm_opportunity_org_company", "org_id", "company_id"),
        Index("ix_crm_opportunity_org_stage", "org_id", "stage"),
        Index("ix_crm_opportunity_org_owner", "org_id", "owner_user_id"),
    )

    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("crm_company.id", ondelete="RESTRICT"), nullable=False
    )
    lead_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    owner_user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    expected_first_year_amount_fen: Mapped[int] = mapped_column(BigInteger, nullable=False)
    membership_tier: Mapped[str | None] = mapped_column(String(20))
    # space_requirement 的 4 个平铺列；接口层双向映射成嵌套对象
    space_type: Mapped[str | None] = mapped_column(String(40))
    seats_needed: Mapped[int | None] = mapped_column(Integer)
    area_sqm: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    expected_move_in_date: Mapped[date | None] = mapped_column(Date)
    expected_close_date: Mapped[date | None] = mapped_column(Date)
    stage: Mapped[str] = mapped_column(String(20), nullable=False, default=OpportunityStage.QUALIFYING.value)
    win_probability: Mapped[int | None] = mapped_column(Integer)
    lost_reason: Mapped[str | None] = mapped_column(String(200))
    closed_at: Mapped[date | None] = mapped_column(Date)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Opportunity {self.id} {self.name} {self.stage}>"
