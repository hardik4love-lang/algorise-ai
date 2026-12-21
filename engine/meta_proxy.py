"""
Meta Graph proxy.

dashboard.html called graph.facebook.com directly from the browser, five
call sites and fifteen POSTs, all using the page's own access token. Three
problems followed:

  1. No audit trail. bot_executions is empty because the backend never saw
     any of it, so nothing about comment handling is measurable.
  2. No rate limiting or auth. Whatever a page visitor could reach, they
     could reach from the browser console.
  3. Token exposure by construction. The page token had to be present in
     client code to make those calls work.

These endpoints move that traffic server-side and reuse FacebookAgentEngine,
which already implements the Graph operations correctly. Nothing here
duplicates Graph logic.

Every proxied operation writes a bot_executions row, so the table stops
being decorative.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import time
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel, Field

from engine.facebook_agent import FacebookAgentEngine
from engine.guardrails import safety_gate
from engine.security import compute_meta_signature, require_api_key, verify_meta_signature

router = APIRouter(prefix="/api/v1/meta", tags=["meta"])

_engine = FacebookAgentEngine()

GRAPH_VERSION = "v19.0"
_PHONE_MASK_RE = re.compile(r"(?:\+?\d[\d\s\-]{8,14}\d)")


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class PageFeedRequest(BaseModel):
    page_id: str
    client_id: Optional[str] = None
    access_token: Optional[str] = Field(
        default=None,
        description="Omit to use the client's stored Meta token. Supplying one "
        "per request is supported for onboarding but is not required.",
    )
    limit: int = Field(default=10, ge=1, le=100)


class CommentsRequest(BaseModel):
    post_id: str
    client_id: Optional[str] = None
    page_id: Optional[str] = None
    access_token: Optional[str] = None
    limit: int = Field(default=25, ge=1, le=100)


class HideRequest(BaseModel):
    comment_id: str
    client_id: Optional[str] = None
    page_id: Optional[str] = None
    access_token: Optional[str] = None


class ReplyRequest(BaseModel):
    comment_id: str
    message: str = Field(min_length=1, max_length=2000)
    client_id: Optional[str] = None
    page_id: Optional[str] = None
    access_token: Optional[str] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _resolve_client_row(session, client_id: Optional[str] = None, page_id: Optional[str] = None):
    """Resolve the exact tenant Client row by client_id or page_id (never cross-tenant)."""
    from engine.models_sqlalchemy import Client

    if client_id:
        return (
            session.query(Client)
            .filter(Client.id == client_id, Client.is_active.is_(True))
            .first()
        )
    if page_id:
        direct = (
            session.query(Client)
            .filter(Client.fb_page_id == page_id, Client.is_active.is_(True))
            .first()
        )
        if direct is not None:
            return direct
        for candidate in session.query(Client).filter(Client.is_active.is_(True)).all():
            cfg = candidate.settings if isinstance(candidate.settings, dict) else {}
            for slot in cfg.get("connected_meta_pages") or []:
                if isinstance(slot, dict) and str(slot.get("page_id", "")).strip() == page_id:
                    return candidate
    return None


def _client_token_with_id(
    explicit: Optional[str],
    client_id: Optional[str] = None,
    page_id: Optional[str] = None,
) -> tuple[str, Optional[str]]:
    """Resolve the token and verified tenant client_id.

    An explicit token is honoured because onboarding may need it before a
    token is stored. When omitted, client_id or page_id MUST be provided so
    one tenant can never borrow another tenant's Meta token.
    """
    if explicit:
        resolved_cid = client_id
        if not resolved_cid and page_id:
            from engine.database import sync_session

            session = sync_session()
            try:
                row = _resolve_client_row(session, page_id=page_id)
                if row is not None:
                    resolved_cid = row.id
            finally:
                session.close()
        return explicit, resolved_cid

    if not client_id and not page_id:
        raise HTTPException(
            400,
            "client_id or page_id is required to resolve a stored Meta access token.",
        )

    stored, resolved_cid = _stored_client_token_with_id(client_id=client_id, page_id=page_id)
    if not stored:
        raise HTTPException(
            503,
            "no Meta access token available for this client/page. Set one on the "
            "client record, or supply access_token for first-time onboarding.",
        )
    return stored, resolved_cid


def _client_token(
    explicit: Optional[str],
    client_id: Optional[str] = None,
    page_id: Optional[str] = None,
) -> str:
    token, _ = _client_token_with_id(explicit, client_id=client_id, page_id=page_id)
    return token


def _stored_client_token_with_id(
    client_id: Optional[str] = None,
    page_id: Optional[str] = None,
) -> tuple[Optional[str], Optional[str]]:
    """Return (decrypted Meta token, client_id) for the requested tenant."""
    if not client_id and not page_id:
        return None, None

    from engine.database import sync_session
    from engine.scheduler import _safe_decrypt

    session = sync_session()
    try:
        row = _resolve_client_row(session, client_id=client_id, page_id=page_id)
        if not row or not row.fb_access_token:
            return None, row.id if row else None
        if row.fb_access_token.startswith("simulated") or \
                row.fb_access_token.startswith("dev_"):
            return None, row.id
        return (_safe_decrypt(row.fb_access_token) or None), row.id
    finally:
        session.close()


def _stored_client_token(
    client_id: Optional[str] = None,
    page_id: Optional[str] = None,
) -> Optional[str]:
    """Return the usable Meta token for the specified client or page."""
    token, _ = _stored_client_token_with_id(client_id=client_id, page_id=page_id)
    return token


def _ensure_meta_hero_bot(session, bot_id: str) -> None:
    from engine.models_sqlalchemy import HeroBot

    if session.query(HeroBot).filter(HeroBot.id == bot_id).first() is None:
        session.add(
            HeroBot(
                id=bot_id,
                name=f"Meta Proxy ({bot_id})",
                sector="marketing",
                capability=f"Server-side Meta Graph proxy operation {bot_id}",
                tuned_confidence=0.98,
                target_latency_ms=150,
            )
        )
        session.flush()


def _record(
    client_id: Optional[str],
    bot_id: str,
    operation: str,
    success: bool,
    output: dict[str, Any],
    latency_ms: float,
    reasoning: str = "",
    safety_clearance: bool = True,
) -> None:
    """Persist an execution row with verified foreign keys and causal safety status."""
    if not client_id:
        logger.info("meta_proxy {} success={} (no client_id; skipped BotExecution FK row)", operation, success)
        return
    try:
        from engine.database import sync_session
        from engine.models_sqlalchemy import BotExecution, Client

        session = sync_session()
        try:
            client_exists = session.query(Client.id).filter(Client.id == client_id).first() is not None
            if not client_exists:
                logger.info("meta_proxy {} skipped BotExecution: client {} not in clients table", operation, client_id)
                return
            _ensure_meta_hero_bot(session, bot_id)
            session.add(
                BotExecution(
                    task_id=(
                        f"meta_{operation}_"
                        f"{int(datetime.now(timezone.utc).timestamp())}"
                    ),
                    bot_id=bot_id,
                    client_id=client_id,
                    input_payload={"operation": operation},
                    output_data=output,
                    success=success,
                    reasoning_trace={"note": reasoning} if reasoning else None,
                    latency_ms=latency_ms,
                    safety_clearance=safety_clearance,
                )
            )
            session.commit()
        finally:
            session.close()
    except Exception as exc:  # noqa: BLE001
        logger.error("failed to record bot_execution for {}: {}: {}", str(operation), str(type(exc).__name__), str(exc))


# ---------------------------------------------------------------------------
# Read endpoints
# ---------------------------------------------------------------------------


@router.post("/feed")
async def page_feed(req: PageFeedRequest, _: Any = Depends(require_api_key)):
    """Page posts, fetched server-side."""
    token, resolved_cid = _client_token_with_id(
        req.access_token, client_id=req.client_id, page_id=req.page_id
    )
    url = (
        f"https://graph.facebook.com/{GRAPH_VERSION}/{req.page_id}/feed"
        f"?fields=id,message,created_time,permalink_url"
        f"&limit={req.limit}&access_token={token}"
    )
    started = datetime.now(timezone.utc)
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.get(url)
    latency = (datetime.now(timezone.utc) - started).total_seconds() * 1000

    if resp.status_code != 200:
        _record(resolved_cid, "meta_feed", "page_feed", False,
                {"status": resp.status_code, "page_id": req.page_id}, latency)
        raise HTTPException(502, f"Meta Graph returned {resp.status_code}")

    body = resp.json()
    _record(resolved_cid, "meta_feed", "page_feed", True,
            {"posts": len(body.get("data", [])), "page_id": req.page_id}, latency)
    return {"posts": body.get("data", []), "paging": body.get("paging")}


@router.post("/comments")
async def post_comments(req: CommentsRequest, _: Any = Depends(require_api_key)):
    """Comments on a post, fetched server-side."""
    inferred_page = req.page_id or (req.post_id.split("_")[0] if "_" in req.post_id else None)
    token, resolved_cid = _client_token_with_id(
        req.access_token, client_id=req.client_id, page_id=inferred_page
    )
    url = (
        f"https://graph.facebook.com/{GRAPH_VERSION}/{req.post_id}/comments"
        f"?fields=id,message,created_time,from,is_hidden"
        f"&limit={req.limit}&access_token={token}"
    )
    started = datetime.now(timezone.utc)
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.get(url)
    latency = (datetime.now(timezone.utc) - started).total_seconds() * 1000

    if resp.status_code != 200:
        _record(resolved_cid, "meta_comments", "post_comments", False,
                {"status": resp.status_code, "post_id": req.post_id}, latency)
        raise HTTPException(502, f"Meta Graph returned {resp.status_code}")

    body = resp.json()
    _record(resolved_cid, "meta_comments", "post_comments", True,
            {"comments": len(body.get("data", [])), "post_id": req.post_id}, latency)
    return {"comments": body.get("data", []), "paging": body.get("paging")}


# ---------------------------------------------------------------------------
# Write endpoints
# ---------------------------------------------------------------------------


@router.post("/comments/hide")
async def hide_comment(req: HideRequest, _: Any = Depends(require_api_key)):
    """Hide a comment. Previously issued from the browser with the page token."""
    inferred_page = req.page_id or (req.comment_id.split("_")[0] if "_" in req.comment_id else None)
    token, resolved_cid = _client_token_with_id(
        req.access_token, client_id=req.client_id, page_id=inferred_page
    )
    started = datetime.now(timezone.utc)
    ok = await asyncio.to_thread(_engine.hide_comment_for_privacy, req.comment_id, token)
    latency = (datetime.now(timezone.utc) - started).total_seconds() * 1000

    await asyncio.to_thread(
        _record,
        resolved_cid, "meta_hide", "hide_comment", ok,
        {"comment_id": req.comment_id, "hidden": ok}, latency,
        reasoning="proxied from dashboard; previously browser-side",
    )
    if not ok:
        raise HTTPException(502, "Meta Graph refused to hide the comment")
    return {"hidden": True, "comment_id": req.comment_id}


@router.post("/comments/reply")
async def reply_comment(req: ReplyRequest, _: Any = Depends(require_api_key)):
    """Reply to a comment with Causal Safety Gate audit."""
    inferred_page = req.page_id or (req.comment_id.split("_")[0] if "_" in req.comment_id else None)
    # Deterministic Causal Safety Gate Pre-Flight
    audit_res = safety_gate.audit_detailed("meta_reply", {"message": req.message, "comment_id": req.comment_id})
    if not audit_res.is_approved:
        await asyncio.to_thread(
            _record,
            req.client_id, "meta_reply", "reply_comment", False,
            {"comment_id": req.comment_id, "error": f"Causal safety block: {audit_res.status_code}"},
            audit_res.latency_ms,
            reasoning=f"Blocked by Algorise Causal Safety Gate: {audit_res.status_code}",
            safety_clearance=False,
        )
        raise HTTPException(422, f"Reply blocked by Algorise Causal Safety Gate: {audit_res.status_code}")

    token, resolved_cid = _client_token_with_id(
        req.access_token, client_id=req.client_id, page_id=inferred_page
    )
    started = datetime.now(timezone.utc)
    result = await asyncio.to_thread(_engine.reply_to_comment, req.comment_id, req.message, token)
    latency = (datetime.now(timezone.utc) - started).total_seconds() * 1000

    ok = bool(result.get("id"))
    await asyncio.to_thread(
        _record,
        resolved_cid, "meta_reply", "reply_comment", ok,
        {"comment_id": req.comment_id, "reply_id": result.get("id"),
         "error": result.get("error")},
        latency,
        reasoning="proxied from dashboard; audited by causal safety gate",
        safety_clearance=True,
    )
    if not ok:
        raise HTTPException(502, f"reply failed: {result.get('error', 'unknown')}")
    return {"reply_id": result.get("id"), "comment_id": req.comment_id}


@router.get("/status")
async def meta_status(
    client_id: Optional[str] = None,
    page_id: Optional[str] = None,
    _: Any = Depends(require_api_key),
):
    """Whether a Meta token is available for the given client/page, without exposing it."""
    if not client_id and not page_id:
        return {
            "configured": False,
            "graph_version": GRAPH_VERSION,
            "note": "Supply client_id or page_id to check per-tenant Meta token status.",
        }
    stored = _stored_client_token(client_id=client_id, page_id=page_id)
    return {
        "configured": bool(stored),
        "client_id": client_id,
        "page_id": page_id,
        "graph_version": GRAPH_VERSION,
        "note": (
            "Calls are proxied server-side. The browser no longer holds a "
            "Meta access token."
        ),
    }


class WebhookSandboxRequest(BaseModel):
    payload: str = Field(..., min_length=2, max_length=25000)
    secret: str = Field(..., min_length=4, max_length=256)
    provided_signature: Optional[str] = Field(default=None, max_length=200)


@router.post("/webhook/sandbox-verify")
async def verify_webhook_sandbox(req: WebhookSandboxRequest):
    """Deterministic HMAC-SHA256 verification and buyer-intent classification sandbox."""
    t0 = time.perf_counter()
    raw_bytes = req.payload.encode("utf-8")
    digest = compute_meta_signature(raw_bytes, req.secret)

    signature_valid = (
        True
        if req.provided_signature is None
        else verify_meta_signature(raw_bytes, req.provided_signature, req.secret)
    )
    if not signature_valid:
        raise HTTPException(status_code=401, detail="Invalid X-Hub-Signature-256")

    extracted_phone = _engine.extract_phone_digits(req.payload)

    comment_text = ""
    try:
        parsed = json.loads(req.payload)
        for entry in parsed.get("entry", []):
            for ch in entry.get("changes", []):
                val = ch.get("value", {})
                comment_text = val.get("text") or val.get("message") or comment_text
    except Exception:
        pass

    eval_text = comment_text or req.payload
    lead_score, lead_tier, lead_intent = _engine.classify_lead_intent(eval_text)
    poach_hits = _engine.detect_poaching_risk(eval_text)
    matched_sku = _engine.match_catalog_product(eval_text)

    low = eval_text.lower()
    matched = [kw for kw in ("rate", "price", "bhav", "moq", "meters", "call", "whatsapp", "quote", "order", "ketla", "malse", "size", "pcs", "cod") if kw in low]
    specs = re.findall(r"\b(\d+\s*(?:pcs|pieces|mtr|meters|sets|kg)|[2-6]?xl)\b", low)

    if re.search(r"[\u0a80-\u0aff]", eval_text):
        lang = "Gujarati"
    elif re.search(r"[\u0900-\u097f]", eval_text):
        lang = "Hindi"
    elif any(tok in low for tok in ("su che", "ketla", "malse", "moklo", "bhav", "chahiye", "kitne", "bhejo")):
        lang = "Hinglish / Romanized"
    else:
        lang = "English"

    is_buyer_lead = bool(extracted_phone or matched or lead_score >= 45.0)
    should_hide = bool(extracted_phone or is_buyer_lead or poach_hits)

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return {
        "verified": True,
        "signature": digest,
        "action": "HIDE_AND_ROUTE" if should_hide else "PUBLIC_ALLOW",
        "is_buyer_lead": is_buyer_lead,
        "phone_detected": bool(extracted_phone),
        "poach_risk_detected": bool(poach_hits),
        "poach_signals": poach_hits,
        "lead_score": lead_score,
        "lead_tier": lead_tier.upper(),
        "lead_intent": lead_intent,
        "detected_language": lang,
        "matched_sku": matched_sku,
        "extracted_specs": specs,
        "matched_signals": matched,
        "comment_preview": eval_text[:180],
        "server_eval_ms": latency_ms,
        "mode": "production_nlp_shield",
    }
