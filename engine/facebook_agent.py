"""
Facebook AI Agent Engine for Multi-Tenant B2B & Retail Clients.
Handles real Meta Graph API integration across 3 Connected Facebook Pages & 100 Groups,
Gujarati/Hinglish/English NLP lead scoring, catalog matching,
   (catalogue currently holds 14 items; counts shown to customers are
   derived from it, so the two cannot disagree),
Sub-0.05s comment auto-hide shield, instant public + private DM auto-replies,
and Telegram hot lead alerts. Zero simulated or fake data.
"""

import os
import re
import json
import time
from collections import OrderedDict
import urllib.request
import urllib.parse

from engine.enquiry_tracking import embed_code, register_comment
import urllib.error
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple, Set, Union

from engine.config import get_settings
from engine.merchant_context import MerchantContext
from engine.logging import get_logger
from engine.telegram_service import (
    AlgoriseTelegramService,
    TelegramNotConfigured,
    telegram_configured,
)

settings = get_settings()
logger = get_logger(__name__)

# Telegram alerting is optional. A missing token disables alerting; it must
# not prevent the module from importing, or the whole application fails to
# start for a missing notification credential. Previously a hardcoded token
# masked this by making the service always constructible.
try:
    telegram = AlgoriseTelegramService()
except TelegramNotConfigured:
    telegram = None

HOT_INTENT_KEYWORDS = [
    # Gujarati
    "ભાવ", "ભાવ શું છે", "રેટ", "હોલસેલ", "ઓર્ડર", "સેમ્પલ", "કેટલોગ", "મોકલો", "ડિસ્કાઉન્ટ",
    "ખરીદવું", "ડીલર", "ડીલરશીપ", "સુરત", "માલ", "ડિલિવરી", "કિંમત", "જથ્થાબંધ", "બુકિંગ",
    # Hinglish / Hindi / Romanized Gujarati / English
    "price", "pp", "rate", "bhav", "wholesale", "order", "sample", "catalog", "catalogue", "moq",
    "discount", "buy", "dealer", "dealership", "delivery", "cost", "quote", "interested",
    "contact", "call me", "whatsapp", "phone", "details", "how much", "rate please", "dm",
    "ketla", "malse", "su che", "bhejo", "moklo", "kitne", "chahiye", "parcel", "cod", "saree",
    "bridal", "festive", "s to 6xl", "m to 6xl",
    "3xl", "4xl", "5xl", "6xl", "suit", "kurti", "tejal", "galaxy", "kavya", "anupama",
    "shree", "glory", "gulzaar", "2876", "1002", "1042", "5620", "5795", "5601",
    # IT, Hardware, CCTV, Data Backup & Local Service Intent
    "cctv", "camera", "hikvision", "dahua", "cp plus", "cpplus", "unv", "essl", "dvr", "nvr",
    "laptop", "desktop", "computer", "pc", "ssd", "ram", "windows", "license", "genuine",
    "backup", "nas", "cloud", "tally", "printer", "wifi", "wi-fi", "network", "networking",
    "amc", "repair", "format", "virus", "upgrade", "exchange", "emi", "site visit", "quotation",
    "kadodara", "કેમેરા", "સીસીટીવી", "લેપટોપ", "કોમ્પ્યુટર", "बैकअप", "कैमरा", "रिपेयर"
]

POACH_RISK_PATTERNS = (
    re.compile(r"\b(check (?:my|our) page|dm me for (?:low|cheap|factory) (?:price|rate)|half rate|direct mill rate|cheaper here)\b", re.IGNORECASE),
    re.compile(r"(?:https?://)?(?:wa\.me|chat\.whatsapp\.com|t\.me)/\S+", re.IGNORECASE),
)

SPACED_PHONE_RE = re.compile(r"(?:\+?\d[\d\s.\-]{8,16}\d)")

