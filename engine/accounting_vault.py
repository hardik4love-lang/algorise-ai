"""
Algorise BooksOS — Zero-Knowledge Envelope Cryptography (ALGBK01),
Encrypted Anywhere Cloud Relay, and User-Owned Gmail / Google Drive / Sheets Backups.

Cryptographic Envelope Layout (Binary `ALGBK01`):
  [0..7]   Magic:   b"ALGBK01" (7 bytes)
  [7..8]   Flags:   0x01 = GZip compressed JSON, 0x00 = Raw UTF-8 JSON
  [8..24]  Salt:    16 random bytes (per-vault CSPRNG)
  [24..28] Iter:    4-byte uint32 big-endian PBKDF2 iterations (default: 600,000)
  [28..40] Nonce:   12 random bytes (96-bit AES-GCM IV)
  [40..]   Payload: AES-256-GCM ciphertext + 16-byte authentication tag,
                    bound via AAD = header[0:40].

100% compatible with browser Web Crypto SubtleCrypto (`PBKDF2` SHA-256 + `AES-GCM`).
Neither Algorise Cloud nor Gmail/Google Drive ever sees plaintext or the passphrase.
"""

from __future__ import annotations

import base64
from contextlib import closing
import ctypes
import gzip
import hashlib
import json
import os
import smtplib
import sqlite3
import struct
import urllib.parse
from datetime import datetime, timezone
from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from engine.accounting import TWOPLACES, AccountingError, AccountingStore, to_decimal

ALGBK_MAGIC = b"ALGBK01"
FLAG_RAW = 0x00
FLAG_GZIP = 0x01
HEADER_LEN = 40
DEFAULT_PBKDF2_ITERATIONS = 600_000
MIN_ALLOWED_ITERATIONS = 10_000


def _derive_kek(passphrase: str, salt: bytes, iterations: int) -> bytes:
    if not passphrase or len(passphrase) < 6:
        raise AccountingError("Vault passphrase must be at least 6 characters")
    if iterations < MIN_ALLOWED_ITERATIONS:
        raise AccountingError(f"PBKDF2 iterations too low: {iterations}")
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def seal_algobk_envelope(
    payload_bytes: bytes,
    passphrase: str,
    compress: bool = True,
    iterations: int = DEFAULT_PBKDF2_ITERATIONS,
) -> bytes:
    """Compress (optional) and seal raw payload into ALGBK01 AES-256-GCM binary format."""
    salt = os.urandom(16)
    nonce = os.urandom(12)
    flag = FLAG_GZIP if compress else FLAG_RAW
    body = gzip.compress(payload_bytes, compresslevel=9) if compress else payload_bytes
    header = ALGBK_MAGIC + bytes([flag]) + salt + struct.pack(">I", int(iterations)) + nonce
    assert len(header) == HEADER_LEN

    key = _derive_kek(passphrase, salt, int(iterations))
    ciphertext = AESGCM(key).encrypt(nonce, body, header)
    return header + ciphertext


def unseal_algobk_envelope(envelope_bytes: bytes, passphrase: str) -> bytes:
    """Verify AAD + GCM tag and decrypt ALGBK01 binary package back to plaintext bytes."""
    if not envelope_bytes or len(envelope_bytes) < HEADER_LEN + 16:
        raise AccountingError("Corrupted ALGBK01 vault file: payload too short")

    header = envelope_bytes[:HEADER_LEN]
    magic = header[:7]
    if magic != ALGBK_MAGIC:
        raise AccountingError("Invalid vault header magic (expected ALGBK01)")

    flag = header[7]
    salt = header[8:24]
    (iterations,) = struct.unpack(">I", header[24:28])
    nonce = header[28:40]
    ciphertext = envelope_bytes[HEADER_LEN:]

    key = _derive_kek(passphrase, salt, iterations)
    try:
        decrypted = AESGCM(key).decrypt(nonce, ciphertext, header)
    except Exception as exc:
        raise AccountingError("Decryption failed: wrong passphrase or tampered vault") from exc

    if flag == FLAG_GZIP:
        try:
            return gzip.decompress(decrypted)
        except Exception as exc:
            raise AccountingError("Corrupted GZip stream inside ALGBK01 vault") from exc
    if flag == FLAG_RAW:
        return decrypted
    raise AccountingError(f"Unsupported ALGBK01 compression flag: {flag}")


