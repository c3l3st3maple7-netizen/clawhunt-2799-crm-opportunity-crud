"""crm_company 桩（S2-CRM-001 提供正式表）。"""

from __future__ import annotations

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from crm.core import Base, Timestamps


class Company(Timestamps, Base):
    __tablename__ = "crm_company"

    name: Mapped[str] = mapped_column(String(200), nullable=False)


__all__ = ["Company"]
