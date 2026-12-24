"""P1 + P2 Omnichannel AI Marketer Tests for Angel Infotech & Multi-Tenant Aria."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture
def omni_client(tmp_path, monkeypatch):
    from engine.config import get_settings
    from engine.database import db_manager

    db_file = tmp_path / "omni_test.db"
    with monkeypatch.context() as mp:
        mp.setenv("ENVIRONMENT", "development")
        mp.setenv("MIGRATE_ON_START", "false")
        mp.setenv("REDIS_REQUIRED", "false")
        mp.setenv("ENABLE_EMBEDDED_SCHEDULER", "false")
        mp.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
        mp.setenv("VEDIC_TEST_DB", f"sqlite:///{db_file.as_posix()}")
        mp.setenv("FB_APP_SECRET", "omni_test_meta_secret")
        mp.setenv("FB_VERIFY_TOKEN", "omni_fb_verify")
        mp.setenv("WHATSAPP_VERIFY_TOKEN", "omni_wa_verify")
        mp.setenv("SECRET_KEY", "omni-test-encryption-key")
        mp.setenv("ANGEL_INFOTECH_PIN", "4321")
        get_settings.cache_clear()
        db_manager.initialize()

        asyncio.run(db_manager.create_tables())

        from engine.main import app

        with TestClient(app) as client:
            yield client, db_file

        asyncio.run(db_manager.close())
    get_settings.cache_clear()
    db_manager.initialize()


def _signed_headers(raw_body: bytes, secret: str = "omni_test_meta_secret") -> dict[str, str]:
    from engine.security import compute_meta_signature

    return {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": compute_meta_signature(raw_body, secret),
    }


def test_seed_angel_infotech_and_catalog_matching(omni_client):
    from engine.database import sync_session
    from engine.facebook_agent import FacebookAgentEngine
    from engine.merchant_context import load_merchant_context
    from engine.models_sqlalchemy import Client

    client, _ = omni_client
    res = client.post("/api/v1/seed/angel-infotech")
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["client_id"] == "client_angel_infotech"
    assert data["fb_page_id"] == "61597561600538"
    assert data["owner_whatsapp"] == "+91 63552 85433"

    session = sync_session()
    try:
        row = session.query(Client).filter(Client.id == "client_angel_infotech").first()
        assert row is not None
        merchant = load_merchant_context(row)
    finally:
        session.close()

    assert merchant.owner_whatsapp == "+91 63552 85433"
    assert merchant.whatsapp_link == "https://wa.me/916355285433"
    assert len(merchant.catalog_items) == 7

    eng = FacebookAgentEngine()
    cctv_reply = eng.select_auto_reply(
        "દુકાન માટે સીસીટીવી કેમેરા લગાવવાના છે રેટ શું છે?",
        sector=merchant.sector,
        buyer_name="Paresh",
        merchant=merchant,
    )
    assert "Angel Infotech" in cctv_reply
    assert "CCTV" in cctv_reply
    assert "916355285433" in cctv_reply
    assert "AnyDesk" not in cctv_reply

    ssd_dm = eng.build_private_dm(
        "Laptop slow che RAM SSD upgrade karvu che",
        buyer_name="Neha",
        comment_id="cmt_angel_ssd_1",
        merchant=merchant,
        page_id="61597561600538",
    )
    assert "SSD" in ssd_dm
    assert "wa.me/916355285433" in ssd_dm
    assert "S to 6XL" not in ssd_dm


def test_messenger_dm_multi_turn_aria_and_whatsapp_forwarding(omni_client):
    from engine.database import sync_session
    from engine.models_sqlalchemy import Lead, LeadForwardLog

    client, _ = omni_client
    assert client.post("/api/v1/seed/angel-infotech").status_code == 200

    # Turn 1: Buyer asks about CCTV in Kadodara
    payload1 = json.dumps({
        "object": "page",
        "entry": [{
            "id": "61597561600538",
            "messaging": [{
                "sender": {"id": "psid_kiran_01", "name": "Kiran Patel"},
                "recipient": {"id": "61597561600538"},
                "message": {"mid": "m_1", "text": "Need 4 CCTV cameras for my shop in Kadodara, price?"},
            }],
        }],
    }).encode("utf-8")
    r1 = client.post("/api/v1/facebook/webhook", content=payload1, headers=_signed_headers(payload1))
    assert r1.status_code == 200, r1.text
    ev1 = r1.json()["results"][0]
    assert ev1["type"] == "messenger"
    assert "CCTV" in ev1["reply_text"]
    assert "916355285433" in ev1["reply_text"]

    # Turn 2: Buyer shares mobile number
    payload2 = json.dumps({
        "object": "page",
        "entry": [{
            "id": "61597561600538",
            "messaging": [{
                "sender": {"id": "psid_kiran_01", "name": "Kiran Patel"},
                "recipient": {"id": "61597561600538"},
                "message": {"mid": "m_2", "text": "Call me on 98250 11223"},
            }],
        }],
    }).encode("utf-8")
    r2 = client.post("/api/v1/facebook/webhook", content=payload2, headers=_signed_headers(payload2))
    assert r2.status_code == 200, r2.text
    ev2 = r2.json()["results"][0]
    assert ev2["extracted_phone"] == "9825011223"
    assert ev2["forwarded"]["recipient_phone"] == "+91 63552 85433"

    session = sync_session()
    try:
        lead = session.query(Lead).filter(
            Lead.client_id == "client_angel_infotech",
            Lead.fb_user_id == "psid_kiran_01",
        ).first()
        assert lead is not None
        assert lead.phone == "9825011223"
        assert lead.status == "hot"
        assert lead.source == "facebook_messenger"

        fwd_logs = session.query(LeadForwardLog).filter(
            LeadForwardLog.client_id == "client_angel_infotech"
        ).all()
        assert len(fwd_logs) >= 1
        assert fwd_logs[-1].recipient_phone == "+91 63552 85433"
    finally:
        session.close()

    # Conversations dashboard endpoint is PIN-gated and shows history + forwards
    assert client.get("/api/v1/client/client_angel_infotech/conversations").status_code == 401
    conv = client.get("/api/v1/client/client_angel_infotech/conversations?pin=4321")
    assert conv.status_code == 200
    cjson = conv.json()
    assert len(cjson["turns"]) == 4
    assert len(cjson["forwarded_leads"]) >= 1


def test_meta_leadgen_ad_ingest_forwarding_and_capi(omni_client, monkeypatch):
    from engine.database import sync_session
    from engine.models_sqlalchemy import Lead

    client, _ = omni_client
    assert client.post("/api/v1/seed/angel-infotech").status_code == 200

    # Mock Baileys bridge delivery to verify live forwarding rail cleanly
    posted_bridge = []

    class MockResp:
        status_code = 200
        text = '{"ok": true}'

        def json(self):
            return {"ok": True}

    class MockAsyncClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kwargs):
            posted_bridge.append((url, kwargs))
            return MockResp()

    monkeypatch.setenv("ALLIOBOT_BRIDGE_URL", "http://localhost:10000")
    monkeypatch.setattr("engine.lead_forwarder.httpx.AsyncClient", MockAsyncClient)

    leadgen_payload = json.dumps({
        "object": "page",
        "entry": [{
            "id": "61597561600538",
            "changes": [{
                "field": "leadgen",
                "value": {
                    "leadgen_id": "998877665544332",
                    "form_id": "form_cctv_kadodara",
                    "ad_id": "ad_cctv_1",
                    "field_data": [
                        {"name": "full_name", "values": ["Mahesh Desai"]},
                        {"name": "phone_number", "values": ["+919898012345"]},
                        {"name": "city", "values": ["Kadodara"]},
                        {"name": "service", "values": ["NAS Backup + 4 CCTV"]},
                    ],
                },
            }],
        }],
    }).encode("utf-8")

    resp = client.post("/api/v1/facebook/webhook", content=leadgen_payload, headers=_signed_headers(leadgen_payload))
    assert resp.status_code == 200, resp.text
    ev = resp.json()["results"][0]
    assert ev["type"] == "leadgen"
    assert ev["forwarded"]["forwarded"] is True
    assert ev["forwarded"]["delivery_status"] == "baileys_bridge_sent"
    assert len(posted_bridge) == 1
    assert posted_bridge[0][1]["json"]["phone"] == "916355285433"
    assert "Mahesh Desai" in posted_bridge[0][1]["json"]["message"]

    session = sync_session()
    try:
        lead = session.query(Lead).filter(
            Lead.client_id == "client_angel_infotech",
            Lead.source == "meta_lead_ad",
        ).first()
        assert lead is not None
        assert lead.name == "Mahesh Desai"
        assert lead.phone == "+919898012345"
        assert lead.qualification_score == 95.0
    finally:
        session.close()


def test_instagram_and_whatsapp_ai_owner_takeover(omni_client):
    from engine.database import sync_session
    from engine.models_sqlalchemy import Client, Lead

    client, _ = omni_client
    assert client.post("/api/v1/seed/angel-infotech").status_code == 200

    # Attach ig_business_id and whatsapp_phone_number_id onto Angel Infotech
    session = sync_session()
    try:
        row = session.query(Client).filter(Client.id == "client_angel_infotech").first()
        cfg = dict(row.settings or {})
        cfg["ig_business_id"] = "178414000000001"
        cfg["whatsapp_phone_number_id"] = "wa_angel_num_01"
        row.settings = cfg
        session.commit()
    finally:
        session.close()

    # Instagram DM webhook
    ig_payload = json.dumps({
        "object": "instagram",
        "entry": [{
            "id": "178414000000001",
            "messaging": [{
                "sender": {"id": "igsid_12345", "name": "Rohan Textile"},
                "recipient": {"id": "178414000000001"},
                "message": {"mid": "igm_1", "text": "Need genuine Windows 11 license quote 9879511122"},
            }],
        }],
    }).encode("utf-8")
    ig_resp = client.post("/api/v1/facebook/webhook", content=ig_payload, headers=_signed_headers(ig_payload))
    assert ig_resp.status_code == 200, ig_resp.text
    ig_ev = ig_resp.json()["results"][0]
    assert ig_ev["type"] == "instagram_dm"
    assert ig_ev["extracted_phone"] == "9879511122"
    assert "Windows" in ig_ev["reply_text"]

    # WhatsApp inbound from customer -> creates Lead & forwards
    wa_cust = json.dumps({
        "entry": [{
            "changes": [{
                "value": {
                    "metadata": {"phone_number_id": "wa_angel_num_01"},
                    "contacts": [{"wa_id": "919825077777", "profile": {"name": "Suresh Bhai"}}],
                    "messages": [{
                        "id": "wamid.angel.1",
                        "from": "919825077777",
                        "type": "text",
                        "timestamp": "1760000001",
                        "text": {"body": "Kadodara factory mate CCTV quotation joiye"},
                    }],
                },
            }],
        }],
    }).encode("utf-8")
    wa_r1 = client.post("/api/v1/whatsapp/webhook", content=wa_cust, headers=_signed_headers(wa_cust))
    assert wa_r1.status_code == 200, wa_r1.text
    assert wa_r1.json()["stored"] == 1
    assert wa_r1.json()["leads_forwarded"] == 1

    # Owner issues !takeover command for that customer -> AI pauses, no self-forward
    wa_owner = json.dumps({
        "entry": [{
            "changes": [{
                "value": {
                    "metadata": {"phone_number_id": "wa_angel_num_01"},
                    "contacts": [{"wa_id": "916355285433", "profile": {"name": "Angel Owner"}}],
                    "messages": [{
                        "id": "wamid.owner.1",
                        "from": "916355285433",
                        "type": "text",
                        "timestamp": "1760000002",
                        "text": {"body": "!takeover 919825077777"},
                    }],
                },
            }],
        }],
    }).encode("utf-8")
    wa_r2 = client.post("/api/v1/whatsapp/webhook", content=wa_owner, headers=_signed_headers(wa_owner))
    assert wa_r2.status_code == 200
    assert wa_r2.json()["leads_forwarded"] == 0

    from engine.whatsapp_cloud_api import WhatsAppCloudAPIService
    assert WhatsAppCloudAPIService().is_human_takeover_active("919825077777", client_id="client_angel_infotech") is True


def test_aria_router_gemini_url_and_capi_outcome(omni_client, monkeypatch):
    from aria.model_router import FreeModelRouter
    from engine.capi import hash_capi_field

    # Verify Gemini OpenAI-compatible URL and empty-model Cloudflare skip
    monkeypatch.setenv("GOOGLE_API_KEY", "dummy_google_key")
    monkeypatch.setenv("CF_API_TOKEN", "dummy_cf_token")
    monkeypatch.delenv("CF_ACCOUNT_ID", raising=False)
    r = FreeModelRouter()
    avail = {p.name: p for p in r.available()}
    assert "google" in avail
    assert avail["google"].base_url.endswith("/v1beta/openai")
    assert "cloudflare" not in avail

    # Verify CAPI Purchase event fires cleanly on outcome conversion
    capi_calls = []

    class MockResp:
        status_code = 200
        text = '{"events_received": 1}'

        def json(self):
            return {"events_received": 1}

    class MockCapiClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kwargs):
            capi_calls.append((url, kwargs))
            return MockResp()

    monkeypatch.setenv("META_PIXEL_ID", "123456789")
    monkeypatch.setenv("META_CAPI_TOKEN", "EAA_CAPI_TEST_TOKEN")
    monkeypatch.setattr("engine.capi.httpx.AsyncClient", MockCapiClient)

    client, _ = omni_client
    assert client.post("/api/v1/seed/angel-infotech").status_code == 200

    # Create comment lead first
    fb_cmt = json.dumps({
        "entry": [{
            "id": "61597561600538",
            "changes": [{
                "field": "feed",
                "value": {
                    "item": "comment",
                    "verb": "add",
                    "comment_id": "cmt_capi_1",
                    "message": "CCTV rate please 9825012345",
                    "from": {"id": "usr_capi", "name": "Hitesh"},
                },
            }],
        }],
    }).encode("utf-8")
    assert client.post("/api/v1/facebook/webhook", content=fb_cmt, headers=_signed_headers(fb_cmt)).status_code == 200

    out_resp = client.post(
        "/api/v1/attribution/outcome",
        headers={"X-Algorise-Key": "alg_live_test_key_9981"},
        json={"comment_id": "cmt_capi_1", "outcome": "converted", "outcome_value_inr": 18500.0},
    )
    assert out_resp.status_code == 201, out_resp.text
    capi_res = out_resp.json()["capi"]
    assert capi_res["sent"] is True
    assert len(capi_calls) == 1
    sent_event = capi_calls[0][1]["json"]["data"][0]
    assert sent_event["event_name"] == "Purchase"
    assert sent_event["custom_data"]["value"] == 18500.0
    assert sent_event["user_data"]["ph"] == [hash_capi_field("9825012345", "phone")]


def test_oauth_callback_rejects_placeholder_and_exchanges_real_token(omni_client, monkeypatch):
    from engine.database import sync_session
    from engine.facebook_token import DerivedPage
    from engine.models_sqlalchemy import Client
    from engine.scheduler import _safe_decrypt

    client, _ = omni_client
    assert client.post("/api/v1/seed/angel-infotech").status_code == 200

    # Placeholder FB_APP_ID must redirect with explicit config error (never fake connected=true)
    monkeypatch.setenv("FB_APP_ID", "123456789012345")
    r_err = client.get("/api/v1/auth/facebook/callback?code=abc&state=client_angel_infotech", follow_redirects=False)
    assert r_err.status_code in (302, 307)
    assert "meta_app_not_configured" in r_err.headers["location"]

    # Real app credentials + mocked Graph exchange saves encrypted Page token
    monkeypatch.setenv("FB_APP_ID", "9988776655")
    monkeypatch.setenv("FB_APP_SECRET", "real_app_secret_xyz")

    class MockResp:
        def __init__(self, data):
            self._data = data
            self.text = json.dumps(data)

        def json(self):
            return self._data

    class MockOAuthHttp:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **kwargs):
            params = kwargs.get("params") or {}
            if params.get("grant_type") == "fb_exchange_token":
                return MockResp({"access_token": "LONG_USER_TOK", "expires_in": 5184000})
            return MockResp({"access_token": "SHORT_USER_TOK"})

    monkeypatch.setattr("httpx.AsyncClient", MockOAuthHttp)
    monkeypatch.setattr(
        "engine.facebook_token.find_page",
        lambda tok, page_id="", name_hint="": DerivedPage(
            page_id="61597561600538",
            name="Angel Infotech",
            page_token="EAA_REAL_EXCHANGED_PAGE_TOKEN",
        ),
    )

    r_ok = client.get("/api/v1/auth/facebook/callback?code=oauth_code_1&state=client_angel_infotech", follow_redirects=False)
    assert r_ok.status_code in (302, 307)
    assert "connected=true" in r_ok.headers["location"]

    session = sync_session()
    try:
        row = session.query(Client).filter(Client.id == "client_angel_infotech").first()
        assert row.fb_access_token is not None
        assert not row.fb_access_token.startswith("EAA")
        assert _safe_decrypt(row.fb_access_token) == "EAA_REAL_EXCHANGED_PAGE_TOKEN"
        assert row.settings.get("fb_token_status") == "connected"
    finally:
        session.close()
