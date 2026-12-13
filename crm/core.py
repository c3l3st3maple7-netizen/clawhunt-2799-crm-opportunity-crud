"""Shared platform plumbing: engine/session, soft-delete base, IAM stub, error envelope."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import DateTime, String, create_engine, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:55807/qa_2799"
)
engine = create_engine(DATABASE_URL, pool_pre_ping=True, future=True, pool_size=20, max_overflow=40)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)

DEFAULT_ORG_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
DEFAULT_SITE_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")
DEFAULT_USER_ID = "user-0001"

VALIDATION_CODE = "CRM_OPPORTUNITY_VALIDATION_ERROR"


class Base(DeclarativeBase):
    """Declarative base for every CRM table."""


def get_session() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def now_utc() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Principal:
    """Login context; replaced by the S2-IAM dependency once that ticket lands."""

    user_id: str
    org_id: uuid.UUID
    site_id: uuid.UUID
    permissions: frozenset[str]


def _uuid_or_fail(raw: str, header: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except (ValueError, AttributeError) as exc:
        raise api_error(422, "IAM_CONTEXT_INVALID", f"{header} must be a UUID") from exc


def get_principal(
    x_user_id: str | None = Header(default=None),
    x_org_id: str | None = Header(default=None),
    x_site_id: str | None = Header(default=None),
    x_permissions: str | None = Header(default=None),
) -> Principal:
    """IAM stub: trust headers issued by the gateway. Real IAM injects the same Principal.

    A malformed tenant header is a client error (422), never a 500 from the UUID parser.
    """
    perms = frozenset(p.strip() for p in (x_permissions or "").split(",") if p.strip())
    return Principal(
        user_id=x_user_id or DEFAULT_USER_ID,
        org_id=_uuid_or_fail(x_org_id, "X-Org-Id") if x_org_id else DEFAULT_ORG_ID,
        site_id=_uuid_or_fail(x_site_id, "X-Site-Id") if x_site_id else DEFAULT_SITE_ID,
        permissions=perms,
    )


def require(permission: str):  # noqa: ANN201 - dependency factories are plain callables
    def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if "*" in principal.permissions or permission in principal.permissions:
            return principal
        raise api_error(
            403,
            "IAM_PERMISSION_DENIED",
            f"missing permission {permission}",
            required_permission=permission,
        )

    return dependency


def api_error(status: int, code: str, message: str, **extra: Any) -> HTTPException:
    detail: dict[str, Any] = {"code": code, "message": message}
    detail.update(extra)
    return HTTPException(status_code=status, detail=detail)


def _validation_errors(exc: RequestValidationError) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for error in exc.errors():
        items.append(
            {
                "loc": [str(part) for part in error.get("loc", ())],
                "msg": str(error.get("msg", "invalid value")),
                "type": str(error.get("type", "value_error")),
            }
        )
    return items


def install_error_handler(app: FastAPI) -> None:
    """Flatten errors into the contract envelope {code, message, ...}.

    Both the FastAPI and the Starlette HTTPException are registered, so a routing 404
    (unknown path) answers with the same envelope as the endpoints' own errors, and
    request-validation failures answer 422 with the same shape instead of FastAPI's
    bare {"detail": [...]}.
    """

    async def http_error(_: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, StarletteHTTPException):
            raise exc
        detail = exc.detail
        if isinstance(detail, dict):
            body: dict[str, Any] = dict(detail)
        else:
            body = {"code": "ERROR", "message": str(detail)}
        return JSONResponse(status_code=exc.status_code, content=body, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "code": VALIDATION_CODE,
                "message": "request body or path is invalid",
                "errors": _validation_errors(exc),
            },
        )

    app.add_exception_handler(StarletteHTTPException, http_error)
    app.add_exception_handler(HTTPException, http_error)


class Timestamps:  # pragma: no cover - declarative mixin
    """Common columns mandated by the platform convention."""

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