def ensure_vault_schema(store: AccountingStore) -> None:
    """Create encrypted cloud relay & backup attestation tables in SQLite WAL."""
    db_key = str(store.db_path)
    if getattr(store, "_vault_schema_ready_path", None) == db_key:
        return
    with store._connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS vault_sync_blobs (
                company_id TEXT PRIMARY KEY,
                device_id TEXT NOT NULL,
                version_seq INTEGER NOT NULL DEFAULT 1,
                envelope_b64 TEXT NOT NULL,
                envelope_sha256 TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS vault_backup_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                target TEXT NOT NULL,
                recipient_or_path TEXT NOT NULL,
                envelope_sha256 TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_vault_hist_comp ON vault_backup_history(company_id, id DESC);
            """
        )
    store._vault_schema_ready_path = db_key


def export_company_snapshot(store: AccountingStore, company_id: str) -> Dict[str, Any]:
    """Export full deterministic company state + Merkle audit blocks for backup."""
    company = store.ensure_company(company_id)
    ledgers = store.get_ledgers(company_id)
    vouchers = store.get_vouchers(company_id, include_cancelled=True)
    audit_blocks = store.get_audit_trail(company_id, limit=500)
    with store._connect() as conn:
        stock_rows = [dict(r) for r in conn.execute("SELECT * FROM stock_items WHERE company_id = ?", (company_id,)).fetchall()]
        einv_rows = [dict(r) for r in conn.execute("SELECT * FROM einvoices WHERE company_id = ?", (company_id,)).fetchall()]
        try:
            mov_rows = [dict(r) for r in conn.execute("SELECT * FROM stock_movements WHERE company_id = ?", (company_id,)).fetchall()]
        except Exception:
            mov_rows = []
        try:
            inv_item_rows = [dict(r) for r in conn.execute("SELECT * FROM invoice_items WHERE company_id = ?", (company_id,)).fetchall()]
        except Exception:
            inv_item_rows = []
    return {
        "schema": "algorise_booksos_snapshot_v1",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "company": company,
        "ledgers": ledgers,
        "stock_items": stock_rows,
        "stock_movements": mov_rows,
        "invoice_items": inv_item_rows,
        "vouchers": vouchers,
        "einvoices": einv_rows,
        "audit_blocks": audit_blocks,
    }


def _paise_to_rupee_str(paise_val: Any) -> str:
    try:
        return str((Decimal(str(paise_val or 0)) / Decimal("100")).quantize(TWOPLACES))
    except Exception as exc:
        raise AccountingError(f"Invalid numeric paise amount: {paise_val!r}") from exc


def _safe_int(val: Any, default: int = 15) -> int:
    try:
        return int(val if val not in (None, "") else default)
    except (ValueError, TypeError) as exc:
        raise AccountingError(f"Invalid integer field: {val!r}") from exc


def _normalize_client_snapshot(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize server (`v1`) and browser-sealed (`v2`) payloads cleanly."""
    if not isinstance(snapshot, dict):
        raise AccountingError("Unsupported or invalid BooksOS snapshot schema")
    schema = snapshot.get("schema")
    if schema == "algorise_booksos_snapshot_v1":
        if not isinstance(snapshot.get("company") or {}, dict):
            raise AccountingError("Invalid company object in snapshot")
        ledgers = snapshot.get("ledgers") or []
        vouchers = snapshot.get("vouchers") or []
        stock_items = snapshot.get("stock_items") or []
        if not isinstance(ledgers, list) or not isinstance(vouchers, list) or not isinstance(stock_items, list):
            raise AccountingError("Snapshot ledgers, stock_items, and vouchers must be lists")
        for l in ledgers:
            if not isinstance(l, dict):
                raise AccountingError("Each ledger entry must be a JSON object")
        for s in stock_items:
            if not isinstance(s, dict):
                raise AccountingError("Each stock_item entry must be a JSON object")
        for v in vouchers:
            if not isinstance(v, dict) or not isinstance(v.get("entries") or [], list):
                raise AccountingError("Each voucher must be a JSON object with an entries list")
        return snapshot

    if schema == "algorise_booksos_v2" and isinstance(snapshot.get("state"), dict):
        st = snapshot["state"]
        raw_ledgers = st.get("ledgers") or []
        raw_stock = st.get("stockItems") if st.get("stockItems") is not None else (st.get("stock_items") or [])
        raw_vouchers = st.get("vouchers") or []
        if not isinstance(raw_ledgers, list) or not isinstance(raw_stock, list) or not isinstance(raw_vouchers, list):
            raise AccountingError("Snapshot ledgers, stockItems, and vouchers must be lists")

        norm_ledgers: List[Dict[str, Any]] = []
        for l in raw_ledgers:
            if not isinstance(l, dict):
                raise AccountingError("Each ledger entry must be a JSON object")
            norm_ledgers.append(
                {
                    "name": l.get("name"),
                    "parent_group": l.get("parent_group") or l.get("parentGroup") or "Sundry Debtors",
                    "gstin": str(l.get("gstin") or ""),
                    "msme_category": str(l.get("msme_category") or l.get("msmeCategory") or "NONE"),
                    "udyam_no": str(l.get("udyam_no") or l.get("udyamNo") or ""),
                    "opening_balance": l["opening_balance"]
                    if "opening_balance" in l
                    else _paise_to_rupee_str(l.get("openingPaise", 0)),
                    "opening_dr_cr": l.get("opening_dr_cr") or l.get("openingDrCr") or "DR",
                    "phone": l.get("phone"),
                }
            )
        norm_stock: List[Dict[str, Any]] = []
        for s in raw_stock:
            if not isinstance(s, dict):
                raise AccountingError("Each stock item must be a JSON object")
            norm_stock.append(
                {
                    "name": s.get("name"),
                    "stock_group": s.get("stock_group") or s.get("stockGroup") or "Primary",
                    "base_unit": s.get("base_unit") or s.get("baseUnit") or "Nos",
                    "hsn_code": s.get("hsn_code") or s.get("hsnCode") or "",
                    "gst_rate": s.get("gst_rate") if s.get("gst_rate") is not None else s.get("gstRate", "5.00"),
                    "opening_qty": s.get("opening_qty") if s.get("opening_qty") is not None else s.get("openingQty", "0"),
                    "opening_value": s.get("opening_value") if s.get("opening_value") is not None else s.get("openingValue", "0.00"),
                    "godown": s.get("godown") or "Main Location",
                    "selling_rate": s.get("selling_rate") if s.get("selling_rate") is not None else s.get("sellingRate", "0.00"),
                    "purchase_rate": s.get("purchase_rate") if s.get("purchase_rate") is not None else s.get("purchaseRate", "0.00"),
                    "barcode": s.get("barcode") or "",
                }
            )
        norm_vouchers: List[Dict[str, Any]] = []
        for v in raw_vouchers:
            if not isinstance(v, dict):
                raise AccountingError("Each voucher must be a JSON object")
            raw_entries = v.get("entries") or []
            if not isinstance(raw_entries, list):
                raise AccountingError("Voucher entries must be a list")
            entries = []
            for e in raw_entries:
                if not isinstance(e, dict):
                    raise AccountingError("Each voucher entry line must be a JSON object")
                entries.append(
                    {
                        "ledger_name": e.get("ledger_name") or e.get("ledgerName") or "",
                        "dr_cr": e.get("dr_cr") or e.get("drCr") or "DR",
                        "amount": e["amount"] if "amount" in e else _paise_to_rupee_str(e.get("amountPaise", 0)),
                        "bill_ref": e.get("bill_ref") or e.get("billRef") or "",
                    }
                )
            norm_vouchers.append(
                {
                    "voucher_id": v.get("voucher_id") or v.get("id") or "",
                    "voucher_type": v.get("voucher_type") or v.get("voucherType") or "JOURNAL",
                    "voucher_date": v.get("voucher_date") or v.get("date"),
                    "voucher_no": v.get("voucher_no") or v.get("voucherNo"),
                    "narration": v.get("narration") or "Restored from ALGBK01 Vault",
                    "status": v.get("status") or "POSTED",
                    "is_pdc": bool(v.get("is_pdc") if "is_pdc" in v else v.get("isPdc", False)),
                    "pdc_date": v.get("pdc_date") or v.get("pdcDate") or "",
                    "party_gstin": v.get("party_gstin") or "",
                    "has_written_agreement": bool(
                        v.get("has_written_agreement")
                        if "has_written_agreement" in v
                        else v.get("hasWrittenAgreement", False)
                    ),
                    "agreed_credit_days": _safe_int(
                        v.get("agreed_credit_days") or v.get("agreedCreditDays"), 15
                    ),
                    "entries": entries,
                }
            )
        comp = st.get("company") or {}
        if not isinstance(comp, dict):
            raise AccountingError("Company object in snapshot must be a JSON object")
        return {
            "schema": "algorise_booksos_snapshot_v1",
            "company": {
                "name": comp.get("name") or "Restored Enterprise",
                "gstin": comp.get("gstin") or "24AABCA1234F1Z5",
                "state_code": comp.get("state_code") or comp.get("stateCode") or "24",
            },
            "ledgers": norm_ledgers,
            "stock_items": norm_stock,
            "stock_movements": st.get("stock_movements") or [],
            "invoice_items": st.get("invoice_items") or [],
            "einvoices": st.get("einvoices") or [],
            "vouchers": norm_vouchers,
        }
    raise AccountingError("Unsupported or invalid BooksOS snapshot schema")


def _entries_signature(voucher: Dict[str, Any]) -> str:
    norm = [
        (
            str(e.get("ledger_name") or "").strip().lower(),
            str(e.get("dr_cr") or "").upper(),
            str(to_decimal(e.get("amount", 0))),
        )
        for e in (voucher.get("entries") or [])
    ]
    return "|".join(f"{ln}:{dc}:{amt}" for ln, dc, amt in sorted(norm))


def restore_company_snapshot(
    store: AccountingStore,
    company_id: str,
    snapshot: Dict[str, Any],
    actor: str = "vault_restore",
) -> Dict[str, Any]:
    """Restore an unsealed ALGBK01 snapshot (`v1` or `v2`) idempotently and verify parity."""
    normalized = _normalize_client_snapshot(snapshot)
    comp_meta = normalized.get("company") or {}
    store.ensure_company(
        company_id,
        name=str(comp_meta.get("name") or "Restored Enterprise"),
        gstin=str(comp_meta.get("gstin") or "24AABCA1234F1Z5"),
        state_code=str(comp_meta.get("state_code") or "24"),
    )

    existing_phones = {
        row["name"]: (row.get("phone") or "")
        for row in store.get_ledgers(company_id)
    }

    restored_ledgers = 0
    for l in normalized.get("ledgers") or []:
        if not l.get("name"):
            continue
        snap_phone = l.get("phone")
        resolved_phone = snap_phone if snap_phone not in (None, "") else existing_phones.get(l["name"], "")
        store.create_or_update_ledger(
            company_id=company_id,
            name=l["name"],
            parent_group=l.get("parent_group", "Sundry Debtors"),
            gstin=l.get("gstin", ""),
            msme_category=l.get("msme_category", "NONE"),
            udyam_no=l.get("udyam_no", ""),
            opening_balance=l.get("opening_balance", "0.00"),
            opening_dr_cr=l.get("opening_dr_cr", "DR"),
            phone=resolved_phone,
            actor=actor,
        )
        restored_ledgers += 1

    restored_stock = 0
    stock_rows = normalized.get("stock_items") or []
    if stock_rows:
        now_iso = datetime.now(timezone.utc).isoformat()
        with store._connect() as conn:
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(stock_items)").fetchall()}
            if "selling_rate" not in cols:
                conn.execute("ALTER TABLE stock_items ADD COLUMN selling_rate TEXT DEFAULT '0.00'")
            if "purchase_rate" not in cols:
                conn.execute("ALTER TABLE stock_items ADD COLUMN purchase_rate TEXT DEFAULT '0.00'")
            if "barcode" not in cols:
                conn.execute("ALTER TABLE stock_items ADD COLUMN barcode TEXT DEFAULT ''")
            for st_it in stock_rows:
                sname = str(st_it.get("name") or "").strip()
                if not sname:
                    continue
                bc = str(st_it.get("barcode") or "").strip()
                if bc:
                    dup_bc = conn.execute(
                        "SELECT name FROM stock_items WHERE company_id = ? AND LOWER(barcode) = LOWER(?) AND name != ?",
                        (company_id, bc, sname),
                    ).fetchone()
                    if dup_bc:
                        raise AccountingError(f"Duplicate barcode {bc!r} conflicts with stock item '{dup_bc['name']}'")
                conn.execute(
                    """
                    INSERT INTO stock_items
                    (company_id, name, stock_group, base_unit, hsn_code, gst_rate, opening_qty, opening_value, godown, selling_rate, purchase_rate, barcode, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(company_id, name) DO UPDATE SET
                        stock_group=excluded.stock_group,
                        base_unit=excluded.base_unit,
                        hsn_code=excluded.hsn_code,
                        gst_rate=excluded.gst_rate,
                        opening_qty=excluded.opening_qty,
                        opening_value=excluded.opening_value,
                        godown=excluded.godown,
                        selling_rate=excluded.selling_rate,
                        purchase_rate=excluded.purchase_rate,
                        barcode=CASE WHEN excluded.barcode != '' THEN excluded.barcode ELSE stock_items.barcode END
                    """,
                    (
                        company_id,
                        sname,
                        str(st_it.get("stock_group") or "Primary"),
                        str(st_it.get("base_unit") or "Nos"),
                        str(st_it.get("hsn_code") or ""),
                        str(to_decimal(st_it.get("gst_rate", "5.00"))),
                        str(to_decimal(st_it.get("opening_qty", "0"))),
                        str(to_decimal(st_it.get("opening_value", "0.00"))),
                        str(st_it.get("godown") or "Main Location"),
                        str(to_decimal(st_it.get("selling_rate", "0.00"))),
                        str(to_decimal(st_it.get("purchase_rate", "0.00"))),
                        bc,
                        now_iso,
                    ),
                )
                restored_stock += 1

    existing_vouchers = store.get_vouchers(company_id, include_cancelled=True)
    existing_no_keys = {
        (v.get("voucher_no") or "", v.get("voucher_date") or "", v.get("voucher_type") or "")
        for v in existing_vouchers
        if v.get("voucher_no")
    }
    existing_sig_keys = {
        (v.get("voucher_date") or "", v.get("voucher_type") or "", v.get("narration") or "", _entries_signature(v))
        for v in existing_vouchers
    }

    old_to_new_vid: Dict[str, str] = {}
    restored_vouchers = 0
    skipped_duplicates = 0
    for v in normalized.get("vouchers") or []:
        if v.get("status") == "QUEUED_OFFLINE":
            continue
        entries = v.get("entries") or []
        if len(entries) < 2:
            continue
        v_no = str(v.get("voucher_no") or "").strip()
        v_dt = str(v.get("voucher_date") or "")
        v_tp = str(v.get("voucher_type") or "JOURNAL")
        no_key = (v_no, v_dt, v_tp)
        sig_key = (v_dt, v_tp, str(v.get("narration") or "Restored from ALGBK01 Vault"), _entries_signature(v))
        if (v_no and no_key in existing_no_keys) or (sig_key in existing_sig_keys):
            skipped_duplicates += 1
            continue
        posted = store.post_voucher(
            company_id=company_id,
            voucher_type=v_tp,
            voucher_date=v.get("voucher_date"),
            voucher_no=v_no or None,
            narration=v.get("narration", "Restored from ALGBK01 Vault"),
            is_pdc=bool(v.get("is_pdc", False)),
            pdc_date=str(v.get("pdc_date") or ""),
            party_gstin=str(v.get("party_gstin") or ""),
            has_written_agreement=bool(v.get("has_written_agreement", False)),
            agreed_credit_days=_safe_int(v.get("agreed_credit_days"), 15),
            entries=entries,
            actor=actor,
        )
        new_vid = posted.get("voucher_id") or ""
        if v.get("voucher_id") and new_vid:
            old_to_new_vid[str(v["voucher_id"])] = new_vid
        if v.get("status") == "CANCELLED" and new_vid:
            store.cancel_voucher(company_id, new_vid, reason="Restored cancelled state", actor=actor)
        if v_no:
            existing_no_keys.add(no_key)
        existing_sig_keys.add(sig_key)
        restored_vouchers += 1

    # Preserve itemized invoice lines & stock movements when restoring full v1 snapshot
    inv_items = normalized.get("invoice_items") or []
    mov_items = normalized.get("stock_movements") or []
    if inv_items or mov_items:
        now_iso = datetime.now(timezone.utc).isoformat()
        with store._connect() as conn:
            for ii in inv_items:
                old_vid = str(ii.get("voucher_id") or "")
                mapped_vid = old_to_new_vid.get(old_vid)
                if not mapped_vid:
                    continue
                conn.execute(
                    """
                    INSERT INTO invoice_items
                    (voucher_id, company_id, item_name, hsn_code, qty, unit, rate, taxable_value, gst_rate, cgst, sgst, igst, line_total)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mapped_vid, company_id, str(ii.get("item_name") or ""), str(ii.get("hsn_code") or ""),
                        str(ii.get("qty") or "0"), str(ii.get("unit") or "Nos"), str(ii.get("rate") or "0.00"),
                        str(ii.get("taxable_value") or "0.00"), str(ii.get("gst_rate") or "0.00"),
                        str(ii.get("cgst") or "0.00"), str(ii.get("sgst") or "0.00"), str(ii.get("igst") or "0.00"),
                        str(ii.get("line_total") or "0.00"),
                    ),
                )
            for sm in mov_items:
                old_vid = str(sm.get("voucher_id") or "")
                mapped_vid = old_to_new_vid.get(old_vid)
                if not mapped_vid:
                    continue
                conn.execute(
                    """
                    INSERT INTO stock_movements
                    (company_id, voucher_id, item_name, direction, qty, unit, rate, taxable_value, gst_rate, hsn_code, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        company_id, mapped_vid, str(sm.get("item_name") or ""), str(sm.get("direction") or "OUT"),
                        str(sm.get("qty") or "0"), str(sm.get("unit") or "Nos"), str(sm.get("rate") or "0.00"),
                        str(sm.get("taxable_value") or "0.00"), str(sm.get("gst_rate") or "0.00"),
                        str(sm.get("hsn_code") or ""), str(sm.get("created_at") or now_iso),
                    ),
                )

    tb = store.get_trial_balance(company_id)
    audit = store.verify_audit_chain(company_id)
    return {
        "status": "RESTORED",
        "company_id": company_id,
        "restored_ledgers": restored_ledgers,
        "restored_stock_items": restored_stock,
        "restored_vouchers": restored_vouchers,
        "skipped_duplicates": skipped_duplicates,
        "trial_balance_balanced": tb["is_balanced"],
        "merkle_audit_valid": audit["valid"],
    }


def push_encrypted_vault_blob(
    store: AccountingStore,
    company_id: str,
    envelope_b64: str,
    device_id: str = "web_client",
    expected_min_version: Optional[int] = None,
) -> Dict[str, Any]:
    """Store opaque client-encrypted ALGBK01 blob for multi-device anywhere sync."""
    ensure_vault_schema(store)
    store.ensure_company(company_id)
    try:
        raw = base64.b64decode(envelope_b64.encode("ascii"), validate=True)
    except Exception as exc:
        raise AccountingError("Invalid base64 encrypted vault blob") from exc
    if len(raw) < HEADER_LEN + 16 or raw[:7] != ALGBK_MAGIC:
        raise AccountingError("Rejected non-ALGBK01 ciphertext blob")

    digest = hashlib.sha256(raw).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    with store._connect() as conn:
        existing = conn.execute(
            "SELECT version_seq FROM vault_sync_blobs WHERE company_id = ?",
            (company_id,),
        ).fetchone()
        next_ver = 1
        if existing:
            cur_ver = int(existing["version_seq"])
            if expected_min_version is not None and expected_min_version < cur_ver:
                raise AccountingError(f"Sync conflict: server version {cur_ver} > client base {expected_min_version}")
            next_ver = cur_ver + 1

        conn.execute(
            """
            INSERT OR REPLACE INTO vault_sync_blobs
            (company_id, device_id, version_seq, envelope_b64, envelope_sha256, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (company_id, device_id, next_ver, envelope_b64, digest, now),
        )
    return {
        "status": "SYNCED_OPAQUE_E2EE",
        "company_id": company_id,
        "version_seq": next_ver,
        "envelope_sha256": digest,
        "size_bytes": len(raw),
        "updated_at": now,
    }


def pull_encrypted_vault_blob(store: AccountingStore, company_id: str) -> Dict[str, Any]:
    ensure_vault_schema(store)
    with store._connect() as conn:
        row = conn.execute("SELECT * FROM vault_sync_blobs WHERE company_id = ?", (company_id,)).fetchone()
        if not row:
            return {"exists": False, "company_id": company_id}
        data = dict(row)
        data["exists"] = True
        return data


def record_backup_event(
    store: AccountingStore,
    company_id: str,
    target: str,
    recipient_or_path: str,
    envelope_bytes: bytes,
    status: str = "DISPATCHED",
) -> Dict[str, Any]:
    ensure_vault_schema(store)
    digest = hashlib.sha256(envelope_bytes).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO vault_backup_history
            (company_id, target, recipient_or_path, envelope_sha256, size_bytes, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (company_id, target, recipient_or_path, digest, len(envelope_bytes), status, now),
        )
    return {
        "target": target,
        "recipient_or_path": recipient_or_path,
        "sha256": digest,
        "size_bytes": len(envelope_bytes),
        "status": status,
        "timestamp": now,
    }


def list_backup_history(store: AccountingStore, company_id: str) -> List[Dict[str, Any]]:
    ensure_vault_schema(store)
    with store._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM vault_backup_history WHERE company_id = ? ORDER BY id DESC LIMIT 50",
            (company_id,),
        ).fetchall()
        return [dict(r) for r in rows]


class GmailVaultDispatcher:
    """Dispatches zero-knowledge ALGBK01 encrypted backups to the user's own Gmail."""

    @staticmethod
    def build_backup_email_message(
        envelope_bytes: bytes,
        file_name: str,
        recipient_email: str,
        sender_email: str,
        company_name: str,
    ) -> EmailMessage:
        checksum = hashlib.sha256(envelope_bytes).hexdigest()
        size_kb = len(envelope_bytes) / 1024.0
        msg = EmailMessage()
        msg["Subject"] = f"[Algorise BooksOS Vault] Encrypted Backup ({company_name}) - {datetime.now(timezone.utc).strftime('%Y-%m-%d')}"
        msg["From"] = sender_email
        msg["To"] = recipient_email
        msg.set_content(
            f"Zero-Knowledge Encrypted Accounting Backup (ALGBK01)\n"
            f"Company: {company_name}\n"
            f"Encryption: PBKDF2-HMAC-SHA256 (600,000 iter) + AES-256-GCM (AAD Authenticated)\n"
            f"File: {file_name} ({size_kb:.2f} KB)\n"
            f"SHA-256 Integrity Checksum: {checksum}\n\n"
            f"Neither Gmail nor Algorise Cloud can decrypt this file without your Master Vault Passphrase.\n"
            f"To restore anywhere: open Algorise BooksOS -> Vault -> Restore From .algobook & enter your passphrase.\n"
        )
        msg.add_attachment(
            envelope_bytes,
            maintype="application",
            subtype="octet-stream",
            filename=file_name,
        )
        return msg

    @classmethod
    def dispatch_via_smtp(
        cls,
        envelope_bytes: bytes,
        file_name: str,
        recipient_email: str,
        sender_email: str,
        gmail_app_password: str,
        company_name: str = "BooksOS Company",
    ) -> Dict[str, Any]:
        if not recipient_email or "@" not in recipient_email:
            raise AccountingError("Valid Gmail recipient address required")
        if not gmail_app_password:
            raise AccountingError("Gmail App Password is required for SMTP dispatch")

        msg = cls.build_backup_email_message(
            envelope_bytes=envelope_bytes,
            file_name=file_name,
            recipient_email=recipient_email,
            sender_email=sender_email or recipient_email,
            company_name=company_name,
        )
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(sender_email or recipient_email, gmail_app_password)
            server.send_message(msg)

        return {
            "status": "DISPATCHED_GMAIL_SMTP",
            "recipient": recipient_email,
            "file_name": file_name,
            "sha256": hashlib.sha256(envelope_bytes).hexdigest(),
            "size_bytes": len(envelope_bytes),
        }

    @classmethod
    async def insert_via_gmail_api(
        cls,
        access_token: str,
        envelope_bytes: bytes,
        file_name: str,
        user_email: str,
        company_name: str = "BooksOS Company",
    ) -> Dict[str, Any]:
        """Insert encrypted backup directly into user's own Gmail via OAuth2 gmail.insert scope."""
        if not access_token:
            raise AccountingError("Google OAuth2 access_token is required")
        msg = cls.build_backup_email_message(
            envelope_bytes=envelope_bytes,
            file_name=file_name,
            recipient_email=user_email,
            sender_email=user_email,
            company_name=company_name,
        )
        raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages",
                headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
                json={"raw": raw_b64, "labelIds": ["INBOX"]},
            )
            if resp.status_code >= 400:
                raise AccountingError(f"Gmail API insert error ({resp.status_code}): {resp.text[:200]}")
            data = resp.json()
            return {
                "status": "INSERTED_GMAIL_OAUTH",
                "gmail_message_id": data.get("id", ""),
                "sha256": hashlib.sha256(envelope_bytes).hexdigest(),
                "size_bytes": len(envelope_bytes),
            }


class GoogleFreeVaultClient:
    """Least-privilege OAuth2 URL builder + Google Drive (drive.file) & Opt-In Sheets adapter."""

    BASE_SCOPES = [
        "https://www.googleapis.com/auth/gmail.insert",
        "https://www.googleapis.com/auth/drive.file",
    ]
    SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"

    @classmethod
    def build_oauth_authorize_url(
        cls,
        client_id: str,
        redirect_uri: str,
        include_sheets_opt_in: bool = False,
        state: str = "algorise_booksos_vault",
    ) -> Dict[str, Any]:
        if not client_id:
            raise AccountingError("Google OAuth Client ID is required")
        scopes = list(cls.BASE_SCOPES)
        if include_sheets_opt_in:
            scopes.append(cls.SHEETS_SCOPE)
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(scopes),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
        return {
            "authorize_url": "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params),
            "scopes": scopes,
            "least_privilege_note": "drive.file only sees files created by Algorise BooksOS; Sheets is strictly opt-in.",
        }

    @staticmethod
    async def upload_to_google_drive(
        access_token: str,
        envelope_bytes: bytes,
        file_name: str,
        folder_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Upload encrypted ALGBK01 package to user's own Google Drive (drive.file scope)."""
        if not access_token:
            raise AccountingError("Google OAuth2 access_token is required")
        metadata: Dict[str, Any] = {"name": file_name, "mimeType": "application/octet-stream"}
        if folder_id:
            metadata["parents"] = [folder_id]

        boundary = "algorise_vault_boundary_2026"
        meta_part = (
            f"--{boundary}\r\n"
            "Content-Type: application/json; charset=UTF-8\r\n\r\n"
            + json.dumps(metadata)
            + "\r\n"
        ).encode("utf-8")
        file_part_hdr = (
            f"--{boundary}\r\n"
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8")
        closing = f"\r\n--{boundary}--".encode("utf-8")
        multipart_body = meta_part + file_part_hdr + envelope_bytes + closing

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": f"multipart/related; boundary={boundary}",
                },
                content=multipart_body,
            )
            if resp.status_code >= 400:
                raise AccountingError(f"Google Drive upload failed ({resp.status_code}): {resp.text[:200]}")
            data = resp.json()
            return {
                "status": "UPLOADED_GOOGLE_DRIVE",
                "drive_file_id": data.get("id", ""),
                "file_name": file_name,
                "sha256": hashlib.sha256(envelope_bytes).hexdigest(),
                "size_bytes": len(envelope_bytes),
            }

    @staticmethod
    async def sync_optin_google_sheet(
        access_token: str,
        spreadsheet_id: str,
        summary_rows: List[List[Any]],
        opt_in_confirmed: bool = False,
    ) -> Dict[str, Any]:
        """Push summarized KPIs to user's Google Sheet ONLY when opt_in_confirmed=True."""
        if not opt_in_confirmed:
            raise AccountingError(
                "Google Sheets KPI Mirror is opt-in only because Sheets stores readable summaries. Set opt_in_confirmed=True to proceed."
            )
        if not access_token or not spreadsheet_id:
            raise AccountingError("access_token and spreadsheet_id are required")

        url = f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}/values/A1:append?valueInputOption=USER_ENTERED"
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
                json={"values": summary_rows},
            )
            if resp.status_code >= 400:
                raise AccountingError(f"Google Sheets sync failed ({resp.status_code}): {resp.text[:200]}")
            return {"status": "SYNCED_OPTIN_SHEETS", "spreadsheet_id": spreadsheet_id, "rows_written": len(summary_rows)}


