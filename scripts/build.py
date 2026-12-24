"""Deterministic build: source surfaces into dist/, then generate config.

One command produces the deployable tree. Previously dist/ was maintained
by hand, which is how five surfaces ended up serving a different document
than the repository contained.

    python scripts/build.py            # build
    python scripts/build.py --check    # fail if dist/ is stale or missing
    python scripts/build.py --check-all   # also report working-tree drift

The check mode is what CI runs, so a stale dist/ fails the pipeline instead
of being discovered by a visitor.
"""

from __future__ import annotations

import argparse
import filecmp
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Windows ships npx as a .cmd shim, which subprocess cannot resolve.
_NPX = 'npx.cmd' if os.name == 'nt' else 'npx'
DIST = ROOT / "dist"

# Copied verbatim from source.
SURFACES = [
    "index.html",
    "aria.html",
    "marketer.html",
    "guardian.html",
    "guardian_mobile.html",
    "guardian_angel_app.html",
    "hrms.html",
    "crm.html",
    "dashboard.html",
    "techsupport.html",
    "creator_studio.html",
    "realtor_sales_console.html",
    "admin.html",
    "cocopeat.html",
    "field_pitch.html",
    "security.html",
    "api-docs.html",
    "assets/algorise-shell.js",
    "algorise-payroll/advance-salaries.html",
    "algorise-payroll/app-settings.html",
    "algorise-payroll/assets/algorise_brand_banner.png",
    "algorise-payroll/assets/fonts/feather.ttf",
    "algorise-payroll/assets/fonts/feather.woff",
    "algorise-payroll/assets/logo.jpg",
    "algorise-payroll/assets/default-avatar.png",
    "algorise-payroll/assets/logo.png",
    "algorise-payroll/assets/flags/4x3/de.svg",
    "algorise-payroll/assets/flags/4x3/es.svg",
    "algorise-payroll/assets/flags/4x3/fr.svg",
    "algorise-payroll/assets/flags/4x3/in.svg",
    "algorise-payroll/assets/flags/4x3/ir.svg",
    "algorise-payroll/assets/flags/4x3/np.svg",
    "algorise-payroll/assets/flags/4x3/pt.svg",
    "algorise-payroll/assets/flags/4x3/ru.svg",
    "algorise-payroll/assets/flags/4x3/sa.svg",
    "algorise-payroll/assets/flags/4x3/us.svg",
    "algorise-payroll/assets/vendor/aadhaar-ocr.js",
    "algorise-payroll/assets/vendor/ai-assistant.css",
    "algorise-payroll/assets/vendor/attendance-core.js",
    "algorise-payroll/assets/vendor/cloud-sync.js",
    "algorise-payroll/assets/vendor/core.css",
    "algorise-payroll/assets/vendor/core.js",
    "algorise-payroll/assets/vendor/dashboard-light.js",
    "algorise-payroll/assets/vendor/feather.min.js",
    "algorise-payroll/assets/vendor/feather.ttf",
    "algorise-payroll/assets/vendor/feather.woff",
    "algorise-payroll/assets/vendor/flag-icon.min.css",
    "algorise-payroll/assets/vendor/hrms-pages.js",
    "algorise-payroll/assets/vendor/iconfont.css",
    "algorise-payroll/assets/vendor/jmfu2-seed.js",
    "algorise-payroll/assets/vendor/mobile-app.js",
    "algorise-payroll/assets/vendor/mobile-responsive.css",
    "algorise-payroll/assets/vendor/mobile-responsive.js",
    "algorise-payroll/assets/vendor/mobile-tailwind.min.css",
    "algorise-payroll/assets/vendor/payroll-core.js",
    "algorise-payroll/assets/vendor/stock-core.js",
    "algorise-payroll/assets/vendor/style.css",
    "algorise-payroll/assets/vendor/template.js",
    "algorise-payroll/attendance-logs.html",
    "algorise-payroll/attendance-report.html",
    "algorise-payroll/attendance-settings.html",
    "algorise-payroll/attendance.html",
    "algorise-payroll/awards.html",
    "algorise-payroll/biometric-devices.html",
    "algorise-payroll/branches.html",
    "algorise-payroll/browser-extension.html",
    "algorise-payroll/canteen.html",
    "algorise-payroll/cctv-sentinel.html",
    "algorise-payroll/companies.html",
    "algorise-payroll/company-features.html",
    "algorise-payroll/company-management.html",
    "algorise-payroll/company.html",
    "algorise-payroll/complaint.html",
    "algorise-payroll/daily-credit.html",
    "algorise-payroll/departments.html",
    "algorise-payroll/docs/index.html",
    "algorise-payroll/employee-create.html",
    "algorise-payroll/employee-loans.html",
    "algorise-payroll/employee-management.html",
    "algorise-payroll/employee-master.html",
    "algorise-payroll/employee-salaries.html",
    "algorise-payroll/employees.html",
    "algorise-payroll/extension.zip",
    "algorise-payroll/extension/background.js",
    "algorise-payroll/extension/content.js",
    "algorise-payroll/extension/icons/icon-128.png",
    "algorise-payroll/extension/icons/icon-16.png",
    "algorise-payroll/extension/icons/icon-48.png",
    "algorise-payroll/extension/manifest.json",
    "algorise-payroll/extension/popup.css",
    "algorise-payroll/extension/popup.html",
    "algorise-payroll/extension/popup.js",
    "algorise-payroll/face-kiosk.html",
    "algorise-payroll/face-profiles.html",
    "algorise-payroll/feature-control.html",
    "algorise-payroll/fiscal-year.html",
    "algorise-payroll/general-settings.html",
    "algorise-payroll/holidays.html",
    "algorise-payroll/hr-setup.html",
    "algorise-payroll/index.html",
    "algorise-payroll/leave-approval.html",
    "algorise-payroll/leave-management.html",
    "algorise-payroll/leave-request.html",
    "algorise-payroll/leaves.html",
    "algorise-payroll/location-logs.html",
    "algorise-payroll/login.html",
    "algorise-payroll/machines.html",
    "algorise-payroll/manifest.webmanifest",
    "algorise-payroll/mobile.html",
    "algorise-payroll/sw.js",
    "algorise-payroll/mobile/icons/icon-192.png",
    "algorise-payroll/mobile/icons/icon-512.png",
    "algorise-payroll/mobile/index.html",
    "algorise-payroll/mobile/manifest.webmanifest",
    "algorise-payroll/mobile/sw.js",
    "algorise-payroll/monthly-report.html",
    "algorise-payroll/nfc.html",
    "algorise-payroll/notice-board.html",
    "algorise-payroll/notifications.html",
    "algorise-payroll/office-times.html",
    "algorise-payroll/payment-currency.html",
    "algorise-payroll/payroll-management.html",
    "algorise-payroll/payroll.html",
    "algorise-payroll/posts.html",
    "algorise-payroll/projects-create.html",
    "algorise-payroll/projects.html",
    "algorise-payroll/promotion.html",
    "algorise-payroll/qr.html",
    "algorise-payroll/recruitment.html",
    "algorise-payroll/reimbursements.html",
    "algorise-payroll/resignation.html",
    "algorise-payroll/roles.html",
    "algorise-payroll/routers.html",
    "algorise-payroll/salary-components.html",
    "algorise-payroll/shift-management.html",
    "algorise-payroll/static-pages.html",
    "algorise-payroll/stock-inventory.html",
    "algorise-payroll/stock-inward.html",
    "algorise-payroll/stock-management.html",
    "algorise-payroll/stock-outward.html",
    "algorise-payroll/supervisor-credits.html",
    "algorise-payroll/supervisor-monthly.html",
    "algorise-payroll/supervisor-payroll-columns.html",
    "algorise-payroll/supervisor-payroll-sheet.html",
    "algorise-payroll/supervisor.html",
    "algorise-payroll/support.html",
    "algorise-payroll/tadas.html",
    "algorise-payroll/tax-report.html",
    "algorise-payroll/termination.html",
    "algorise-payroll/theme-color.html",
    "algorise-payroll/time-leave-request.html",
    "algorise-payroll/transfer.html",
    "algorise-payroll/user-management.html",
    "algorise-payroll/users.html",
    "algorise-payroll/warning.html",
    "algorise-accounting/index.html",
    "algorise-accounting/download.html",
    "algorise-accounting/guides.html",
    "algorise-accounting/booksos.css",
    "algorise-accounting/offline-sync.js",
    "algorise-accounting/app.js",
    "algorise-accounting/qr.js",
    "algorise-accounting/barcode.js",
    "algorise-accounting/invoice-print.js",
    "algorise-accounting/tally-pro-print.js",
    "algorise-accounting/tally-pro.js",
    "algorise-accounting/manifest.webmanifest",
    "algorise-accounting/sw.js",
    "algorise-accounting/samples/tally_sample_masters.xml",
    "algorise-accounting/samples/tally_sample_daybook.xml",
    "algorise-accounting/samples/bank_statement_sample.csv",
    "algorise-accounting/ca-console.html",
    "algorise-accounting/ca-console.js",
    "algorise-accounting/billing-admin.html",
    "algorise-accounting/billing-admin.js",
    "algorise-accounting/docs/ALGORISE_ACCOUNTING_MASTER_BLUEPRINT.md",
    "compare/manychat-alternative.html",
    "compare/wati-alternative.html",
    "compare/tally-alternative.html",
    "industry/diamond-cvd-sales-agent.html",
    "industry/textile-saree-wholesale-ai-agent.html",
    "industry/real-estate-whatsapp-ai.html",
    "industry/b2b-lead-defense.html",
]

