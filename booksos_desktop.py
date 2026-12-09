"""
Algorise BooksOS — Standalone Offline Desktop App Launcher (Windows / Cross-Platform)

Starts the local encrypted SQLite WAL accounting backend (`engine.main:app`) on
127.0.0.1 and opens Algorise BooksOS inside a dedicated chromeless desktop window
(Microsoft Edge / Google Chrome `--app=` mode with isolated persistent IndexedDB),
falling back cleanly to the default OS browser.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Optional


APP_PATH = "/algorise-accounting/"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def resolve_app_root() -> Path:
    """Resolve bundled or repository root cleanly in both source and frozen builds."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return Path(__file__).resolve().parent


def resolve_runtime_storage_root(custom_dir: Optional[str] = None) -> Path:
    """Pick writable directory for accounting SQLite DB, backups, and Edge profile."""
    if custom_dir:
        root = Path(custom_dir).expanduser().resolve()
    elif os.environ.get("ALGORISE_BOOKS_HOME"):
        root = Path(os.environ["ALGORISE_BOOKS_HOME"]).expanduser().resolve()
    elif getattr(sys, "frozen", False):
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        root = Path(local_app) / "AlgoriseBooksOS"
    else:
        root = Path(__file__).resolve().parent
    root.mkdir(parents=True, exist_ok=True)
    return root


def configure_offline_environment(custom_data_dir: Optional[str] = None) -> dict[str, str]:
    """Ensure local SQLite + offline accounting env vars are set before engine import."""
    storage_root = resolve_runtime_storage_root(custom_data_dir)
    if custom_data_dir:
        acct_dir = Path(custom_data_dir).expanduser().resolve()
    elif os.environ.get("ALGORISE_ACCOUNTING_DIR"):
        acct_dir = Path(os.environ["ALGORISE_ACCOUNTING_DIR"]).expanduser().resolve()
    else:
        acct_dir = storage_root / "data" / "accounting"
    acct_dir.mkdir(parents=True, exist_ok=True)

    os.environ["ALGORISE_ACCOUNTING_DIR"] = str(acct_dir)
    os.environ["ENVIRONMENT"] = os.environ.get("ALGORISE_DESKTOP_ENV", "development")
    os.environ.setdefault("MIGRATE_ON_START", "false")
    os.environ.setdefault("REDIS_REQUIRED", "false")
    os.environ.setdefault("ENABLE_EMBEDDED_SCHEDULER", "false")
    if getattr(sys, "frozen", False):
        db_file = (storage_root / "algorise_prod.db").as_posix()
        os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")

    return {
        "storage_root": str(storage_root),
        "accounting_dir": str(acct_dir),
        "profile_dir": str((storage_root / ".desktop_browser_profile").resolve()),
        "log_file": str((storage_root / "booksos_desktop.log").resolve()),
    }


def is_server_healthy(host: str, port: int, timeout: float = 1.0) -> bool:
    """Return True when /health responds with HTTP 200 on host:port."""
    try:
        req = urllib.request.Request(f"http://{host}:{port}/health", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def choose_port(host: str = DEFAULT_HOST, preferred_port: int = DEFAULT_PORT, allow_reuse: bool = True) -> tuple[int, bool]:
    """Return `(port, already_running)` reusing healthy BooksOS when allowed, else a free port."""
    if allow_reuse and is_server_healthy(host, preferred_port):
        return (preferred_port, True)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if probe.connect_ex((host, preferred_port)) != 0:
            return (preferred_port, False)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as ephem:
        ephem.bind((host, 0))
        return (int(ephem.getsockname()[1]), False)


def find_app_browser_executable() -> Optional[Path]:
    """Locate Microsoft Edge or Google Chrome for chromeless desktop `--app=` mode."""
    pf_x86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    local = os.environ.get("LOCALAPPDATA", "")

    candidates = [
        Path(pf_x86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(pf_x86) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    if local:
        candidates.extend([
            Path(local) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(local) / "Google" / "Chrome" / "Application" / "chrome.exe",
        ])

    for path in candidates:
        if path.is_file():
            return path

    for exe in ("msedge", "msedge.exe", "google-chrome", "chrome", "chromium"):
        resolved = shutil.which(exe)
        if resolved:
            return Path(resolved)
    return None


def launch_desktop_window(url: str, profile_dir: str) -> Optional[subprocess.Popen]:
    """Open BooksOS in a standalone app window or fall back to OS browser."""
    exe = find_app_browser_executable()
    if exe:
        Path(profile_dir).mkdir(parents=True, exist_ok=True)
        cmd = [
            str(exe),
            f"--app={url}",
            f"--user-data-dir={profile_dir}",
            "--window-size=1420,900",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        try:
            return subprocess.Popen(cmd)
        except OSError:
            pass
    webbrowser.open(url, new=1)
    return None


def wait_for_server(host: str, port: int, timeout_s: float = 25.0) -> bool:
    """Wait until local FastAPI server answers /health."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if is_server_healthy(host, port, timeout=0.6):
            return True
        time.sleep(0.25)
    return False


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Algorise BooksOS Offline Desktop App")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--data-dir", default=None, help="Override local SQLite data directory")
    parser.add_argument("--no-browser", action="store_true", help="Start offline server only")
    args = parser.parse_args(argv)

    paths = configure_offline_environment(args.data_dir)
    app_root = resolve_app_root()
    if str(app_root) not in sys.path:
        sys.path.insert(0, str(app_root))
    os.chdir(app_root)

    allow_reuse = args.data_dir is None and not os.environ.get("ALGORISE_BOOKS_HOME")
    port, already_running = choose_port(args.host, args.port, allow_reuse=allow_reuse)
    url = f"http://{args.host}:{port}{APP_PATH}"

    server = None
    server_thread = None

    if not already_running:
        import uvicorn

        config = uvicorn.Config(
            "engine.main:app",
            host=args.host,
            port=port,
            log_level="warning",
            workers=1,
        )
        server = uvicorn.Server(config)

        def _run_server() -> None:
            try:
                server.run()
            except Exception as exc:
                Path(paths["log_file"]).write_text(f"BooksOS server error: {exc}\n", encoding="utf-8")

        server_thread = threading.Thread(target=_run_server, daemon=True)
        server_thread.start()
        if not wait_for_server(args.host, port):
            print(f"ERROR: Timed out waiting for Algorise BooksOS offline engine. Check {paths['log_file']}")
            return 1

    print("============================================================")
    print("  Algorise BooksOS — Offline Desktop Accounting Engine")
    print(f"  Workspace URL : {url}")
    print(f"  Local Vault   : {paths['accounting_dir']}")
    print("  Trial Policy  : 7-Day Full Free Trial")
    print("============================================================")

    proc = None
    if not args.no_browser:
        t0 = time.monotonic()
        proc = launch_desktop_window(url, paths["profile_dir"])
        if proc is not None and not already_running:
            proc.wait()
            elapsed = time.monotonic() - t0
            if elapsed < 3.0:
                print("BooksOS desktop window opened. Press Ctrl+C here to stop the local engine.")
                try:
                    while server_thread is not None and server_thread.is_alive():
                        time.sleep(0.5)
                except KeyboardInterrupt:
                    pass
            if server is not None:
                server.should_exit = True
                if server_thread is not None:
                    server_thread.join(timeout=3.0)
            return 0

    if not already_running and server_thread is not None:
        print("BooksOS running in background. Press Ctrl+C to stop.")
        try:
            while server_thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            if server is not None:
                server.should_exit = True
                server_thread.join(timeout=3.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
