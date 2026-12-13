"""S2-CRM-014 endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from crm.core import Principal, get_session, require
from crm.schemas import OpportunityCreate, OpportunityOut, OpportunityPatch
from crm.services import opportunity_service as svc

router = APIRouter(prefix="/api/crm/opportunities", tags=["crm-opportunity"])


@router.post("", response_model=OpportunityOut, status_code=201)
def create_opportunity(
    payload: OpportunityCreate,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require("crm.opportunity.write")),
) -> OpportunityOut:
    row = svc.create_opportunity(session, principal, payload)
    return OpportunityOut.model_validate(svc.to_out(row))


@router.get("/{opp_id}", response_model=OpportunityOut)
def get_opportunity(
    opp_id: uuid.UUID,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require("crm.opportunity.read")),
) -> OpportunityOut:
    row = svc.get_opportunity(session, principal, opp_id)
    return OpportunityOut.model_validate(svc.to_out(row))


@router.patch("/{opp_id}", response_model=OpportunityOut)
def patch_opportunity(
    opp_id: uuid.UUID,
    payload: OpportunityPatch,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require("crm.opportunity.write")),
) -> OpportunityOut:
    row = svc.update_opportunity(session, principal, opp_id, payload)
    return OpportunityOut.model_validate(svc.to_out(row))


@router.delete("/{opp_id}", status_code=204)
def delete_opportunity(
    opp_id: uuid.UUID,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require("crm.opportunity.delete")),
) -> Response:
    svc.delete_opportunity(session, principal, opp_id)
    return Response(status_code=204)
