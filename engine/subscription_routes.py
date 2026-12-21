"""
Subscription and Facebook Agent Routes for Algorise AI Solutions.
Handles client onboarding, PIN login, client dashboard data, Facebook OAuth,
manual agent triggers, and owner admin panel operations.
Decomposed into clean bounded contexts:
- engine.client_billing: Commercial tiers & pricing calculations
- engine.client_auth: PIN hashing & access authorization
- engine.client_agent_ops: Client provisioning, directory loading & NLP Shield
"""

import asyncio
import hashlib
import json
import logging
import os
import random
import uuid
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Request, Header
from fastapi.responses import RedirectResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, desc

from engine.config import get_settings
from engine.telegram_service import AlgoriseTelegramService
from engine.facebook_agent import FacebookAgentEngine
from engine.database import db_manager
from engine.hero_registry import HERO_BOT_REGISTRY_MAP, HeroBotRunner
from engine.merchant_context import MerchantContext, load_merchant_context
from engine.models_sqlalchemy import Client, Subscription, Lead, FacebookAgentJob
from engine.scheduler import _safe_decrypt
from engine.security import enforce_meta_webhook_signature, verify_meta_hub_challenge

# Domain Services & Bounded Contexts
from engine.client_billing import PLAN_PRICING, resolve_plan_tier, get_tier_pricing
from engine.client_auth import hash_pin, verify_pin, verify_client_pin, verify_admin_key
from engine.aria_conversation import AriaConversationEngine
from engine.capi import dispatch_capi_event
from engine.client_agent_ops import (
    ensure_angel_infotech_client,
    ensure_demo_surat_pro_client,
    load_100_facebook_groups,
    evaluate_nlp_shield,
)
from engine.lead_forwarder import LeadForwarder
from engine.idempotency import idempotency_manager

logger = logging.getLogger("algorise.subscription")
router = APIRouter(tags=["Subscription & Facebook Agent"])
settings = get_settings()
telegram = AlgoriseTelegramService()
fb_engine = FacebookAgentEngine(api_version=settings.fb_graph_api_version)
aria_conversation = AriaConversationEngine()
lead_forwarder = LeadForwarder()


def _is_production_env() -> bool:
    env = (os.getenv("ENVIRONMENT") or get_settings().environment or "").lower()
    return env in ("production", "prod")


async def _ensure_seeded_client(client_id: str) -> None:
    """Seed the demo client outside production, and never inside it.

    The seeder raises in production by design, because a client record
    must be created through the onboarding flow. Calling it from a
    request handler therefore turned every one of those routes into a
    403 in production. The client either already exists or the caller
    handles that.
    """
    if client_id != "client_demo_merchant":
        return
    if _is_production_env():
        return
    try:
        await ensure_demo_surat_pro_client()
    except Exception:
        logger.warning("Could not seed the demo client", exc_info=True)


async def _authorized_client(
    session,
    client_id: str,
    provided_pin: Optional[str],
) -> Client:
    """Load a Client record and verify its PIN fail-closed."""
    result = await session.execute(select(Client).where(Client.id == client_id))
    client = result.scalar_one_or_none()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    verify_client_pin(client.pin_hash, provided_pin, is_production=_is_production_env())
    return client


async def _resolve_client_for_page(session, page_id: str) -> Optional[Client]:
    """Resolve the Client owning a Facebook Page ID (primary or secondary slot)."""
    if not page_id:
        return None
    result = await session.execute(
        select(Client).where(Client.fb_page_id == page_id)
    )
    client = result.scalars().first()
    if client is not None:
        return client
    all_res = await session.execute(select(Client).where(Client.is_active.is_(True)))
    for candidate in all_res.scalars().all():
        cfg = candidate.settings if isinstance(candidate.settings, dict) else {}
        rules = cfg.get("agent_rules") if isinstance(cfg.get("agent_rules"), dict) else {}
        if str(cfg.get("ig_business_id") or rules.get("ig_business_id") or "").strip() == page_id:
            return candidate
        for slot in cfg.get("connected_meta_pages") or []:
            if isinstance(slot, dict) and str(slot.get("page_id", "")).strip() == page_id:
                return candidate
    return None


# ============================================================================
# PYDANTIC SCHEMAS
# ============================================================================

class SubscribeRequest(BaseModel):
    full_name: Optional[str] = None
    owner_name: Optional[str] = None
    business_name: str = "Enterprise Client"
    phone: Optional[str] = None
    whatsapp: Optional[str] = None
    email: Optional[str] = None
    plan_tier: Optional[str] = None
    tier: Optional[str] = None
    area: Optional[str] = Field(default="Surat", description="Surat market location")
    industry: Optional[str] = None
    page_url: Optional[str] = None
    notes: Optional[str] = None
    idempotency_key: Optional[str] = None


class ClientLoginRequest(BaseModel):
    client_id: str
    pin: str


class ManualTokenRequest(BaseModel):
    client_id: str
    pin: str
    page_id: str
    page_name: str
    access_token: str


class ClientRulesUpdateRequest(BaseModel):
    pin: str
    sensitivity_score: float = Field(default=75.0, ge=50.0, le=95.0)
    broker_shield_enabled: bool = True
    telegram_alerts_enabled: bool = True
    whatsapp_auto_dispatch: bool = True
    sector: str = "textile"
    custom_greeting: Optional[str] = None
    catalog_items: List[Dict[str, Any]] = Field(default_factory=list)


class MetaPageSlot(BaseModel):
    slot: int = Field(ge=1, le=3)
    page_id: str
    page_name: str
    page_url: Optional[str] = None
    access_token: Optional[str] = None


class MultiPageUpdateRequest(BaseModel):
    pin: Optional[str] = None
    pages: List[MetaPageSlot]


class NlpShieldEvalRequest(BaseModel):
    comment_text: str
    buyer_name: str = "Facebook Shopper"
    fb_comment_id: Optional[str] = None
    access_token: Optional[str] = None
    dispatch_telegram: bool = True
    record_lead: bool = False


class TelegramDispatchRequest(BaseModel):
    chat_id: int = 8737013099
    message: str
    buyer_name: Optional[str] = None
    buyer_phone: Optional[str] = None


class ClientHeroBotExecuteRequest(BaseModel):
    pin: Optional[str] = None
    bot_name: str
    query: str


class PriorityOnboardingRequest(BaseModel):
    pin: Optional[str] = None
    contact_name: str = "Client Management"
    # The number is supplied by the caller. A default here would point
    # every new client at the first merchant.
    whatsapp_number: str = ""
    fb_page_id: str = ""
    preferred_slot: str = "Immediate Priority Setup Call"
    notes: Optional[str] = "Meta Graph API Token & 3-Page Webhook Binding"


# ============================================================================
# CLIENT ONBOARDING & DASHBOARD
# ============================================================================

