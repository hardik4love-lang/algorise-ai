"""
Algorise BooksOS Commercial SaaS Engine:
- Multi-Company Workspace Registration, Salted PBKDF2 PIN Login & Multi-Device Sessions
- Annual GSTIN Licensing (`STARTER` / `GROWTH` / `ENTERPRISE`) + 7-Day Trial Entitlements
- Manual UPI / Bank NEFT Checkout, UTR Verification Queue & 1-Click Founder Admin Activation
- 25% Lifetime CA Partner Referral Attribution & Commission Tracking
- Live Stock/HSN Inventory Masters, Itemized GST Billing & Printable A4 Tax Invoice DTO
- Chronological Party Khata Statement with Running Dr/Cr Balances
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import secrets
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

from engine.accounting import (
    TWOPLACES,
    ZERO,
    AccountingError,
    AccountingStore,
    STANDARD_TALLY_GROUPS,
    _parse_iso_date,
    compute_gst_breakdown,
    to_decimal,
)
from engine.accounting_phase2 import (
    GSTIN_REGEX,
    HSN_REGEX,
    PLAN_FEES_INR,
    list_einvoices,
    register_ca_firm_and_link_client,
)
from engine.config import get_settings
from engine.telegram_service import AlgoriseTelegramService

PBKDF2_ITERS = 200_000
EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TRIAL_VOUCHER_LIMIT = 25
TRIAL_DAYS = 7

PLAN_CATALOG: Dict[str, Dict[str, Any]] = {
    "TRIAL": {
        "name": "7-Day Free Trial",
        "annual_fee_inr": "0.00",
        "billing_cycle": "trial",
        "duration_days": TRIAL_DAYS,
        "max_companies": 1,
        "max_vouchers": TRIAL_VOUCHER_LIMIT,
        "cloud_vault_sync": False,
        "ca_console": False,
        "badge": "7-Day Trial",
        "features": [
            "1 Business GSTIN Workspace (Offline + Web)",
            "Non-C: Drive Rolling Backups + 25 Vouchers",
            "A4 Tax Invoice PDF + 80mm POS + UPI QR",
            "Offline Encrypted .algobook Download",
        ],
    },
    "MONTHLY": {
        "name": "Single Business · Monthly",
        "annual_fee_inr": str(PLAN_FEES_INR["MONTHLY"]),
        "billing_cycle": "month",
        "duration_days": 30,
        "max_companies": 1,
        "max_vouchers": 1_000_000,
        "cloud_vault_sync": True,
        "ca_console": False,
        "badge": "₹500/mo · vs Tally ₹750/mo",
        "features": [
            "1 GSTIN · Unlimited Invoices & Offline POS",
            "0-Data-Loss Cloud Mirror (Desktop <-> Cloud Sync)",
            "Non-C: Drive Hot Checkpoints + Gmail/Drive Vault",
            "Flexible Monthly Billing · No Lock-In",
        ],
    },
    "STARTER": {
        "name": "Single Business · Annual",
        "annual_fee_inr": str(PLAN_FEES_INR["STARTER"]),
        "billing_cycle": "year",
        "duration_days": 365,
        "max_companies": 1,
        "max_vouchers": 1_000_000,
        "cloud_vault_sync": True,
        "ca_console": False,
        "badge": "₹5,000/yr · Save ₹1,000",
        "features": [
            "1 GSTIN · All Monthly Features Included",
            "Save ₹1,000 vs ₹500/mo Plan (vs Tally ₹8,100/yr)",
            "Fuzzy GSTR-2B / IMS & Sec 43B(h) Radar",
            "WhatsApp Khata Reminders + Gmail/Drive E2EE",
        ],
    },
    "GROWTH": {
        "name": "Single Business · Lifetime",
        "annual_fee_inr": str(PLAN_FEES_INR["GROWTH"]),
        "billing_cycle": "lifetime",
        "duration_days": 36500,
        "max_companies": 1,
        "max_vouchers": 1_000_000,
        "cloud_vault_sync": True,
        "ca_console": False,
        "badge": "Most Popular · Lifetime",
        "features": [
            "1 GSTIN · Pay Once, Own Forever (vs Tally ₹22,500)",
            "0-Data-Loss Cloud Mirror + Desktop Non-C: Vault",
            "Stock/HSN, Barcode POS, A4 & 80mm Prints",
            "1-Click Tally XML, Vyapar, Zoho & Busy Import",
        ],
    },
    "ENTERPRISE": {
        "name": "Multi-GST & CA Enterprise",
        "annual_fee_inr": str(PLAN_FEES_INR["ENTERPRISE"]),
        "billing_cycle": "lifetime",
        "duration_days": 36500,
        "max_companies": 25,
        "max_vouchers": 10_000_000,
        "cloud_vault_sync": True,
        "ca_console": True,
        "badge": "Up to 25 GSTINs · Lifetime",
        "features": [
            "Up to 25 GSTIN Companies · Multi-Branch & Multi-User",
            "AlgoBridge Tally Port 9000 Live Sync",
            "CA Super-Console (Schedule III, GSTR-9 & Batch Merkle)",
            "25% Lifetime Partner Rev-Share Dashboard",
        ],
    },
}


def ensure_commercial_schema(store: AccountingStore) -> None:
    """Create multi-tenant SaaS auth, billing, inventory & invoice tables idempotently."""
    db_key = str(store.db_path)
    if getattr(store, "_comm_schema_ready_path", None) == db_key:
        return
    with store._connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS books_accounts (
                company_id TEXT PRIMARY KEY,
                business_name TEXT NOT NULL,
                owner_name TEXT DEFAULT '',
                email TEXT NOT NULL,
                phone TEXT DEFAULT '',
                gstin TEXT DEFAULT '',
                state_code TEXT DEFAULT '24',
                fy_start TEXT DEFAULT '2026-04-01',
                pin_hash TEXT NOT NULL,
                plan_tier TEXT NOT NULL DEFAULT 'TRIAL',
                license_status TEXT NOT NULL DEFAULT 'TRIAL_ACTIVE',
                valid_until TEXT NOT NULL,
                ca_partner_id TEXT DEFAULT '',
                upi_vpa TEXT DEFAULT '',
                invoice_prefix TEXT DEFAULT 'INV/26-27/',
                bank_details_json TEXT DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS books_sessions (
                token_hash TEXT PRIMARY KEY,
                email TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS books_orders (
                order_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                business_name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone TEXT DEFAULT '',
                gstin TEXT DEFAULT '',
                plan_tier TEXT NOT NULL,
                amount_inr TEXT NOT NULL,
                currency TEXT NOT NULL DEFAULT 'INR',
                payment_method TEXT NOT NULL DEFAULT 'UPI_MANUAL',
                utr_reference TEXT DEFAULT '',
                payer_upi TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'AWAITING_PAYMENT',
                ca_partner_id TEXT DEFAULT '',
                ca_commission_inr TEXT DEFAULT '0.00',
                upi_uri TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                activated_at TEXT DEFAULT '',
                activated_by TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS stock_movements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                voucher_id TEXT NOT NULL,
                item_name TEXT NOT NULL,
                direction TEXT NOT NULL,
                qty TEXT NOT NULL,
                unit TEXT DEFAULT 'Nos',
                rate TEXT DEFAULT '0.00',
                taxable_value TEXT DEFAULT '0.00',
                gst_rate TEXT DEFAULT '0.00',
                hsn_code TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS invoice_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                voucher_id TEXT NOT NULL,
                company_id TEXT NOT NULL,
                item_name TEXT NOT NULL,
                hsn_code TEXT DEFAULT '',
                qty TEXT NOT NULL,
                unit TEXT DEFAULT 'Nos',
                rate TEXT NOT NULL,
                taxable_value TEXT NOT NULL,
                gst_rate TEXT NOT NULL,
                cgst TEXT NOT NULL,
                sgst TEXT NOT NULL,
                igst TEXT NOT NULL,
                line_total TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_books_email ON books_accounts(email);
            CREATE INDEX IF NOT EXISTS idx_orders_status ON books_orders(status, created_at);
            CREATE INDEX IF NOT EXISTS idx_orders_comp_dt ON books_orders(company_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_orders_utr ON books_orders(utr_reference);
            CREATE INDEX IF NOT EXISTS idx_stock_mov_comp ON stock_movements(company_id, item_name);
            CREATE INDEX IF NOT EXISTS idx_stock_mov_vch ON stock_movements(voucher_id);
            CREATE INDEX IF NOT EXISTS idx_inv_items_vch ON invoice_items(voucher_id);
            CREATE INDEX IF NOT EXISTS idx_inv_items_comp ON invoice_items(company_id);
            """
        )
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(stock_items)").fetchall()}
        if "selling_rate" not in cols:
            conn.execute("ALTER TABLE stock_items ADD COLUMN selling_rate TEXT DEFAULT '0.00'")
        if "purchase_rate" not in cols:
            conn.execute("ALTER TABLE stock_items ADD COLUMN purchase_rate TEXT DEFAULT '0.00'")
        if "barcode" not in cols:
            conn.execute("ALTER TABLE stock_items ADD COLUMN barcode TEXT DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_stock_items_barcode ON stock_items(company_id, LOWER(barcode))")
        inv_cols = {row["name"] for row in conn.execute("PRAGMA table_info(invoice_items)").fetchall()}
        if "discount_pct" not in inv_cols:
            conn.execute("ALTER TABLE invoice_items ADD COLUMN discount_pct TEXT DEFAULT '0.00'")
    store._comm_schema_ready_path = db_key


