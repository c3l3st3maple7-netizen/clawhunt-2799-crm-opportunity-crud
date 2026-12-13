"""FastAPI entrypoint for the S2-CRM-014 opportunity slice."""

from __future__ import annotations

from fastapi import FastAPI

from crm.api.opportunities import router as opportunities_router
from crm.core import install_error_handler

app = FastAPI(title="crm-opportunity", version="1.0.0")
install_error_handler(app)
app.include_router(opportunities_router)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