# Copied verbatim from source (assets and static root files).
STATIC_FILES = ["CNAME", "robots.txt", "sitemap.xml", "brand.js", "manifest.webmanifest", "sw.js", "crm-manifest.webmanifest", "crm-sw.js"]
STATIC_DIRS = ["assets"]


# Generated from source rather than maintained by hand.
#   200.html           - SPA fallback for static hosts that use it
#   cocopeat/index.html - clean-URL variant of cocopeat.html
GENERATED = {
    "200.html": "index.html",
    "cocopeat/index.html": "cocopeat.html",
    "guardian/index.html": "guardian.html",
    "mobile/index.html": "guardian_mobile.html",
    "aria/index.html": "aria.html",
    "marketer/index.html": "marketer.html",
    "hrms/index.html": "hrms.html",
    "crm/index.html": "crm.html",
}

OFFLINE_ZIP_REL = "algorise-accounting/downloads/Algorise-BooksOS-Offline-Desktop.zip"
GENERATED_ARCHIVES = {OFFLINE_ZIP_REL}


def _zip_write_file(zf: zipfile.ZipFile, src: Path, arcname: str) -> None:
    """Write a file deterministically into a zip archive with Windows CRLF on .bat scripts."""
    data = src.read_bytes()
    if src.suffix.lower() == ".bat":
        data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    zinfo = zipfile.ZipInfo(arcname, date_time=(2026, 12, 10, 0, 0, 0))
    zinfo.compress_type = zipfile.ZIP_DEFLATED
    zinfo.external_attr = 0o644 << 16
    zf.writestr(zinfo, data)


