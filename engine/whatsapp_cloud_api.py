"""
Official Meta WhatsApp Cloud API Direct Dispatcher & 24/7 AI Concierge.
Supports "Until I Jump In" Human Takeover (!takeover / !ai) and the
merchant catalogue reply.

The number the concierge speaks for is configured, not hardcoded. A
fixed number meant a second client was answered with the first
merchant's contact details.
"""

import os
import re
import json
import urllib.request
import urllib.parse
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone, timedelta

from engine.config import get_settings
from engine.facebook_agent import DEMO_TEXTILE_CATALOG, DEMO_TEXTILE_CATALOG_COUNT
from engine.merchant_context import MerchantContext

settings = get_settings()

WHATSAPP_API_VERSION = "v19.0"
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "108920194829102")
WHATSAPP_TOKEN = os.getenv("WHATSAPP_CLOUD_TOKEN", "dev_whatsapp_cloud_token_simulated")
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
# The business number the concierge answers on. It is deployment
# configuration, not a constant in the code.
OFFICIAL_BUSINESS_WHATSAPP = os.getenv("WHATSAPP_BUSINESS_NUMBER", "")
HUMAN_TAKEOVER_PAUSE_HOURS = 12


class WhatsAppCloudAPIService:
    """Direct client & 24/7 AI Concierge for the Meta WhatsApp Cloud API."""

    def __init__(
        self,
        phone_number_id: Optional[str] = None,
        access_token: Optional[str] = None
    ):
        self.phone_number_id = phone_number_id or WHATSAPP_PHONE_NUMBER_ID
        self.access_token = access_token or WHATSAPP_TOKEN
        self.base_url = f"https://graph.facebook.com/{WHATSAPP_API_VERSION}/{self.phone_number_id}/messages"
        # L1 cache: (client_id, customer_phone) -> datetime until which AI is paused
        self.human_takeover_until: Dict[tuple[str, str], datetime] = {}
        self._takeover_table_url: Optional[str] = None

    def _ensure_takeover_table(self, session) -> None:
        from engine.database import _database_url
        from engine.models_sqlalchemy import WhatsAppTakeoverState

        cur_url = _database_url()
        if self._takeover_table_url != cur_url:
            WhatsAppTakeoverState.__table__.create(bind=session.get_bind(), checkfirst=True)
            self._takeover_table_url = cur_url

    def format_phone_number(self, phone: str) -> str:
        """Cleans and standardizes Indian phone numbers to 91XXXXXXXXXX."""
        clean = "".join(filter(str.isdigit, phone or ""))
        if len(clean) == 10:
            return f"91{clean}"
        if len(clean) == 12 and clean.startswith("91"):
            return clean
        return clean

    def activate_human_takeover(self, customer_phone: str, client_id: str = "") -> None:
        norm = self.format_phone_number(customer_phone)
        cid = client_id or ""
        until = datetime.now(timezone.utc) + timedelta(hours=HUMAN_TAKEOVER_PAUSE_HOURS)
        self.human_takeover_until[(cid, norm)] = until
        try:
            from engine.database import sync_session
            from engine.models_sqlalchemy import WhatsAppTakeoverState

            session = sync_session()
            try:
                self._ensure_takeover_table(session)
                existing = (
                    session.query(WhatsAppTakeoverState)
                    .filter(
                        WhatsAppTakeoverState.client_id == cid,
                        WhatsAppTakeoverState.customer_phone == norm,
                    )
                    .first()
                )
                if existing is None:
                    session.add(
                        WhatsAppTakeoverState(
                            client_id=cid,
                            customer_phone=norm,
                            paused_until=until,
                        )
                    )
                else:
                    existing.paused_until = until
                session.commit()
            finally:
                session.close()
        except Exception:
            pass

    def resume_ai_mode(self, customer_phone: str, client_id: str = "") -> None:
        norm = self.format_phone_number(customer_phone)
        cid = client_id or ""
        self.human_takeover_until.pop((cid, norm), None)
        try:
            from engine.database import sync_session
            from engine.models_sqlalchemy import WhatsAppTakeoverState

            session = sync_session()
            try:
                self._ensure_takeover_table(session)
                session.query(WhatsAppTakeoverState).filter(
                    WhatsAppTakeoverState.client_id == cid,
                    WhatsAppTakeoverState.customer_phone == norm,
                ).delete()
                session.commit()
            finally:
                session.close()
        except Exception:
            pass

    def is_human_takeover_active(self, customer_phone: str, client_id: str = "") -> bool:
        norm = self.format_phone_number(customer_phone)
        cid = client_id or ""
        now = datetime.now(timezone.utc)
        until = self.human_takeover_until.get((cid, norm))
        if until is not None:
            if now < until:
                return True
            self.human_takeover_until.pop((cid, norm), None)

        try:
            from engine.database import sync_session
            from engine.models_sqlalchemy import WhatsAppTakeoverState

            session = sync_session()
            try:
                self._ensure_takeover_table(session)
                row = (
                    session.query(WhatsAppTakeoverState)
                    .filter(
                        WhatsAppTakeoverState.client_id == cid,
                        WhatsAppTakeoverState.customer_phone == norm,
                    )
                    .first()
                )
                if row is None:
                    return False
                paused_until = row.paused_until
                if paused_until.tzinfo is None:
                    paused_until = paused_until.replace(tzinfo=timezone.utc)
                if now >= paused_until:
                    session.delete(row)
                    session.commit()
                    return False
                self.human_takeover_until[(cid, norm)] = paused_until
                return True
            finally:
                session.close()
        except Exception:
            return False

    def generate_whatsapp_ai_reply(
        self,
        customer_phone: str,
        incoming_text: str,
        is_from_owner: bool = False,
        merchant: Optional[MerchantContext] = None,
        client_id: str = "",
    ) -> Optional[str]:
        """
        Generates the 24/7 concierge response for WhatsApp unless the
        owner has jumped in ("Until I Jump In").

        The business name, number and domain come from the merchant
        context, so each client is answered with its own details.
        """
        ctx = merchant or MerchantContext(
            client_id=client_id,
            business_name=os.getenv("WHATSAPP_BUSINESS_NAME", "our store"),
            whatsapp_number=OFFICIAL_BUSINESS_WHATSAPP,
            domain=os.getenv("WHATSAPP_BUSINESS_DOMAIN", ""),
        )
        cid = ctx.client_id or client_id or ""
        text = (incoming_text or "").strip()
        lower = text.lower()

        if is_from_owner or lower in ("!takeover", "/takeover"):
            self.activate_human_takeover(customer_phone, client_id=cid)
            return None

        if lower in ("!ai", "/ai"):
            self.resume_ai_mode(customer_phone, client_id=cid)
            return (
                f"🤖 *{ctx.business_name} 24/7 AI Concierge Resumed!* "
                "How may we assist you today?"
            )

        if self.is_human_takeover_active(customer_phone, client_id=cid):
            return None

        if ctx.sector and ctx.sector.lower() not in ("textile", "default"):
            if ctx.catalog_items:
                for item in ctx.catalog_items:
                    name = str(item.get("item") or item.get("name") or item.get("service") or "").strip()
                    rate = str(item.get("ex_factory_rate") or item.get("price") or "Quote on request")
                    moq = str(item.get("moq") or item.get("eta") or "Available")
                    if name and any(tok in lower for tok in re.findall(r"[a-z0-9]{3,}", name.lower())):
                        return (
                            f"Namaste! 🙏 Welcome to *{ctx.business_name}*\n\n"
                            f"✨ *{name}*\n"
                            f"• *Rate:* {rate}\n"
                            f"• *Details:* {moq}\n\n"
                            "Please share your requirement or preferred callback time and our specialist will confirm immediately!"
                        )
            if ctx.custom_greeting:
                return ctx.custom_greeting
            return (
                f"Namaste! 🙏 Welcome to *{ctx.business_name}* "
                f"(Official WhatsApp: *{ctx.whatsapp_display}*).\n"
                f"Please share your requirement and our team will assist you right away!"
            )

        # Match specific product from 29-outfit catalog
        for item in DEMO_TEXTILE_CATALOG:
            if any(k in lower for k in item["keys"]):
                return (
                    f"Namaste! 🙏 Welcome to *{ctx.business_name}* (Official Online Store: {ctx.domain or 'our store'})\n\n"
                    f"✨ *{item['name']}*\n"
                    f"• *Boutique Price:* {item['price']}\n"
                    f"• *Sizes Ready to Ship:* {item['sizes']} (Full S to 6XL Range)\n"
                    f"• *Dispatch:* 100% Online Store • Pan-India & Worldwide Express Delivery\n\n"
                    f"Please reply with your *Size (S to 6XL)* and *Delivery Pincode* to confirm your order, or our team will jump in shortly! 🛍️"
                )

        if any(w in lower for w in ["3xl", "4xl", "5xl", "6xl", "plus", "curvy", "size"]):
            return (
                f"Namaste! 🙏 *{ctx.business_name} — Curvy & Plus-Size "
                f"Haute Couture (S to 6XL)*\n\n"
                "We specialize in true-fit Indian Festive & Designer Suits up to *6XL*:\n"
                "• *TEJAL 3-Piece Heavy Suit:* ₹2,850 (M to 6XL)\n"
                "• *KAVYA Royal Bandhani Couture:* ₹3,250 (M to 6XL)\n"
                "• *B-2876 Curvy Festive Edition:* ₹2,650 (3XL to 6XL)\n"
                "• *GALAXY Silk Co-ord & Suit:* ₹2,450 (S to 5XL)\n\n"
                f"🛍️ Browse all {DEMO_TEXTILE_CATALOG_COUNT}+ designs at: "
                f"{ctx.domain or 'our store'}\n"
                "Reply with your preferred design code or size to book immediately!"
            )

        return (
            f"નમસ્તે / Namaste! 🙏 Welcome to *{ctx.business_name}* "
            f"(Official WhatsApp: *{ctx.whatsapp_display}*)\n\n"
            f"✨ *{DEMO_TEXTILE_CATALOG_COUNT}+ Verified 4K Designer Ethnic, "
            f"Festive & Curvy Couture Outfits*\n"
            "• *Sizes:* S, M, L, XL, 2XL, 3XL, 4XL, 5XL & 6XL\n"
            "• *Boutique Price Range:* ₹850 – ₹3,550\n"
            "• *Storefront:* 100% Online Store • Pan-India & Worldwide Express Delivery\n\n"
            f"🛍️ *View Full 4K Catalog & Viral Runway Reel:*\n"
            f"{ctx.domain or 'our store'}/\n\n"
            "Reply with any outfit name (e.g., *TEJAL*, *KAVYA*, *GALAXY*, *B-2876*, *ANUPAMA*, *1042*) or your size (*S–6XL*) for instant pricing & booking!"
        )

    def send_text_message(self, recipient_phone: str, message_body: str) -> Dict[str, Any]:
        """Sends a standard text message within the 24-hour service window."""
        formatted_phone = self.format_phone_number(recipient_phone)

        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": formatted_phone,
            "type": "text",
            "text": {"preview_url": True, "body": message_body}
        }

        return self._execute_request(payload)

    def send_template_message(
        self,
        recipient_phone: str,
        template_name: str = "surat_b2b_instant_welcome",
        language_code: str = "gu",
        parameters: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        Sends an approved WhatsApp template message to initiate conversations
        outside the 24-hour service window.
        """
        formatted_phone = self.format_phone_number(recipient_phone)

        components = []
        if parameters:
            components.append({
                "type": "body",
                "parameters": [{"type": "text", "text": str(p)} for p in parameters]
            })

        payload = {
            "messaging_product": "whatsapp",
            "to": formatted_phone,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": language_code},
                "components": components
            }
        }

        return self._execute_request(payload)

    def send_catalog_document(
        self,
        recipient_phone: str,
        document_url: str,
        filename: str = "Merchant_4K_Catalog.pdf",
        caption: Optional[str] = None
    ) -> Dict[str, Any]:
        """Sends PDF catalog or invoice directly to prospect."""
        formatted_phone = self.format_phone_number(recipient_phone)

        payload = {
            "messaging_product": "whatsapp",
            "to": formatted_phone,
            "type": "document",
            "document": {
                "link": document_url,
                "filename": filename,
                "caption": caption or "Verified 4K Designer Catalog"
            }
        }

        return self._execute_request(payload)

    def _execute_request(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatches HTTP POST to Meta Graph API or returns mock in test environment."""
        if not self.access_token or self.access_token.startswith("dev_"):
            return {
                "messaging_product": "whatsapp",
                "contacts": [{"input": payload.get("to"), "wa_id": payload.get("to")}],
                "messages": [{"id": f"wamid.HBgL{int(datetime.now().timestamp())}SIM"}],
                "simulated": True,
                "delivered_at": datetime.now(timezone.utc).isoformat()
            }

        try:
            req = urllib.request.Request(
                self.base_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": f"Bearer {self.access_token}",
                    "Content-Type": "application/json"
                }
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            return {"error": str(e), "success": False}