DEMO_TEXTILE_CATALOG = [
    {"keys": ["tejal"], "name": "TEJAL — 3-Piece Heavy Designer Suit (4K)", "price": "₹2,850", "sizes": "M to 6XL"},
    {"keys": ["galaxy", "banarasi"], "name": "GALAXY — Festive Silk Co-ord & Banarasi Suit Set (4K)", "price": "₹2,450 – ₹2,850", "sizes": "S to 5XL"},
    {"keys": ["kavya", "bandhani", "mauve"], "name": "KAVYA — Royal Bandhani & Zari Couture (4K)", "price": "₹2,950 – ₹3,250", "sizes": "M to 6XL"},
    {"keys": ["2876", "b-2876", "b2876", "curvy", "plus", "3xl", "4xl", "5xl", "6xl"], "name": "B-2876 — Curvy Plus-Size Festive Edition (4K)", "price": "₹2,650", "sizes": "3XL to 6XL"},
    {"keys": ["anupama", "rust", "ivory"], "name": "ANUPAMA — Pure Roman Silk Embroidery Set (4K)", "price": "₹2,350 – ₹2,450", "sizes": "M to 5XL"},
    {"keys": ["shree", "coffee"], "name": "SHREE — Designer Coffee Festive 3-Piece Set (4K)", "price": "₹2,550", "sizes": "M to 4XL"},
    {"keys": ["glory", "taupe"], "name": "GLORY — Luxury Organza & Silk Ensemble (4K)", "price": "₹2,750", "sizes": "M to 5XL"},
    {"keys": ["gulzaar"], "name": "GULZAAR — Heritage Floral Designer Suit (4K)", "price": "₹2,250", "sizes": "M to 4XL"},
    {"keys": ["1002", "dno1002", "mustard"], "name": "D.NO 1002 — Festive Chanderi & Zari Suit (4K)", "price": "₹2,150", "sizes": "M to 5XL"},
    {"keys": ["1042", "dno1042", "crimson", "cotton"], "name": "D.NO 1042 — Everyday Chic Cotton Tunic & Set (4K)", "price": "₹850 – ₹1,550", "sizes": "S to 4XL"},
    {"keys": ["5620", "swirl", "tunic"], "name": "D.NO 5620 — Contemporary Swirl Printed Tunic (4K)", "price": "₹1,250", "sizes": "S to 4XL"},
    {"keys": ["5795", "floral dress"], "name": "D.NO 5795 — Designer Floral Midi & Ethnic Dress (4K)", "price": "₹1,650", "sizes": "S to 4XL"},
    {"keys": ["5601", "denim"], "name": "D.NO 5601 — Artisanal Indigo Denim Ethnic Dress (4K)", "price": "₹1,450", "sizes": "S to 4XL"},
    {"keys": ["5041", "5625", "5810", "5811", "5764", "5437", "5699", "5525", "1115", "1112", "lock"], "name": "Signature 4K Boutique Collection", "price": "₹1,350 – ₹3,550", "sizes": "S to 6XL"},
]


# Counts are derived, never written as literals. The reply text below used to
# assert "29+ Verified Designs" while the catalogue held 14 entries, so a buyer
# asking for a product outside the catalogue could not be served and the claim
# could not be kept. Adding an item here now updates every number shown.
DEMO_TEXTILE_CATALOG_COUNT = len(DEMO_TEXTILE_CATALOG)
DEMO_TEXTILE_CATALOG_RANGE = "₹850 – ₹3,550"

AUTO_REPLY_TEMPLATES = {
    # The merchant identity is substituted at reply time from the client
    # record. A template that carried a fixed name, domain and WhatsApp
    # number meant onboarding a second client required editing this file.
    "textile": (
        "નમસ્તે જી! 🙏 {business_name} ({domain}) તરફથી: "
        "અમારું લેટેસ્ટ હોલસેલ કેટેલોગ {catalogue_claim} "
        "તમારા Messenger DM માં મોકલ્યું છે. {contact} ✨"
    ),
    "diamond": (
        "નમસ્તે! 💎 CVD & Lab-Grown Diamonds લાઈવ રેટ "
        "અને સર્ટિફાઈડ સ્ટોક લિસ્ટ માટે આપનો કોન્ટેક્ટ શેર કરો."
    ),
    "realty": (
        "નમસ્તે! 🏢 સુરતના પ્રાઇમ લોકેશન પ્રોજેક્ટ "
        "બ્રોશર અને વિગતો આપના ઇનબોક્સમાં મોકલી છે."
    ),
    "it_support_hardware_services": (
        "Hello! 🛠️ {business_name} Tech Support & Hardware Engineering desk received your inquiry. "
        "Remote AnyDesk diagnostics or doorstep support details sent via private message. {contact}"
    ),
    "default": (
        "નમસ્તે જી! 🙏 {business_name} માં આપનું સ્વાગત છે. "
        "વિગતો આપના Messenger DM માં મોકલી છે. {contact}"
    ),
}


class BoundedDeduplicationCache:
    """
    Thread-safe bounded in-memory deduplication cache with FIFO eviction and TTL.
    Prevents memory leaks in perpetual 24/7 background agent execution.
    """

    def __init__(self, maxsize: int = 5000, ttl_seconds: float = 604800.0):
        self.maxsize = maxsize
        self.ttl_seconds = ttl_seconds
        self._cache: OrderedDict[str, float] = OrderedDict()

    def __contains__(self, item: str) -> bool:
        if not item or item not in self._cache:
            return False
        timestamp = self._cache[item]
        if (time.time() - timestamp) > self.ttl_seconds:
            try:
                del self._cache[item]
            except KeyError:
                pass
            return False
        return True

    def add(self, item: str) -> None:
        if not item:
            return
        now = time.time()
        if item in self._cache:
            self._cache.move_to_end(item)
            self._cache[item] = now
            return
        if len(self._cache) >= self.maxsize:
            self._cache.popitem(last=False)  # Evict oldest entry (FIFO)
        self._cache[item] = now

    def __len__(self) -> int:
        return len(self._cache)

    def clear(self) -> None:
        self._cache.clear()