DESKTOP_REQUIREMENTS = """# Lightweight offline desktop dependencies for Algorise BooksOS (Python 3.10-3.14)
fastapi>=0.115,<1.0
uvicorn[standard]>=0.30,<1.0
pydantic>=2.7,<3.0
pydantic-settings>=2.2,<3.0
python-dotenv>=1.0
python-multipart>=0.0.9
httpx>=0.27
cryptography>=42.0
redis>=5.0
structlog>=24.1
python-json-logger>=2.0
prometheus-client>=0.20
colorama>=0.4.6; sys_platform == "win32"
"""


def build_offline_desktop_zip() -> str:
    """Package lightweight, self-contained Offline Desktop BooksOS kit (<2 MB) into dist/."""
    dest = DIST / OFFLINE_ZIP_REL
    dest.parent.mkdir(parents=True, exist_ok=True)
    bundle_root = "AlgoriseBooksOS"
    top_files = [
        "Setup_Offline_Desktop.bat",
        "Setup_Wizard.ps1",
        "Launch_BooksOS.bat",
        "Launch_BooksOS.vbs",
        "Install_BooksOS_Other_Drive.bat",
        "Create_Desktop_Shortcut.bat",
        "Uninstall_BooksOS.ps1",
        "booksos_desktop.py",
        "requirements.txt",
        "scripts/gen_config.py",
        "assets/booksos.ico",
        "assets/booksos-icon-64.png",
        "assets/booksos-icon-192.png",
    ]
    books_assets = {
        "assets/booksos.ico",
        "assets/booksos-icon-64.png",
        "assets/booksos-icon-192.png",
        "assets/booksos-icon-512.png",
        "assets/logo.jpg",
        "assets/icon-192.png",
        "assets/icon-512.png",
        "assets/algorise-shell.js",
    }
    tmp_zip = dest.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in top_files:
            p = ROOT / rel
            if p.is_file():
                _zip_write_file(zf, p, f"{bundle_root}/{rel}")
        zinfo_req = zipfile.ZipInfo(f"{bundle_root}/requirements_desktop.txt", date_time=(2026, 12, 10, 0, 0, 0))
        zinfo_req.compress_type = zipfile.ZIP_DEFLATED
        zinfo_req.external_attr = 0o644 << 16
        zf.writestr(zinfo_req, DESKTOP_REQUIREMENTS.encode("utf-8"))
        engine_dir = ROOT / "engine"
        if engine_dir.is_dir():
            for p in sorted(engine_dir.rglob("*")):
                if not p.is_file():
                    continue
                rel = p.relative_to(ROOT).as_posix()
                if "__pycache__" in rel or rel.endswith(".pyc") or rel.startswith("engine/packages/"):
                    continue
                _zip_write_file(zf, p, f"{bundle_root}/{rel}")
        # Include pre-built dist/ static runtime needed by offline engine/main.py cleanly
        for p in sorted(DIST.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(DIST).as_posix()
            if rel.startswith("algorise-accounting/downloads/") or rel.endswith(".zip"):
                continue
            if rel in {"app.css", "config.js"} or rel in books_assets or rel.startswith("algorise-accounting/"):
                _zip_write_file(zf, p, f"{bundle_root}/dist/{rel}")
    tmp_zip.replace(dest)
    return OFFLINE_ZIP_REL


def sync(verbose: bool = True) -> list[str]:
    """Copy source into dist. Returns the list of copied paths."""
    copied: list[str] = []
    DIST.mkdir(parents=True, exist_ok=True)

    for rel in SURFACES + STATIC_FILES:
        src = ROOT / rel
        if not src.exists():
            continue
        dest = DIST / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied.append(rel)

    for rel in STATIC_DIRS:
        src = ROOT / rel
        if not src.is_dir():
            continue
        dest = DIST / rel
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(src, dest, ignore=shutil.ignore_patterns("*.pyc", "__pycache__"))
        copied.append(f"{rel}/")

    for dest_rel, source_rel in GENERATED.items():
        src = ROOT / source_rel
        if not src.exists():
            continue
        dest = DIST / dest_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied.append(f"{dest_rel} (from {source_rel})")

    # Compile Tailwind at build time (prefer local node_modules binary when installed).
    _local_tw = ROOT / 'node_modules' / '.bin' / ('tailwindcss.cmd' if os.name == 'nt' else 'tailwindcss')
    _tw_cmd = [str(_local_tw)] if _local_tw.exists() else [_NPX, 'tailwindcss']
    try:
        r = subprocess.run(
            [*_tw_cmd, '-i', 'app.css', '-o', str(DIST / 'app.css'), '--minify'],
            cwd=ROOT, capture_output=True, text=True, timeout=45,
        )
    except Exception as e:
        class _FakeR:
            returncode = 1
            stdout = ''
            stderr = str(e)
        r = _FakeR()
    if r.returncode != 0:
        print(f'  WARNING: tailwind build failed:\n{(r.stdout + r.stderr)[-500:]}')
        fallback = ROOT / 'assets' / 'app.compiled.css'
        if fallback.exists():
            shutil.copy2(fallback, DIST / 'app.css')
            size = (DIST / 'app.css').stat().st_size
            copied.append(f'app.css ({size // 1024} KB from fallback)')
            print(f'  INFO: restored precompiled fallback stylesheet ({size // 1024} KB)')
        else:
            raise RuntimeError('Tailwind failed and no precompiled fallback exists!')
    else:
        size = (DIST / 'app.css').stat().st_size
        copied.append(f'app.css ({size // 1024} KB compiled)')
        fallback = ROOT / 'assets' / 'app.compiled.css'
        shutil.copy2(DIST / 'app.css', fallback)

    if not (DIST / 'app.css').exists() or (DIST / 'app.css').stat().st_size < 1000:
        raise RuntimeError('FATAL: dist/app.css is missing or smaller than 1KB!')

    # config.js is generated, never copied.
    cfg = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "gen_config.py")],
        cwd=ROOT, capture_output=True, text=True,
    )
    if cfg.returncode != 0:
        print(f"  gen_config failed:\n{cfg.stderr}")
        raise SystemExit(1)
    copied.append("config.js")
    copied.append(build_offline_desktop_zip())

    if verbose:
        print(f"  built {len(copied)} entries into dist/")
    return copied


