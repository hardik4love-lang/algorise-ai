"""P0 Hardening & Multi-Tenant Marketer Security Tests."""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture
def isolated_marketer_client(tmp_path, monkeypatch):
    """TestClient backed by an isolated SQLite DB and clean Settings cache."""
    from engine.client_auth import hash_pin
    from engine.config import get_settings
    from engine.database import db_manager
    from engine.models_sqlalchemy import Client

    db_file = tmp_path / "p0_marketer_test.db"
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("MIGRATE_ON_START", "false")
    monkeypatch.setenv("REDIS_REQUIRED", "false")
    monkeypatch.setenv("ENABLE_EMBEDDED_SCHEDULER", "false")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("FB_APP_SECRET", "p0_test_meta_app_secret")
    monkeypatch.setenv("FB_VERIFY_TOKEN", "p0_fb_verify_token")
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "p0_wa_verify_token")
    monkeypatch.setenv("SECRET_KEY", "p0-test-secret-key-for-encryption")
    get_settings.cache_clear()
    db_manager.initialize()

    async def seed():
        await db_manager.create_tables()
        async with db_manager.session() as session:
            session.add(
                Client(
                    id="client_angel_infotech",
                    name="Angel Infotech (Owner)",
                    tier="Omnichannel Pro",
                    api_key_hash=hashlib.sha256(b"angel_key").hexdigest(),
                    pin_hash=hash_pin("4321"),
                    phone="+91 63552 85433",
                    email="info@angelinfotech.example",
                    city="Surat",
                    fb_page_id="999000111222",
                    fb_page_name="Angel Infotech Official",
                    is_active=True,
                    settings={
                        "domain": "https://angelinfotech.example",
                        "whatsapp_phone_number_id": "wa_phone_angel_01",
                        "agent_rules": {
                            "sector": "it_services",
                            "owner_whatsapp": "+91 63552 85433",
                            "hours": "Mon-Sat 9:30-19:30 IST",
                            "catalog_items": [
                                {
                                    "item": "Custom ERP & Tally Integration",
                                    "moq": "1 Company",
                                    "ex_factory_rate": "₹25,000",
                                }
                            ],
                        },
                    },
                )
            )
            session.add(
                Client(
                    id="client_empty_pin",
                    name="Unconfigured Client",
                    tier="Starter",
                    api_key_hash=hashlib.sha256(b"empty_pin_key").hexdigest(),
                    pin_hash="",
                    phone="+91 90000 00001",
                    city="Surat",
                    fb_page_id="888000111222",
                    is_active=True,
                    settings={},
                )
            )

    asyncio.run(seed())

    from engine.main import app

    with TestClient(app) as client:
        yield client, db_file

    asyncio.run(db_manager.close())
    get_settings.cache_clear()
    db_manager.initialize()


def test_whatsapp_webhook_route_is_unified_without_shadowing():
    from engine.main import app

    wa_get = [
        r.endpoint.__module__
        for r in app.routes
        if getattr(r, "path", "") == "/api/v1/whatsapp/webhook"
        and "GET" in getattr(r, "methods", set())
    ]
    wa_post = [
        r.endpoint.__module__
        for r in app.routes
        if getattr(r, "path", "") == "/api/v1/whatsapp/webhook"
        and "POST" in getattr(r, "methods", set())
    ]
    assert wa_get == ["engine.whatsapp_webhook"]
    assert wa_post == ["engine.whatsapp_webhook"]


