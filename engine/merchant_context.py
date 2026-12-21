"""Merchant identity resolved from the client record.

The auto-reply used to hardcode one merchant's name, domain and
WhatsApp number. Onboarding a second client then required editing the
reply code, which is the tell that the product is not multi-tenant.

This module resolves that identity from the client record so a reply is
built from the database, and a new client needs no code change.
"""
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# A reply always needs somewhere to send the buyer. When the client has
# no number configured the reply says so rather than pointing at another
# merchant's.
UNKNOWN_PHONE_DISPLAY = "our WhatsApp"


@dataclass
class MerchantContext:
    """The identity used inside an auto-reply."""

    client_id: str = ""
    business_name: str = "our store"
    domain: str = ""
    whatsapp_number: str = ""
    sector: str = "default"
    catalogue_count: int = 0
    catalogue_range: str = ""
    custom_greeting: str = ""
    catalog_items: List[Dict[str, Any]] = field(default_factory=list)
    owner_whatsapp: str = ""
    sales_phone: str = ""
    service_phone: str = ""
    address: str = ""
    hours: str = ""
    email: str = ""
    ig_account: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_cloud_token: str = ""
    lead_alert_template: str = ""
    meta_pixel_id: str = ""
    meta_capi_token: str = ""

    @property
    def whatsapp_display(self) -> str:
        if not self.whatsapp_number:
            return UNKNOWN_PHONE_DISPLAY
        return self.whatsapp_number

    @property
    def whatsapp_link(self) -> str:
        """The wa.me link with country code preserved, or empty when unset."""
        if not self.whatsapp_number:
            return ""
        digits = "".join(ch for ch in self.whatsapp_number if ch.isdigit())
        if not digits:
            return ""
        # Normalize 10-digit Indian mobile numbers to E.164 digits (91XXXXXXXXXX).
        if len(digits) == 10:
            digits = f"91{digits}"
        return f"https://wa.me/{digits}"

    @property
    def catalogue_claim(self) -> str:
        """The catalogue summary, or an empty string when there is none."""
        if not self.catalogue_count:
            return ""
        summary = f"{self.catalogue_count}+ Verified Designs"
        if self.catalogue_range:
            summary += f" • {self.catalogue_range}"
        return summary

    def from_settings(self, settings: Optional[Dict[str, Any]]) -> "MerchantContext":
        """Fill the context from a client settings mapping."""
        if not isinstance(settings, dict):
            return self

        rules = settings.get("agent_rules")
        if not isinstance(rules, dict):
            rules = {}

        self.domain = settings.get("domain") or self.domain
        self.sector = (rules.get("sector") or settings.get("sector") or self.sector)
        self.custom_greeting = rules.get("custom_greeting") or self.custom_greeting
        raw_items = rules.get("catalog_items") or settings.get("catalog_items") or []
        if isinstance(raw_items, list):
            self.catalog_items = [item for item in raw_items if isinstance(item, dict)]
        self.catalogue_count = int(rules.get("catalogue_count") or 0) or len(self.catalog_items)
        self.catalogue_range = rules.get("catalogue_range") or settings.get("catalogue_range") or ""
        self.address = str(rules.get("address") or settings.get("address") or settings.get("area") or self.address or "")
        self.hours = str(rules.get("hours") or settings.get("hours") or self.hours or "")
        self.email = str(rules.get("email") or settings.get("email") or self.email or "")
        self.ig_account = str(rules.get("ig_account") or settings.get("ig_account") or self.ig_account or "")
        self.sales_phone = str(rules.get("sales_phone") or settings.get("sales_phone") or self.sales_phone or "")
        self.service_phone = str(rules.get("service_phone") or settings.get("service_phone") or self.service_phone or "")
        self.whatsapp_phone_number_id = str(
            rules.get("whatsapp_phone_number_id")
            or settings.get("whatsapp_phone_number_id")
            or self.whatsapp_phone_number_id
            or ""
        )
        self.whatsapp_cloud_token = str(
            rules.get("whatsapp_cloud_token")
            or settings.get("whatsapp_cloud_token")
            or self.whatsapp_cloud_token
            or ""
        )
        self.lead_alert_template = str(
            rules.get("lead_alert_template")
            or settings.get("lead_alert_template")
            or self.lead_alert_template
            or ""
        )
        self.meta_pixel_id = str(
            rules.get("meta_pixel_id")
            or settings.get("meta_pixel_id")
            or self.meta_pixel_id
            or ""
        )
        self.meta_capi_token = str(
            rules.get("meta_capi_token")
            or settings.get("meta_capi_token")
            or self.meta_capi_token
            or ""
        )

        # The WhatsApp number may live in settings, in agent rules, or on
        # the client record itself.
        for candidate in (
            rules.get("whatsapp"),
            settings.get("whatsapp"),
            settings.get("whatsapp_number"),
            rules.get("whatsapp_number"),
        ):
            if candidate and not self.whatsapp_number:
                self.whatsapp_number = str(candidate)

        for owner_candidate in (
            rules.get("owner_whatsapp"),
            settings.get("owner_whatsapp"),
            self.whatsapp_number,
        ):
            if owner_candidate and not self.owner_whatsapp:
                self.owner_whatsapp = str(owner_candidate)

        return self

    def contact_line(self) -> str:
        """The order-contact sentence for this merchant."""
        link = self.whatsapp_link
        if not link:
            return f"📲 Order on WhatsApp: {self.whatsapp_display}"
        return f"📲 Order on WhatsApp: {self.whatsapp_display} ({link})"


def _business_name_from(client_name: str) -> str:
    """Derive the trading name from a client record name.

    Client names are stored as "Business (Contact Person)". Only the
    business part belongs in a reply.
    """
    if not client_name:
        return ""
    if "(" in client_name:
        return client_name.split("(")[0].strip()
    return client_name.strip()


def load_merchant_context(client) -> MerchantContext:
    """Build the merchant context from a Client record.

    The WhatsApp number comes from the client record when it is set.
    It is never inherited from another merchant: a client without a
    number gets a reply that asks the buyer to respond instead of
    pointing them at someone else.
    """
    if client is None:
        return MerchantContext()

    settings = client.settings if isinstance(client.settings, dict) else {}

    ctx = MerchantContext(
        client_id=getattr(client, "id", "") or "",
        business_name=_business_name_from(getattr(client, "name", "") or ""),
        sector="default",
        address=str(getattr(client, "city", "") or ""),
        email=str(getattr(client, "email", "") or ""),
    )

    # The client record holds the canonical phone number.
    phone = getattr(client, "phone", None)
    if phone:
        ctx.whatsapp_number = str(phone)

    ctx.from_settings(settings)
    return ctx