def is_stale() -> list[str]:
    """Files where dist/ does not match source, or dist/ is missing."""
    stale: list[str] = []
    for rel in SURFACES + STATIC_FILES:
        src, dest = ROOT / rel, DIST / rel
        if not src.exists():
            continue
        if not dest.exists():
            stale.append(f"{rel} (missing from dist/)")
        elif not filecmp.cmp(src, dest, shallow=False):
            stale.append(f"{rel} (differs from source)")

    if not (DIST / "config.js").exists():
        stale.append("config.js (missing; run gen_config.py)")
    if not (DIST / "app.css").exists() or (DIST / "app.css").stat().st_size < 1000:
        stale.append("app.css (missing or uncompiled in dist/)")
    zip_path = DIST / OFFLINE_ZIP_REL
    if not zip_path.exists() or zip_path.stat().st_size < 10_000:
        stale.append(f"{OFFLINE_ZIP_REL} (missing or incomplete; run scripts/build.py)")
    return stale


def untracked_in_dist() -> list[str]:
    """Files in dist/ with no counterpart in source.

    These are leftovers from the hand-maintained era. After a build they
    should not exist, because dist/ is fully derived.
    """
    expected = (
        set(SURFACES) | set(STATIC_FILES) | {"config.js", "app.css"} | set(STATIC_DIRS)
        | set(GENERATED) | set(GENERATED_ARCHIVES)
    )
    found = []
    for p in DIST.rglob("*"):
        if p.is_dir():
            continue
        rel = str(p.relative_to(DIST)).replace("\\", "/")
        top = rel.split("/")[0]
        if rel in expected or top in STATIC_DIRS:
            continue
        found.append(rel)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="report staleness without rebuilding")
    parser.add_argument("--check-all", action="store_true",
                        help="also list untracked files in dist/")
    args = parser.parse_args()

    if args.check or args.check_all:
        stale = is_stale()
        print("\n  BUILD CHECK\n  " + "-" * 52)
        if stale:
            print(f"  {len(stale)} stale item(s):")
            for s in stale:
                print(f"    {s}")
            print("\n  Fix with: python scripts/build.py\n")
            return 1
        print("  dist/ matches source.")

        if args.check_all:
            extra = untracked_in_dist()
            if extra:
                print(f"\n  {len(extra)} untracked file(s) in dist/:")
                for e in extra[:15]:
                    print(f"    {e}")
                print()
            else:
                print("  no untracked files in dist/.")
        print()
        return 0

    sync()
    stale = is_stale()
    if stale:
        print("  WARNING: build completed but these still differ:")
        for s in stale:
            print(f"    {s}")
        return 1
    print("  dist/ is current.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())