def test_meta_webhook_signature_and_verify_handshake(isolated_marketer_client, monkeypatch):
    from engine.security import compute_meta_signature

    client, _ = isolated_marketer_client

    # Verify handshakes succeed only on exact token match
    assert (
        client.get(
            "/api/v1/facebook/webhook?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=abc"
        ).status_code
        == 403
    )
    ok_fb = client.get(
        "/api/v1/facebook/webhook?hub.mode=subscribe&hub.verify_token=p0_fb_verify_token&hub.challenge=ch123"
    )
    assert ok_fb.status_code == 200 and ok_fb.text == "ch123"

    ok_wa = client.get(
        "/api/v1/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=p0_wa_verify_token&hub.challenge=wa456"
    )
    assert ok_wa.status_code == 200 and ok_wa.text == "wa456"

    # Unset verify token returns 503 rather than matching empty string
    monkeypatch.delenv("FB_VERIFY_TOKEN", raising=False)
    monkeypatch.delenv("META_VERIFY_TOKEN", raising=False)
    monkeypatch.delenv("WHATSAPP_VERIFY_TOKEN", raising=False)
    assert (
        client.get(
            "/api/v1/facebook/webhook?hub.mode=subscribe&hub.verify_token=&hub.challenge=x"
        ).status_code
        == 503
    )

    # POST webhooks require valid X-Hub-Signature-256 when secret is configured
    fb_body = (
        '{"entry":[{"id":"999000111222","changes":[{"field":"feed","value":'
        '{"item":"comment","verb":"add","comment_id":"cmt_p0_1","message":"Need ERP quote 9825011223",'
        '"from":{"id":"usr_1","name":"Ramesh"}}}]}]}'
    ).encode("utf-8")

    assert (
        client.post(
            "/api/v1/facebook/webhook",
            content=fb_body,
            headers={"Content-Type": "application/json"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/facebook/webhook",
            content=fb_body,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=deadbeef"},
        ).status_code
        == 403
    )

    valid_sig = compute_meta_signature(fb_body, "p0_test_meta_app_secret")
    fb_ok = client.post(
        "/api/v1/facebook/webhook",
        content=fb_body,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": valid_sig},
    )
    assert fb_ok.status_code == 200
    fb_json = fb_ok.json()
    assert fb_json["events"] == 1
    assert "Angel Infotech" in fb_json["results"][0]["private_dm"]
    assert "916355285433" in fb_json["results"][0]["private_dm"]
    assert "S to 6XL" not in fb_json["results"][0]["private_dm"]

    # Production without real secret fails closed (503)
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("FB_APP_SECRET", "dev_fb_secret_key")
    assert (
        client.post(
            "/api/v1/whatsapp/webhook",
            content=b'{"entry":[]}',
            headers={"Content-Type": "application/json"},
        ).status_code
        == 503
    )


def test_whatsapp_webhook_persists_uuid_lead_and_attribution(isolated_marketer_client):
    from engine.database import sync_session
    from engine.enquiry_tracking import embed_code, register_comment
    from engine.models_sqlalchemy import Lead
    from engine.security import compute_meta_signature
    from engine.whatsapp_webhook import InboundMessage

    client, _ = isolated_marketer_client
    code = register_comment("cmt_attr_1", page_id="999000111222", client_id="client_angel_infotech")
    msg_text = embed_code("Need Tally ERP setup", code)

    wa_payload = (
        '{"entry":[{"changes":[{"value":{"metadata":{"phone_number_id":"wa_phone_angel_01"},'
        '"contacts":[{"wa_id":"919825099999","profile":{"name":"Kiran Shah"}}],'
        f'"messages":[{{"id":"wamid.p0.1","from":"919825099999","type":"text","timestamp":"1760000000","text":{{"body":{__import__("json").dumps(msg_text)}}}}}]'
        "}}]}]}"
    ).encode("utf-8")
    sig = compute_meta_signature(wa_payload, "p0_test_meta_app_secret")
    resp = client.post(
        "/api/v1/whatsapp/webhook",
        content=wa_payload,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
    )
    assert resp.status_code == 200
    assert resp.json()["stored"] == 1

    session = sync_session()
    try:
        inb = session.query(InboundMessage).filter(InboundMessage.wa_message_id == "wamid.p0.1").first()
        assert inb is not None
        assert inb.client_id == "client_angel_infotech"
        assert inb.tracked_comment_id == "cmt_attr_1"
        lead = session.query(Lead).filter(Lead.id == inb.lead_id).first()
        assert lead is not None
        assert lead.client_id == "client_angel_infotech"
    finally:
        session.close()


def test_pin_auth_fails_closed_and_gates_client_endpoints(isolated_marketer_client):
    client, _ = isolated_marketer_client

    # Empty pin_hash on client_empty_pin must reject even if PIN is supplied or omitted
    assert client.get("/api/v1/dashboard/client_empty_pin").status_code == 401
    assert client.get("/api/v1/dashboard/client_empty_pin?pin=2026").status_code == 401

    # Gated routes must reject missing or wrong PIN
    assert client.get("/api/v1/client/client_angel_infotech/meta-pages").status_code == 401
    assert client.get("/api/v1/client/client_angel_infotech/meta-pages?pin=9999").status_code == 401
    assert client.get("/api/v1/client/client_angel_infotech/meta-pages?pin=4321").status_code == 200

    assert client.get("/api/v1/client/client_angel_infotech/groups-and-reel").status_code == 401
    assert client.get("/api/v1/client/client_angel_infotech/groups-and-reel?pin=4321").status_code == 200

    assert (
        client.post(
            "/api/v1/client/client_angel_infotech/hero-bots/execute",
            json={"bot_name": "nexus", "query": "test"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/client/client_angel_infotech/hero-bots/execute",
            json={"pin": "4321", "bot_name": "nexus", "query": "status check"},
        ).status_code
        == 200
    )

    assert (
        client.post(
            "/api/v1/client/client_angel_infotech/priority-onboarding",
            json={"contact_name": "Owner", "whatsapp_number": "+91 63552 85433"},
        ).status_code
        == 401
    )


def test_meta_proxy_requires_tenant_identifier(isolated_marketer_client):
    client, _ = isolated_marketer_client

    # Without client_id or page_id, meta_proxy must fail with 400 (never borrow another tenant's token)
    resp = client.post(
        "/api/v1/meta/comments/hide",
        headers={"X-Algorise-Key": "alg_live_test_key_9981"},
        json={"comment_id": "12345"},
    )
    assert resp.status_code == 400

    status_resp = client.get(
        "/api/v1/meta/status",
        headers={"X-Algorise-Key": "alg_live_test_key_9981"},
    )
    assert status_resp.status_code == 200
    assert status_resp.json()["configured"] is False


def test_persistent_comment_dedupe_poach_shield_and_takeover(isolated_marketer_client, monkeypatch):
    from engine.client_agent_ops import evaluate_nlp_shield
    from engine.facebook_agent import FacebookAgentEngine
    from engine.whatsapp_cloud_api import WhatsAppCloudAPIService

    eng1 = FacebookAgentEngine()
    hidden_calls = []
    monkeypatch.setattr(eng1, "hide_comment_for_privacy", lambda cid, tok: hidden_calls.append(cid) or True)
    monkeypatch.setattr(eng1, "reply_to_comment", lambda cid, msg, tok: {"id": f"rep_{cid}"})
    monkeypatch.setattr(eng1, "send_private_reply", lambda pid, cid, msg, tok: {"message_id": f"dm_{cid}"})

    # Poaching link without phone digits must trigger auto-hide shield as poach_risk
    res1 = eng1.process_single_comment_event(
        page_id="999000111222",
        comment_id="cmt_poach_1",
        comment_text="Check my page direct mill rate https://t.me/competitor_deals",
        buyer_name="Competitor",
        buyer_id="u_poach",
        access_token="EAA_LIVE_DUMMY_FOR_TEST_CALL_0001",
    )
    assert res1["shield_hidden"] is True
    assert res1["hide_reason"] == "poach_risk"
    assert "cmt_poach_1" in hidden_calls

    # Spaced buyer phone must trigger auto-hide shield as phone_exposed
    res_phone = eng1.process_single_comment_event(
        page_id="999000111222",
        comment_id="cmt_phone_1",
        comment_text="Need details call +91 98250 44118",
        buyer_name="Buyer",
        buyer_id="u_buyer",
        access_token="EAA_LIVE_DUMMY_FOR_TEST_CALL_0001",
    )
    assert res_phone["shield_hidden"] is True
    assert res_phone["hide_reason"] == "phone_exposed"

    # Fresh engine instance (simulating process restart) must read persistent dedupe
    eng2 = FacebookAgentEngine()
    res2 = eng2.process_single_comment_event(
        page_id="999000111222",
        comment_id="cmt_poach_1",
        comment_text="duplicate delivery",
        buyer_name="Competitor",
        buyer_id="u_poach",
        access_token="EAA_LIVE_DUMMY_FOR_TEST_CALL_0001",
    )
    assert res2 == {"skipped": True, "reason": "already_replied"}

    # Takeover state persists across WhatsAppCloudAPIService instances
    wa1 = WhatsAppCloudAPIService()
    wa1.activate_human_takeover("+91 98250 11111", client_id="client_angel_infotech")
    wa2 = WhatsAppCloudAPIService()
    assert wa2.is_human_takeover_active("9825011111", client_id="client_angel_infotech") is True
    assert wa2.generate_whatsapp_ai_reply("9825011111", "hello", client_id="client_angel_infotech") is None
    wa2.resume_ai_mode("9825011111", client_id="client_angel_infotech")
    assert WhatsAppCloudAPIService().is_human_takeover_active("9825011111", client_id="client_angel_infotech") is False

    # Latency clamp removed: verify actual measured timing is returned cleanly
    shield_out = evaluate_nlp_shield("Price for TEJAL? 9825011111", dispatch_telegram=False)
    assert isinstance(shield_out["latency_seconds"], float)
    assert shield_out["latency_seconds"] >= 0.0