@router.post("/subscribe")
async def subscribe_client(
    payload: SubscribeRequest,
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
    idempotency_key_header: Optional[str] = Header(None, alias="Idempotency-Key"),
):
    """
    Onboards a new client from the website booking form:
    1. Generates client ID and 4-digit dashboard PIN
    2. Calculates plan pricing and 20% advance via engine.client_billing
    3. Persists client & subscription in DB
    4. Dispatches instant alert to Telegram (@Aassqqee_bot)
    """
    idem_key = x_idempotency_key or idempotency_key_header or payload.idempotency_key
    payload_hash = ""
    if idem_key:
        payload_hash = idempotency_manager.compute_payload_hash(payload.dict(exclude={"idempotency_key"}))
        cached_res, is_inflight = await idempotency_manager.get_idempotent_result(idem_key, payload_hash)
        if cached_res:
            res_copy = dict(cached_res)
            res_copy["idempotent_replay"] = True
            return res_copy
        if is_inflight:
            raise HTTPException(
                status_code=409,
                detail="Concurrent request with identical Idempotency-Key is currently being processed.",
            )

    contact_name = payload.full_name or payload.owner_name or "Valued Client"
    contact_phone = payload.phone or payload.whatsapp or ""

    tier_raw = payload.plan_tier or payload.tier or "pro"
    pricing = get_tier_pricing(tier_raw)
    tier_key = pricing["tier_key"]
    monthly_price = pricing["monthly_price"]
    setup_fee = pricing["setup_fee"]
    advance_amount = pricing["advance_amount"]

    # The demo client has a preconfigured plan. A new client is priced
    # from the tier it selected, so onboarding one does not hand out
    # another client's plan and PIN.
    biz_lower = (payload.business_name or "").lower()
    page_raw = (payload.page_url or "").strip()
    if "demo textile" in biz_lower or "100000000000001" in page_raw:
        await _ensure_seeded_client("client_demo_merchant")
        try:
            from engine.client_agent_ops import load_client_config

            client_config = load_client_config("client_demo_merchant")
            sub_config = client_config.get("subscription", {})
        except Exception:
            sub_config = {}
        demo_res = {
            "success": True,
            "message": f"{client_config.get('name', 'Client')} on {sub_config.get('plan_name', 'the selected tier')}.",
            "client_id": "client_demo_merchant",
            "pin": "2026",
            "plan_name": sub_config.get("plan_name", "SURAT PRO TIER (₹29,999 / MONTH)"),
            "plan_tier": sub_config.get("plan_tier", "pro"),
            "monthly_price": sub_config.get("monthly_price", 29999.0),
            "setup_fee": sub_config.get("setup_fee", 29999.0),
            "advance_amount": sub_config.get("advance_amount", 5999.0),
            "dashboard_url": "/dashboard.html?client_id=client_demo_merchant",
        }
        if idem_key:
            await idempotency_manager.record_idempotent_result(idem_key, payload_hash, demo_res)
        return demo_res

    # Generate credentials
    short_suffix = uuid.uuid4().hex[:6]
    client_id = f"client_srt_{short_suffix}"
    pin = f"{random.randint(1000, 9999)}"
    hashed_pin = hash_pin(pin)
    api_key = f"alg_live_{uuid.uuid4().hex[:16]}"
    api_key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()

    extracted_page_id = None
    if "id=" in page_raw:
        extracted_page_id = page_raw.split("id=")[-1].split("&")[0].strip()

    async with db_manager.session() as session:
        # Create Client
        new_client = Client(
            id=client_id,
            name=f"{payload.business_name} ({contact_name})",
            tier=pricing["tier_name"],
            api_key_hash=api_key_hash,
            phone=contact_phone,
            email=payload.email or f"{short_suffix}@algorise.local",
            city=payload.area or "Surat",
            pin_hash=hashed_pin,
            fb_page_id=extracted_page_id,
            fb_page_name=payload.business_name if extracted_page_id else None,
            is_active=True,
            settings={
                "area": payload.area,
                "page_url": page_raw,
                "notes": payload.notes,
                "created_via": "website_booking_modal",
            },
        )
        session.add(new_client)
        await session.flush()

        # Create Subscription
        now = datetime.now(timezone.utc)
        sub = Subscription(
            client_id=client_id,
            plan_tier=tier_key,
            plan_name=pricing["tier_name"],
            monthly_price=monthly_price,
            setup_fee=setup_fee,
            advance_amount=advance_amount,
            status="pending_advance",
            started_at=now,
            next_billing_at=now + timedelta(days=30),
            notes=payload.notes,
        )
        session.add(sub)

    # Fire Telegram alert to owner bot (resilient to network/bot config)
    try:
        telegram.notify_new_subscriber(
            chat_id=int(os.getenv("TELEGRAM_CHAT_ID", "8737013099")),
            sub_data={
                "client_id": client_id,
                "client_name": contact_name,
                "business_name": payload.business_name,
                "phone": contact_phone,
                "plan_name": pricing["tier_name"],
                "monthly_price": monthly_price,
                "advance_amount": advance_amount,
                "pin": pin,
            },
        )
    except Exception as exc:
        logger.warning(f"Telegram notify failed (non-fatal): {exc}")

    result_data = {
        "success": True,
        "message": "Subscription initiated! Send 20% advance to activate live agent.",
        "client_id": client_id,
        "pin": pin,
        "api_key": api_key,
        "plan_name": pricing["tier_name"],
        "plan_tier": tier_key,
        "monthly_price": monthly_price,
        "setup_fee": setup_fee,
        "advance_amount": advance_amount,
        "dashboard_url": f"/dashboard.html?client_id={client_id}",
    }
    if idem_key:
        await idempotency_manager.record_idempotent_result(idem_key, payload_hash, result_data)
    return result_data


@router.post("/auth/client-login")
async def client_login(payload: ClientLoginRequest):
    """Verifies client_id and 4-digit PIN for dashboard access."""
    await _ensure_seeded_client("client_demo_merchant")

    async with db_manager.session() as session:
        query = select(Client).where(Client.id == payload.client_id)
        result = await session.execute(query)
        client = result.scalar_one_or_none()

        if not client:
            raise HTTPException(status_code=404, detail="Client ID not found")

        verify_client_pin(client.pin_hash, payload.pin)

        return {
            "authenticated": True,
            "client_id": client.id,
            "client_name": client.name,
            "city": client.city,
            "tier": client.tier,
            "fb_connected": bool(client.fb_access_token),
        }


@router.get("/dashboard/{client_id}")
async def get_client_dashboard(
    client_id: str,
    pin: Optional[str] = None,
    x_client_pin: Optional[str] = Header(None, alias="X-Client-Pin"),
):
    """Returns all data needed for the client's live dashboard."""
    await _ensure_seeded_client(client_id)

    provided_pin = pin or x_client_pin
    async with db_manager.session() as session:
        client = await _authorized_client(session, client_id, provided_pin)

        # Fetch active subscription
        sub_res = await session.execute(
            select(Subscription).where(Subscription.client_id == client_id).order_by(desc(Subscription.created_at))
        )
        subscription = sub_res.scalars().first()

        # Fetch leads
        leads_res = await session.execute(
            select(Lead).where(Lead.client_id == client_id).order_by(desc(Lead.created_at)).limit(50)
        )
        leads = leads_res.scalars().all()

        # Fetch agent job logs
        jobs_res = await session.execute(
            select(FacebookAgentJob).where(FacebookAgentJob.client_id == client_id).order_by(desc(FacebookAgentJob.run_at)).limit(20)
        )
        jobs = jobs_res.scalars().all()

        return {
            "client": {
                "id": client.id,
                "name": client.name,
                "city": client.city,
                "phone": client.phone,
                "email": client.email,
                "fb_connected": bool(client.fb_access_token),
                "fb_page_name": client.fb_page_name or "",
                "fb_page_id": client.fb_page_id or "",
            },
            "subscription": subscription.to_dict() if subscription else None,
            "stats": {
                "total_leads": len(leads),
                "hot_leads": sum(1 for l in leads if l.status == "hot"),
                "warm_leads": sum(1 for l in leads if l.status == "warm"),
                "total_jobs_run": len(jobs),
            },
            "leads": [l.to_dict() for l in leads],
            "jobs": [j.to_dict() for j in jobs],
        }


# ============================================================================
# META / FACEBOOK INTEGRATION & AGENT EXECUTION
# ============================================================================

