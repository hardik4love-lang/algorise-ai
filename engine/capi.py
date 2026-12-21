"""Meta Conversions API (CAPI) feedback dispatcher for closed-loop Ad ROI optimization."""
from __future__ import annotations

import hashlib
import os
import re
import time
from typing import Any, Dict, Optional

import httpx

from engine.logging import get_logger

logger = get_logger("algorise.capi")
GRAPH_VERSION = "v19.0"


def hash_capi_field(value: Optional[str], kind: str = "email") -> Optional[str]:
    """Normalize and SHA-256 hash PII fields per Meta Conversions API specification."""
    if not value:
        return None
    raw = value.strip()
    if kind == "phone":
        digits = re.sub(r"\D", "", raw)
        if len(digits) == 10:
            digits = f"91{digits}"
        if len(digits) < 8:
            return None
        normalized = digits
    else:
        normalized = raw.lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def build_capi_payload(
    event_name: str,
    phone: Optional[str] = None,
    email: Optional[str] = None,
    lead_id: Optional[str] = None,
    ctwa_clid: Optional[str] = None,
    fbclid: Optional[str] = None,
    value_inr: Optional[float] = None,
    event_id: Optional[str] = None,
    action_source: str = "system_generated",
    test_event_code: Optional[str] = None,
) -> Dict[str, Any]:
    """Construct a Meta CAPI v19.0 event payload."""
    user_data: Dict[str, Any] = {}
    ph_hash = hash_capi_field(phone, kind="phone")
    em_hash = hash_capi_field(email, kind="email")
    if ph_hash:
        user_data["ph"] = [ph_hash]
    if em_hash:
        user_data["em"] = [em_hash]
    if lead_id and str(lead_id).isdigit():
        user_data["lead_id"] = int(lead_id)
    if ctwa_clid:
        user_data["ctwa_clid"] = ctwa_clid
    if fbclid:
        user_data["fbc"] = f"fb.1.{int(time.time())}.{fbclid}"

    event: Dict[str, Any] = {
        "event_name": event_name,
        "event_time": int(time.time()),
        "action_source": action_source,
        "user_data": user_data,
    }
    if event_id:
        event["event_id"] = event_id
    if value_inr is not None:
        event["custom_data"] = {
            "currency": "INR",
            "value": float(value_inr),
        }

    body: Dict[str, Any] = {"data": [event]}
    if test_event_code:
        body["test_event_code"] = test_event_code
    return body


async def dispatch_capi_event(
    pixel_id: Optional[str],
    access_token: Optional[str],
    event_name: str,
    phone: Optional[str] = None,
    email: Optional[str] = None,
    lead_id: Optional[str] = None,
    ctwa_clid: Optional[str] = None,
    fbclid: Optional[str] = None,
    value_inr: Optional[float] = None,
    event_id: Optional[str] = None,
    action_source: str = "system_generated",
) -> Dict[str, Any]:
    """Send a conversion event to Meta CAPI; safely skips when pixel/token is unconfigured."""
    pid = (pixel_id or os.getenv("META_PIXEL_ID", "")).strip()
    tok = (access_token or os.getenv("META_CAPI_TOKEN", "")).strip()
    if not pid or not tok or tok.startswith("dev_"):
        return {"sent": False, "status": "skipped_no_pixel"}

    payload = build_capi_payload(
        event_name=event_name,
        phone=phone,
        email=email,
        lead_id=lead_id,
        ctwa_clid=ctwa_clid,
        fbclid=fbclid,
        value_inr=value_inr,
        event_id=event_id,
        action_source=action_source,
        test_event_code=os.getenv("META_CAPI_TEST_EVENT_CODE", "").strip() or None,
    )
    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{pid}/events?access_token={tok}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload)
        data = resp.json() if resp.text else {}
        if resp.status_code == 200:
            return {"sent": True, "status": "sent", "events_received": data.get("events_received", 1), "response": data}
        return {"sent": False, "status": "error", "http_status": resp.status_code, "error": data}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Meta CAPI dispatch error: %s", exc)
        return {"sent": False, "status": "error", "error": str(exc)}
