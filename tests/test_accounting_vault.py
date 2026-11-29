"""
Tests for Phase A Zero-Knowledge ALGBK01 Cryptography, Anywhere E2EE Cloud Sync,
Own-Gmail SMTP Attachment Dispatch, Google OAuth2 Least-Privilege Scopes & Restore.
"""

import base64
import json
import smtplib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.accounting import AccountingError, AccountingStore
from engine.accounting_vault import (
    ALGBK_MAGIC,
    HEADER_LEN,
    GmailVaultDispatcher,
    GoogleFreeVaultClient,
    export_company_snapshot,
    restore_company_snapshot,
    seal_algobk_envelope,
    unseal_algobk_envelope,
)


def test_algobk01_seal_unseal_and_tamper_resistance():
    raw = json.dumps({"hello": "surat-books", "balance": "125000.00"}).encode("utf-8")
    env_gz = seal_algobk_envelope(raw, "StrongPass#2026", compress=True, iterations=12_000)
    assert env_gz[:7] == ALGBK_MAGIC
    assert env_gz[7] == 0x01
    assert len(env_gz) > HEADER_LEN + 16
    assert unseal_algobk_envelope(env_gz, "StrongPass#2026") == raw

    # Uncompressed flag 0x00 also round-trips cleanly
    env_raw = seal_algobk_envelope(raw, "StrongPass#2026", compress=False, iterations=12_000)
    assert env_raw[7] == 0x00
    assert unseal_algobk_envelope(env_raw, "StrongPass#2026") == raw

    # Wrong passphrase fails GCM tag verification
    with pytest.raises(AccountingError, match="Decryption failed"):
        unseal_algobk_envelope(env_gz, "WrongPassphrase")

    # Tampering a header byte (AAD-protected) fails decryption
    tampered_hdr = bytearray(env_gz)
    tampered_hdr[10] ^= 0xFF
    with pytest.raises(AccountingError, match="Decryption failed"):
        unseal_algobk_envelope(bytes(tampered_hdr), "StrongPass#2026")

    # Tampering ciphertext fails decryption
    tampered_body = bytearray(env_gz)
    tampered_body[-3] ^= 0xAA
    with pytest.raises(AccountingError, match="Decryption failed"):
        unseal_algobk_envelope(bytes(tampered_body), "StrongPass#2026")


def test_snapshot_seal_unseal_and_full_disaster_restore(tmp_path):
    src_store = AccountingStore(db_path=tmp_path / "src.db")
    src_store.create_or_update_ledger("demo_v_01", "Capital", "Capital Account", opening_balance="100000.00", opening_dr_cr="CR")
    src_store.create_or_update_ledger("demo_v_01", "HDFC Bank", "Bank Accounts", opening_balance="100000.00", opening_dr_cr="DR")
    src_store.post_voucher(
        "demo_v_01",
        "SALES",
        "2026-11-27",
        voucher_no="INV-900",
        entries=[
            {"ledger_name": "Buyer One", "dr_cr": "DR", "amount": "10500.00", "bill_ref": "INV-900"},
            {"ledger_name": "Sales GST", "dr_cr": "CR", "amount": "10000.00"},
            {"ledger_name": "CGST Output", "dr_cr": "CR", "amount": "250.00"},
            {"ledger_name": "SGST Output", "dr_cr": "CR", "amount": "250.00"},
        ],
    )
    snap = export_company_snapshot(src_store, "demo_v_01")
    sealed = seal_algobk_envelope(json.dumps(snap).encode("utf-8"), "VaultKey#99", iterations=12_000)

    # Restore onto a completely blank database
    dst_store = AccountingStore(db_path=tmp_path / "dst.db")
    unsealed_snap = json.loads(unseal_algobk_envelope(sealed, "VaultKey#99").decode("utf-8"))
    res = restore_company_snapshot(dst_store, "demo_restored_01", unsealed_snap)
    assert res["status"] == "RESTORED"
    assert res["restored_vouchers"] == 1
    assert res["trial_balance_balanced"] is True
    assert res["merkle_audit_valid"] is True