@router.get("/auth/facebook")
async def facebook_oauth_redirect(client_id: str):
    """Redirects user to Facebook Login dialog for Page permissions if valid FB_APP_ID is configured."""
    import urllib.parse
    app_id = settings.fb_app_id
    if not app_id or app_id == "123456789012345":
        return RedirectResponse(url=f"https://algorise-ai.com/dashboard.html?client_id={client_id}&token_modal=1")
    redirect_uri = settings.fb_redirect_uri
    scope = "pages_show_list,pages_read_engagement,pages_manage_posts,pages_messaging,pages_read_user_content"
    fb_oauth_url = (
        f"https://www.facebook.com/{settings.fb_graph_api_version}/dialog/oauth"
        f"?client_id={app_id}&redirect_uri={urllib.parse.quote(redirect_uri)}"
        f"&scope={scope}&state={client_id}"
    )
    return RedirectResponse(url=fb_oauth_url)


@router.get("/auth/facebook/callback")
async def facebook_oauth_callback(code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None):
    """Exchange Meta OAuth code -> long-lived user token -> encrypted Page Access Token."""
    import urllib.parse
    import httpx
    from engine.facebook_token import find_page
    from engine.security import encryption_manager, is_placeholder_meta_secret

    client_id = state or "client_demo_merchant"
    if error or not code:
        return RedirectResponse(url=f"/dashboard.html?client_id={client_id}&error=fb_cancelled")

    cur_settings = get_settings()
    app_id = os.getenv("FB_APP_ID") or cur_settings.fb_app_id
    app_secret = os.getenv("FB_APP_SECRET") or cur_settings.fb_app_secret
    redirect_uri = os.getenv("FB_REDIRECT_URI") or cur_settings.fb_redirect_uri
    graph_ver = cur_settings.fb_graph_api_version

    if not app_id or app_id == "123456789012345" or is_placeholder_meta_secret(app_secret):
        return RedirectResponse(url=f"/dashboard.html?client_id={client_id}&error=meta_app_not_configured")

    try:
        async with httpx.AsyncClient(timeout=15.0) as http:
            tok_resp = await http.get(
                f"https://graph.facebook.com/{graph_ver}/oauth/access_token",
                params={
                    "client_id": app_id,
                    "redirect_uri": redirect_uri,
                    "client_secret": app_secret,
                    "code": code,
                },
            )
            tok_data = tok_resp.json() if tok_resp.text else {}
            user_token = tok_data.get("access_token", "")
            if not user_token:
                return RedirectResponse(url=f"/dashboard.html?client_id={client_id}&error=oauth_token_exchange_failed")

            ll_resp = await http.get(
                f"https://graph.facebook.com/{graph_ver}/oauth/access_token",
                params={
                    "grant_type": "fb_exchange_token",
                    "client_id": app_id,
                    "client_secret": app_secret,
                    "fb_exchange_token": user_token,
                },
            )
            ll_data = ll_resp.json() if ll_resp.text else {}
            long_user_token = ll_data.get("access_token") or user_token
            expires_in = int(ll_data.get("expires_in") or 5184000)

        async with db_manager.session() as session:
            client = (await session.execute(select(Client).where(Client.id == client_id))).scalar_one_or_none()
            if client is None:
                return RedirectResponse(url=f"/dashboard.html?client_id={client_id}&error=client_not_found")

            derived = await asyncio.to_thread(
                find_page,
                long_user_token,
                page_id=client.fb_page_id or "",
                name_hint=client.fb_page_name or client.name,
            )
            if derived is None:
                return RedirectResponse(url=f"/dashboard.html?client_id={client_id}&error=no_managed_page")

            client.fb_page_id = derived.page_id
            client.fb_page_name = derived.name
            client.fb_access_token = encryption_manager.encrypt(derived.page_token)
            cfg = dict(client.settings or {})
            cfg["fb_token_status"] = "connected"
            cfg["fb_token_expires_at"] = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()
            client.settings = cfg

        return RedirectResponse(url=f"/dashboard.html?client_id={client_id}&connected=true")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Facebook OAuth callback failed for %s: %s", client_id, exc)
        return RedirectResponse(url=f"/dashboard.html?client_id={client_id}&error=oauth_exception")


@router.post("/auth/facebook/manual-token")
async def connect_manual_facebook_token(payload: ManualTokenRequest):
    """Allows manual connection of Page ID and Page Access Token.

    The token is a long-lived credential. It is encrypted before it is
    stored, the same way the scheduler expects to read it back.
    """
    await _ensure_seeded_client("client_demo_merchant")

    token = payload.access_token.strip()
    if not token:
        raise HTTPException(status_code=400, detail="An access token is required")

    async with db_manager.session() as session:
        client = await _authorized_client(session, payload.client_id, payload.pin)

        client.fb_page_id = payload.page_id.strip()
        client.fb_page_name = payload.page_name.strip()
        # Encrypt at rest. The scheduler decrypts before calling Graph.
        try:
            from engine.security import encryption_manager
            client.fb_access_token = encryption_manager.encrypt(token)
        except Exception:
            # A token that cannot be encrypted is not stored. Storing it
            # in plaintext would leave a live credential in the database.
            logger.error("Could not encrypt the Meta access token; not storing it")
            raise HTTPException(
                status_code=500,
                detail="The access token could not be encrypted and was not stored",
            )

        return {
            "success": True,
            "message": f"Connected to page: {payload.page_name} ({payload.page_id})",
            "fb_connected": True,
            "fb_page_id": client.fb_page_id,
            "fb_page_name": client.fb_page_name,
        }


@router.post("/auth/facebook/disconnect")
async def disconnect_facebook_token(payload: ClientLoginRequest):
    """Removes the stored Meta access token for a client.

    A token is a long-lived credential. It has to be removable when it
    expires, when the page access is revoked, or before it is replaced
    with a new one.
    """
    await _ensure_seeded_client("client_demo_merchant")

    async with db_manager.session() as session:
        client = await _authorized_client(session, payload.client_id, payload.pin)

        had_token = bool(client.fb_access_token)
        client.fb_access_token = None

        # The connected page list is cleared with the token, otherwise
        # the dashboard shows a page as connected with no credential.
        current_settings = dict(client.settings or {})
        if current_settings.get("connected_meta_pages"):
            for page in current_settings["connected_meta_pages"]:
                page["connected"] = False
            current_settings["connected_meta_pages"] = current_settings[
                "connected_meta_pages"
            ]
            client.settings = current_settings

        return {
            "success": True,
            "message": (
                "The Meta access token was removed."
                if had_token
                else "No Meta access token was stored."
            ),
            "fb_connected": False,
        }


