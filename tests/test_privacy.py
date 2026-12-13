"""Data handling and safety: fictional data only, no secrets, no outbound SDKs."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import create, make_company, opp_body

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {
    ".git",
    ".venv",
    ".venv-2799",
    ".pgdata",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "__pycache__",
    "node_modules",
    ".coverage",
}
SUFFIXES = {".py", ".md", ".sh", ".toml", ".ini", ".txt", ".cfg", ".yaml", ".yml", ".mako"}


def _repo_texts() -> Iterator[tuple[Path, str]]:
    for path in ROOT.rglob("*"):
        if (
            any(part in SKIP_DIRS or part.startswith(".venv") for part in path.parts)
            or path.name == "test_privacy.py"
        ):
            continue
        if path.is_file() and path.suffix in SUFFIXES:
            yield path, path.read_text(encoding="utf-8", errors="replace")


EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
CN_MOBILE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
CN_ID = re.compile(r"(?<!\d)\d{6}(19|20)\d{2}(0[1-9]|1[0-2])\d{2}\d{3}[\dXx](?!\d)")
CREDENTIALS = ("ghp_", "github_pat_", "AKIA", "sk-", "-----BEGIN", "PrivateKey")


def test_no_personal_or_enterprise_data_in_the_repository() -> None:
    offenders: list[str] = []
    for path, text in _repo_texts():
        for pattern, label in ((EMAIL, "email"), (CN_MOBILE, "phone"), (CN_ID, "id-number")):
            for match in pattern.finditer(text):
                offenders.append(f"{path.name}: {label} {match.group()!r}")
    assert offenders == []


def test_no_credentials_are_committed() -> None:
    offenders: list[str] = []
    for path, text in _repo_texts():
        for marker in CREDENTIALS:
            if marker in text:
                offenders.append(f"{path.name}: {marker}")
        # The only password is the documented throw-away local default of the gate cluster.
        for match in re.finditer(r"password\s*=\s*[\"'][^\"']+[\"']", text, re.IGNORECASE):
            if "poc_local_pw" not in match.group():
                offenders.append(f"{path.name}: {match.group()}")
    assert offenders == []


BANNED_IMPORTS = (
    "requests",
    "boto3",
    "openai",
    "anthropic",
    "stripe",
    "sentry_sdk",
    "google.cloud",
    "azure",
    "aliyunsdk",
)


def test_no_third_party_sdk_that_sends_data_abroad() -> None:
    offenders: list[str] = []
    for path, text in _repo_texts():
        if path.suffix != ".py":
            continue
        for module in BANNED_IMPORTS:
            if re.search(rf"^\s*(import|from)\s+{re.escape(module)}\b", text, re.MULTILINE):
                offenders.append(f"{path.name}: {module}")
    assert offenders == []


def test_application_code_makes_no_network_calls() -> None:
    offenders: list[str] = []
    for path, text in _repo_texts():
        if path.suffix != ".py":
            continue
        for match in re.finditer(r"https?://[^\s\"')]+", text):
            url = match.group()
            if "127.0.0.1" not in url and "localhost" not in url:
                offenders.append(f"{path.name}: {url}")
    assert offenders == []


def test_responses_use_fictional_data_and_never_echo_internals(
    client: TestClient,
) -> None:
    company = make_company(name="虚构企业 B")
    created = create(client, company, name="虚构商机")
    for response in (
        client.get(f"/api/crm/opportunities/{created['id']}"),
        client.post("/api/crm/opportunities", json=opp_body(company)),
        client.patch(
            f"/api/crm/opportunities/{created['id']}",
            json={"updated_at": created["updated_at"], "stage": "won"},
        ),
        client.get(f"/api/crm/opportunities/{uuid.uuid4()}"),
    ):
        body = response.text.lower()
        assert "traceback" not in body
        assert "psycopg" not in body
        assert "sqlalchemy" not in body


@pytest.mark.parametrize("field", ["name", "owner_user_id"])
def test_user_text_is_stored_verbatim(client: TestClient, field: str) -> None:
    """User text is data, not markup: stored and returned byte-for-byte, never interpreted."""
    company = make_company(name="虚构企业 C")
    payload = "<script>alert('x')</script>"
    body = create(client, company, **{field: payload})
    assert body[field] == payload
    assert client.get(f"/api/crm/opportunities/{body['id']}").json()[field] == payload