def detect_windows_non_c_fixed_drives() -> List[str]:
    """Return available non-system fixed drives on Windows (e.g. ['D:', 'E:'])."""
    if os.name != "nt":
        return []
    sys_drive = (os.environ.get("SystemDrive") or "C:").upper().rstrip("\\/")
    drives: List[str] = []
    get_drive_type = ctypes.windll.kernel32.GetDriveTypeW
    for code in range(ord("A"), ord("Z") + 1):
        letter = chr(code)
        if f"{letter}:" == sys_drive:
            continue
        root = f"{letter}:\\"
        try:
            if get_drive_type(root) == 3 and os.path.isdir(root):
                drives.append(f"{letter}:")
        except OSError:
            continue
    return drives


def resolve_vault_backup_dir(db_path: Path) -> Path:
    """Resolve rolling SQLite hot-backup directory beside the storage root."""
    acct_dir = Path(db_path).resolve().parent
    if acct_dir.name == "accounting" and acct_dir.parent.name == "data":
        return (acct_dir.parent.parent / "rolling_backups").resolve()
    return (acct_dir / "rolling_backups").resolve()


def inspect_local_storage_protection(store: AccountingStore) -> Dict[str, Any]:
    """Inspect whether local SQLite DB sits on a non-C: protected Windows drive."""
    db_path = Path(store.db_path).resolve()
    drive = (db_path.drive or "").upper()
    sys_drive = (os.environ.get("SystemDrive") or "C:").upper().rstrip("\\/")
    backup_dir = resolve_vault_backup_dir(db_path)
    baks = (
        sorted(
            list(backup_dir.glob("books_os_auto_*.sqlite.bak")) + list(backup_dir.glob("*_checkpoint_*.sqlite.bak")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if backup_dir.is_dir()
        else []
    )
    latest_iso = datetime.fromtimestamp(baks[0].stat().st_mtime, tz=timezone.utc).isoformat() if baks else ""
    is_protected = bool(os.name == "nt" and drive and drive != sys_drive)
    return {
        "storage_drive": drive or str(db_path.anchor or "/"),
        "system_drive": sys_drive if os.name == "nt" else "/",
        "is_protected_non_c": is_protected,
        "available_non_c_drives": detect_windows_non_c_fixed_drives(),
        "rolling_backup_count": len(baks),
        "latest_backup_at": latest_iso,
        "wal_mode": True,
    }


def create_local_sqlite_checkpoint(
    store: AccountingStore,
    company_id: str,
    keep: int = 10,
) -> Dict[str, Any]:
    """Write an immediate transaction-consistent SQLite hot backup into rolling_backups."""
    db_path = Path(store.db_path).resolve()
    if not db_path.is_file():
        raise AccountingError("Local SQLite database file not found for local checkpoint")
    backup_dir = resolve_vault_backup_dir(db_path)
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    safe_cid = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in company_id)[:40]
    dest = backup_dir / f"{safe_cid}_checkpoint_{ts}.sqlite.bak"
    with closing(sqlite3.connect(str(db_path), timeout=15.0)) as src, closing(sqlite3.connect(str(dest), timeout=15.0)) as dst:
        src.backup(dst)
    existing = sorted(
        list(backup_dir.glob("*_checkpoint_*.sqlite.bak")) + list(backup_dir.glob("books_os_auto_*.sqlite.bak")),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    for stale in existing[max(1, int(keep)):]:
        try:
            stale.unlink(missing_ok=True)
        except OSError:
            pass
    raw_bytes = dest.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    record_backup_event(store, company_id, "LOCAL_SQLITE_CHECKPOINT", dest.name, raw_bytes[:65536] or b"bak", "BACKUP_SAVED")
    prot = inspect_local_storage_protection(store)
    return {
        "status": "BACKUP_SAVED",
        "file_name": dest.name,
        "size_bytes": len(raw_bytes),
        "sha256": digest,
        **prot,
    }
