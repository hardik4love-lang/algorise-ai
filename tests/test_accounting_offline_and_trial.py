"""
Offline PWA, Desktop Launcher, 7-Day Trial, Vault Restore & POS Launch Regression Tests.
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import booksos_desktop
from engine.accounting import AccountingStore
from engine.accounting_commercial import (
    PLAN_CATALOG,
    TRIAL_DAYS,
    get_company_entitlement,
    register_business_workspace,
)


def test_seven_day_trial_duration_and_expiry_gate(tmp_path):
    assert TRIAL_DAYS == 7
    assert PLAN_CATALOG["TRIAL"]["name"] == "7-Day Free Trial"
    assert PLAN_CATALOG["TRIAL"]["badge"] == "7-Day Trial"

    store = AccountingStore(db_path=tmp_path / "trial7.sqlite")
    reg = register_business_workspace(
        store,
        business_name="Seven Day Textiles",
        owner_name="Neha Shah",
        email="neha@sevenday.in",
        pin="4321",
        gstin="24AABCS1122K1Z3",
    )
    cid = reg["active_company"]["company_id"]
    created = datetime.fromisoformat(reg["active_company"]["created_at"])
    valid_until = datetime.fromisoformat(reg["active_company"]["valid_until"])
    span_days = (valid_until - created).total_seconds() / 86400.0
    assert 6.95 <= span_days <= 7.05

    ok_now, _ = get_company_entitlement(store, cid, "voucher")
    assert ok_now is True

    expired_ts = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    with store._connect() as conn:
        conn.execute(
            "UPDATE books_accounts SET valid_until = ? WHERE company_id = ?",
            (expired_ts, cid),
        )

    ok_expired, msg = get_company_entitlement(store, cid, "voucher")
    assert ok_expired is False
    assert "7-day free trial" in msg


def test_offline_desktop_launcher_helpers_and_environment(tmp_path, monkeypatch):
    target_dir = tmp_path / "offline_vault"
    monkeypatch.delenv("ALGORISE_ACCOUNTING_DIR", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "development")

    env_paths = booksos_desktop.configure_offline_environment(str(target_dir))
    assert Path(env_paths["accounting_dir"]).resolve() == target_dir.resolve()
    assert Path(env_paths["accounting_dir"]).is_dir()
    assert os.environ["ALGORISE_ACCOUNTING_DIR"] == str(target_dir.resolve())

    port, already_running = booksos_desktop.choose_port("127.0.0.1", preferred_port=59991)
    assert isinstance(port, int) and port > 0
    assert already_running in (True, False)


def test_offline_pwa_assets_barcode_pos_and_vault_restore_e2e(tmp_path, monkeypatch):
    from scripts.build import sync

    sync(verbose=False)

    import engine.accounting_routes as accounting_routes

    monkeypatch.setattr(
        accounting_routes,
        "accounting_store",
        AccountingStore(db_path=tmp_path / "pwa_pos_api.db"),
    )
    previous = dict(os.environ)
    os.environ["ENVIRONMENT"] = "development"
    os.environ["MIGRATE_ON_START"] = "false"
    os.environ["REDIS_REQUIRED"] = "false"
    os.environ["ENABLE_EMBEDDED_SCHEDULER"] = "false"
    os.environ["FOUNDER_UPI_VPA"] = "demo95624@kotak811"
    os.environ["FOUNDER_UPI_NAME"] = "HARDIK KAKKAD"

    try:
        from fastapi.testclient import TestClient
        from engine.main import app

        with TestClient(app) as client:
            manifest_resp = client.get("/algorise-accounting/manifest.webmanifest")
            assert manifest_resp.status_code == 200
            manifest = json.loads(manifest_resp.text)
            assert manifest["id"] == "/algorise-accounting/"
            assert manifest["display"] == "standalone"
            icon_paths = [i["src"] for i in manifest["icons"]]
            assert "/assets/icon-192.png" in icon_paths
            assert "/assets/icon-512.png" in icon_paths

            for asset_path in (
                "/algorise-accounting/sw.js",
                "/algorise-accounting/offline-sync.js",
                "/algorise-accounting/invoice-print.js",
                "/assets/icon-192.png",
                "/assets/icon-512.png",
                "/algorise-accounting/index.html",
                "/compare/tally-alternative.html",
            ):
                r = client.get(asset_path)
                assert r.status_code == 200, f"{asset_path} returned {r.status_code}"

            html = client.get("/algorise-accounting/index.html").text
            assert 'rel="manifest"' in html
            assert 'id="offlineStatusPill"' in html
            assert 'id="installPwaBtn"' in html
            assert 'id="posBarcodeScan"' in html
            assert 'id="stBarcode"' in html
            assert 'id="printToggleThermalBtn"' in html
            assert "Start 7-Day Free Trial" in html
            assert "14-day" not in html.lower()

            inv_js = client.get("/algorise-accounting/invoice-print.js").text
            assert "openThermalReceiptModal" in inv_js
            assert "Sandbox Preview" in inv_js

            plans = client.get("/api/v1/accounting/plans").json()["plans"]
            assert plans["TRIAL"]["name"] == "7-Day Free Trial"

            reg = client.post(
                "/api/v1/accounting/workspace/register",
                json={
                    "business_name": "Kakkad Silks POS",
                    "owner_name": "Hardik",
                    "email": "pos@kakkadsilks.in",
                    "pin": "5624",
                    "gstin": "24AABCK1122D1Z9",
                },
            ).json()
            cid = reg["active_company"]["company_id"]
            hdr = {"X-Algorise-Key": reg["api_key"]}

            # Barcode field persisted on stock items
            st_resp = client.post(
                f"/api/v1/accounting/companies/{cid}/stock-items",
                headers=hdr,
                json={
                    "name": "Banarasi Saree SKU1",
                    "barcode": "8901234500011",
                    "hsn_code": "5407",
                    "gst_rate": 5.0,
                    "base_unit": "Pcs",
                    "selling_rate": 1500.0,
                    "purchase_rate": 1000.0,
                    "opening_qty": 25.0,
                    "opening_value": 25000.0,
                },
            )
            assert st_resp.status_code == 200
            assert st_resp.json()["barcode"] == "8901234500011"

            # Order checkout includes configured Kotak UPI URI
            ord_resp = client.post(
                f"/api/v1/accounting/companies/{cid}/billing/orders",
                headers=hdr,
                json={"plan_tier": "STARTER", "payment_method": "UPI_MANUAL"},
            )
            assert ord_resp.status_code == 200
            assert "demo95624%40kotak811" in ord_resp.json()["upi_uri"]
            assert ord_resp.json()["payment_rails"]["upi_configured"] is True

            # Browser-decrypted v2 snapshot persists cleanly and stays idempotent on replay
            v2_snap = {
                "schema": "algorise_booksos_v2",
                "state": {
                    "company": {"name": "Kakkad Silks POS", "gstin": "24AABCK1122D1Z9", "stateCode": "24"},
                    "ledgers": [
                        {"name": "Cash Counter", "parentGroup": "Cash-in-Hand", "openingPaise": 500000, "openingDrCr": "DR"},
                        {"name": "Counter Capital", "parentGroup": "Capital Account", "openingPaise": 500000, "openingDrCr": "CR"},
                    ],
                    "stockItems": [
                        {"name": "POS Lace Roll", "barcode": "8901234500099", "hsn_code": "5407", "base_unit": "Pcs", "gst_rate": 5, "selling_rate": 250, "purchase_rate": 180, "opening_qty": 40}
                    ],
                    "vouchers": [
                        {
                            "voucherType": "SALES",
                            "voucherNo": "POS-001",
                            "date": "2026-12-08",
                            "narration": "Counter cash bill",
                            "status": "POSTED",
                            "entries": [
                                {"ledgerName": "Cash Counter", "drCr": "DR", "amountPaise": 105000, "billRef": "POS-001"},
                                {"ledgerName": "Sales GST", "drCr": "CR", "amountPaise": 105000, "billRef": ""},
                            ],
                        }
                    ],
                },
            }
            r1 = client.post(
                f"/api/v1/accounting/companies/{cid}/vault/restore-snapshot",
                headers=hdr,
                json={"snapshot": v2_snap},
            )
            assert r1.status_code == 200
            assert r1.json()["restored_vouchers"] == 1
            assert r1.json()["restored_stock_items"] == 1
            assert r1.json()["trial_balance_balanced"] is True

            # Second restore must skip identical voucher rather than double-posting
            r2 = client.post(
                f"/api/v1/accounting/companies/{cid}/vault/restore-snapshot",
                headers=hdr,
                json={"snapshot": v2_snap},
            )
            assert r2.status_code == 200
            assert r2.json()["restored_vouchers"] == 0
            assert r2.json()["skipped_duplicates"] == 1
    finally:
        os.environ.clear()
        os.environ.update(previous)


def test_launch_security_audit_hardening(tmp_path, monkeypatch):
    from engine.config import Settings

    # 1. Production safety must not crash when MIGRATE_ON_START=False & secrets are set
    prod_cfg = Settings(
        environment="production",
        migrate_on_start=False,
        enforce_production_security=True,
        secret_key="prod-secret-xyz-32-chars-minimum-ok",
        admin_secret="prod-admin-xyz-32-chars-minimum-ok",
        fb_app_secret="prod-fb-xyz-32-chars-minimum-ok",
    )
    prod_cfg.validate_production_safety()

    import engine.accounting_routes as accounting_routes
    import engine.accounting_tally_pro_routes as tally_pro_routes

    store = AccountingStore(db_path=tmp_path / "hardening.db")
    monkeypatch.setattr(accounting_routes, "accounting_store", store)
    monkeypatch.setattr(tally_pro_routes, "accounting_store", store)
    previous = dict(os.environ)
    os.environ["ENVIRONMENT"] = "development"
    os.environ["MIGRATE_ON_START"] = "false"
    os.environ["REDIS_REQUIRED"] = "false"
    os.environ["ENABLE_EMBEDDED_SCHEDULER"] = "false"

    try:
        from fastapi.testclient import TestClient
        from engine.main import app

        with TestClient(app) as client:
            reg = client.post(
                "/api/v1/accounting/workspace/register",
                json={
                    "business_name": "Audit Safe Pvt Ltd",
                    "owner_name": "Hardik",
                    "email": "safe@audit.in",
                    "pin": "9876",
                    "gstin": "24AABCA1234F1Z5",
                },
            ).json()
            cid = reg["active_company"]["company_id"]
            hdr = {"X-Algorise-Key": reg["api_key"]}

            # 2. Viewer API key blocked on mutations (403)
            v_block = client.post(
                f"/api/v1/accounting/companies/{cid}/ledgers",
                headers={"X-Algorise-Key": "alg_readonly_key_002"},
                json={"name": "Rogue Ledger", "parent_group": "Indirect Expenses"},
            )
            assert v_block.status_code == 403

            # 3. Demo CA firm cannot link real tenant company
            ca_block = client.post(
                "/api/v1/accounting/ca/demo_ca_firm_01/clients",
                json={
                    "firm_name": "Fake CA",
                    "company_id": cid,
                    "company_name": "Victim Corp",
                    "company_gstin": "24AABCA1234F1Z5",
                },
            )
            assert ca_block.status_code == 403

            # 4. Trial 25-voucher cap enforced on /vouchers/pro too
            for idx in range(25):
                ok = client.post(
                    f"/api/v1/accounting/companies/{cid}/vouchers/pro",
                    headers=hdr,
                    json={
                        "voucher_type": "JOURNAL",
                        "voucher_no": f"JV-{idx+1}",
                        "voucher_date": "2026-12-08",
                        "entries": [
                            {"ledger_name": "Cash", "dr_cr": "DR", "amount": 100.0},
                            {"ledger_name": "Capital Account", "dr_cr": "CR", "amount": 100.0},
                        ],
                    },
                )
                assert ok.status_code == 200
            cap_hit = client.post(
                f"/api/v1/accounting/companies/{cid}/vouchers/pro",
                headers=hdr,
                json={
                    "voucher_type": "JOURNAL",
                    "voucher_no": "JV-26",
                    "voucher_date": "2026-12-08",
                    "entries": [
                        {"ledger_name": "Cash", "dr_cr": "DR", "amount": 100.0},
                        {"ledger_name": "Capital Account", "dr_cr": "CR", "amount": 100.0},
                    ],
                },
            )
            assert cap_hit.status_code == 402

            # 5. Paid plan expiry enforces HTTP 402
            with store._connect() as conn:
                conn.execute(
                    "UPDATE books_accounts SET plan_tier='STARTER', license_status='PAID_ACTIVE', valid_until='2020-01-01T00:00:00+00:00' WHERE company_id=?",
                    (cid,),
                )
            paid_expired = client.post(
                f"/api/v1/accounting/companies/{cid}/vouchers",
                headers=hdr,
                json={
                    "voucher_type": "JOURNAL",
                    "voucher_no": "JV-27",
                    "voucher_date": "2026-12-08",
                    "entries": [
                        {"ledger_name": "Cash", "dr_cr": "DR", "amount": 100.0},
                        {"ledger_name": "Capital Account", "dr_cr": "CR", "amount": 100.0},
                    ],
                },
            )
            assert paid_expired.status_code == 402
    finally:
        os.environ.clear()
        os.environ.update(previous)


def test_non_c_drive_protection_and_rolling_sqlite_backup(tmp_path, monkeypatch):
    from contextlib import closing
    import sqlite3

    acct_dir = tmp_path / "data" / "accounting"
    store = AccountingStore(db_path=acct_dir / "books_os.db")
    store.ensure_company("nonc_comp", "D-Drive Silks", gstin="24AABCA1234F1Z5")

    baks = []
    for _ in range(4):
        p = booksos_desktop.create_rolling_sqlite_backup(acct_dir, keep=3)
        assert p is not None and p.is_file()
        baks.append(p)

    bak_dir = booksos_desktop.resolve_rolling_backup_dir(acct_dir)
    kept = list(bak_dir.glob("books_os_auto_*.sqlite.bak"))
    assert len(kept) == 3
    with closing(sqlite3.connect(str(kept[0]))) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    info = booksos_desktop.inspect_storage_protection(acct_dir)
    assert info["rolling_backup_count"] == 3
    assert info["latest_backup_at"]

    # Windowless pythonw.exe stdio guard handles None stdout/stderr without uvicorn logging crash
    prev_out, prev_err = sys.stdout, sys.stderr
    try:
        sys.stdout = None
        sys.stderr = None
        log_file = tmp_path / "windowless_test.log"
        booksos_desktop._ensure_windowless_stdio(str(log_file))
        assert sys.stdout is not None and sys.stderr is not None
        assert sys.stdout.isatty() is False
        import uvicorn
        cfg = uvicorn.Config("engine.booksos_desktop_app:app", host="127.0.0.1", port=0, log_level="warning", use_colors=False)
        assert cfg.use_colors is False

        # Maximized preference writer persists window_placement_popup.maximized=True
        prof = tmp_path / "edge_prof"
        (prof / "Default").mkdir(parents=True, exist_ok=True)
        (prof / "Default" / "Preferences").write_text('{"browser": {"window_placement_popup": {"maximized": false}}}', encoding="utf-8")
        booksos_desktop._ensure_maximized_profile_prefs(str(prof))
        prefs = json.loads((prof / "Default" / "Preferences").read_text(encoding="utf-8"))
        assert prefs["browser"]["window_placement_popup"]["maximized"] is True
        assert prefs["browser"]["window_placement"]["maximized"] is True
    finally:
        for stream in (sys.stdout, sys.stderr):
            if stream not in (prev_out, prev_err, None):
                try:
                    stream.close()
                except OSError:
                    pass
        sys.stdout, sys.stderr = prev_out, prev_err

    # Frozen build picks detected non-C: fixed drive cleanly when writable and no legacy C: DB exists
    mock_non_c = tmp_path / "mock_d_drive"
    monkeypatch.setattr(booksos_desktop.sys, "frozen", True, raising=False)
    monkeypatch.setattr(booksos_desktop, "detect_non_system_fixed_drives", lambda: [str(mock_non_c)])
    monkeypatch.setattr(booksos_desktop, "_read_persisted_storage_root", lambda: None)
    monkeypatch.delenv("ALGORISE_BOOKS_HOME", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "empty_localappdata"))
    chosen = booksos_desktop.resolve_runtime_storage_root(None, prefer_non_c=True)
    assert chosen.resolve() == (mock_non_c / "AlgoriseBooksOS").resolve()


def test_zero_loss_cloud_mirror_entitlement_and_offline_sync_guards(tmp_path, monkeypatch):
    from scripts.build import sync

    sync(verbose=False)

    import engine.accounting_routes as accounting_routes

    store = AccountingStore(db_path=tmp_path / "mirror_api.db")
    monkeypatch.setattr(accounting_routes, "accounting_store", store)
    previous = dict(os.environ)
    os.environ["ENVIRONMENT"] = "development"
    os.environ["MIGRATE_ON_START"] = "false"
    os.environ["REDIS_REQUIRED"] = "false"
    os.environ["ENABLE_EMBEDDED_SCHEDULER"] = "false"

    try:
        from fastapi.testclient import TestClient
        from engine.main import app

        with TestClient(app) as client:
            health = client.get("/api/v1/accounting/system/storage-health")
            assert health.status_code == 200
            hdata = health.json()
            assert hdata["mode"] == "desktop_local"
            assert hdata["wal_mode"] is True

            # Verify production mode masks host paths cleanly
            monkeypatch.setenv("ENVIRONMENT", "production")
            import engine.config as cfg_mod
            cfg_mod.get_settings.cache_clear()
            prod_health = client.get("/api/v1/accounting/system/storage-health").json()
            assert prod_health["mode"] == "cloud_managed"
            assert prod_health["is_protected_non_c"] is True
            monkeypatch.setenv("ENVIRONMENT", "development")
            cfg_mod.get_settings.cache_clear()

            # Register local Desktop workspace and destination Cloud workspace
            local_reg = client.post(
                "/api/v1/accounting/workspace/register",
                json={
                    "business_name": "Kakkad Desktop Store",
                    "owner_name": "Hardik",
                    "email": "desktop@kakkad.in",
                    "pin": "1122",
                    "gstin": "24AABCA1234F1Z5",
                },
            ).json()
            l_cid = local_reg["active_company"]["company_id"]
            l_hdr = {"X-Algorise-Key": local_reg["api_key"]}

            cloud_reg = client.post(
                "/api/v1/accounting/workspace/register",
                json={
                    "business_name": "Kakkad Cloud Mirror",
                    "owner_name": "Hardik",
                    "email": "cloud@kakkad.in",
                    "pin": "3344",
                    "gstin": "24AABCA1234F1Z5",
                },
            ).json()
            c_cid = cloud_reg["active_company"]["company_id"]
            c_hdr = {"X-Algorise-Key": cloud_reg["api_key"]}

            # Create voucher in local workspace & local SQLite checkpoint
            v_post = client.post(
                f"/api/v1/accounting/companies/{l_cid}/vouchers",
                headers=l_hdr,
                json={
                    "voucher_type": "JOURNAL",
                    "voucher_no": "DSK-101",
                    "voucher_date": "2026-12-10",
                    "narration": "Offline Desktop Sale Sync Test",
                    "entries": [
                        {"ledger_name": "Cash", "dr_cr": "DR", "amount": 5000.0},
                        {"ledger_name": "Sales GST", "dr_cr": "CR", "amount": 5000.0},
                    ],
                },
            )
            assert v_post.status_code == 200

            chk = client.post(
                f"/api/v1/accounting/companies/{l_cid}/vault/local-checkpoint",
                headers=l_hdr,
            )
            assert chk.status_code == 200
            assert chk.json()["status"] == "BACKUP_SAVED"
            assert chk.json()["rolling_backup_count"] >= 1

            snap_resp = client.get(
                f"/api/v1/accounting/companies/{l_cid}/vault/snapshot",
                headers=l_hdr,
            )
            assert snap_resp.status_code == 200
            snap = snap_resp.json()

            # Cloud Mirror enforces Starter+ entitlement (402 on Trial)
            blocked_mirror = client.post(
                f"/api/v1/accounting/companies/{c_cid}/vault/cloud-mirror",
                headers=c_hdr,
                json={"snapshot": snap, "actor": "test_trial_block"},
            )
            assert blocked_mirror.status_code == 402

            # Upgrade Cloud workspace to STARTER -> mirror succeeds & stays idempotent
            future_iso = (datetime.now(timezone.utc) + timedelta(days=365)).isoformat()
            with store._connect() as conn:
                conn.execute(
                    "UPDATE books_accounts SET plan_tier='STARTER', license_status='PAID_ACTIVE', valid_until=? WHERE company_id=?",
                    (future_iso, c_cid),
                )

            ok_mirror = client.post(
                f"/api/v1/accounting/companies/{c_cid}/vault/cloud-mirror",
                headers=c_hdr,
                json={"snapshot": snap, "actor": "desktop_cloud_mirror"},
            )
            assert ok_mirror.status_code == 200
            m_data = ok_mirror.json()
            assert m_data["restored_vouchers"] >= 1
            assert m_data["trial_balance_balanced"] is True

            # Repeat push must be 100% idempotent (zero duplicate vouchers)
            repeat_mirror = client.post(
                f"/api/v1/accounting/companies/{c_cid}/vault/cloud-mirror",
                headers=c_hdr,
                json={"snapshot": snap, "actor": "desktop_cloud_mirror"},
            )
            assert repeat_mirror.status_code == 200
            assert repeat_mirror.json()["restored_vouchers"] == 0
            assert repeat_mirror.json()["skipped_duplicates"] >= 1

            # SSRF defense on Cloud Mirror relay URL
            ssrf = client.post(
                f"/api/v1/accounting/companies/{l_cid}/vault/relay-cloud-mirror",
                headers=l_hdr,
                json={
                    "cloud_api_base": "http://169.254.169.254/latest/meta-data",
                    "cloud_company_id": c_cid,
                    "cloud_api_key": cloud_reg["api_key"],
                },
            )
            assert ssrf.status_code == 400

            # Verify Seed Sample is 100% idempotent even when clicked multiple times
            seed1 = client.post("/api/v1/accounting/companies/demo_booksos_01/seed-tally-pro-sample")
            seed2 = client.post("/api/v1/accounting/companies/demo_booksos_01/seed-tally-pro-sample")
            assert seed1.status_code == 200
            assert seed2.status_code == 200
            assert seed2.json().get("already_seeded") is True

            # Verify PWA cache bust + offline POS/invoice numbering + non-C installer script
            sw_js = client.get("/algorise-accounting/sw.js").text
            idx_html = client.get("/algorise-accounting/index.html").text
            app_js = client.get("/algorise-accounting/app.js").text
            off_js = client.get("/algorise-accounting/offline-sync.js").text
            assert "qr.js?v=20261225" in sw_js
            assert "booksos-shell-v20261225" in sw_js
            assert "barcode.js?v=20261225" in sw_js
            assert "app.js?v=20261225" in idx_html
            assert "barcode.js?v=20261225" in idx_html
            assert 'id="openBarcodeStudioBtn"' in idx_html
            assert "offline-sync.js?v=20261225" in idx_html
            assert "buildLocalPrintablePayload" in app_js
            assert "generateNextVoucherNumber" in app_js
            assert "pushDesktopToCloudMirror" in app_js
            assert "openBarcodePrintModal" in app_js
            barcode_res = client.get("/algorise-accounting/barcode.js")
            assert barcode_res.status_code == 200
            for marker in ("encodeCode128B", "A4_65", "A4_84", "TH_100150", "TH_JEWEL_8012", "booksos_custom_barcode_presets_v1"):
                assert marker in barcode_res.text
            assert "Offline browser storage is unavailable or full" in off_js
            assert (ROOT / "Install_BooksOS_Other_Drive.bat").is_file()
            assert (ROOT / "Setup_Offline_Desktop.bat").is_file()

            # Verify Offline Download Bundle, Demo Video & EN/HI/GU Guides
            import io
            import zipfile

            dl_html = client.get("/algorise-accounting/download.html")
            assert dl_html.status_code == 200
            assert "Algorise-BooksOS-Offline-Desktop.zip" in dl_html.text
            assert "booksos-demo.mp4" in dl_html.text

            g_html = client.get("/algorise-accounting/guides.html")
            assert g_html.status_code == 200
            assert "English Manual" in g_html.text
            assert "हिंदी गाइड" in g_html.text
            assert "ગુજરાતી ગાઈડ" in g_html.text

            vid = client.get("/assets/media/booksos-demo.mp4")
            assert vid.status_code == 200
            assert len(vid.content) > 100_000

            pkg = client.get("/algorise-accounting/downloads/Algorise-BooksOS-Offline-Desktop.zip")
            assert pkg.status_code == 200
            with zipfile.ZipFile(io.BytesIO(pkg.content)) as zf:
                names = set(zf.namelist())
                assert "AlgoriseBooksOS/Setup_Offline_Desktop.bat" in names
                assert "AlgoriseBooksOS/Setup_Wizard.ps1" in names
                assert "AlgoriseBooksOS/Launch_BooksOS.vbs" in names
                assert "AlgoriseBooksOS/Install_BooksOS_Other_Drive.bat" in names
                assert "AlgoriseBooksOS/Uninstall_BooksOS.ps1" in names
                assert "AlgoriseBooksOS/booksos_desktop.py" in names
                assert "AlgoriseBooksOS/dist/assets/booksos.ico" in names
                assert "AlgoriseBooksOS/dist/assets/booksos-icon-192.png" in names
                assert "AlgoriseBooksOS/requirements_desktop.txt" in names
                assert "AlgoriseBooksOS/engine/booksos_desktop_app.py" in names
                assert "AlgoriseBooksOS/dist/algorise-accounting/index.html" in names
                assert "AlgoriseBooksOS/dist/algorise-accounting/barcode.js" in names
                assert not any(n.endswith(".env") or n.endswith(".db") or ".sqlite" in n for n in names)

            # Verify lightweight desktop FastAPI entrypoint serves UI and Accounting API cleanly
            from engine.booksos_desktop_app import app as desktop_app
            with TestClient(desktop_app) as dclient:
                assert dclient.get("/health").status_code == 200
                assert dclient.get("/api/v1/accounting/plans").status_code == 200
                assert dclient.get("/algorise-accounting/index.html").status_code == 200
    finally:
        import engine.config as cfg_mod
        cfg_mod.get_settings.cache_clear()
        os.environ.clear()
        os.environ.update(previous)
