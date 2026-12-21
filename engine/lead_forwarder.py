"""Real-time multi-channel Lead Forwarder to client's owner WhatsApp (+ Baileys/Telegram fallbacks).

Forwards qualified inquiries from Facebook Comments, Messenger DMs, Instagram
Comments/DMs, Meta Instant Lead Ads (leadgen), and Inbound WhatsApp directly to
the client's configured owner_whatsapp number with persistent idempotency.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import httpx

from engine.logging import get_logger
from engine.merchant_context import MerchantContext
from engine.models_sqlalchemy import LeadForwardLog
from engine.whatsapp_cloud_api import WhatsAppCloudAPIService

logger = get_logger("algorise.lead_forwarder")


def _digits_only(phone: Optional[str]) -> str:
    clean = re.sub(r"\D", "", phone or "")
    if len(clean) == 10:
        return f"91{clean}"
    return clean


class LeadForwarder:
    """Forwards qualified leads to a merchant's owner WhatsApp with DB idempotency."""

    def __init__(self):
        self._table_url: Optional[str] = None

    def _ensure_table(self, session) -> None:
        from engine.database import _database_url

        cur_url = _database_url()
        if self._table_url != cur_url:
            LeadForwardLog.__table__.create(bind=session.get_bind(), checkfirst=True)
            self._table_url = cur_url

    def already_forwarded(self, client_id: str, lead_ref: str) -> bool:
        if not client_id or not lead_ref:
            return False
        try:
            from engine.database import sync_session

            session = sync_session()
            try:
                self._ensure_table(session)
                found = (
                    session.query(LeadForwardLog)
                    .filter(
                        LeadForwardLog.client_id == client_id,
                        LeadForwardLog.lead_ref == lead_ref,
                    )
                    .first()
                )
                return found is not None
            finally:
                session.close()
        except Exception:
            return False

    def _record_log(
        self,
        client_id: str,
        lead_ref: str,
        channel: str,
        recipient_phone: str,
        delivery_status: str,
        provider: str,
        payload_json: Dict[str, Any],
        error_message: Optional[str] = None,
    ) -> None:
        try:
            from engine.database import sync_session

            session = sync_session()
            try:
                self._ensure_table(session)
                existing = (
                    session.query(LeadForwardLog)
                    .filter(
                        LeadForwardLog.client_id == client_id,
                        LeadForwardLog.lead_ref == lead_ref,
                    )
                    .first()
                )
                if existing is not None:
                    return
                session.add(
                    LeadForwardLog(
                        client_id=client_id,
                        lead_ref=lead_ref,
                        channel=channel,
                        recipient_phone=recipient_phone,
                        delivery_status=delivery_status,
                        provider=provider,
                        payload_json=payload_json,
                        error_message=error_message,
                        created_at=datetime.now(timezone.utc),
                    )
                )
                session.commit()
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not write lead_forward_logs: %s", exc)

    @staticmethod
    def format_owner_alert(
        merchant: MerchantContext,
        source: str,
        lead_name: str,
        lead_phone: str,
        message_text: str,
        service_interest: str = "",
        area: str = "",
        score: float = 85.0,
    ) -> str:
        lines = [
            f"🔔 *NEW LEAD — {merchant.business_name}*",
            f"📌 *Source:* {source}",
            f"👤 *Name:* {lead_name or 'Customer'}",
            f"📞 *Contact:* {lead_phone or 'Messenger/IG reply'}",
        ]
        if service_interest:
            lines.append(f"🛠️ *Service:* {service_interest}")
        if area:
            lines.append(f"📍 *Area:* {area}")
        lines.append(f"⭐ *Score:* {int(score)}/100")
        if message_text:
            snippet = message_text.strip().replace("\n", " ")[:350]
            lines.append(f"💬 *Message:* {snippet}")
        if lead_phone and re.search(r"\d{8,}", lead_phone):
            digits = _digits_only(lead_phone)
            lines.append(f"📲 *Reply Now:* https://wa.me/{digits}")
            lines.append(f"💡 *Pause AI:* Reply `!takeover` in chat")
        return "\n".join(lines)

    async def forward_lead(
        self,
        merchant: MerchantContext,
        lead_ref: str,
        source: str,
        lead_name: str,
        lead_phone: str,
        message_text: str,
        service_interest: str = "",
        area: str = "",
        score: float = 85.0,
    ) -> Dict[str, Any]:
        """Forward a qualified lead to the merchant's owner_whatsapp (plus optional bridge/Telegram)."""
        client_id = merchant.client_id or "unassigned"
        owner_phone = merchant.owner_whatsapp or merchant.whatsapp_number
        if not owner_phone:
            return {"forwarded": False, "status": "no_owner_whatsapp"}

        if lead_phone and _digits_only(lead_phone) == _digits_only(owner_phone):
            return {"forwarded": False, "status": "skipped_self_owner_message"}

        if lead_ref and self.already_forwarded(client_id, lead_ref):
            return {"forwarded": False, "status": "skipped_duplicate"}

        alert_text = self.format_owner_alert(
            merchant=merchant,
            source=source,
            lead_name=lead_name,
            lead_phone=lead_phone,
            message_text=message_text,
            service_interest=service_interest,
            area=area,
            score=score,
        )

        wa_svc = WhatsAppCloudAPIService(
            phone_number_id=merchant.whatsapp_phone_number_id or os.getenv("WHATSAPP_PHONE_NUMBER_ID"),
            access_token=merchant.whatsapp_cloud_token or os.getenv("WHATSAPP_CLOUD_TOKEN"),
        )
        template_name = merchant.lead_alert_template or os.getenv("WHATSAPP_LEAD_ALERT_TEMPLATE", "").strip()
        template_lang = os.getenv("WHATSAPP_LEAD_ALERT_LANG", "en").strip() or "en"

        wa_token_is_live = bool(wa_svc.access_token and not wa_svc.access_token.startswith("dev_"))
        delivery_status = "simulated_no_credentials"
        provider = "whatsapp_cloud_api"
        error_msg: Optional[str] = None
        provider_resp: Dict[str, Any] = {}

        if wa_token_is_live:
            if template_name:
                provider_resp = wa_svc.send_template_message(
                    recipient_phone=owner_phone,
                    template_name=template_name,
                    language_code=template_lang,
                    parameters=[
                        merchant.business_name,
                        lead_name or "Customer",
                        lead_phone or source,
                        (service_interest or message_text or "Inquiry")[:120],
                    ],
                )
            else:
                provider_resp = wa_svc.send_text_message(
                    recipient_phone=owner_phone,
                    message_body=alert_text,
                )
            if provider_resp.get("messages"):
                delivery_status = "whatsapp_cloud_sent"
            else:
                error_msg = str(provider_resp.get("error") or "cloud_api_failed")
                delivery_status = "failed"
        else:
            bridge_url = os.getenv("ALLIOBOT_BRIDGE_URL", "").strip().rstrip("/")
            if bridge_url:
                provider = "alliobot_baileys_bridge"
                headers = {"Content-Type": "application/json"}
                bridge_secret = os.getenv("ALLIOBOT_BRIDGE_SECRET", "").strip()
                if bridge_secret:
                    headers["X-Bridge-Secret"] = bridge_secret
                try:
                    async with httpx.AsyncClient(timeout=8.0) as client:
                        resp = await client.post(
                            f"{bridge_url}/send-message",
                            headers=headers,
                            json={
                                "client_id": client_id,
                                "phone": _digits_only(owner_phone),
                                "message": alert_text,
                            },
                        )
                    if resp.status_code < 300:
                        delivery_status = "baileys_bridge_sent"
                        provider_resp = resp.json() if resp.text else {"ok": True}
                    else:
                        delivery_status = "failed"
                        error_msg = f"bridge_http_{resp.status_code}"
                except Exception as exc:  # noqa: BLE001
                    delivery_status = "failed"
                    error_msg = str(exc)
            else:
                provider_resp = wa_svc.send_text_message(owner_phone, alert_text)

        # Optional Telegram backup when configured
        telegram_sent = False
        tg_chat = int(os.getenv("TELEGRAM_CHAT_ID", "0") or 0)
        if tg_chat:
            try:
                from engine.telegram_service import AlgoriseTelegramService, telegram_configured

                if telegram_configured():
                    tg_res = AlgoriseTelegramService().notify_facebook_hot_lead(
                        chat_id=tg_chat,
                        lead_data={
                            "business_name": merchant.business_name,
                            "lead_name": lead_name or "Customer",
                            "phone": lead_phone or source,
                            "score": int(score),
                            "comment": message_text[:400],
                            "intent": service_interest or source,
                        },
                    )
                    telegram_sent = bool(tg_res.get("ok"))
            except Exception:
                telegram_sent = False

        if lead_ref:
            self._record_log(
                client_id=client_id,
                lead_ref=lead_ref,
                channel=source,
                recipient_phone=owner_phone,
                delivery_status=delivery_status,
                provider=provider,
                payload_json={
                    "lead_name": lead_name,
                    "lead_phone": lead_phone,
                    "service": service_interest,
                    "area": area,
                    "score": score,
                    "telegram_backup": telegram_sent,
                },
                error_message=error_msg,
            )

        return {
            "forwarded": delivery_status in ("whatsapp_cloud_sent", "baileys_bridge_sent"),
            "delivery_status": delivery_status,
            "provider": provider,
            "recipient_phone": owner_phone,
            "telegram_backup": telegram_sent,
            "preview_text": alert_text,
            "error": error_msg,
        }