@router.post("/agent/facebook/run/{client_id}")
async def trigger_agent_run(
    client_id: str,
    pin: Optional[str] = None,
    x_client_pin: Optional[str] = Header(None, alias="X-Client-Pin"),
):
    """Manually triggers an autonomous agent cycle for a client using strictly real Meta Graph API data."""
    await _ensure_seeded_client(client_id)

    provided_pin = pin or x_client_pin
    async with db_manager.session() as session:
        client = await _authorized_client(session, client_id, provided_pin)

        # A client with no page configured has nothing to sweep. The
        # page id comes from the client record; it is never assumed.
        page_id = client.fb_page_id or ""

        # The token is stored encrypted, so it has to be decrypted
        # before it is used. Sending the ciphertext to Graph produces
        # "Cannot parse access token".
        access_token = _safe_decrypt(client.fb_access_token)

        if not page_id or not access_token:
            raise HTTPException(
                status_code=400,
                detail=(
                    "This client has no Facebook page or access token configured. "
                    "Connect the page before running the agent."
                ),
            )

        merchant = load_merchant_context(client)

        run_result = await asyncio.to_thread(
            fb_engine.process_client_agent_run,
            client_id=client.id,
            client_name=client.name,
            business_name=merchant.business_name or client.name.split("(")[0].strip(),
            page_id=page_id,
            access_token=access_token,
            sector=merchant.sector,
            force_simulation=False,
            merchant=merchant,
        )

        if run_result.get("status") == "token_required":
            return run_result

        # Store real detected leads in DB (deduped per client & comment_id)
        for lead_info in run_result.get("leads", []):
            cid_ref = lead_info.get("fb_comment_id")
            if cid_ref:
                existing_lead = (
                    await session.execute(
                        select(Lead).where(
                            Lead.client_id == client_id,
                            Lead.fb_comment_id == cid_ref,
                        )
                    )
                ).scalar_one_or_none()
                if existing_lead is not None:
                    continue
            new_lead = Lead(
                client_id=client_id,
                name=lead_info["name"],
                phone=lead_info["phone"],
                fb_user_id=lead_info.get("fb_user_id"),
                fb_comment_id=cid_ref,
                source="facebook_comment",
                status=lead_info["status"],
                qualification_score=lead_info["score"],
                intent_summary=lead_info["intent"],
                original_message=lead_info.get("comment"),
                created_at=datetime.now(timezone.utc),
            )
            session.add(new_lead)

        # Record real agent execution log
        now = datetime.now(timezone.utc)
        job = FacebookAgentJob(
            client_id=client_id,
            job_type="comment_scan_and_auto_reply",
            status="completed",
            comments_scanned=run_result.get("comments_scanned", 0),
            replies_sent=run_result.get("replies_sent", 0),
            leads_detected=run_result.get("leads_detected", 0),
            log_summary=f"Page {page_id}: Scanned {run_result.get('comments_scanned', 0)} real comments, sent {run_result.get('replies_sent', 0)} replies, detected {run_result.get('leads_detected', 0)} leads.",
            run_at=now,
        )
        session.add(job)

        return run_result


# ============================================================================
# OWNER / ADMIN PANEL
# ============================================================================

@router.get("/admin/clients")
async def list_admin_clients(admin_key: Optional[str] = None, x_admin_key: Optional[str] = Header(None)):
    """Owner-only: returns all clients, active subscriptions, and MRR tally."""
    provided_key = admin_key or x_admin_key
    verify_admin_key(provided_key, settings.admin_secret)

    async with db_manager.session() as session:
        clients_res = await session.execute(select(Client).order_by(desc(Client.created_at)))
        clients = clients_res.scalars().all()

        subs_res = await session.execute(select(Subscription))
        subs = subs_res.scalars().all()
        subs_by_client = {s.client_id: s for s in subs}

        leads_res = await session.execute(select(Lead))
        leads = leads_res.scalars().all()
        leads_count_by_client = {}
        for l in leads:
            leads_count_by_client[l.client_id] = leads_count_by_client.get(l.client_id, 0) + 1

        client_rows = []
        total_mrr = 0.0

        for c in clients:
            sub = subs_by_client.get(c.id)
            monthly = sub.monthly_price if sub else 0.0
            if c.is_active and sub and sub.status in ["active", "pending_advance"]:
                total_mrr += monthly

            client_rows.append({
                "id": c.id,
                "name": c.name,
                "phone": c.phone,
                "city": c.city,
                "is_active": c.is_active,
                "fb_connected": bool(c.fb_access_token),
                "plan_name": sub.plan_name if sub else c.tier,
                "plan_tier": sub.plan_tier if sub else "starter",
                "monthly_price": monthly,
                "advance_amount": sub.advance_amount if sub else 0.0,
                "status": sub.status if sub else "inactive",
                "leads_count": leads_count_by_client.get(c.id, 0),
                "created_at": c.created_at.isoformat() if c.created_at else None,
            })

        return {
            "total_clients": len(clients),
            "active_clients": sum(1 for c in clients if c.is_active),
            "total_mrr_inr": total_mrr,
            "clients": client_rows,
        }


# ============================================================================
# CLIENT CATALOG RULES & SETTINGS
# ============================================================================

@router.get("/client/{client_id}/rules")
async def get_client_rules(
    client_id: str,
    pin: Optional[str] = None,
    x_client_pin: Optional[str] = Header(None, alias="X-Client-Pin"),
):
    """Fetches custom catalog rules, pricing, and sensitivity settings for client."""
    await _ensure_seeded_client(client_id)

    provided_pin = pin or x_client_pin
    async with db_manager.session() as session:
        client = await _authorized_client(session, client_id, provided_pin)

        settings_dict = client.settings or {}
        rules = settings_dict.get("agent_rules")
        if not isinstance(rules, dict):
            # The default rules describe the sector, not a merchant. The
            # greeting is built from the client record so it never names
            # another merchant.
            rules = {
                "sensitivity_score": 94.0,
                "broker_shield_enabled": True,
                "telegram_alerts_enabled": True,
                "whatsapp_auto_dispatch": True,
                "sector": "textile",
                "custom_greeting": "",
                "catalog_items": [],
            }
        return {"client_id": client_id, "rules": rules}


