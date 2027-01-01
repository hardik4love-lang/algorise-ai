"""Cross-origin CORS preflight and header contract regression tests.

Prevents shipping frontend headers (e.g. X-Idempotency-Key, If-Match, Last-Event-ID)
that Render / FastAPI CORSMiddleware would reject with HTTP 400 on preflight OPTIONS.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.main import app
from engine.security import get_cors_config

ROOT_DIR = Path(__file__).resolve().parent.parent


def test_frontend_headers_match_cors_allow_headers():
    cors = get_cors_config()
    allowed = {h.strip().lower() for h in cors["allow_headers"]}
    sources = [
        (ROOT_DIR / "crm.html").read_text(encoding="utf-8", errors="replace"),
        (ROOT_DIR / "assets" / "algorise-shell.js").read_text(encoding="utf-8", errors="replace"),
    ]
    used_headers = set()
    for src in sources:
        for m in re.findall(r'["\'](X-[A-Za-z0-9-]+|If-Match|Last-Event-ID|Authorization|Content-Type|Accept)["\']', src):
            used_headers.add(m.lower())
        for m in re.findall(r'(?:^|[\s{,])(Accept)\s*:', src, flags=re.MULTILINE):
            used_headers.add(m.lower())

    # Sanity check critical headers we know CRM sends across origins
    for required in ("content-type", "x-algorise-key", "x-idempotency-key", "if-match", "last-event-id", "accept"):
        assert required in used_headers, f"Expected {required} to be referenced in client code"
        assert required in allowed, f"Frontend header {required!r} is missing from CORS allow_headers: {sorted(allowed)}"

    missing = sorted(used_headers - allowed)
    assert not missing, f"Client sends headers missing from get_cors_config()['allow_headers']: {missing}"


@pytest.mark.parametrize(
    "origin,req_headers",
    [
        ("https://algorise-ai.com", "content-type,x-algorise-key,x-idempotency-key"),
        ("https://www.algorise-ai.com", "content-type,x-algorise-key,x-idempotency-key,if-match"),
        ("http://127.0.0.1:8011", "accept,last-event-id,x-algorise-key"),
    ],
)
def test_cors_preflight_options_allows_production_and_local_origins(origin: str, req_headers: str):
    with TestClient(app) as client:
        resp = client.options(
            "/api/v1/field/complaints",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": req_headers,
            },
        )
        assert resp.status_code == 200, f"CORS preflight failed ({resp.status_code}): {resp.text}"
        assert resp.headers.get("access-control-allow-origin") == origin
        allow_hdrs = {h.strip().lower() for h in (resp.headers.get("access-control-allow-headers") or "").split(",")}
        for h in req_headers.split(","):
            assert h.strip().lower() in allow_hdrs or "*" in allow_hdrs


def test_cors_preflight_rejects_untrusted_origin_and_wraps_401_errors():
    with TestClient(app) as client:
        evil = client.options(
            "/api/v1/field/complaints",
            headers={
                "Origin": "https://untrusted-phish.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,x-algorise-key,x-idempotency-key",
            },
        )
        assert evil.status_code == 400
        assert evil.headers.get("access-control-allow-origin") != "https://untrusted-phish.example"

        # Outer CORS middleware must still attach Access-Control-Allow-Origin on 401 errors
        unauth = client.get(
            "/api/v1/field/overview?workspace_id=private_live_ws",
            headers={"Origin": "https://algorise-ai.com"},
        )
        assert unauth.status_code == 401
        assert unauth.headers.get("access-control-allow-origin") == "https://algorise-ai.com"

        # Actual cross-origin manual complaint write with X-Idempotency-Key succeeds on demo workspace
        post_ok = client.post(
            "/api/v1/field/complaints",
            headers={
                "Origin": "https://algorise-ai.com",
                "Content-Type": "application/json",
                "X-Idempotency-Key": "cors-e2e-epson-1",
            },
            json={
                "workspace_id": "demo_cors_smoke",
                "customer_name": "Epson Printer Clinic",
                "product_name": "Epson EcoTank L3250",
                "issue_summary": "Cross-origin preflight test entry",
                "status": "VISIT",
            },
        )
        assert post_ok.status_code == 200, post_ok.text
        assert post_ok.headers.get("access-control-allow-origin") == "https://algorise-ai.com"