def test_gmail_smtp_encrypted_dispatch_and_google_oauth_least_privilege(monkeypatch):
    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=20):
            assert host == "smtp.gmail.com"
            assert port == 587
            self.tls_started = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def starttls(self):
            self.tls_started = True

        def login(self, user, password):
            assert user == "owner@gmail.com"
            assert password == "abcd efgh ijkl mnop"

        def send_message(self, msg):
            assert self.tls_started is True
            sent_messages.append(msg)

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    envelope = seal_algobk_envelope(b'{"secret":"books"}', "Pass#1234", iterations=10_000)
    res = GmailVaultDispatcher.dispatch_via_smtp(
        envelope_bytes=envelope,
        file_name="demo-vault.algobook",
        recipient_email="owner@gmail.com",
        sender_email="owner@gmail.com",
        gmail_app_password="abcd efgh ijkl mnop",
        company_name="Apex Fabrics",
    )
    assert res["status"] == "DISPATCHED_GMAIL_SMTP"
    assert len(sent_messages) == 1
    attachments = list(sent_messages[0].iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_filename() == "demo-vault.algobook"
    assert attachments[0].get_payload(decode=True)[:7] == ALGBK_MAGIC

    # Default Google OAuth excludes spreadsheets unless explicitly opted in
    url_default = GoogleFreeVaultClient.build_oauth_authorize_url("cid-12345678", "https://algorise-ai.com/cb")
    assert "gmail.insert" in " ".join(url_default["scopes"])
    assert "drive.file" in " ".join(url_default["scopes"])
    assert "spreadsheets" not in " ".join(url_default["scopes"])

    url_optin = GoogleFreeVaultClient.build_oauth_authorize_url(
        "cid-12345678", "https://algorise-ai.com/cb", include_sheets_opt_in=True
    )
    assert "https://www.googleapis.com/auth/spreadsheets" in url_optin["scopes"]


@pytest.mark.asyncio
async def test_google_sheets_requires_explicit_opt_in():
    with pytest.raises(AccountingError, match="opt-in only"):
        await GoogleFreeVaultClient.sync_optin_google_sheet(
            access_token="tok-1234567890",
            spreadsheet_id="sheet-1",
            summary_rows=[["Ledger", "Bal"]],
            opt_in_confirmed=False,
        )


def test_vault_api_sync_relay_and_rejects_plaintext(tmp_path, monkeypatch):
    import engine.accounting_routes as accounting_routes

    monkeypatch.setattr(accounting_routes, "accounting_store", AccountingStore(db_path=tmp_path / "vault_api.db"))

    from fastapi.testclient import TestClient
    from engine.main import app

    with TestClient(app) as client:
        # Reject plaintext JSON disguised as vault sync
        bad = client.post(
            "/api/v1/accounting/companies/demo_vault_api/vault/sync-push",
            json={
                "device_id": "laptop-1",
                "envelope_b64": base64.b64encode(b'{"plaintext":"should_be_rejected_by_algobk01_check"}').decode("ascii"),
            },
        )
        assert bad.status_code == 400

        # Valid ALGBK01 sync push & pull works
        sealed = client.post(
            "/api/v1/accounting/companies/demo_vault_api/vault/seal",
            json={"passphrase": "MySecretVaultPassword", "compress": True},
        )
        assert sealed.status_code == 200
        env_b64 = sealed.json()["envelope_b64"]

        pushed = client.post(
            "/api/v1/accounting/companies/demo_vault_api/vault/sync-push",
            json={"device_id": "laptop-1", "envelope_b64": env_b64},
        )
        assert pushed.status_code == 200
        assert pushed.json()["version_seq"] == 1

        pulled = client.get("/api/v1/accounting/companies/demo_vault_api/vault/sync-pull")
        assert pulled.status_code == 200
        assert pulled.json()["exists"] is True
        assert pulled.json()["envelope_b64"] == env_b64
