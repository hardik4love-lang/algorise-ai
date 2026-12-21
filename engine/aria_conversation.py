"""24/7 Conversational AI Rep ('Aria') across Messenger, Instagram DM, and WhatsApp.

Uses FreeModelRouter when LLM credentials are configured and falls back cleanly
to a trilingual, catalog-grounded deterministic concierge so every client page
always replies, qualifies leads (service + area + phone), and triggers owner
WhatsApp forwarding even without an active LLM key.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from aria.model_router import FreeModelRouter
from engine.logging import get_logger
from engine.merchant_context import MerchantContext
from engine.models_sqlalchemy import ConversationTurn

logger = get_logger("algorise.aria.conversation")

_PHONE_RE = re.compile(r"(?:\+?91[\s.\-]?)?([6-9]\d{4}[\s.\-]?\d{5})")
_GUJARATI_SCRIPT_RE = re.compile(r"[\u0a80-\u0aff]")
_HINDI_SCRIPT_RE = re.compile(r"[\u0900-\u097f]")

_KNOWN_AREAS = (
    "kadodara", "palsana", "chalthan", "bardoli", "sachin", "hazira",
    "kamrej", "vesu", "adajan", "katargam", "varachha", "ring road",
    "udhna", "pandesara", "surat", "navsari", "ankleshwar", "bharuch",
)

_HIGH_INTENT_TERMS = (
    "price", "cost", "rate", "quote", "quotation", "visit", "site visit",
    "install", "installation", "cctv", "camera", "hikvision", "dahua", "cp plus",
    "backup", "nas", "cloud", "windows", "license", "ssd", "ram", "upgrade",
    "repair", "format", "laptop", "desktop", "computer", "printer", "wifi",
    "networking", "amc", "exchange", "emi", "order", "buy", "urgent",
    "ભાવ", "રેટ", "કેમેરા", "સીસીટીવી", "લેપટોપ", "કોમ્પ્યુટર",
    "रेट", "प्राइस", "कैमरा", "बैकअप", "रिपेयर", "चाहिए",
)


@dataclass
class ConversationResult:
    reply_text: str
    detected_language: str
    extracted_phone: Optional[str]
    matched_service: str
    area_mentioned: str
    qualification_score: float
    should_forward: bool
    used_llm: bool = False
    provider: str = "deterministic_fallback"
    history_turns: int = 0
    extracted_fields: Dict[str, Any] = field(default_factory=dict)


def _detect_language(text: str) -> str:
    low = (text or "").lower()
    if _GUJARATI_SCRIPT_RE.search(text or "") or any(
        w in low for w in ("kem cho", "ketla", "bhav", "su che", "malse", "moklo", "dukan")
    ):
        return "gujarati"
    if _HINDI_SCRIPT_RE.search(text or "") or any(
        w in low for w in ("kya rate", "kitne", "chahiye", "karwana", "batao", "bhejo", "aaj", "mera")
    ):
        return "hindi"
    return "english"


def _extract_phone(text: str) -> Optional[str]:
    match = _PHONE_RE.search(text or "")
    if not match:
        return None
    digits = re.sub(r"\D", "", match.group(1))
    return digits if len(digits) == 10 else None


def _extract_area(text: str) -> str:
    low = (text or "").lower()
    for area in _KNOWN_AREAS:
        if area in low:
            return area.title()
    return ""


def _match_catalog(text: str, merchant: MerchantContext) -> Tuple[str, str, str]:
    low = (text or "").lower()
    for item in merchant.catalog_items:
        name = str(item.get("item") or item.get("name") or item.get("service") or "").strip()
        keys = item.get("keys") or re.findall(r"[a-z0-9]{3,}", name.lower())
        if any(str(k).lower() in low for k in keys if k):
            rate = str(item.get("ex_factory_rate") or item.get("price") or "Custom quote")
            scope = str(item.get("moq") or item.get("eta") or "Available")
            return name, rate, scope
    return "", "", ""


def _score_conversation(
    text: str,
    extracted_phone: Optional[str],
    matched_service: str,
    area: str,
) -> float:
    low = (text or "").lower()
    score = 30.0
    hits = sum(1 for term in _HIGH_INTENT_TERMS if term in low)
    score += min(hits * 12.0, 36.0)
    if matched_service:
        score += 15.0
    if area:
        score += 10.0
    if extracted_phone:
        score += 35.0
    return min(score, 99.0)


class AriaConversationEngine:
    """Multi-turn conversational sales & support rep backed by persistent history."""

    def __init__(self, router: Optional[FreeModelRouter] = None):
        self.router = router or FreeModelRouter()
        self._table_url: Optional[str] = None

    def _ensure_table(self, session) -> None:
        from engine.database import _database_url

        cur_url = _database_url()
        if self._table_url != cur_url:
            ConversationTurn.__table__.create(bind=session.get_bind(), checkfirst=True)
            self._table_url = cur_url

    def load_recent_turns(
        self,
        client_id: str,
        channel: str,
        external_user_id: str,
        limit: int = 8,
    ) -> List[Dict[str, str]]:
        if not client_id or not external_user_id:
            return []
        try:
            from engine.database import sync_session

            session = sync_session()
            try:
                self._ensure_table(session)
                rows = (
                    session.query(ConversationTurn)
                    .filter(
                        ConversationTurn.client_id == client_id,
                        ConversationTurn.channel == channel,
                        ConversationTurn.external_user_id == external_user_id,
                    )
                    .order_by(ConversationTurn.id.desc())
                    .limit(limit)
                    .all()
                )
                return [{"role": r.role, "content": r.content} for r in reversed(rows)]
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to load conversation history: %s", exc)
            return []

    def append_turn(
        self,
        client_id: str,
        channel: str,
        external_user_id: str,
        role: str,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        if not client_id or not external_user_id or not content:
            return
        try:
            from engine.database import sync_session

            session = sync_session()
            try:
                self._ensure_table(session)
                session.add(
                    ConversationTurn(
                        client_id=client_id,
                        channel=channel,
                        external_user_id=external_user_id,
                        role=role,
                        content=content[:4000],
                        metadata_json=metadata,
                        created_at=datetime.now(timezone.utc),
                    )
                )
                session.commit()
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to save conversation turn: %s", exc)

    def build_system_prompt(self, merchant: MerchantContext) -> str:
        catalog_lines = []
        for item in merchant.catalog_items[:10]:
            name = item.get("item") or item.get("name") or item.get("service") or ""
            rate = item.get("ex_factory_rate") or item.get("price") or "Quote on request"
            scope = item.get("moq") or item.get("eta") or ""
            if name:
                catalog_lines.append(f"- {name}: {rate} ({scope})")
        catalog_block = "\n".join(catalog_lines) if catalog_lines else "- General business inquiry & callback"

        contacts = [f"Primary Call/WhatsApp: {merchant.whatsapp_display}"]
        if merchant.sales_phone:
            contacts.append(f"Sales: {merchant.sales_phone}")
        if merchant.service_phone:
            contacts.append(f"Service: {merchant.service_phone}")

        return (
            f"You are Aria, the 24/7 AI Sales & Support Representative for {merchant.business_name}.\n"
            f"Business Details:\n"
            f"- Address: {merchant.address or 'Available on request'}\n"
            f"- Hours: {merchant.hours or 'Standard business hours'}\n"
            f"- Email: {merchant.email or 'N/A'}\n"
            f"- Contacts: {' | '.join(contacts)}\n"
            f"- Direct WhatsApp Link: {merchant.whatsapp_link or 'N/A'}\n\n"
            f"Verified Catalog & Services:\n{catalog_block}\n\n"
            "Rules:\n"
            "1. Reply warmly and concisely (max 4 short lines) in the exact language/script the user used (Gujarati, Hindi, Hinglish, or English).\n"
            "2. NEVER invent prices, offers, or warranties outside the verified catalog above.\n"
            "3. Qualify the buyer by confirming: (a) service/product needed, (b) their area/location, and (c) their 10-digit mobile/WhatsApp number for a callback or free site visit.\n"
            "4. Include the direct WhatsApp link when helpful so they can connect immediately."
        )

    def _deterministic_reply(
        self,
        user_name: str,
        user_text: str,
        merchant: MerchantContext,
        lang: str,
        matched_service: str,
        matched_rate: str,
        matched_scope: str,
        extracted_phone: Optional[str],
        area: str,
    ) -> str:
        wa_ref = (
            f"{merchant.whatsapp_display} ({merchant.whatsapp_link})"
            if merchant.whatsapp_link
            else merchant.whatsapp_display
        )
        hours_part = f" | Open: {merchant.hours}" if merchant.hours else ""
        addr_part = f" | {merchant.address}" if merchant.address else ""

        if extracted_phone:
            if lang == "gujarati":
                return (
                    f"આભાર {user_name} જી! 🙏 {merchant.business_name} ટીમે આપનો નંબર "
                    f"{extracted_phone} નોંધી લીધો છે"
                    f"{f' ({matched_service})' if matched_service else ''}. "
                    f"અમારા એક્સપર્ટ તરત જ આપનો સંપર્ક કરશે! WhatsApp: {wa_ref}"
                )
            if lang == "hindi":
                return (
                    f"धन्यवाद {user_name} जी! 🙏 {merchant.business_name} ने आपका नंबर "
                    f"{extracted_phone} नोट कर लिया है"
                    f"{f' ({matched_service})' if matched_service else ''}. "
                    f"हमारी टीम तुरंत कॉल/WhatsApp करेगी! WhatsApp: {wa_ref}"
                )
            return (
                f"Thank you {user_name}! 🙏 {merchant.business_name} has logged your number "
                f"{extracted_phone}{f' for {matched_service}' if matched_service else ''}. "
                f"Our specialist will reach out shortly! Direct WhatsApp: {wa_ref}"
            )

        if matched_service:
            missing_ask = (
                "કૃપા કરીને તમારો વિસ્તાર અને 10-અંકનો મોબાઇલ નંબર શેર કરો જેથી તરત કોલ/વિઝિટ ગોઠવી શકાય."
                if lang == "gujarati"
                else "कृपया अपना Area और 10-digit मोबाइल नंबर शेयर करें ताकि हम तुरंत callback/site visit बुक कर सकें।"
                if lang == "hindi"
                else "Please share your area and 10-digit mobile number so we can arrange a quick quote or callback."
            )
            return (
                f"Namaste {user_name}! 🙏 *{merchant.business_name}*\n"
                f"• *{matched_service}*: {matched_rate}"
                f"{f' ({matched_scope})' if matched_scope else ''}\n"
                f"{missing_ask}\n"
                f"📲 WhatsApp: {wa_ref}{hours_part}{addr_part}"
            )

        top_items = [
            str(i.get("item") or i.get("name") or "")
            for i in merchant.catalog_items[:3]
            if i.get("item") or i.get("name")
        ]
        summary = " | ".join(top_items) if top_items else "Sales, Repair & Support"
        if lang == "gujarati":
            return (
                f"નમસ્તે {user_name} જી! 🙏 *{merchant.business_name}* માં સ્વાગત છે.\n"
                f"સેવાઓ: {summary}\n"
                f"કૃપા કરીને તમારી જરૂરિયાત, વિસ્તાર અને મોબાઇલ નંબર જણાવો — અમારી ટીમ તરત સંપર્ક કરશે!\n"
                f"📲 WhatsApp: {wa_ref}{hours_part}"
            )
        if lang == "hindi":
            return (
                f"नमस्ते {user_name} जी! 🙏 *{merchant.business_name}* में आपका स्वागत है।\n"
                f"सेवाएं: {summary}\n"
                f"कृपया अपनी ज़रूरत, Area और 10-digit मोबाइल नंबर भेजें — हमारी टीम तुरंत कॉल करेगी!\n"
                f"📲 WhatsApp: {wa_ref}{hours_part}"
            )
        return (
            f"Namaste {user_name}! 🙏 Welcome to *{merchant.business_name}*.\n"
            f"Services: {summary}\n"
            f"Please share what service you need, your area{f' ({area} noted)' if area else ''}, "
            f"and your 10-digit phone number for an instant callback.\n"
            f"📲 WhatsApp: {wa_ref}{hours_part}"
        )

    async def handle_message(
        self,
        merchant: MerchantContext,
        channel: str,
        external_user_id: str,
        user_name: str,
        message_text: str,
        prior_phone: Optional[str] = None,
    ) -> ConversationResult:
        """Process an incoming message, persist turn history, and return reply + lead signals."""
        client_id = merchant.client_id or "unassigned"
        history = self.load_recent_turns(client_id, channel, external_user_id, limit=8)
        combined_text = "\n".join([t["content"] for t in history] + [message_text or ""])

        lang = _detect_language(message_text)
        extracted_phone = _extract_phone(message_text) or prior_phone or _extract_phone(combined_text)
        area = _extract_area(message_text) or _extract_area(combined_text)
        matched_service, matched_rate, matched_scope = _match_catalog(message_text, merchant)
        if not matched_service:
            matched_service, matched_rate, matched_scope = _match_catalog(combined_text, merchant)

        score = _score_conversation(combined_text, extracted_phone, matched_service, area)
        should_forward = bool(extracted_phone or score >= 60.0)

        reply_text = ""
        used_llm = False
        provider = "deterministic_fallback"

        if self.router.available():
            messages = [{"role": "system", "content": self.build_system_prompt(merchant)}]
            messages.extend(history[-6:])
            messages.append({"role": "user", "content": f"{user_name}: {message_text}"})
            llm_res = await self.router.generate_chat(messages=messages, max_tokens=320, temperature=0.25)
            candidate = (llm_res.get("text") or "").strip()
            if candidate and not llm_res.get("error"):
                reply_text = candidate
                used_llm = True
                provider = str(llm_res.get("provider") or "llm")

        if not reply_text:
            reply_text = self._deterministic_reply(
                user_name=user_name or "Friend",
                user_text=message_text,
                merchant=merchant,
                lang=lang,
                matched_service=matched_service,
                matched_rate=matched_rate,
                matched_scope=matched_scope,
                extracted_phone=extracted_phone,
                area=area,
            )

        self.append_turn(
            client_id=client_id,
            channel=channel,
            external_user_id=external_user_id,
            role="user",
            content=message_text or "",
            metadata={"user_name": user_name, "phone": extracted_phone, "area": area},
        )
        self.append_turn(
            client_id=client_id,
            channel=channel,
            external_user_id=external_user_id,
            role="assistant",
            content=reply_text,
            metadata={"provider": provider, "matched_service": matched_service, "score": score},
        )

        return ConversationResult(
            reply_text=reply_text,
            detected_language=lang,
            extracted_phone=extracted_phone,
            matched_service=matched_service,
            area_mentioned=area,
            qualification_score=score,
            should_forward=should_forward,
            used_llm=used_llm,
            provider=provider,
            history_turns=len(history) + 2,
            extracted_fields={
                "phone": extracted_phone,
                "service": matched_service,
                "area": area,
                "language": lang,
            },
        )