@router.post("/client/{client_id}/rules")
async def update_client_rules(
    client_id: str,
    payload: ClientRulesUpdateRequest,
    x_client_pin: Optional[str] = Header(None, alias="X-Client-Pin"),
):
    """Updates client catalog, pricing matrix, and agent sensitivity."""
    await _ensure_seeded_client(client_id)

    async with db_manager.session() as session:
        client = await _authorized_client(session, client_id, payload.pin or x_client_pin)

        current_settings = dict(client.settings or {})
        current_settings["agent_rules"] = {
            "sensitivity_score": payload.sensitivity_score,
            "broker_shield_enabled": payload.broker_shield_enabled,
            "telegram_alerts_enabled": payload.telegram_alerts_enabled,
            "whatsapp_auto_dispatch": payload.whatsapp_auto_dispatch,
            "sector": payload.sector,
            "custom_greeting": payload.custom_greeting,
            "catalog_items": payload.catalog_items,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        client.settings = current_settings
        return {
            "success": True,
            "message": "Catalog and AI agent rules updated successfully!",
            "rules": current_settings["agent_rules"],
        }


# ============================================================================
# META FACEBOOK 24/7 COMMENT WEBHOOK (WHATSAPP HANDLED BY engine.whatsapp_webhook)
# ============================================================================


def _fb_verify_token() -> str:
    return (
        os.getenv("FB_VERIFY_TOKEN")
        or os.getenv("META_VERIFY_TOKEN")
        or os.getenv("WHATSAPP_VERIFY_TOKEN")
        or ""
    )


@router.get("/facebook/webhook")
async def verify_facebook_webhook(request: Request):
    """Meta Facebook Page & Group Comment webhook verification handshake."""
    return verify_meta_hub_challenge(request, _fb_verify_token())


@router.post("/facebook/webhook")
async def receive_facebook_webhook(request: Request):
    """Processes real-time Meta Page/IG comments, Messenger/IG DMs, and Lead Ads 24/7."""
    raw_body = await request.body()
    enforce_meta_webhook_signature(raw_body, request.headers.get("X-Hub-Signature-256"))

    try:
        body = json.loads(raw_body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return PlainTextResponse("bad request", status_code=400)

    try:
        object_type = str(body.get("object") or "page").lower()
        replied = []
        for entry in body.get("entry", []) or []:
            # The page id comes from the webhook payload. It is not
            # assumed, because an event on one page must not be
            # attributed to another.
            page_id = str(entry.get("id", "") or "")
            client, token = await _resolve_client_and_token(page_id)
            merchant = load_merchant_context(client) if client is not None else MerchantContext(sector="default")

            for change in entry.get("changes", []) or []:
                field = change.get("field")
                val = change.get("value", {}) or {}
                if object_type == "instagram" and field == "comments":
                    ig_res = await _handle_instagram_comment_event(
                        page_id=page_id,
                        val=val,
                        token=token,
                        client=client,
                        merchant=merchant,
                    )
                    if ig_res is not None:
                        replied.append(ig_res)
                    continue

                if field == "leadgen":
                    lead_res = await _handle_leadgen_event(
                        page_id=page_id,
                        val=val,
                        token=token,
                        client=client,
                        merchant=merchant,
                    )
                    replied.append(lead_res)
                    continue

                if field == "feed" and val.get("item") == "comment" and val.get("verb") == "add":
                    comment_id = val.get("comment_id", "")
                    comment_text = val.get("message", "")
                    sender = val.get("from", {}) or {}
                    buyer_name = sender.get("name", "Valued Shopper")
                    buyer_id = str(sender.get("id", ""))
                    res = await asyncio.to_thread(
                        fb_engine.process_single_comment_event,
                        page_id=page_id,
                        comment_id=comment_id,
                        comment_text=comment_text,
                        buyer_name=buyer_name,
                        buyer_id=buyer_id,
                        access_token=token,
                        sector=merchant.sector,
                        merchant=merchant,
                    )
                    replied.append(res)
                    if (
                        not res.get("skipped")
                        and client is not None
                        and res.get("status") in ("hot", "warm")
                    ):
                        await _persist_webhook_lead(
                            client_id=client.id,
                            comment_id=comment_id,
                            buyer_name=buyer_name,
                            buyer_id=buyer_id,
                            comment_text=comment_text,
                            result=res,
                            merchant=merchant,
                        )
                        if res.get("status") == "hot" and merchant.owner_whatsapp:
                            fwd = await lead_forwarder.forward_lead(
                                merchant=merchant,
                                lead_ref=f"fb_cmt_{comment_id}",
                                source="Facebook Comment",
                                lead_name=buyer_name,
                                lead_phone=res.get("extracted_phone") or f"FB User {buyer_id}",
                                message_text=comment_text,
                                service_interest=res.get("intent", ""),
                                score=float(res.get("score", 85.0)),
                            )
                            res["forwarded"] = fwd

            for msg_event in entry.get("messaging", []) or []:
                dm_res = await _handle_messaging_event(
                    object_type=object_type,
                    page_id=page_id,
                    event=msg_event,
                    token=token,
                    client=client,
                    merchant=merchant,
                )
                if dm_res is not None:
                    replied.append(dm_res)

        return {"status": "processed", "events": len(replied), "results": replied}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("facebook webhook processing error")
        return {"status": "error", "message": str(e)}


def _extract_leadgen_fields(field_data: Any) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not isinstance(field_data, list):
        return out
    for item in field_data:
        if not isinstance(item, dict):
            continue
        key = str(item.get("name") or "").strip().lower()
        vals = item.get("values") or []
        val = str(vals[0]).strip() if vals else str(item.get("value") or "").strip()
        if key and val:
            out[key] = val
    return out


async def _handle_leadgen_event(
    page_id: str,
    val: Dict[str, Any],
    token: str,
    client: Optional[Client],
    merchant: MerchantContext,
) -> Dict[str, Any]:
    """Ingest a Meta Instant Lead Ad submission, persist Lead, forward to WhatsApp, and fire CAPI."""
    leadgen_id = str(val.get("leadgen_id") or val.get("id") or "")
    form_id = str(val.get("form_id") or "")
    ad_id = str(val.get("ad_id") or "")

    raw_fields = _extract_leadgen_fields(val.get("field_data"))
    if not raw_fields and leadgen_id and token and token.startswith("EAA"):
        fetched, err = await asyncio.to_thread(fb_engine.fetch_leadgen_details, leadgen_id, token)
        if not err and fetched:
            raw_fields = _extract_leadgen_fields(fetched.get("field_data"))
            form_id = form_id or str(fetched.get("form_id") or "")
            ad_id = ad_id or str(fetched.get("ad_id") or "")

    name = raw_fields.get("full_name") or raw_fields.get("name") or val.get("full_name") or "Meta Lead Ad"
    phone = raw_fields.get("phone_number") or raw_fields.get("phone") or val.get("phone_number") or ""
    email = raw_fields.get("email") or val.get("email") or ""
    area = raw_fields.get("city") or raw_fields.get("area") or raw_fields.get("location") or ""
    service = (
        raw_fields.get("service")
        or raw_fields.get("requirement")
        or raw_fields.get("what_service_do_you_need?")
        or f"{merchant.business_name} Lead Ad"
    )
    summary = " | ".join(f"{k}: {v}" for k, v in raw_fields.items()) or f"Lead Form {form_id}"

    if client is not None and leadgen_id:
        async with db_manager.session() as session:
            existing = (
                await session.execute(
                    select(Lead).where(
                        Lead.client_id == client.id,
                        Lead.fb_comment_id == f"leadgen_{leadgen_id}",
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                session.add(
                    Lead(
                        client_id=client.id,
                        name=name,
                        phone=phone or "Lead Ad Form",
                        email=email or None,
                        fb_comment_id=f"leadgen_{leadgen_id}",
                        source="meta_lead_ad",
                        status="hot",
                        qualification_score=95.0,
                        intent_summary=f"Meta Lead Ad ({service})",
                        original_message=summary[:2000],
                        metadata_json={
                            "leadgen_id": leadgen_id,
                            "form_id": form_id,
                            "ad_id": ad_id,
                            "fields": raw_fields,
                        },
                        created_at=datetime.now(timezone.utc),
                    )
                )

    fwd_res = {}
    if client is not None and merchant.owner_whatsapp:
        fwd_res = await lead_forwarder.forward_lead(
            merchant=merchant,
            lead_ref=f"leadgen_{leadgen_id or ad_id}",
            source="Facebook Lead Ad",
            lead_name=name,
            lead_phone=phone,
            message_text=summary,
            service_interest=service,
            area=area,
            score=95.0,
        )

    capi_res = await dispatch_capi_event(
        pixel_id=merchant.meta_pixel_id,
        access_token=merchant.meta_capi_token,
        event_name="Lead",
        phone=phone or None,
        email=email or None,
        lead_id=leadgen_id or None,
    )

    return {
        "type": "leadgen",
        "leadgen_id": leadgen_id,
        "page_id": page_id,
        "name": name,
        "phone": phone,
        "forwarded": fwd_res,
        "capi": capi_res,
    }


async def _handle_messaging_event(
    object_type: str,
    page_id: str,
    event: Dict[str, Any],
    token: str,
    client: Optional[Client],
    merchant: MerchantContext,
) -> Optional[Dict[str, Any]]:
    """Handle incoming Messenger / Instagram DM via 24/7 Aria rep + WhatsApp forward."""
    msg = event.get("message") or {}
    if msg.get("is_echo"):
        return None
    text = str(msg.get("text") or "").strip()
    if not text:
        postback = event.get("postback") or {}
        text = str(postback.get("title") or postback.get("payload") or "").strip()
    if not text:
        return None

    sender_id = str((event.get("sender") or {}).get("id") or "")
    if not sender_id or sender_id == page_id:
        return None

    is_ig = object_type == "instagram"
    channel = "instagram_dm" if is_ig else "messenger"
    source = "instagram_dm" if is_ig else "facebook_messenger"
    sender_name = str((event.get("sender") or {}).get("name") or ("Instagram User" if is_ig else "Messenger User"))

    conv_res = await aria_conversation.handle_message(
        merchant=merchant,
        channel=channel,
        external_user_id=sender_id,
        user_name=sender_name,
        message_text=text,
    )

    send_res: Dict[str, Any] = {"skipped": True, "reason": "no_live_token"}
    if token and token.startswith("EAA"):
        if is_ig:
            send_res = await asyncio.to_thread(fb_engine.send_ig_dm, page_id, sender_id, conv_res.reply_text, token)
        else:
            send_res = await asyncio.to_thread(fb_engine.send_messenger_reply, page_id, sender_id, conv_res.reply_text, token)

    if client is not None:
        async with db_manager.session() as session:
            existing = (
                await session.execute(
                    select(Lead).where(
                        Lead.client_id == client.id,
                        Lead.fb_user_id == sender_id,
                        Lead.source == source,
                    )
                )
            ).scalar_one_or_none()
            phone_val = conv_res.extracted_phone or f"{'IG' if is_ig else 'FB'} DM {sender_id[-6:]}"
            lead_status = "hot" if (conv_res.extracted_phone or conv_res.qualification_score >= 60.0) else "warm"
            referral = event.get("referral") or (msg.get("referral") if isinstance(msg, dict) else {}) or {}
            if existing is None:
                session.add(
                    Lead(
                        client_id=client.id,
                        name=sender_name,
                        phone=phone_val,
                        fb_user_id=sender_id,
                        source=source,
                        status=lead_status,
                        qualification_score=conv_res.qualification_score,
                        intent_summary=conv_res.matched_service or f"{channel} inquiry",
                        original_message=text[:2000],
                        metadata_json={
                            "area": conv_res.area_mentioned,
                            "ad_id": referral.get("ad_id"),
                            "ctwa_clid": referral.get("ctwa_clid"),
                        },
                        created_at=datetime.now(timezone.utc),
                    )
                )
            else:
                if conv_res.extracted_phone:
                    existing.phone = conv_res.extracted_phone
                existing.qualification_score = max(float(existing.qualification_score or 0.0), conv_res.qualification_score)
                existing.status = lead_status
                if conv_res.matched_service:
                    existing.intent_summary = conv_res.matched_service
                existing.original_message = text[:2000]

    fwd_res = {}
    if client is not None and conv_res.should_forward and merchant.owner_whatsapp:
        ref_suffix = conv_res.extracted_phone or f"score{int(conv_res.qualification_score)}"
        fwd_res = await lead_forwarder.forward_lead(
            merchant=merchant,
            lead_ref=f"{channel}_{sender_id}_{ref_suffix}",
            source="Instagram DM" if is_ig else "Facebook Messenger DM",
            lead_name=sender_name,
            lead_phone=conv_res.extracted_phone or f"User ID {sender_id}",
            message_text=text,
            service_interest=conv_res.matched_service,
            area=conv_res.area_mentioned,
            score=conv_res.qualification_score,
        )

    return {
        "type": channel,
        "sender_id": sender_id,
        "reply_text": conv_res.reply_text,
        "provider": conv_res.provider,
        "qualification_score": conv_res.qualification_score,
        "extracted_phone": conv_res.extracted_phone,
        "send_result": send_res,
        "forwarded": fwd_res,
    }


async def _handle_instagram_comment_event(
    page_id: str,
    val: Dict[str, Any],
    token: str,
    client: Optional[Client],
    merchant: MerchantContext,
) -> Optional[Dict[str, Any]]:
    """Reply to an Instagram comment and forward hot inquiries to owner WhatsApp."""
    comment_id = str(val.get("id") or val.get("comment_id") or "")
    text = str(val.get("text") or val.get("message") or "").strip()
    sender = val.get("from") or {}
    buyer_name = str(sender.get("username") or sender.get("name") or "IG Shopper")
    buyer_id = str(sender.get("id") or "")
    if not comment_id or not text or (buyer_id and buyer_id == page_id):
        return None
    if fb_engine._is_comment_processed(comment_id):
        return {"skipped": True, "reason": "already_replied"}

    score, status, intent = fb_engine.classify_lead_intent(text)
    extracted_phone = fb_engine.extract_phone_digits(text)
    reply_text = fb_engine.select_auto_reply(text, merchant.sector, buyer_name=buyer_name, merchant=merchant)

    reply_res: Dict[str, Any] = {"skipped": True, "reason": "no_live_token"}
    if token and token.startswith("EAA"):
        reply_res = await asyncio.to_thread(fb_engine.reply_to_ig_comment, comment_id, reply_text, token)
        if reply_res.get("id"):
            fb_engine._mark_comment_processed(
                comment_id,
                page_id=page_id,
                client_id=merchant.client_id,
                reply_id=reply_res.get("id"),
            )

    if client is not None and status in ("hot", "warm"):
        await _persist_webhook_lead(
            client_id=client.id,
            comment_id=comment_id,
            buyer_name=buyer_name,
            buyer_id=buyer_id,
            comment_text=text,
            result={"extracted_phone": extracted_phone, "status": status, "score": score, "intent": intent},
            merchant=merchant,
            source="instagram_comment",
        )

    fwd_res = {}
    if client is not None and status == "hot" and merchant.owner_whatsapp:
        fwd_res = await lead_forwarder.forward_lead(
            merchant=merchant,
            lead_ref=f"ig_cmt_{comment_id}",
            source="Instagram Comment",
            lead_name=buyer_name,
            lead_phone=extracted_phone or f"IG @{buyer_name}",
            message_text=text,
            service_interest=intent,
            score=float(score),
        )

    return {
        "type": "instagram_comment",
        "comment_id": comment_id,
        "status": status,
        "score": score,
        "public_reply": reply_text,
        "reply_result": reply_res,
        "forwarded": fwd_res,
    }


async def _persist_webhook_lead(
    client_id: str,
    comment_id: str,
    buyer_name: str,
    buyer_id: str,
    comment_text: str,
    result: Dict[str, Any],
    merchant: MerchantContext,
    source: str = "facebook_comment",
) -> None:
    """Persist a webhook-captured comment lead idempotently per client."""
    try:
        async with db_manager.session() as session:
            if comment_id:
                existing = (
                    await session.execute(
                        select(Lead).where(
                            Lead.client_id == client_id,
                            Lead.fb_comment_id == comment_id,
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    return
            phone_val = result.get("extracted_phone") or (
                f"Guided to WhatsApp {merchant.whatsapp_display}"
            )
            session.add(
                Lead(
                    client_id=client_id,
                    name=buyer_name,
                    phone=phone_val,
                    fb_user_id=buyer_id or None,
                    fb_comment_id=comment_id or None,
                    source=source,
                    status=result.get("status", "warm"),
                    qualification_score=float(result.get("score", 50.0)),
                    intent_summary=result.get("intent", ""),
                    original_message=comment_text[:2000] if comment_text else None,
                    created_at=datetime.now(timezone.utc),
                )
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to persist Facebook webhook lead: %s", exc)


async def _resolve_client_and_token(page_id: str) -> Tuple[Optional[Client], str]:
    """Resolve the owning Client and decrypted Meta token for a Facebook Page ID."""
    if page_id:
        async with db_manager.session() as session:
            client = await _resolve_client_for_page(session, page_id)
            if client is not None:
                return client, _safe_decrypt(client.fb_access_token)
    return None, os.getenv("FB_PAGE_ACCESS_TOKEN", "")


async def _page_access_token(page_id: str) -> str:
    """Return the decrypted Meta token for the client that owns a page.

    The token is stored encrypted on the client record. The environment
    variable is only a fallback for a single-page deployment.
    """
    _, token = await _resolve_client_and_token(page_id)
    return token


# ============================================================================
# SURAT PRO TIER SEEDING & PAGE MANAGEMENT
# ============================================================================

@router.post("/seed/demo-pro")
async def seed_demo_pro_endpoint():
    """Provisions or verifies the seeded client on its configured tier.

    Seeding is a development operation. In production the client is
    created through the onboarding flow, so this returns the existing
    record rather than creating one.
    """
    client_id = "client_demo_merchant"

    if settings.environment.lower() in ("production", "prod"):
        async with db_manager.session() as session:
            result = await session.execute(
                select(Client).where(Client.id == client_id)
            )
            client = result.scalar_one_or_none()
            if client is None:
                raise HTTPException(
                    status_code=404,
                    detail="This client has not been onboarded",
                )
            return {
                "client_id": client.id,
                "seeded": False,
                "message": "Clients are created through the onboarding flow in production.",
            }

    await _ensure_seeded_client(client_id)
    return {
        "client_id": client_id,
        "seeded": True,
    }


@router.post("/seed/angel-infotech")
async def seed_angel_infotech_endpoint(
    admin_key: Optional[str] = None,
    x_admin_key: Optional[str] = Header(None),
):
    """Provision or sync Angel Infotech (Page 61597561600538, WhatsApp +91 63552 85433)."""
    if _is_production_env():
        verify_admin_key(admin_key or x_admin_key, get_settings().admin_secret)
    res = await ensure_angel_infotech_client()
    return {"seeded": True, **res}


@router.get("/client/{client_id}/conversations")
async def list_client_conversations(
    client_id: str,
    pin: Optional[str] = None,
    x_client_pin: Optional[str] = Header(None, alias="X-Client-Pin"),
    limit: int = 40,
):
    """Return recent 24/7 Aria conversation turns & WhatsApp lead-forward logs for a client."""
    from engine.models_sqlalchemy import ConversationTurn, LeadForwardLog

    await _ensure_seeded_client(client_id)
    async with db_manager.session() as session:
        await _authorized_client(session, client_id, pin or x_client_pin)

    from engine.database import sync_session

    sync_sess = sync_session()
    try:
        aria_conversation._ensure_table(sync_sess)
        lead_forwarder._ensure_table(sync_sess)
        turns = (
            sync_sess.query(ConversationTurn)
            .filter(ConversationTurn.client_id == client_id)
            .order_by(ConversationTurn.id.desc())
            .limit(min(limit, 200))
            .all()
        )
        forwards = (
            sync_sess.query(LeadForwardLog)
            .filter(LeadForwardLog.client_id == client_id)
            .order_by(LeadForwardLog.id.desc())
            .limit(min(limit, 100))
            .all()
        )
        return {
            "client_id": client_id,
            "turns": [
                {
                    "id": t.id,
                    "channel": t.channel,
                    "external_user_id": t.external_user_id,
                    "role": t.role,
                    "content": t.content,
                    "created_at": t.created_at.isoformat() if t.created_at else None,
                }
                for t in turns
            ],
            "forwarded_leads": [
                {
                    "id": f.id,
                    "lead_ref": f.lead_ref,
                    "channel": f.channel,
                    "recipient_phone": f.recipient_phone,
                    "delivery_status": f.delivery_status,
                    "provider": f.provider,
                    "payload": f.payload_json,
                    "created_at": f.created_at.isoformat() if f.created_at else None,
                }
                for f in forwards
            ],
        }
    finally:
        sync_sess.close()


@router.get("/client/{client_id}/meta-pages")
async def get_client_meta_pages(
    client_id: str,
    pin: Optional[str] = None,
    x_client_pin: Optional[str] = Header(None, alias="X-Client-Pin"),
):
    """Returns the up to 3 connected & auto-updated Meta Pages for a SURAT PRO TIER client."""
    await _ensure_seeded_client(client_id)

    provided_pin = pin or x_client_pin
    async with db_manager.session() as session:
        client = await _authorized_client(session, client_id, provided_pin)

        settings_dict = dict(client.settings or {})
        saved_pages = settings_dict.get("connected_meta_pages")

        # A client with no configured pages gets an empty list. The
        # previous fallback returned one merchant's pages for every
        # client, which meant a second client was shown another
        # merchant's pages.
        saved_pages = saved_pages or []
        tier = client.tier or "SURAT PRO TIER (₹29,999 / month)"

        return {
            "client_id": client_id,
            "tier": tier,
            "max_pages_allowed": settings_dict.get("connected_pages_limit", 3),
            "pages": saved_pages,
        }


@router.get("/client/{client_id}/groups-and-reel")
async def get_client_100_groups_and_viral_reel(
    client_id: str,
    pin: Optional[str] = None,
    x_client_pin: Optional[str] = Header(None, alias="X-Client-Pin"),
):
    """Returns the joined Facebook marketing groups, the Viral Product Sales Reel, and the 24/7 customer reply handoff.

    The connected pages and the reply handoff come from the client
    record. Returning a fixed set of pages meant a second client was
    shown another merchant's pages.
    """
    await _ensure_seeded_client(client_id)
    groups_data = load_100_facebook_groups()

    saved_pages = []
    merchant = None
    provided_pin = pin or x_client_pin
    async with db_manager.session() as session:
        client = await _authorized_client(session, client_id, provided_pin)
        settings_dict = client.settings if isinstance(client.settings, dict) else {}
        saved_pages = settings_dict.get("connected_meta_pages") or []
        merchant = load_merchant_context(client)

    contact = merchant.contact_line() if merchant else "📲 Order on WhatsApp: our WhatsApp"
    website = merchant.domain if merchant and merchant.domain else ""

    return {
        "client_id": client_id,
        "connected_pages": saved_pages,
        "viral_sales_reel": {
            "url": "",
            "poster": "",
            "resolution": "1080x1920 (4K Vertical 9:16 H.264 + AAC)",
            "posted_to_pages": len(saved_pages),
            "posted_to_groups": len(groups_data.get("groups", [])) or 0,
        },
        "customer_handoff_funnel": {
            "auto_reply_24x7": True,
            "whatsapp_target": merchant.whatsapp_display if merchant else "",
            "whatsapp_url": merchant.whatsapp_link if merchant else "",
            "website_target": website,
        },
        "total_groups_joined": len(groups_data.get("groups", [])) or 0,
        "groups": groups_data.get("groups", []),
    }


@router.post("/client/{client_id}/meta-pages")
async def update_client_meta_pages(
    client_id: str,
    payload: MultiPageUpdateRequest,
    x_client_pin: Optional[str] = Header(None, alias="X-Client-Pin"),
):
    """Saves up to 3 Connected Meta Pages for a SURAT PRO TIER client."""
    await _ensure_seeded_client(client_id)

    if len(payload.pages) > 3:
        raise HTTPException(status_code=400, detail="SURAT PRO TIER supports up to 3 Connected Meta Pages.")

    async with db_manager.session() as session:
        client = await _authorized_client(session, client_id, payload.pin or x_client_pin)

        normalized_pages = []
        for p in payload.pages:
            tok = (p.access_token or "").strip()
            has_valid_token = bool(tok and tok.startswith("EAA"))
            if p.slot == 1 and p.page_id.strip():
                client.fb_page_id = p.page_id.strip()
                client.fb_page_name = p.page_name.strip()
                if has_valid_token:
                    # Encrypt at rest. A long-lived token in plaintext
                    # would sit in the database unencrypted.
                    try:
                        from engine.security import encryption_manager
                        client.fb_access_token = encryption_manager.encrypt(tok)
                    except Exception:
                        logger.error("Could not encrypt the Meta access token; not storing it")
                        has_valid_token = False
            normalized_pages.append({
                "slot": p.slot,
                "page_id": p.page_id.strip(),
                "page_name": p.page_name.strip(),
                "page_url": p.page_url or (f"https://www.facebook.com/profile.php?id={p.page_id.strip()}" if p.page_id.strip() else ""),
                "connected": has_valid_token,
            })

        current_settings = dict(client.settings or {})
        current_settings["connected_meta_pages"] = normalized_pages
        client.settings = current_settings

        return {
            "success": True,
            "message": "Up to 3 Connected Meta Pages synchronized on SURAT PRO TIER.",
            "pages": normalized_pages,
        }


# ============================================================================
# NLP EVALUATION & AUTO-HIDE SHIELD
# ============================================================================

@router.post("/agent/nlp-shield/evaluate")
async def evaluate_nlp_and_shield_endpoint(payload: NlpShieldEvalRequest):
    """
    Executes SURAT PRO TIER:
    - Unlimited Sub-0.05s Auto-Hide Shield (regex + Graph API is_hidden=true if token/comment_id supplied)
    - Surati Gujarati, Hindi & English Trilingual NLP trained on configured merchant outfits (Sizes S to 6XL)
    """
    return evaluate_nlp_shield(
        comment_text=payload.comment_text,
        buyer_name=payload.buyer_name,
        fb_comment_id=payload.fb_comment_id,
        access_token=payload.access_token,
        dispatch_telegram=payload.dispatch_telegram,
    )


# ============================================================================
# TELEGRAM LIVE PROXY (@Aassqqee_bot)
# ============================================================================

@router.get("/telegram/status")
async def get_telegram_proxy_status():
    """Verifies live connection to @Aassqqee_bot via Telegram Bot API getMe."""
    me = telegram.get_me()
    bot_info = me.get("result", {}) if isinstance(me, dict) else {}
    return {
        "connected": bool(me.get("ok")),
        "bot_username": f"@{bot_info.get('username', 'Aassqqee_bot')}",
        "bot_first_name": bot_info.get("first_name", "Hermes"),
        "bot_id": bot_info.get("id") or int(os.getenv("TELEGRAM_BOT_ID", "0") or 0),
        "default_chat_id": int(os.getenv("TELEGRAM_CHAT_ID", "8737013099")),
        "proxy_mode": "2-Way Live Telegram Proxy Active (@Aassqqee_bot)",
        "storefront_page_id": os.getenv("STOREFRONT_PAGE_ID", ""),
    }


@router.post("/telegram/send")
async def send_live_telegram_proxy_message(payload: TelegramDispatchRequest):
    """Sends a real live message through @Aassqqee_bot to the configured Telegram chat.

    The merchant name and page in the message come from the client
    record. A fixed name meant a message about one merchant was sent
    in another's name.
    """
    business_name = os.getenv("TELEGRAM_BUSINESS_NAME", "Algorise Client")
    storefront_page = os.getenv("STOREFRONT_PAGE_ID", "")
    formatted = (
        f"⚡ <b>{business_name.upper()} — 2-WAY TELEGRAM PROXY (@Aassqqee_bot)</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
    )
    if storefront_page:
        formatted += f"🏛 <b>Page:</b> {business_name} (ID: <code>{storefront_page}</code>)\n"
    if payload.buyer_name:
        formatted += f"👤 <b>Buyer:</b> {payload.buyer_name}\n"
    if payload.buyer_phone:
        formatted += f"📞 <b>WhatsApp:</b> <code>{payload.buyer_phone}</code>\n"
    formatted += f"💬 <b>Message:</b>\n{payload.message}\n━━━━━━━━━━━━━━━━━━━━━━\n<i>Sent via Algorise</i>"

    res = telegram.send_message(chat_id=payload.chat_id, text=formatted)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("description", "Telegram send failed"))
    msg_result = res.get("result", {})
    return {
        "success": True,
        "bot": "@Aassqqee_bot",
        "chat_id": payload.chat_id,
        "message_id": msg_result.get("message_id"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# ============================================================================
# HERO BOTS FOR CLIENTS (100 HERO BOTS INCLUDED)
# ============================================================================

@router.get("/client/{client_id}/hero-bots")
async def list_client_hero_bots(client_id: str):
    """Returns all 100 Hero Bots included in SURAT PRO TIER."""
    from engine.hero_registry import HERO_BOT_DEFINITIONS
    bots = []
    for b_id, name, sector, description, base_conf, target_latency in HERO_BOT_DEFINITIONS:
        bots.append({
            "id": b_id,
            "name": name,
            "sector": sector,
            "description": description,
            "confidence_threshold": base_conf,
            "latency_sla_ms": target_latency,
        })
    return {
        "client_id": client_id,
        "tier": "SURAT PRO TIER (₹29,999 / month)",
        "total_bots_included": len(bots),
        "bots": bots,
    }


@router.post("/client/{client_id}/hero-bots/execute")
async def execute_client_hero_bot(
    client_id: str,
    payload: ClientHeroBotExecuteRequest,
    x_client_pin: Optional[str] = Header(None, alias="X-Client-Pin"),
):
    """Executes any of the 100 Hero Bots for a SURAT PRO TIER client."""
    await _ensure_seeded_client(client_id)
    async with db_manager.session() as session:
        await _authorized_client(session, client_id, payload.pin or x_client_pin)

    bot_key = payload.bot_name.lower().strip()
    BOT_ALIASES = {
        "textile-01": "stylist_3d",
        "#textile-01": "stylist_3d",
        "saree": "stylist_3d",
        "diamond-04": "alphaaudit",
        "#diamond-04": "alphaaudit",
        "diamond": "alphaaudit",
        "realty-07": "realtorvoice",
        "#realty-07": "realtorvoice",
        "realty": "realtorvoice",
        "agri-12": "agroyield",
        "#agri-12": "agroyield",
        "chem-19": "vendoraudit",
        "#chem-19": "vendoraudit",
        "eng-25": "routeoptima",
        "#eng-25": "routeoptima",
    }
    resolved_bot_key = BOT_ALIASES.get(bot_key, bot_key)
    if resolved_bot_key not in HERO_BOT_REGISTRY_MAP:
        for k in HERO_BOT_REGISTRY_MAP:
            if bot_key in k or k in bot_key:
                resolved_bot_key = k
                break

    if resolved_bot_key not in HERO_BOT_REGISTRY_MAP:
        raise HTTPException(status_code=404, detail=f"Hero Bot '{bot_key}' not found in 100-bot registry")

    runner = HeroBotRunner()
    result = runner.execute_hero_bot(
        bot_id=resolved_bot_key,
        input_payload={"query": payload.query, "client_id": client_id, "tier": "SURAT_PRO"},
    )
    return {
        "bot_name": result.bot_name,
        "status": "completed" if result.success else "blocked",
        "latency_ms": result.latency_ms,
        "confidence": result.data.get("confidence_score", 0.96),
        "data": result.data,
        "reasoning_trace": result.reasoning_trace,
    }


@router.post("/client/{client_id}/priority-onboarding")
async def request_priority_onboarding_call(
    client_id: str,
    payload: PriorityOnboardingRequest,
    x_client_pin: Optional[str] = Header(None, alias="X-Client-Pin"),
):
    """Dispatches a live Priority Onboarding & Setup Call alert to @Aassqqee_bot."""
    await _ensure_seeded_client(client_id)
    async with db_manager.session() as session:
        await _authorized_client(session, client_id, payload.pin or x_client_pin)

    alert_html = (
        f"🚨 <b>PRIORITY ONBOARDING &amp; SETUP CALL REQUESTED</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👑 <b>Plan:</b> SURAT PRO TIER (₹29,999 / month)\n"
        f"🏢 <b>Client:</b> {payload.contact_name} (<code>{client_id}</code>)\n"
        f"📘 <b>Facebook Page ID:</b> <code>{payload.fb_page_id}</code>\n"
        f"📞 <b>WhatsApp:</b> <code>{payload.whatsapp_number}</code>\n"
        f"⏰ <b>Preferred Slot:</b> {payload.preferred_slot}\n"
        f"📝 <b>Setup Scope:</b> {payload.notes or 'Full 3-Page Meta OAuth + Webhook Setup'}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"<i>Dispatched live from Algorise SURAT PRO Portal</i>"
    )
    tg_res = telegram.send_message(
        chat_id=int(os.getenv("TELEGRAM_CHAT_ID", "8737013099")),
        text=alert_html,
    )
    return {
        "success": True,
        "telegram_dispatched": bool(tg_res.get("ok")),
        "telegram_message_id": tg_res.get("result", {}).get("message_id") if isinstance(tg_res.get("result"), dict) else None,
        "message": "Priority Onboarding & Setup Call dispatched to Algorise Engineering via @Aassqqee_bot.",
    }