def _hash_pin(pin: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, PBKDF2_ITERS)
    return f"pbkdf2${PBKDF2_ITERS}${salt.hex()}${dk.hex()}"


def _verify_pin(pin: str, stored: str) -> bool:
    try:
        parts = stored.split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2":
            return False
        iters = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
        candidate = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iters)
        return hmac.compare_digest(candidate, expected)
    except Exception:
        return False


def _issue_session_token(store: AccountingStore, email: str) -> str:
    raw_token = f"alg_bk_{secrets.token_hex(20)}"
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=30)
    with store._connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO books_sessions (token_hash, email, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token_hash, email.lower().strip(), now.isoformat(), expires.isoformat()),
        )
    return raw_token


def verify_tenant_session_key(store: AccountingStore, company_id: str, raw_key: Optional[str]) -> bool:
    """Validate persistent BooksOS tenant key against SQLite books_sessions + books_accounts."""
    if not raw_key or not company_id:
        return False
    ensure_commercial_schema(store)
    token_hash = hashlib.sha256(raw_key.strip().encode("utf-8")).hexdigest()
    now_iso = datetime.now(timezone.utc).isoformat()
    with store._connect() as conn:
        sess = conn.execute(
            "SELECT email, expires_at FROM books_sessions WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
        if not sess or sess["expires_at"] < now_iso:
            return False
        acct = conn.execute(
            "SELECT 1 FROM books_accounts WHERE company_id = ? AND email = ?",
            (company_id, sess["email"]),
        ).fetchone()
        return acct is not None


def _resolve_state_code(gstin: str, explicit_state: str = "24") -> str:
    clean = (gstin or "").strip().upper()
    if clean:
        if not GSTIN_REGEX.match(clean):
            raise AccountingError(f"Invalid 15-character GSTIN format: {clean}")
        return clean[:2]
    return (explicit_state or "24").strip().zfill(2)[:2]


def _serialize_account(row: Any) -> Dict[str, Any]:
    d = dict(row)
    d.pop("pin_hash", None)
    try:
        d["bank_details"] = json.loads(d.pop("bank_details_json", "{}") or "{}")
    except json.JSONDecodeError:
        d["bank_details"] = {}
    return d


def register_business_workspace(
    store: AccountingStore,
    business_name: str,
    owner_name: str,
    email: str,
    pin: str,
    phone: str = "",
    gstin: str = "",
    state_code: str = "24",
    ca_partner_id: str = "",
) -> Dict[str, Any]:
    """Create a real isolated business accounting tenant and issue a session token."""
    ensure_commercial_schema(store)
    clean_name = (business_name or "").strip()
    clean_email = (email or "").strip().lower()
    if len(clean_name) < 2:
        raise AccountingError("Business name must be at least 2 characters")
    if not EMAIL_REGEX.match(clean_email):
        raise AccountingError("Enter a valid business email address")
    if not pin or len(pin.strip()) < 4:
        raise AccountingError("Workspace PIN must be at least 4 characters")

    clean_gstin = (gstin or "").strip().upper()
    resolved_state = _resolve_state_code(clean_gstin, state_code)

    with store._connect() as conn:
        existing_for_email = conn.execute(
            "SELECT company_id FROM books_accounts WHERE email = ?",
            (clean_email,),
        ).fetchall()
        if existing_for_email:
            raise AccountingError("Email already registered — please sign in or add branches from inside your workspace")

    cid = f"bk_{uuid.uuid4().hex[:10]}"
    now = datetime.now(timezone.utc)
    trial_end = (now + timedelta(days=TRIAL_DAYS)).isoformat()
    pin_hash = _hash_pin(pin.strip())

    store.ensure_company(cid, name=clean_name, gstin=clean_gstin, state_code=resolved_state)
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO books_accounts
            (company_id, business_name, owner_name, email, phone, gstin, state_code, fy_start,
             pin_hash, plan_tier, license_status, valid_until, ca_partner_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, '2026-04-01', ?, 'TRIAL', 'TRIAL_ACTIVE', ?, ?, ?)
            """,
            (
                cid,
                clean_name,
                (owner_name or clean_name).strip(),
                clean_email,
                (phone or "").strip(),
                clean_gstin,
                resolved_state,
                pin_hash,
                trial_end,
                (ca_partner_id or "").strip(),
                now.isoformat(),
            ),
        )
        acct = conn.execute("SELECT * FROM books_accounts WHERE company_id = ?", (cid,)).fetchone()

    token = _issue_session_token(store, clean_email)
    return {
        "api_key": token,
        "active_company": _serialize_account(acct),
        "companies": [_serialize_account(acct)],
    }


def login_business_workspace(store: AccountingStore, email: str, pin: str) -> Dict[str, Any]:
    """Authenticate business owner across all linked GSTIN workspaces."""
    ensure_commercial_schema(store)
    clean_email = (email or "").strip().lower()
    with store._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM books_accounts WHERE email = ? ORDER BY created_at ASC",
            (clean_email,),
        ).fetchall()
    if not rows:
        raise AccountingError("No workspace found for that email address")
    if not _verify_pin((pin or "").strip(), rows[0]["pin_hash"]):
        raise AccountingError("Invalid workspace PIN")

    token = _issue_session_token(store, clean_email)
    companies = [_serialize_account(r) for r in rows]
    return {
        "api_key": token,
        "active_company": companies[0],
        "companies": companies,
    }


def verify_workspace_pin(store: AccountingStore, company_id: str, pin: str) -> bool:
    """Verify the owner's salted PBKDF2 workspace security PIN for Privacy Lock unlock."""
    ensure_commercial_schema(store)
    clean_pin = (pin or "").strip()
    if not clean_pin:
        return False
    with store._connect() as conn:
        row = conn.execute(
            "SELECT pin_hash FROM books_accounts WHERE company_id = ?",
            (company_id,),
        ).fetchone()
    if not row:
        return False
    return _verify_pin(clean_pin, row["pin_hash"])


def change_workspace_pin(
    store: AccountingStore,
    company_id: str,
    current_pin: str,
    new_pin: str,
) -> Dict[str, Any]:
    """Allow an authenticated workspace owner to rotate their security PIN across all branches."""
    ensure_commercial_schema(store)
    clean_new = (new_pin or "").strip()
    if len(clean_new) < 4:
        raise AccountingError("New security PIN must be at least 4 characters")
    with store._connect() as conn:
        acct = conn.execute(
            "SELECT email, pin_hash FROM books_accounts WHERE company_id = ?",
            (company_id,),
        ).fetchone()
        if not acct:
            raise AccountingError("Workspace account not found")
        if not _verify_pin((current_pin or "").strip(), acct["pin_hash"]):
            raise AccountingError("Current security PIN is incorrect")
        new_hash = _hash_pin(clean_new)
        conn.execute(
            "UPDATE books_accounts SET pin_hash = ? WHERE email = ?",
            (new_hash, acct["email"]),
        )
    return {"status": "PIN_UPDATED", "company_id": company_id}


def reset_workspace_pin_admin(store: AccountingStore, email: str, new_pin: str) -> Dict[str, Any]:
    """Support-verified founder reset for locked-out merchant accounts."""
    ensure_commercial_schema(store)
    clean_email = (email or "").strip().lower()
    clean_new = (new_pin or "").strip()
    if not EMAIL_REGEX.match(clean_email):
        raise AccountingError("Enter a valid registered business email")
    if len(clean_new) < 4:
        raise AccountingError("New PIN must be at least 4 characters")
    new_hash = _hash_pin(clean_new)
    with store._connect() as conn:
        cur = conn.execute(
            "UPDATE books_accounts SET pin_hash = ? WHERE email = ?",
            (new_hash, clean_email),
        )
        if cur.rowcount == 0:
            raise AccountingError(f"No workspace found for {clean_email}")
    return {"status": "PIN_RESET_OK", "email": clean_email, "branches_updated": cur.rowcount}


def create_additional_company(
    store: AccountingStore,
    raw_session_key: str,
    business_name: str,
    gstin: str = "",
    state_code: str = "24",
) -> Dict[str, Any]:
    """Create another GSTIN company/branch for an authenticated owner (plan-enforced)."""
    ensure_commercial_schema(store)
    token_hash = hashlib.sha256((raw_session_key or "").strip().encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    with store._connect() as conn:
        sess = conn.execute("SELECT email, expires_at FROM books_sessions WHERE token_hash = ?", (token_hash,)).fetchone()
        if not sess or sess["expires_at"] < now.isoformat():
            raise AccountingError("Authentication required to create another company")
        owner_rows = conn.execute(
            "SELECT * FROM books_accounts WHERE email = ? ORDER BY created_at ASC",
            (sess["email"],),
        ).fetchall()
    if not owner_rows:
        raise AccountingError("Owner workspace not found")

    # Highest tier owned governs multi-GSTIN quota
    tier_rank = {"TRIAL": 0, "MONTHLY": 1, "STARTER": 2, "GROWTH": 3, "ENTERPRISE": 4}
    top_row = max(owner_rows, key=lambda r: tier_rank.get(r["plan_tier"], 0))
    if top_row["valid_until"] < now.isoformat():
        raise AccountingError(f"Your {top_row['plan_tier']} subscription has expired. Renew to add another GSTIN company.")
    max_allowed = PLAN_CATALOG.get(top_row["plan_tier"], PLAN_CATALOG["TRIAL"])["max_companies"]
    if len(owner_rows) >= max_allowed:
        raise AccountingError(
            f"Your {top_row['plan_tier']} license supports up to {max_allowed} GSTIN company workspace(s). Upgrade to Multi-GST Enterprise (₹30,000 Lifetime) for more GSTIN branches."
        )

    clean_name = (business_name or "").strip()
    if len(clean_name) < 2:
        raise AccountingError("Branch / business name must be at least 2 characters")
    clean_gstin = (gstin or "").strip().upper()
    resolved_state = _resolve_state_code(clean_gstin, state_code)
    cid = f"bk_{uuid.uuid4().hex[:10]}"
    store.ensure_company(cid, name=clean_name, gstin=clean_gstin, state_code=resolved_state)

    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO books_accounts
            (company_id, business_name, owner_name, email, phone, gstin, state_code, fy_start,
             pin_hash, plan_tier, license_status, valid_until, ca_partner_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, '2026-04-01', ?, ?, ?, ?, ?, ?)
            """,
            (
                cid,
                clean_name,
                top_row["owner_name"],
                top_row["email"],
                top_row["phone"],
                clean_gstin,
                resolved_state,
                top_row["pin_hash"],
                top_row["plan_tier"],
                top_row["license_status"],
                top_row["valid_until"],
                top_row["ca_partner_id"],
                now.isoformat(),
            ),
        )
        created = conn.execute("SELECT * FROM books_accounts WHERE company_id = ?", (cid,)).fetchone()
    return _serialize_account(created)


def update_business_settings(
    store: AccountingStore,
    company_id: str,
    business_name: Optional[str] = None,
    gstin: Optional[str] = None,
    upi_vpa: Optional[str] = None,
    invoice_prefix: Optional[str] = None,
    bank_details: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Update billing profile, merchant UPI VPA for invoice QRs, and bank NEFT info."""
    ensure_commercial_schema(store)
    store.ensure_company(company_id)
    clean_gstin = (gstin or "").strip().upper() if gstin is not None else None
    state_code = _resolve_state_code(clean_gstin, "24") if clean_gstin else None

    with store._connect() as conn:
        acct = conn.execute("SELECT * FROM books_accounts WHERE company_id = ?", (company_id,)).fetchone()
        if acct:
            new_name = (business_name or acct["business_name"]).strip()
            new_gstin = acct["gstin"] if clean_gstin is None else clean_gstin
            new_state = state_code or acct["state_code"]
            new_upi = acct["upi_vpa"] if upi_vpa is None else upi_vpa.strip()
            new_pref = acct["invoice_prefix"] if invoice_prefix is None else invoice_prefix.strip() or "INV/26-27/"
            new_bank = acct["bank_details_json"] if bank_details is None else json.dumps(bank_details)
            conn.execute(
                """
                UPDATE books_accounts SET business_name=?, gstin=?, state_code=?, upi_vpa=?, invoice_prefix=?, bank_details_json=?
                WHERE company_id=?
                """,
                (new_name, new_gstin, new_state, new_upi, new_pref, new_bank, company_id),
            )
            conn.execute(
                "UPDATE companies SET name=?, gstin=?, state_code=? WHERE company_id=?",
                (new_name, new_gstin, new_state, company_id),
            )
            updated = conn.execute("SELECT * FROM books_accounts WHERE company_id = ?", (company_id,)).fetchone()
            return _serialize_account(updated)

        if business_name or clean_gstin is not None:
            comp = conn.execute("SELECT * FROM companies WHERE company_id = ?", (company_id,)).fetchone()
            new_name = (business_name or comp["name"]).strip()
            new_gstin = comp["gstin"] if clean_gstin is None else clean_gstin
            new_state = state_code or comp["state_code"]
            conn.execute(
                "UPDATE companies SET name=?, gstin=?, state_code=? WHERE company_id=?",
                (new_name, new_gstin, new_state, company_id),
            )
    return {"company_id": company_id, "business_name": business_name or "", "gstin": clean_gstin or "", "upi_vpa": upi_vpa or ""}


def get_company_entitlement(store: AccountingStore, company_id: str, feature: str = "voucher") -> Tuple[bool, str]:
    """Check whether a real workspace tenant meets plan & trial limits."""
    ensure_commercial_schema(store)
    if company_id.startswith("demo_"):
        return (True, "Sandbox mode")
    with store._connect() as conn:
        acct = conn.execute("SELECT * FROM books_accounts WHERE company_id = ?", (company_id,)).fetchone()
        if not acct:
            return (True, "API partner tenant")
        plan_key = acct["plan_tier"]
        plan_meta = PLAN_CATALOG.get(plan_key, PLAN_CATALOG["TRIAL"])
        now_iso = datetime.now(timezone.utc).isoformat()
        if acct["valid_until"] < now_iso:
            if plan_key == "TRIAL":
                return (False, "Your 7-day free trial has ended. Upgrade starting at ₹500/mo, ₹5,000/yr, or ₹15,000 Lifetime to continue posting.")
            return (False, f"Your {plan_key} license has expired. Renew your plan to continue posting.")
        if plan_key == "TRIAL":
            if feature == "cloud_vault" and not plan_meta["cloud_vault_sync"]:
                return (False, "Cloud E2EE Anywhere Sync & Gmail/Drive Auto-Backup require a paid license (₹500/mo or higher).")
            if feature in {"voucher", "create_voucher"}:
                cnt = conn.execute("SELECT COUNT(*) AS c FROM vouchers WHERE company_id = ?", (company_id,)).fetchone()["c"]
                if cnt >= TRIAL_VOUCHER_LIMIT:
                    return (False, f"Trial limit of {TRIAL_VOUCHER_LIMIT} vouchers reached. Upgrade starting at ₹500/mo for unlimited vouchers.")
    return (True, "OK")


# ============================================================================
# STOCK INVENTORY & ITEMIZED GST BILLING
# ============================================================================

def upsert_stock_item(
    store: AccountingStore,
    company_id: str,
    name: str,
    hsn_code: str = "",
    gst_rate: Any = "5.00",
    base_unit: str = "Nos",
    stock_group: str = "Primary",
    selling_rate: Any = "0.00",
    purchase_rate: Any = "0.00",
    opening_qty: Any = "0",
    opening_value: Any = "0.00",
    godown: str = "Main Location",
    barcode: str = "",
) -> Dict[str, Any]:
    ensure_commercial_schema(store)
    store.ensure_company(company_id)
    clean_name = (name or "").strip()
    if not clean_name:
        raise AccountingError("Stock item name cannot be empty")
    clean_hsn = (hsn_code or "").strip()
    if clean_hsn and not HSN_REGEX.match(clean_hsn):
        raise AccountingError(f"HSN/SAC must be 4, 6, or 8 digits (got {clean_hsn})")

    rate_gst = str(to_decimal(gst_rate))
    s_rate = str(to_decimal(selling_rate))
    p_rate = str(to_decimal(purchase_rate))
    op_qty = str(to_decimal(opening_qty))
    op_val = str(to_decimal(opening_value))
    clean_barcode = (barcode or "").strip()
    now = datetime.now(timezone.utc).isoformat()

    with store._connect() as conn:
        if clean_barcode:
            dup_bc = conn.execute(
                "SELECT name FROM stock_items WHERE company_id = ? AND LOWER(barcode) = LOWER(?) AND name != ?",
                (company_id, clean_barcode, clean_name),
            ).fetchone()
            if dup_bc:
                raise AccountingError(f"Barcode {clean_barcode!r} is already assigned to '{dup_bc['name']}'")
        existing = conn.execute(
            "SELECT * FROM stock_items WHERE company_id = ? AND name = ?",
            (company_id, clean_name),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE stock_items
                SET stock_group=?, base_unit=?, hsn_code=?, gst_rate=?, opening_qty=?, opening_value=?, godown=?, selling_rate=?, purchase_rate=?, barcode=?
                WHERE company_id=? AND name=?
                """,
                (stock_group, base_unit, clean_hsn, rate_gst, op_qty, op_val, godown, s_rate, p_rate, clean_barcode, company_id, clean_name),
            )
        else:
            conn.execute(
                """
                INSERT INTO stock_items
                (company_id, name, stock_group, base_unit, hsn_code, gst_rate, opening_qty, opening_value, godown, selling_rate, purchase_rate, barcode, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (company_id, clean_name, stock_group, base_unit, clean_hsn, rate_gst, op_qty, op_val, godown, s_rate, p_rate, clean_barcode, now),
            )
        row = conn.execute(
            "SELECT * FROM stock_items WHERE company_id = ? AND name = ?",
            (company_id, clean_name),
        ).fetchone()
    return dict(row)


def list_stock_items_live(store: AccountingStore, company_id: str) -> List[Dict[str, Any]]:
    """Return stock items with real-time Closing Quantity calculated from movements."""
    ensure_commercial_schema(store)
    store.ensure_company(company_id)
    with store._connect() as conn:
        items = conn.execute("SELECT * FROM stock_items WHERE company_id = ? ORDER BY name ASC", (company_id,)).fetchall()
        movs = conn.execute(
            """
            SELECT m.item_name, m.direction, m.qty
            FROM stock_movements m
            JOIN vouchers v ON v.voucher_id = m.voucher_id
            WHERE m.company_id = ? AND v.status = 'POSTED'
            """,
            (company_id,),
        ).fetchall()

    net_delta: Dict[str, Decimal] = {}
    for m in movs:
        q = to_decimal(m["qty"])
        net_delta[m["item_name"]] = net_delta.get(m["item_name"], ZERO) + (q if m["direction"] == "IN" else -q)

    out = []
    for it in items:
        d = dict(it)
        closing = (to_decimal(d["opening_qty"]) + net_delta.get(d["name"], ZERO)).quantize(TWOPLACES)
        d["closing_qty"] = str(closing)
        out.append(d)
    return out


def post_itemized_voucher(
    store: AccountingStore,
    company_id: str,
    voucher_type: str,
    party_name: str,
    items: List[Dict[str, Any]],
    voucher_date: Optional[str] = None,
    voucher_no: Optional[str] = None,
    party_gstin: str = "",
    party_state_code: Optional[str] = None,
    narration: str = "",
    actor: str = "accountant",
    extra_charges: Any = "0.00",
    extra_charges_label: str = "Shipping & Packing Charges",
    auto_round_off: bool = False,
) -> Dict[str, Any]:
    """Post an itemized Sales/Purchase invoice updating stock movements & double-entry ledger atomically."""
    ensure_commercial_schema(store)
    allowed, reason = get_company_entitlement(store, company_id, "voucher")
    if not allowed:
        raise AccountingError(reason)

    v_type = (voucher_type or "SALES").upper().strip()
    if v_type not in {"SALES", "PURCHASE", "CREDIT_NOTE", "DEBIT_NOTE"}:
        raise AccountingError("Itemized billing supports SALES, PURCHASE, CREDIT_NOTE, or DEBIT_NOTE vouchers")
    clean_party = (party_name or "").strip()
    if not clean_party:
        raise AccountingError("Customer / Supplier ledger name is required")
    if not items:
        raise AccountingError("At least 1 invoice line item is required")

    with store._connect() as conn:
        comp = conn.execute("SELECT state_code FROM companies WHERE company_id = ?", (company_id,)).fetchone()
        comp_state = comp["state_code"] if comp else "24"

    total_taxable = ZERO
    total_cgst = ZERO
    total_sgst = ZERO
    total_igst = ZERO
    computed_lines: List[Dict[str, Any]] = []

    for line in items:
        i_name = str(line.get("item_name") or "").strip()
        if not i_name:
            raise AccountingError("Item name missing in invoice row")
        qty = to_decimal(line.get("qty", 1))
        rate = to_decimal(line.get("rate", 0))
        disc_pct = to_decimal(line.get("discount_pct", 0))
        if disc_pct < ZERO or disc_pct > Decimal("100.00"):
            raise AccountingError(f"Discount % must be between 0 and 100 for {i_name}")
        if qty <= ZERO or rate <= ZERO:
            raise AccountingError(f"Qty and Rate must be positive for item {i_name}")
        gross_line = (qty * rate).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
        taxable = (gross_line * (Decimal("100.00") - disc_pct) / Decimal("100.00")).quantize(
            TWOPLACES, rounding=ROUND_HALF_UP
        )
        gst_pct = to_decimal(line.get("gst_rate", 5))
        gst = compute_gst_breakdown(
            taxable_amount=taxable,
            gst_rate_pct=gst_pct,
            company_state_code=comp_state,
            party_gstin=party_gstin,
            party_state_code=party_state_code,
        )
        cg = to_decimal(gst["cgst"])
        sg = to_decimal(gst["sgst"])
        ig = to_decimal(gst["igst"])
        total_taxable += taxable
        total_cgst += cg
        total_sgst += sg
        total_igst += ig
        computed_lines.append(
            {
                "item_name": i_name,
                "hsn_code": str(line.get("hsn_code") or "").strip(),
                "qty": str(qty),
                "unit": str(line.get("unit") or "Nos").strip() or "Nos",
                "rate": str(rate),
                "discount_pct": str(disc_pct),
                "taxable_value": str(taxable),
                "gst_rate": str(gst_pct),
                "cgst": str(cg),
                "sgst": str(sg),
                "igst": str(ig),
                "line_total": gst["gross_total"],
            }
        )

    extra_amt = max(ZERO, to_decimal(extra_charges or 0))
    extra_label = (extra_charges_label or "Shipping & Packing Charges").strip()[:64] or "Shipping & Packing Charges"
    raw_gross = (total_taxable + total_cgst + total_sgst + total_igst + extra_amt).quantize(
        TWOPLACES, rounding=ROUND_HALF_UP
    )
    if auto_round_off:
        grand_total = raw_gross.quantize(Decimal("1"), rounding=ROUND_HALF_UP).quantize(TWOPLACES)
    else:
        grand_total = raw_gross
    round_diff = (grand_total - raw_gross).quantize(TWOPLACES, rounding=ROUND_HALF_UP)
    vno_final = (voucher_no or "").strip() or f"INV-{uuid.uuid4().hex[:6].upper()}"

    is_sales_side = v_type in {"SALES", "CREDIT_NOTE"}
    party_group = "Sundry Debtors" if is_sales_side else "Sundry Creditors"
    base_ledger = "Sales GST" if is_sales_side else "Purchase GST"
    tax_suffix = "Output" if is_sales_side else "Input"
    party_dr_cr = "DR" if v_type in {"SALES", "DEBIT_NOTE"} else "CR"
    goods_dr_cr = "CR" if party_dr_cr == "DR" else "DR"
    direction = "OUT" if v_type in {"SALES", "DEBIT_NOTE"} else "IN"

    needed_ledgers: List[Tuple[str, str, str]] = [(clean_party, party_group, party_gstin)]
    if extra_amt > ZERO:
        needed_ledgers.append((extra_label, "Direct Incomes" if is_sales_side else "Direct Expenses", ""))
    if round_diff != ZERO:
        needed_ledgers.append(("Round Off", "Indirect Expenses", ""))

    with store._connect() as conn:
        for lname, _grp, _gst in needed_ledgers:
            exists = conn.execute(
                "SELECT 1 FROM ledgers WHERE company_id = ? AND name = ?",
                (company_id, lname),
            ).fetchone()
            if not exists:
                conn.execute(
                    "INSERT INTO ledgers (company_id, name, parent_group, nature, gstin, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        company_id,
                        lname,
                        _grp,
                        "INCOME" if "Incomes" in _grp else ("EXPENSE" if "Expenses" in _grp else ("ASSET" if _grp == "Sundry Debtors" else "LIABILITY")),
                        _gst,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )

    entries: List[Dict[str, str]] = [
        {"ledger_name": clean_party, "dr_cr": party_dr_cr, "amount": str(grand_total), "bill_ref": vno_final},
    ]
    if total_taxable > ZERO:
        entries.append({"ledger_name": base_ledger, "dr_cr": goods_dr_cr, "amount": str(total_taxable)})
    for tax_label, tax_amt in (("IGST", total_igst), ("CGST", total_cgst), ("SGST", total_sgst)):
        if tax_amt > ZERO:
            entries.append({"ledger_name": f"{tax_label} {tax_suffix}", "dr_cr": goods_dr_cr, "amount": str(tax_amt)})
    if extra_amt > ZERO:
        entries.append({"ledger_name": extra_label, "dr_cr": goods_dr_cr, "amount": str(extra_amt)})
    if round_diff != ZERO:
        entries.append(
            {
                "ledger_name": "Round Off",
                "dr_cr": goods_dr_cr if round_diff > ZERO else party_dr_cr,
                "amount": str(abs(round_diff)),
            }
        )

    voucher = store.post_voucher(
        company_id=company_id,
        voucher_type=v_type,
        voucher_date=voucher_date,
        voucher_no=vno_final,
        narration=narration or f"Itemized {v_type} ({len(computed_lines)} items)",
        party_gstin=party_gstin,
        entries=entries,
        actor=actor,
    )

    now = datetime.now(timezone.utc).isoformat()
    with store._connect() as conn:
        for cl in computed_lines:
            conn.execute(
                """
                INSERT INTO invoice_items
                (voucher_id, company_id, item_name, hsn_code, qty, unit, rate, discount_pct, taxable_value, gst_rate, cgst, sgst, igst, line_total)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    voucher["voucher_id"],
                    company_id,
                    cl["item_name"],
                    cl["hsn_code"],
                    cl["qty"],
                    cl["unit"],
                    cl["rate"],
                    cl["discount_pct"],
                    cl["taxable_value"],
                    cl["gst_rate"],
                    cl["cgst"],
                    cl["sgst"],
                    cl["igst"],
                    cl["line_total"],
                ),
            )
            conn.execute(
                """
                INSERT INTO stock_movements
                (company_id, voucher_id, item_name, direction, qty, unit, rate, taxable_value, gst_rate, hsn_code, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    company_id,
                    voucher["voucher_id"],
                    cl["item_name"],
                    direction,
                    cl["qty"],
                    cl["unit"],
                    cl["rate"],
                    cl["taxable_value"],
                    cl["gst_rate"],
                    cl["hsn_code"],
                    now,
                ),
            )
    voucher["items"] = computed_lines
    voucher["extra_charges"] = str(extra_amt)
    voucher["round_off"] = str(round_diff)
    voucher["grand_total"] = str(grand_total)
    return voucher


def _two_digit_words(n: int) -> str:
    ones = [
        "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
        "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen",
    ]
    tens = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]
    if n < 20:
        return ones[n]
    return (tens[n // 10] + (" " + ones[n % 10] if n % 10 else "")).strip()


def _inr_to_words(amount: Any) -> str:
    val = to_decimal(amount)
    rupees = int(val)
    paise = int(((val - Decimal(rupees)) * 100).quantize(Decimal("1")))
    if rupees == 0:
        words = "Zero"
    else:
        parts: List[str] = []
        crore = rupees // 10_000_000
        rupees %= 10_000_000
        lakh = rupees // 100_000
        rupees %= 100_000
        thousand = rupees // 1000
        rupees %= 1000
        hundred = rupees // 100
        rest = rupees % 100
        if crore:
            parts.append(f"{_two_digit_words(crore)} Crore")
        if lakh:
            parts.append(f"{_two_digit_words(lakh)} Lakh")
        if thousand:
            parts.append(f"{_two_digit_words(thousand)} Thousand")
        if hundred:
            parts.append(f"{_two_digit_words(hundred)} Hundred")
        if rest:
            parts.append(_two_digit_words(rest))
        words = " ".join(parts)
    if paise > 0:
        return f"INR {words} and {_two_digit_words(paise)} Paise Only"
    return f"INR {words} Only"


def get_printable_invoice_payload(store: AccountingStore, company_id: str, voucher_id: str) -> Dict[str, Any]:
    """Assemble full A4 GST Tax Invoice DTO + scannable merchant UPI payment URI."""
    ensure_commercial_schema(store)
    with store._connect() as conn:
        comp = conn.execute("SELECT * FROM companies WHERE company_id = ?", (company_id,)).fetchone()
        if not comp:
            raise AccountingError(f"Company not found: {company_id}")
        acct = conn.execute("SELECT * FROM books_accounts WHERE company_id = ?", (company_id,)).fetchone()
        vch = conn.execute(
            "SELECT * FROM vouchers WHERE company_id = ? AND voucher_id = ?",
            (company_id, voucher_id),
        ).fetchone()
        if not vch:
            raise AccountingError(f"Voucher not found: {voucher_id}")
        entries = conn.execute(
            "SELECT * FROM voucher_entries WHERE voucher_id = ?",
            (voucher_id,),
        ).fetchall()
        inv_items = conn.execute(
            "SELECT * FROM invoice_items WHERE voucher_id = ?",
            (voucher_id,),
        ).fetchall()
        irn_row = conn.execute(
            "SELECT irn, ack_no, ack_dt, ewb_no FROM einvoices WHERE company_id = ? AND (voucher_id = ? OR doc_no = ?) AND status = 'ACTIVE' LIMIT 1",
            (company_id, voucher_id, vch["voucher_no"]),
        ).fetchone()

        # Identify party ledger (single batch query instead of N per-entry lookups)
        party_name = entries[0]["ledger_name"] if entries else "Customer"
        party_gstin = vch["party_gstin"] or ""
        party_phone = ""
        party_bill_amount = ZERO
        led_names = sorted({e["ledger_name"] for e in entries if e["ledger_name"]})
        led_lookup: Dict[str, Any] = {}
        if led_names:
            ph = ",".join("?" for _ in led_names)
            for lr in conn.execute(
                f"SELECT name, parent_group, gstin, phone FROM ledgers WHERE company_id = ? AND name IN ({ph})",
                [company_id, *led_names],
            ).fetchall():
                led_lookup[lr["name"]] = lr
        for e in entries:
            led = led_lookup.get(e["ledger_name"])
            if led and led["parent_group"] in {"Sundry Debtors", "Sundry Creditors"}:
                party_name = led["name"]
                party_gstin = party_gstin or led["gstin"]
                party_phone = led["phone"] or ""
                party_bill_amount = to_decimal(e["amount"])
                break

    seller_name = acct["business_name"] if acct else comp["name"]
    seller_gstin = acct["gstin"] if acct else comp["gstin"]
    seller_state = acct["state_code"] if acct else comp["state_code"]
    upi_vpa = acct["upi_vpa"] if acct else ""
    bank_details = json.loads(acct["bank_details_json"] or "{}") if acct else {}

    line_items = [dict(x) for x in inv_items]
    if not line_items:
        # Synthesize line item breakdown from ledger voucher entries
        taxable = ZERO
        cgst = ZERO
        sgst = ZERO
        igst = ZERO
        for e in entries:
            ln = e["ledger_name"].lower()
            amt = to_decimal(e["amount"])
            if "cgst" in ln:
                cgst += amt
            elif "sgst" in ln:
                sgst += amt
            elif "igst" in ln:
                igst += amt
            elif "sales" in ln or "purchase" in ln:
                taxable += amt
        if taxable == ZERO:
            taxable = to_decimal(vch["total_amount"])
        rate_guess = "0.00"
        if taxable > ZERO and (cgst + sgst + igst) > ZERO:
            rate_guess = str(((cgst + sgst + igst) * Decimal("100") / taxable).quantize(TWOPLACES))
        line_items = [
            {
                "item_name": vch["narration"] or f"{vch['voucher_type']} Supply",
                "hsn_code": "5407",
                "qty": "1.00",
                "unit": "Lot",
                "rate": str(taxable),
                "taxable_value": str(taxable),
                "gst_rate": rate_guess,
                "cgst": str(cgst),
                "sgst": str(sgst),
                "igst": str(igst),
                "line_total": vch["total_amount"],
            }
        ]

    total_taxable = sum((to_decimal(x["taxable_value"]) for x in line_items), ZERO)
    total_cgst = sum((to_decimal(x["cgst"]) for x in line_items), ZERO)
    total_sgst = sum((to_decimal(x["sgst"]) for x in line_items), ZERO)
    total_igst = sum((to_decimal(x["igst"]) for x in line_items), ZERO)
    goods_side_drcr = "CR" if vch["voucher_type"] in {"SALES", "DEBIT_NOTE"} else "DR"
    extra_charges = ZERO
    extra_charges_label = ""
    round_off = ZERO
    for e in entries:
        lname_low = str(e["ledger_name"] or "").lower()
        amt_d = to_decimal(e["amount"])
        if lname_low == "round off":
            round_off += amt_d if e["dr_cr"] == goods_side_drcr else -amt_d
        elif "shipping" in lname_low or "packing" in lname_low or "freight" in lname_low:
            if e["dr_cr"] == goods_side_drcr:
                extra_charges += amt_d
                extra_charges_label = e["ledger_name"]
    grand_total = party_bill_amount if party_bill_amount > ZERO else to_decimal(vch["total_amount"])

    upi_uri = ""
    if upi_vpa:
        params = urllib.parse.urlencode(
            {
                "pa": upi_vpa,
                "pn": seller_name[:35],
                "am": f"{grand_total:.2f}",
                "cu": "INR",
                "tn": f"Inv {vch['voucher_no']}",
            }
        )
        upi_uri = f"upi://pay?{params}"

    doc_titles = {
        "SALES": "TAX INVOICE",
        "PURCHASE": "PURCHASE BILL",
        "CREDIT_NOTE": "CREDIT NOTE (GST RETURN)",
        "DEBIT_NOTE": "DEBIT NOTE",
    }
    return {
        "document_title": doc_titles.get(vch["voucher_type"], f"{vch['voucher_type']} VOUCHER"),
        "voucher_id": vch["voucher_id"],
        "voucher_no": vch["voucher_no"],
        "voucher_date": vch["voucher_date"],
        "seller": {
            "name": seller_name,
            "gstin": seller_gstin,
            "state_code": seller_state,
            "upi_vpa": upi_vpa,
            "bank_details": bank_details,
            "address": bank_details.get("address", ""),
            "phone": bank_details.get("phone", ""),
            "email": bank_details.get("email", ""),
            "terms": bank_details.get("terms", ""),
            "invoice_theme": bank_details.get("invoice_theme", "classic"),
            "logo_data_url": bank_details.get("logo_data_url", ""),
            "signature_data_url": bank_details.get("signature_data_url", ""),
        },
        "buyer": {
            "name": party_name,
            "gstin": party_gstin,
            "phone": party_phone,
        },
        "einvoice": dict(irn_row) if irn_row else None,
        "items": line_items,
        "totals": {
            "taxable_value": str(total_taxable),
            "cgst": str(total_cgst),
            "sgst": str(total_sgst),
            "igst": str(total_igst),
            "extra_charges": str(extra_charges),
            "extra_charges_label": extra_charges_label or "Shipping & Packing Charges",
            "round_off": str(round_off),
            "grand_total": str(grand_total),
            "amount_in_words": _inr_to_words(grand_total),
        },
        "upi_uri": upi_uri,
        "narration": vch["narration"],
    }


def get_party_statement(store: AccountingStore, company_id: str, ledger_name: str) -> Dict[str, Any]:
    """Compute chronological Party Khata Ledger Statement with running balance."""
    store.ensure_company(company_id)
    with store._connect() as conn:
        led = conn.execute(
            "SELECT * FROM ledgers WHERE company_id = ? AND name = ?",
            (company_id, ledger_name),
        ).fetchone()
        if not led:
            raise AccountingError(f"Ledger not found: {ledger_name}")
        rows = conn.execute(
            """
            SELECT v.voucher_id, v.voucher_date, v.voucher_type, v.voucher_no, v.narration,
                   ve.dr_cr, ve.amount, ve.bill_ref
            FROM voucher_entries ve
            JOIN vouchers v ON v.voucher_id = ve.voucher_id
            WHERE ve.company_id = ? AND ve.ledger_name = ? AND v.status = 'POSTED'
            ORDER BY v.voucher_date ASC, v.created_at ASC
            """,
            (company_id, ledger_name),
        ).fetchall()

    op_amt = to_decimal(led["opening_balance"])
    running = op_amt if led["opening_dr_cr"] == "DR" else -op_amt
    txns: List[Dict[str, Any]] = []
    tot_dr = op_amt if led["opening_dr_cr"] == "DR" else ZERO
    tot_cr = op_amt if led["opening_dr_cr"] == "CR" else ZERO

    for r in rows:
        amt = to_decimal(r["amount"])
        if r["dr_cr"] == "DR":
            running += amt
            tot_dr += amt
        else:
            running -= amt
            tot_cr += amt
        txns.append(
            {
                "voucher_id": r["voucher_id"],
                "date": r["voucher_date"],
                "voucher_type": r["voucher_type"],
                "voucher_no": r["voucher_no"],
                "narration": r["narration"],
                "bill_ref": r["bill_ref"],
                "debit": str(amt) if r["dr_cr"] == "DR" else "0.00",
                "credit": str(amt) if r["dr_cr"] == "CR" else "0.00",
                "running_balance": str(abs(running)),
                "balance_side": "Dr" if running >= ZERO else "Cr",
            }
        )

    return {
        "company_id": company_id,
        "ledger": dict(led),
        "opening_balance": str(op_amt),
        "opening_side": led["opening_dr_cr"],
        "total_debit": str(tot_dr),
        "total_credit": str(tot_cr),
        "closing_balance": str(abs(running)),
        "closing_side": "Dr" if running >= ZERO else "Cr",
        "transactions": txns,
    }


def get_company_bootstrap(store: AccountingStore, company_id: str) -> Dict[str, Any]:
    """Return full authenticated company state in a single HTTP round-trip."""
    ensure_commercial_schema(store)
    comp = store.ensure_company(company_id)
    with store._connect() as conn:
        acct = conn.execute("SELECT * FROM books_accounts WHERE company_id = ?", (company_id,)).fetchone()
    license_info = _serialize_account(acct) if acct else {
        "company_id": company_id,
        "business_name": comp["name"],
        "gstin": comp["gstin"],
        "state_code": comp["state_code"],
        "plan_tier": "SANDBOX" if company_id.startswith("demo_") else "GROWTH",
        "license_status": "SANDBOX_ACTIVE" if company_id.startswith("demo_") else "API_ACTIVE",
        "valid_until": "",
        "upi_vpa": "",
        "invoice_prefix": "INV/26-27/",
        "bank_details": {},
    }
    summary = store.get_financial_summary(company_id)
    vouchers = store.get_vouchers(company_id)
    stock_items = list_stock_items_live(store, company_id)
    einvoices = list_einvoices(store, company_id)
    ledgers = store.get_ledgers(company_id)
    return {
        "company": comp,
        "license": license_info,
        "plans": PLAN_CATALOG,
        "ledgers": ledgers,
        "stock_items": stock_items,
        "vouchers": vouchers,
        "einvoices": einvoices,
        "summary": summary,
    }


# ============================================================================
# MANUAL UPI / BANK NEFT CHECKOUT + 1-CLICK ADMIN KEY ACTIVATION
# ============================================================================

def _founder_payment_rails() -> Dict[str, Any]:
    cfg = get_settings()
    upi_vpa = (os.getenv("FOUNDER_UPI_VPA") or cfg.founder_upi_vpa or "").strip()
    upi_name = (os.getenv("FOUNDER_UPI_NAME") or cfg.founder_upi_name or "Algorise BooksOS").strip()
    bank_name = (os.getenv("FOUNDER_BANK_NAME") or cfg.founder_bank_name or "").strip()
    bank_ac = (os.getenv("FOUNDER_BANK_ACCOUNT") or cfg.founder_bank_account or "").strip()
    bank_ifsc = (os.getenv("FOUNDER_BANK_IFSC") or cfg.founder_bank_ifsc or "").strip()
    return {
        "upi_configured": bool(upi_vpa),
        "upi_vpa": upi_vpa,
        "upi_name": upi_name,
        "bank_configured": bool(bank_name and bank_ac and bank_ifsc),
        "bank_name": bank_name,
        "bank_account": bank_ac,
        "bank_ifsc": bank_ifsc,
    }


def create_license_order(
    store: AccountingStore,
    company_id: str,
    plan_tier: str,
    payment_method: str = "UPI_MANUAL",
    ca_partner_id: str = "",
) -> Dict[str, Any]:
    """Create a pending annual GSTIN license order with exact UPI/NEFT coordinates."""
    ensure_commercial_schema(store)
    comp = store.ensure_company(company_id)
    tier = (plan_tier or "GROWTH").upper().strip()
    if tier not in PLAN_FEES_INR:
        raise AccountingError(f"Select a valid paid tier: MONTHLY, STARTER, GROWTH, or ENTERPRISE (got {tier})")
    amount = PLAN_FEES_INR[tier]

    with store._connect() as conn:
        acct = conn.execute("SELECT * FROM books_accounts WHERE company_id = ?", (company_id,)).fetchone()
    bname = acct["business_name"] if acct else comp["name"]
    email = acct["email"] if acct else f"{company_id}@algorise.local"
    phone = acct["phone"] if acct else ""
    gstin = acct["gstin"] if acct else comp["gstin"]
    ca_code = (ca_partner_id or (acct["ca_partner_id"] if acct else "")).strip()
    if ca_code.lower().startswith(("demo_", "bk_")) or ca_code == company_id:
        ca_code = ""
    commission = (amount * Decimal("0.25")).quantize(TWOPLACES) if ca_code else ZERO

    order_id = f"BK-ORD-{uuid.uuid4().hex[:8].upper()}"
    rails = _founder_payment_rails()
    upi_uri = ""
    if rails["upi_configured"]:
        params = urllib.parse.urlencode(
            {
                "pa": rails["upi_vpa"],
                "pn": rails["upi_name"],
                "am": f"{amount:.2f}",
                "cu": "INR",
                "tn": f"BooksOS {order_id}",
            }
        )
        upi_uri = f"upi://pay?{params}"

    now = datetime.now(timezone.utc).isoformat()
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO books_orders
            (order_id, company_id, business_name, email, phone, gstin, plan_tier, amount_inr, currency,
             payment_method, status, ca_partner_id, ca_commission_inr, upi_uri, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'INR', ?, 'AWAITING_PAYMENT', ?, ?, ?, ?)
            """,
            (
                order_id,
                company_id,
                bname,
                email,
                phone,
                gstin,
                tier,
                str(amount),
                (payment_method or "UPI_MANUAL").upper().strip(),
                ca_code,
                str(commission),
                upi_uri,
                now,
            ),
        )
        order = dict(conn.execute("SELECT * FROM books_orders WHERE order_id = ?", (order_id,)).fetchone())

    order["payment_rails"] = rails
    return order


def submit_payment_utr(
    store: AccountingStore,
    company_id: str,
    order_id: str,
    utr_reference: str,
    payer_upi: str = "",
) -> Dict[str, Any]:
    """Attach customer's 12-digit UPI UTR / Bank NEFT ref and notify Founder desk."""
    ensure_commercial_schema(store)
    clean_utr = re.sub(r"\s+", "", (utr_reference or "").strip()).upper()
    if len(clean_utr) < 6:
        raise AccountingError("Enter a valid UPI UTR / Bank reference number (minimum 6 characters)")

    with store._connect() as conn:
        row = conn.execute(
            "SELECT * FROM books_orders WHERE order_id = ? AND company_id = ?",
            (order_id, company_id),
        ).fetchone()
        if not row:
            raise AccountingError(f"Order not found: {order_id}")
        if row["status"] == "ACTIVATED":
            raise AccountingError("This order is already activated")
        dup_utr = conn.execute(
            "SELECT order_id FROM books_orders WHERE utr_reference = ? AND order_id != ?",
            (clean_utr, order_id),
        ).fetchone()
        if dup_utr:
            raise AccountingError(f"UTR reference {clean_utr} has already been submitted on order {dup_utr['order_id']}")
        conn.execute(
            "UPDATE books_orders SET utr_reference=?, payer_upi=?, status='UTR_SUBMITTED' WHERE order_id=?",
            (clean_utr, (payer_upi or "").strip(), order_id),
        )
        updated = dict(conn.execute("SELECT * FROM books_orders WHERE order_id = ?", (order_id,)).fetchone())

    try:
        if not os.getenv("PYTEST_CURRENT_TEST") or os.getenv("ALLOW_TELEGRAM_IN_TESTS") == "1":
            cfg = get_settings()
            tg = AlgoriseTelegramService(token=(os.getenv("TELEGRAM_BOT_TOKEN") or cfg.telegram_bot_token or None))
            chat_id = (os.getenv("TELEGRAM_CHAT_ID") or cfg.telegram_chat_id or "").strip()
            if tg.configured and chat_id:
                tg.send_message(
                    chat_id,
                    (
                        "💰 <b>BooksOS UTR Received!</b>\n"
                        f"Order: <code>{html.escape(order_id)}</code>\n"
                        f"Business: {html.escape(str(updated['business_name']))} ({html.escape(str(updated.get('gstin') or 'Unregistered'))})\n"
                        f"Email: {html.escape(str(updated['email']))} | Phone: {html.escape(str(updated.get('phone') or '-'))}\n"
                        f"Plan: {html.escape(str(updated['plan_tier']))} (₹{html.escape(str(updated['amount_inr']))})\n"
                        f"UTR: <code>{html.escape(clean_utr)}</code>\n"
                        "Activate via: /algorise-accounting/billing-admin.html"
                    ),
                )
    except Exception:
        pass

    return updated


def list_company_orders(store: AccountingStore, company_id: str) -> List[Dict[str, Any]]:
    ensure_commercial_schema(store)
    with store._connect() as conn:
        rows = conn.execute(
            """
            SELECT o.*,
                   (SELECT MAX(a.valid_until) FROM books_accounts a WHERE a.company_id = o.company_id) AS license_valid_until
            FROM books_orders o
            WHERE o.company_id = ?
            ORDER BY o.created_at DESC
            """,
            (company_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def list_admin_orders(store: AccountingStore, status_filter: Optional[str] = None) -> Dict[str, Any]:
    ensure_commercial_schema(store)
    base_select = """
        SELECT o.*,
               (SELECT MAX(a.valid_until) FROM books_accounts a WHERE a.company_id = o.company_id) AS license_valid_until
        FROM books_orders o
    """
    with store._connect() as conn:
        if status_filter:
            rows = conn.execute(
                base_select + " WHERE o.status = ? ORDER BY o.created_at DESC",
                (status_filter.upper().strip(),),
            ).fetchall()
        else:
            rows = conn.execute(base_select + " ORDER BY o.created_at DESC LIMIT 200").fetchall()
        paid_rows = conn.execute("SELECT amount_inr, ca_commission_inr FROM books_orders WHERE status = 'ACTIVATED'").fetchall()

    activated_arr = sum((to_decimal(r["amount_inr"]) for r in paid_rows), ZERO)
    ca_payable = sum((to_decimal(r["ca_commission_inr"]) for r in paid_rows), ZERO)
    return {
        "summary": {
            "total_orders": len(rows),
            "activated_arr_inr": str(activated_arr),
            "ca_commission_payable_inr": str(ca_payable),
            "net_founder_revenue_inr": str((activated_arr - ca_payable).quantize(TWOPLACES)),
        },
        "orders": [dict(r) for r in rows],
    }


def activate_license_order(
    store: AccountingStore,
    order_id: str,
    actor: str = "founder_admin",
    ca_id_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Activate customer's annual license, upgrade all owner branches, & credit CA rev-share."""
    ensure_commercial_schema(store)
    now = datetime.now(timezone.utc)
    default_valid = (now + timedelta(days=365)).isoformat()

    with store._connect() as conn:
        ord_row = conn.execute("SELECT * FROM books_orders WHERE order_id = ?", (order_id,)).fetchone()
        if not ord_row:
            raise AccountingError(f"Order not found: {order_id}")
        if ord_row["status"] == "ACTIVATED":
            acct_cur = conn.execute("SELECT valid_until FROM books_accounts WHERE company_id = ?", (ord_row["company_id"],)).fetchone()
            return {
                "status": "ALREADY_ACTIVATED",
                "order": dict(ord_row),
                "valid_until": acct_cur["valid_until"] if acct_cur else default_valid,
            }
        cid = ord_row["company_id"]
        tier = ord_row["plan_tier"]
        ca_code = (ca_id_override or ord_row["ca_partner_id"] or "").strip()
        if ca_code.lower().startswith(("demo_", "bk_")) or ca_code == cid:
            ca_code = ""

        dur_days = int((PLAN_CATALOG.get(tier) or {}).get("duration_days") or 365)
        acct = conn.execute("SELECT email, plan_tier, valid_until FROM books_accounts WHERE company_id = ?", (cid,)).fetchone()
        base_dt = now
        if acct and acct["plan_tier"] in PLAN_FEES_INR and acct["valid_until"]:
            try:
                cur_vu = datetime.fromisoformat(acct["valid_until"])
                if cur_vu > now:
                    base_dt = cur_vu
            except ValueError:
                pass
        valid_until = (base_dt + timedelta(days=dur_days)).isoformat()

        conn.execute(
            "UPDATE books_orders SET status='ACTIVATED', activated_at=?, activated_by=? WHERE order_id=?",
            (now.isoformat(), actor, order_id),
        )
        if acct:
            conn.execute(
                "UPDATE books_accounts SET plan_tier=?, license_status='PAID_ACTIVE', valid_until=?, ca_partner_id=? WHERE email=?",
                (tier, valid_until, ca_code, acct["email"]),
            )
        updated_order = dict(conn.execute("SELECT * FROM books_orders WHERE order_id = ?", (order_id,)).fetchone())

    if ca_code:
        try:
            register_ca_firm_and_link_client(
                store=store,
                ca_id=ca_code,
                firm_name=f"CA Partner ({ca_code})",
                company_id=cid,
                company_name=ord_row["business_name"],
                company_gstin=ord_row["gstin"] or "24AABCA1234F1Z5",
                plan_tier=tier,
            )
        except Exception:
            pass

    return {
        "status": "LICENSE_ACTIVATED",
        "order": updated_order,
        "valid_until": valid_until,
    }


def generate_gstr1_gstr3b_json(store: AccountingStore, company_id: str) -> Dict[str, Any]:
    """Generate GST-portal-ready GSTR-1 (B2B/B2CS/CDNR/HSN) & GSTR-3B return payload."""
    ensure_commercial_schema(store)
    comp = store.ensure_company(company_id)
    with store._connect() as conn:
        acct = conn.execute("SELECT gstin, state_code, business_name FROM books_accounts WHERE company_id = ?", (company_id,)).fetchone()
        ledgers = {
            r["name"]: dict(r)
            for r in conn.execute("SELECT name, gstin, parent_group FROM ledgers WHERE company_id = ?", (company_id,)).fetchall()
        }
        item_rows = conn.execute("SELECT * FROM invoice_items WHERE company_id = ?", (company_id,)).fetchall()

    seller_gstin = (acct["gstin"] if acct else comp.get("gstin")) or ""
    seller_state = (acct["state_code"] if acct else comp.get("state_code")) or "24"
    vouchers = store.get_vouchers(company_id, include_cancelled=False)

    b2b_map: Dict[str, List[Dict[str, Any]]] = {}
    cdnr_map: Dict[str, List[Dict[str, Any]]] = {}
    b2cs_taxable = ZERO
    b2cs_cgst = ZERO
    b2cs_sgst = ZERO
    b2cs_igst = ZERO

    out_taxable = ZERO
    out_cgst = ZERO
    out_sgst = ZERO
    out_igst = ZERO
    in_cgst = ZERO
    in_sgst = ZERO
    in_igst = ZERO

    for v in vouchers:
        vt = v["voucher_type"]
        if vt not in {"SALES", "CREDIT_NOTE", "PURCHASE", "DEBIT_NOTE"}:
            continue
        taxable = ZERO
        cg = ZERO
        sg = ZERO
        ig = ZERO
        party_gstin = v.get("party_gstin") or ""
        party_name = ""
        for e in v["entries"]:
            ln = e["ledger_name"].lower()
            amt = to_decimal(e["amount"])
            if "cgst" in ln:
                cg += amt
            elif "sgst" in ln:
                sg += amt
            elif "igst" in ln:
                ig += amt
            elif "sales" in ln or "purchase" in ln:
                taxable += amt
            else:
                party_name = e["ledger_name"]
                if not party_gstin and party_name in ledgers:
                    party_gstin = ledgers[party_name].get("gstin", "") or ""
        if vt == "SALES":
            out_taxable += taxable
            out_cgst += cg
            out_sgst += sg
            out_igst += ig
            doc = {"inum": v["voucher_no"], "idt": v["voucher_date"], "val": str(to_decimal(v["total_amount"])), "txval": str(taxable), "camt": str(cg), "samt": str(sg), "iamt": str(ig)}
            if GSTIN_REGEX.match(party_gstin):
                b2b_map.setdefault(party_gstin, []).append(doc)
            else:
                b2cs_taxable += taxable
                b2cs_cgst += cg
                b2cs_sgst += sg
                b2cs_igst += ig
        elif vt == "CREDIT_NOTE":
            out_taxable -= taxable
            out_cgst -= cg
            out_sgst -= sg
            out_igst -= ig
            if GSTIN_REGEX.match(party_gstin):
                cdnr_map.setdefault(party_gstin, []).append({"nt_num": v["voucher_no"], "nt_dt": v["voucher_date"], "ntty": "C", "val": str(to_decimal(v["total_amount"])), "txval": str(taxable), "camt": str(cg), "samt": str(sg), "iamt": str(ig)})
        elif vt == "PURCHASE":
            in_cgst += cg
            in_sgst += sg
            in_igst += ig
        elif vt == "DEBIT_NOTE":
            in_cgst -= cg
            in_sgst -= sg
            in_igst -= ig

    hsn_agg: Dict[str, Dict[str, Any]] = {}
    for ir in item_rows:
        hsn = ir["hsn_code"] or "5407"
        bucket = hsn_agg.setdefault(hsn, {"hsn_sc": hsn, "uqc": ir["unit"], "qty": ZERO, "txval": ZERO, "camt": ZERO, "samt": ZERO, "iamt": ZERO})
        bucket["qty"] += to_decimal(ir["qty"])
        bucket["txval"] += to_decimal(ir["taxable_value"])
        bucket["camt"] += to_decimal(ir["cgst"])
        bucket["samt"] += to_decimal(ir["sgst"])
        bucket["iamt"] += to_decimal(ir["igst"])

    return {
        "gstin": seller_gstin,
        "legal_name": (acct["business_name"] if acct else comp["name"]) or "Business",
        "state_code": seller_state,
        "fp": datetime.now(timezone.utc).strftime("%m%Y"),
        "gstr1": {
            "b2b": [{"ctin": ctin, "inv": invs} for ctin, invs in b2b_map.items()],
            "b2cs": [{"sply_ty": "INTRA", "txval": str(b2cs_taxable), "camt": str(b2cs_cgst), "samt": str(b2cs_sgst), "iamt": str(b2cs_igst)}] if b2cs_taxable > ZERO else [],
            "cdnr": [{"ctin": ctin, "nt": notes} for ctin, notes in cdnr_map.items()],
            "hsn": {"data": [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in row.items()} for row in hsn_agg.values()]},
        },
        "gstr3b": {
            "sup_details": {
                "osup_det": {
                    "txval": str(out_taxable.quantize(TWOPLACES)),
                    "iamt": str(out_igst.quantize(TWOPLACES)),
                    "camt": str(out_cgst.quantize(TWOPLACES)),
                    "samt": str(out_sgst.quantize(TWOPLACES)),
                }
            },
            "itc_elg": {
                "itc_net": {
                    "iamt": str(in_igst.quantize(TWOPLACES)),
                    "camt": str(in_cgst.quantize(TWOPLACES)),
                    "samt": str(in_sgst.quantize(TWOPLACES)),
                }
            },
        },
    }
