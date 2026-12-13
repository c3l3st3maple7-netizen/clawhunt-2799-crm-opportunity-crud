"""ORM 등록."""

from __future__ import annotations

from crm.models.company import Company
from crm.models.opportunity import Opportunity, OpportunityStage

__all__ = ["Company", "Opportunity", "OpportunityStage"]