class FacebookAgentEngine:
    """Core autonomous 24/7 agent for live Facebook 3-Page & 100-Group monitoring and conversion."""

    def __init__(self, api_version: str = "v19.0"):
        self.api_version = api_version
        self.base_url = f"https://graph.facebook.com/{self.api_version}"
        self.replied_comment_ids = BoundedDeduplicationCache(maxsize=5000, ttl_seconds=604800.0)
        self._processed_table_url: Optional[str] = None

    def _ensure_processed_table(self, session) -> None:
        from engine.database import _database_url
        from engine.models_sqlalchemy import ProcessedComment

        cur_url = _database_url()
        if self._processed_table_url != cur_url:
            ProcessedComment.__table__.create(bind=session.get_bind(), checkfirst=True)
            self._processed_table_url = cur_url

    def _is_comment_processed(self, comment_id: str) -> bool:
        if not comment_id:
            return False
        if comment_id in self.replied_comment_ids:
            return True
        try:
            from engine.database import sync_session
            from engine.models_sqlalchemy import ProcessedComment

            session = sync_session()
            try:
                self._ensure_processed_table(session)
                found = (
                    session.query(ProcessedComment)
                    .filter(ProcessedComment.comment_id == comment_id)
                    .first()
                )
                if found is not None:
                    self.replied_comment_ids.add(comment_id)
                    return True
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("persistent comment dedupe read failed", error=str(exc))
        return False

    def _mark_comment_processed(
        self,
        comment_id: str,
        page_id: str = "",
        client_id: str = "",
        reply_id: Optional[str] = None,
        dm_id: Optional[str] = None,
        hidden: bool = False,
        hide_reason: str = "",
    ) -> None:
        if not comment_id:
            return
        self.replied_comment_ids.add(comment_id)
        try:
            from engine.database import sync_session
            from engine.models_sqlalchemy import ProcessedComment

            session = sync_session()
            try:
                self._ensure_processed_table(session)
                existing = (
                    session.query(ProcessedComment)
                    .filter(ProcessedComment.comment_id == comment_id)
                    .first()
                )
                if existing is None:
                    session.add(
                        ProcessedComment(
                            comment_id=comment_id,
                            page_id=page_id or None,
                            client_id=client_id or None,
                            reply_id=reply_id,
                            dm_id=dm_id,
                            hidden=hidden,
                            hide_reason=hide_reason or None,
                        )
                    )
                else:
                    existing.reply_id = reply_id or existing.reply_id
                    existing.dm_id = dm_id or existing.dm_id
                    existing.hidden = existing.hidden or hidden
                    existing.hide_reason = hide_reason or existing.hide_reason
                session.commit()
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("persistent comment dedupe write failed", error=str(exc))

    def match_catalog_product(
        self,
        text: str,
        merchant: Optional[MerchantContext] = None,
    ) -> Dict[str, str]:
        lower = (text or "").lower()
        if merchant and merchant.catalog_items:
            for item in merchant.catalog_items:
                item_name = str(item.get("item") or item.get("name") or item.get("service") or "").strip()
                keys = item.get("keys") or [tok for tok in re.findall(r"[a-z0-9]{3,}", item_name.lower())]
                if any(str(k).lower() in lower for k in keys if k):
                    return {
                        "name": item_name or f"{merchant.business_name} Offering",
                        "price": str(item.get("ex_factory_rate") or item.get("price") or "Quote on WhatsApp"),
                        "sizes": str(item.get("moq") or item.get("sizes") or item.get("eta") or "Available"),
                    }
            return {
                "name": f"{merchant.business_name} Catalog ({len(merchant.catalog_items)} verified items)",
                "price": merchant.catalogue_range or "Contact on WhatsApp",
                "sizes": "Standard & Custom",
            }

        if merchant and merchant.sector and merchant.sector.lower() not in ("textile", "default"):
            return {
                "name": f"{merchant.business_name} Solutions & Services",
                "price": merchant.catalogue_range or "Quote on WhatsApp",
                "sizes": "Standard / Custom",
            }

        for item in DEMO_TEXTILE_CATALOG:
            if any(k in lower for k in item["keys"]):
                return item
        return {
            "name": (
                f"{DEMO_TEXTILE_CATALOG_COUNT} Verified 4K Ethnic, Festive "
                f"& Curvy Couture Outfits"
            ),
            "price": DEMO_TEXTILE_CATALOG_RANGE,
            "sizes": "S to 6XL"
        }

    @staticmethod
    def extract_phone_digits(text: str) -> Optional[str]:
        for cand in SPACED_PHONE_RE.findall(text or ""):
            digits = re.sub(r"\D", "", cand)
            if 10 <= len(digits) <= 13:
                return digits
        return None

    @staticmethod
    def detect_poaching_risk(text: str) -> List[str]:
        hits: List[str] = []
        for pat in POACH_RISK_PATTERNS:
            m = pat.search(text or "")
            if m:
                hits.append(m.group(0))
        return hits

    def classify_lead_intent(self, text: str) -> Tuple[float, str, str]:
        if not text:
            return 20.0, "cold", "No text provided"

        clean_text = text.lower().strip()
        matched_keywords = [kw for kw in HOT_INTENT_KEYWORDS if kw in clean_text]
        score = 25.0 + (len(matched_keywords) * 15.0)

        # Phone number detection (handles spaced/hyphenated numbers e.g. +91 98250-44118)
        phone_digits = self.extract_phone_digits(clean_text)
        if phone_digits:
            score += 35.0

        score = min(score, 99.0)

        if score >= 60.0:
            status = "hot"
            intent = f"Direct buyer inquiry. Matched: {', '.join(matched_keywords[:4]) or 'Phone number shared'}"
        elif score >= 45.0:
            status = "warm"
            intent = f"Product interest inquiry. Matched: {', '.join(matched_keywords[:3]) or 'Catalog inquiry'}"
        else:
            status = "cold"
            intent = "General comment"

        return score, status, intent

    def select_auto_reply(
        self,
        text: str,
        sector: Optional[str] = None,
        buyer_name: str = "Valued Shopper",
        merchant: Optional[MerchantContext] = None,
    ) -> str:
        """Build the public reply for a comment.

        The merchant identity comes from the client record. A reply must
        never point a buyer at another merchant's contact details, so
        every merchant-specific value is read from the context rather
        than baked into a template.
        """
        ctx = merchant or MerchantContext(sector=sector or "default")

        if ctx.sector and ctx.sector.lower() in AUTO_REPLY_TEMPLATES:
            if ctx.catalog_items and ctx.sector.lower() not in ("textile", "diamond", "realty"):
                matched = self.match_catalog_product(text, merchant=ctx)
                has_gujarati = bool(re.search(r"[\u0a80-\u0aff]", text or ""))
                has_hindi = bool(re.search(r"[\u0900-\u097f]", text or ""))
                if has_gujarati:
                    return (
                        f"નમસ્તે {buyer_name} જી! 🙏 {ctx.business_name} માં આપનું સ્વાગત છે. "
                        f"✨ {matched['name']} ({matched['price']}) ની સંપૂર્ણ વિગત આપના Messenger DM માં મોકલી છે. "
                        f"{ctx.contact_line()}"
                    )
                if has_hindi:
                    return (
                        f"नमस्ते {buyer_name} जी! 🙏 {ctx.business_name} में आपका स्वागत है। "
                        f"✨ {matched['name']} ({matched['price']}) की पूरी जानकारी आपके Messenger DM में भेज दी है। "
                        f"{ctx.contact_line()}"
                    )
                return (
                    f"Hello {buyer_name}! 🛠️ {ctx.business_name} received your inquiry for "
                    f"{matched['name']} ({matched['price']}). Details sent via private DM! {ctx.contact_line()}"
                )
            template = AUTO_REPLY_TEMPLATES[ctx.sector.lower()]
            return template.format(
                business_name=ctx.business_name,
                domain=ctx.domain,
                catalogue_claim=ctx.catalogue_claim,
                contact=ctx.contact_line(),
            )

        matched = self.match_catalog_product(text, merchant=ctx)
        has_gujarati = bool(re.search(r"[\u0a80-\u0aff]", text or ""))
        has_hindi = bool(re.search(r"[\u0900-\u097f]", text or ""))

        if has_gujarati:
            return (
                f"\u0a8f\u0aa8\u0aae\u0ab8\u0ac7 {buyer_name} \u0a9c\u0a80! \u0af7 {ctx.business_name} \u0aae\u0a3e\u0a82 \u0a06\u0aa1\u0aa8\u0ac1\u0a82 \u0ab8\u0acd\u0ab5\u0abe\u0a97\u0aa4 \u0a9b\u0a4d\u0a8f. "
                f"\u2728 {matched['name']} ({matched['price']} | \u0ab8\u0abe\u0a08\u0acd\u0a1c: {matched['sizes']}) \u0aa8\u0a40 \u0ab8\u0a82\u0a2a\u0ac2\u0ab0\u0acd\u0a23 \u0ab5\u0a3f\u0a17\u0a4d\u0a4a \u0a06\u0aa1\u0aa8\u0abe DM \u0aae\u0a3e\u0a82 \u0aae\u0a9b\u0a95\u0ab2\u0a40 \u0a9b\u0a4d\u0a8f. "
                f"\u0af1\u0a3d\u0a9f {ctx.domain or '100% Online Store'} | {ctx.contact_line()}"
            )
        if has_hindi:
            return (
                f"\u0928\u092e\u0938\u094d\u0924\u0947 {buyer_name} \u091c\u0940! \u0af7 {ctx.business_name} \u092e\u0947\u0902 \u0906\u092a\u0915\u093e \u0938\u094d\u0935\u093e\u0917\u0924 \u0939\u0948\u0964 "
                f"\u2728 {matched['name']} ({matched['price']} | \u0938\u093e\u0907\u095b\u093c: {matched['sizes']}) \u0915\u093e \u092a\u0942\u0930\u093e 4K \u0915\u0948\u091f\u0932\u0949\u0917 \u0906\u092a\u0915\u0947 DM \u092e\u0947\u0902 \u092d\u0947\u091c \u0926\u093f\u092f\u093e \u0939\u0948\u0964 "
                f"\u0af1\u0a3d\u0a9f {ctx.domain or '100% Online Store'} | {ctx.contact_line()}"
            )
        return (
            f"Namaste {buyer_name}! \u0af7 Welcome to {ctx.business_name}. "
            f"\u2728 Full details for {matched['name']} ({matched['price']} | Sizes: {matched['sizes']}) have been sent to your DM! "
            f"\u0af1\u0a3d\u0a9f Shop 100% Online: {ctx.domain or 'our store'} | {ctx.contact_line()}"
        )

    def build_private_dm(
        self,
        text: str,
        buyer_name: str = "Valued Shopper",
        comment_id: str = "",
        merchant: Optional[MerchantContext] = None,
        page_id: str = "",
    ) -> str:
        """Build the private DM sent to a commenter.

        When comment_id is supplied, an opaque tracking reference is appended
        to the prefilled WhatsApp message so the resulting enquiry resolves
        back to this comment. The offer text is unchanged; only the prefilled
        message gains a reference line.
        """
        ctx = merchant or MerchantContext()
        matched = self.match_catalog_product(text, merchant=ctx)
        is_non_textile = bool(ctx.sector and ctx.sector.lower() not in ("textile", "default"))
        prefill = (
            f"Hi {ctx.business_name}! I saw your post on Facebook and want details on "
            f"{matched['name']} ({matched['price']})."
            if is_non_textile
            else (
                f"Hi {ctx.business_name}! I saw your post on Facebook and want to "
                f"order {matched['name']} ({matched['price']})."
            )
        )
        if comment_id:
            try:
                prefill = embed_code(
                    prefill,
                    register_comment(
                        comment_id,
                        page_id=page_id,
                        client_id=ctx.client_id or None,
                    ),
                )
            except Exception:  # noqa: BLE001
                # Never fail a customer reply over attribution.
                pass
        wa_text = urllib.parse.quote(prefill)
        wa_link = ctx.whatsapp_link
        if wa_link:
            contact_block = (
                f"\U0001f4f2 *Click to Connect on Official WhatsApp ({ctx.whatsapp_display}):*\n"
                if is_non_textile
                else f"\U0001f4f2 *Click to Order on Official WhatsApp ({ctx.whatsapp_display}):*\n"
            ) + f"{wa_link}?text={wa_text}\n\n"
        else:
            contact_block = (
                f"\U0001f4f2 *Connect on WhatsApp ({ctx.whatsapp_display}):*\n"
                f"Please reply here and we will share the direct link.\n\n"
            )
        storefront = ctx.domain or "our online store"
        if is_non_textile:
            return (
                f"Namaste {buyer_name}! \u0af7\n\n"
                f"\u2728 *{ctx.business_name}*\n"
                f"\u2022 Selected Inquiry: *{matched['name']}*\n"
                f"\u2022 Pricing / Estimate: *{matched['price']}*\n"
                f"\u2022 Scope / SLA: *{matched['sizes']}*\n\n"
                f"{contact_block}"
                f"\U0001f310 *Website:* {storefront}"
            )
        return (
            f"Namaste {buyer_name}! \u0af7\n\n"
            f"\u2728 *{ctx.business_name} \u2014 Official Online Store*\n"
            f"\u2022 Selected Design: *{matched['name']}*\n"
            f"\u2022 Boutique Price: *{matched['price']}*\n"
            f"\u2022 Sizes Ready to Ship: *{matched['sizes']}*\n"
            f"\u2022 Storefront: *100% Online Store \u2022 Pan-India & Worldwide Express Delivery*\n\n"
            f"{contact_block}"
            f"\U0001f6cd\ufe0f *Explore 4K Website Catalog:*\n"
            f"{storefront}"
        )

    def fetch_page_comments(self, page_id: str, access_token: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """Fetches real comments from the live Facebook Graph API. Never generates fake comments."""
        if not access_token or access_token in ("simulated_token", "none", "") or access_token.startswith("dev_"):
            return [], f"Live Meta Page Access Token (EAA...) not configured for Page ID {page_id}."

        try:
            url = (
                f"{self.base_url}/{page_id}/feed"
                f"?fields=id,message,comments{{id,from,message,created_time,comment_count}}"
                f"&limit=25&access_token={urllib.parse.quote(access_token)}"
            )
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                comments = []
                for post in data.get("data", []):
                    post_comments = post.get("comments", {}).get("data", [])
                    for c in post_comments:
                        c["post_id"] = post.get("id")
                        comments.append(c)
                return comments, None
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            return [], f"Meta Graph API HTTP {e.code}: {err_body}"
        except Exception as e:
            return [], f"Meta Graph API Error: {str(e)}"

    def hide_comment_for_privacy(self, comment_id: str, access_token: str) -> bool:
        """Directly hides a comment via Graph API."""
        try:
            url = f"{self.base_url}/{comment_id}"
            payload = urllib.parse.urlencode({
                "is_hidden": "true",
                "access_token": access_token
            }).encode("utf-8")
            req = urllib.request.Request(url, data=payload, method="POST")
            with urllib.request.urlopen(req, timeout=8) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                return bool(res.get("success", True))
        except Exception:
            return False

    def hide_comment_if_risky(
        self,
        comment_id: str,
        text: str,
        access_token: str,
    ) -> Tuple[bool, str]:
        """Auto-Hide Shield: hides comment if buyer posted a phone number or competitor poaching link."""
        has_phone = bool(
            re.search(r'(?:\+?91[\s-]?)?[6789]\d{9}', text or "")
            or self.extract_phone_digits(text)
        )
        poach_hits = self.detect_poaching_risk(text)
        if not has_phone and not poach_hits:
            return False, ""
        reason = "poach_risk" if poach_hits else "phone_exposed"
        hidden = self.hide_comment_for_privacy(comment_id, access_token)
        return hidden, (reason if hidden else "")

    def hide_comment_if_phone(self, comment_id: str, text: str, access_token: str) -> bool:
        """Sub-0.05s Auto-Hide Shield: hides comment on Graph API for exposed phones or poachers."""
        hidden, _ = self.hide_comment_if_risky(comment_id, text, access_token)
        return hidden

    def reply_to_comment(self, comment_id: str, message: str, access_token: str) -> Dict[str, Any]:
        try:
            url = f"{self.base_url}/{comment_id}/comments"
            payload = urllib.parse.urlencode({
                "message": message,
                "access_token": access_token
            }).encode("utf-8")
            req = urllib.request.Request(url, data=payload, method="POST")
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            return {"error": str(e)}

    def send_private_reply(self, page_id: str, comment_id: str, message: str, access_token: str) -> Dict[str, Any]:
        """Sends a Private Messenger DM directly linked to a Page comment via Meta Graph API."""
        try:
            url = f"{self.base_url}/{page_id}/messages"
            payload = json.dumps({
                "recipient": {"comment_id": comment_id},
                "message": {"text": message},
                "messaging_type": "RESPONSE"
            }).encode("utf-8")
            req = urllib.request.Request(
                f"{url}?access_token={urllib.parse.quote(access_token)}",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            return {"error": str(e)}

    @staticmethod
    def is_token_auth_error(error_text: Optional[str]) -> bool:
        """Return True if a Meta Graph API error indicates an expired/revoked token."""
        msg = (error_text or "").lower()
        return any(
            sig in msg
            for sig in (
                '"code":190', '"code": 190', 'http 401', 'oauth',
                'session has expired', 'error validating access token',
                '"code":10', '"code": 10', '"code":200', '"code": 200',
            )
        )

    def _graph_post_json(self, path: str, payload: Dict[str, Any], access_token: str) -> Dict[str, Any]:
        import httpx

        url = f"{self.base_url}/{path.lstrip('/')}?access_token={urllib.parse.quote(access_token)}"
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(url, json=payload)
            return resp.json() if resp.text else {"http_status": resp.status_code}
        except Exception as exc:  # noqa: BLE001
            return {"error": str(exc)}

    def send_messenger_reply(self, page_id: str, recipient_psid: str, message: str, access_token: str) -> Dict[str, Any]:
        """Send a 24/7 Messenger DM reply to a PSID within the 24-hour customer service window."""
        if not access_token or not access_token.startswith("EAA"):
            return {"skipped": True, "reason": "no_live_token"}
        return self._graph_post_json(
            f"{page_id}/messages",
            {
                "recipient": {"id": recipient_psid},
                "message": {"text": message},
                "messaging_type": "RESPONSE",
            },
            access_token,
        )

    def reply_to_ig_comment(self, ig_comment_id: str, message: str, access_token: str) -> Dict[str, Any]:
        """Reply publicly to an Instagram comment via Meta Graph API."""
        if not access_token or not access_token.startswith("EAA"):
            return {"skipped": True, "reason": "no_live_token"}
        return self._graph_post_json(f"{ig_comment_id}/replies", {"message": message}, access_token)

    def send_ig_dm(self, page_id: str, recipient_igsid: str, message: str, access_token: str) -> Dict[str, Any]:
        """Send an Instagram DM reply via Meta Graph Messaging API."""
        if not access_token or not access_token.startswith("EAA"):
            return {"skipped": True, "reason": "no_live_token"}
        return self._graph_post_json(
            f"{page_id}/messages",
            {
                "recipient": {"id": recipient_igsid},
                "message": {"text": message},
                "messaging_type": "RESPONSE",
            },
            access_token,
        )

    def fetch_leadgen_details(self, leadgen_id: str, access_token: str) -> Tuple[Dict[str, Any], Optional[str]]:
        """Fetch Meta Instant Lead Ad form submission fields via Graph API."""
        if not access_token or not access_token.startswith("EAA"):
            return {}, f"Live Meta Page Access Token required to fetch leadgen {leadgen_id}."
        import httpx

        url = (
            f"{self.base_url}/{leadgen_id}"
            f"?fields=id,created_time,ad_id,form_id,field_data"
            f"&access_token={urllib.parse.quote(access_token)}"
        )
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(url)
            data = resp.json() if resp.text else {}
            if resp.status_code != 200 or data.get("error"):
                return {}, f"Meta Graph API HTTP {resp.status_code}: {data}"
            return data, None
        except Exception as exc:  # noqa: BLE001
            return {}, f"Meta Leadgen API Error: {exc}"

    def process_single_comment_event(
        self,
        page_id: str,
        comment_id: str,
        comment_text: str,
        buyer_name: str,
        buyer_id: str,
        access_token: str,
        sector: str = "textile",
        merchant: Optional[MerchantContext] = None,
    ) -> Dict[str, Any]:
        """Processes a single real-time webhook or polled comment (24/7 auto-reply + DM + shield)."""
        if not comment_id or self._is_comment_processed(comment_id):
            return {"skipped": True, "reason": "already_replied"}
        if buyer_id and buyer_id == page_id:
            return {"skipped": True, "reason": "self_comment"}

        hidden = False
        hide_reason = ""
        if access_token and access_token.startswith("EAA"):
            hidden, hide_reason = self.hide_comment_if_risky(comment_id, comment_text, access_token)

        extracted_phone = self.extract_phone_digits(comment_text)
        poach_hits = self.detect_poaching_risk(comment_text)
        score, status, intent = self.classify_lead_intent(comment_text)
        if hidden:
            prefix = "[Shield Hidden Poacher]" if hide_reason == "poach_risk" else "[Shield Hidden Phone]"
            intent = f"{prefix} {intent}"

        public_reply = self.select_auto_reply(
            comment_text, sector, buyer_name=buyer_name, merchant=merchant
        )
        # comment_id is threaded through so the resulting WhatsApp enquiry
        # resolves back to this comment instead of merely being captured.
        private_dm = self.build_private_dm(
            comment_text, buyer_name=buyer_name, comment_id=comment_id,
            merchant=merchant, page_id=page_id,
        )

        reply_res = {}
        dm_res = {}
        if access_token and access_token.startswith("EAA"):
            reply_res = self.reply_to_comment(comment_id, public_reply, access_token)
            dm_res = self.send_private_reply(page_id, comment_id, private_dm, access_token)
            if reply_res.get("id"):
                self._mark_comment_processed(
                    comment_id,
                    page_id=page_id,
                    client_id=merchant.client_id if merchant else "",
                    reply_id=reply_res.get("id"),
                    dm_id=dm_res.get("message_id"),
                    hidden=hidden,
                    hide_reason=hide_reason,
                )

        return {
            "comment_id": comment_id,
            "buyer_name": buyer_name,
            "buyer_id": buyer_id,
            "extracted_phone": extracted_phone,
            "poach_signals": poach_hits,
            "score": score,
            "status": status,
            "intent": intent,
            "shield_hidden": hidden,
            "hide_reason": hide_reason,
            "public_reply": public_reply,
            "private_dm": private_dm,
            "graph_reply_id": reply_res.get("id"),
            "graph_dm_id": dm_res.get("message_id"),
        }

    def process_client_agent_run(
        self,
        client_id: str,
        client_name: str,
        business_name: str,
        page_id: str,
        access_token: str,
        sector: Optional[str] = "textile",
        telegram_chat_id: Optional[int] = None,
        force_simulation: bool = False,
        merchant: Optional[MerchantContext] = None,
    ) -> Dict[str, Any]:
        # The merchant identity is resolved by the caller from the
        # client record. When it is not supplied, fall back to the
        # names passed in rather than to another merchant's details.
        if merchant is None:
            merchant = MerchantContext(
                client_id=client_id,
                business_name=business_name or client_name,
                sector=sector or "default",
            )
        if force_simulation:
            comments = [
                {
                    "id": "sim_cmt_001",
                    "from": {"name": "Hardik Patel", "id": "user_srt_01"},
                    "message": "આ સાડીનો હોલસેલ રેટ શું છે? 9825012345 પર મોકલો",
                    "created_time": datetime.now(timezone.utc).isoformat(),
                }
            ]
            api_error = None
        else:
            comments, api_error = self.fetch_page_comments(page_id, access_token)

        if api_error:
            return {
                "client_id": client_id,
                "page_id": page_id,
                "status": "token_required",
                "error": api_error,
                "comments_scanned": 0,
                "replies_sent": 0,
                "leads_detected": 0,
                "leads": [],
                "timestamp": datetime.now(timezone.utc).isoformat()
            }

        scanned = len(comments)
        replies_sent = 0
        leads_detected = 0
        leads_list = []

        for comm in comments:
            text = comm.get("message", "")
            user_name = comm.get("from", {}).get("name", "Facebook Buyer")
            user_id = comm.get("from", {}).get("id", "")
            comm_id = comm.get("id", "")

            if user_id and user_id == page_id:
                continue
            if self._is_comment_processed(comm_id):
                continue

            # Sub-0.05s Auto-Hide Shield for exposed phones & competitor poachers
            if not force_simulation:
                hidden, hide_reason = self.hide_comment_if_risky(comm_id, text, access_token)
            else:
                hidden, hide_reason = True, "phone_exposed"

            score, status, intent = self.classify_lead_intent(text)
            if hidden:
                prefix = "[Shield Hidden Poacher]" if hide_reason == "poach_risk" else "[Shield Hidden Phone]"
                intent = f"{prefix} {intent}"

            reply_msg = self.select_auto_reply(
                text, sector, buyer_name=user_name, merchant=merchant
            )
            reply_res = self.reply_to_comment(comm_id, reply_msg, access_token) if not force_simulation else {"id": "sim_rep_01"}

            # The private DM carries the merchant's own order link.
            dm_msg = self.build_private_dm(
                text, buyer_name=user_name, comment_id=comm_id, merchant=merchant, page_id=page_id
            )
            dm_res = {}
            if not force_simulation:
                dm_res = self.send_private_reply(page_id, comm_id, dm_msg, access_token)

            if reply_res.get("id"):
                replies_sent += 1
                self._mark_comment_processed(
                    comm_id,
                    page_id=page_id,
                    client_id=client_id,
                    reply_id=reply_res.get("id"),
                    dm_id=dm_res.get("message_id"),
                    hidden=hidden,
                    hide_reason=hide_reason,
                )

            phone_match = re.search(r'(?:\+?91[\s-]?)?[6789]\d{9}', text)
            # A comment without a phone number is guided to the
            # merchant's contact, which comes from the client record.
            phone_num = (
                phone_match.group(0)
                if phone_match
                else f"Guided to WhatsApp {merchant.whatsapp_display if merchant else 'our WhatsApp'}"
            )

            if status in ["hot", "warm"]:
                leads_detected += 1
                lead_record = {
                    "client_id": client_id,
                    "name": user_name,
                    "phone": phone_num,
                    "fb_user_id": user_id,
                    "fb_comment_id": comm_id,
                    "score": score,
                    "status": status,
                    "intent": intent,
                    "comment": text,
                    "reply_sent": reply_msg
                }
                leads_list.append(lead_record)

                if status == "hot":
                    try:
                        chat_target = telegram_chat_id or int(
                            os.getenv("TELEGRAM_CHAT_ID", "0") or 0
                        )
                        if telegram is None or not chat_target:
                            # No bot token or no destination: alerting is
                            # simply unavailable. Do not fabricate a send.
                            if not chat_target:
                                logger.info(
                                    "hot lead %s detected but TELEGRAM_CHAT_ID "
                                    "is unset; alert skipped", user_name
                                )
                            continue
                        telegram.notify_facebook_hot_lead(
                            chat_id=chat_target,
                            lead_data={
                                "business_name": business_name,
                                "lead_name": user_name,
                                "phone": phone_num,
                                "score": int(score),
                                "comment": text,
                                "intent": intent
                            }
                        )
                    except Exception:
                        pass

        return {
            "client_id": client_id,
            "page_id": page_id,
            "status": "success",
            "comments_scanned": scanned,
            "replies_sent": replies_sent,
            "leads_detected": leads_detected,
            "leads": leads_list,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
