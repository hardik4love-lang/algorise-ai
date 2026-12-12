"""
Algorise BooksOS — Standalone Offline Desktop App Launcher (Windows / Cross-Platform)

Starts the local encrypted SQLite WAL accounting backend (`engine.main:app`) on
127.0.0.1 and opens Algorise BooksOS inside a dedicated chromeless desktop window
(Microsoft Edge / Google Chrome `--app=` mode with isolated persistent IndexedDB),
falling back cleanly to the default OS browser.
"""

from __future__ import annotations

import argparse
from contextlib import closing
import ctypes
from datetime import datetime, timezone
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Optional


APP_PATH = "/algorise-accounting/"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
DRIVE_FIXED = 3


def resolve_app_root() -> Path:
    """Resolve bundled or repository root cleanly in both source and frozen builds."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return Path(__file__).resolve().parent


def detect_non_system_fixed_drives() -> list[str]:
    """Return fixed local Windows drive roots excluding the OS system drive (e.g. D:\\)."""
    if os.name != "nt":
        return []
    sys_drive = (os.environ.get("SystemDrive") or "C:").upper().rstrip("\\/")
    drives: list[str] = []
    get_drive_type = ctypes.windll.kernel32.GetDriveTypeW
    for code in range(ord("A"), ord("Z") + 1):
        letter = chr(code)
        if f"{letter}:" == sys_drive:
            continue
        root = f"{letter}:\\"
        try:
            if get_drive_type(root) == DRIVE_FIXED and os.path.isdir(root):
                drives.append(root)
        except OSError:
            continue
    return drives


def _is_dir_writable(path: Path) -> bool:
    """Verify target directory can be created and written cleanly."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".booksos_write_probe_{os.getpid()}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _read_persisted_storage_root() -> Optional[Path]:
    """Read sticky custom non-C: storage path saved by the protected drive installer."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    candidates = [resolve_app_root() / "storage_root.txt"]
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    candidates.append(Path(local_app) / "AlgoriseBooksOS" / "storage_root.txt")
    for cfg in candidates:
        try:
            if cfg.is_file():
                raw = cfg.read_text(encoding="utf-8").strip()
                if raw:
                    p = Path(raw).expanduser().resolve()
                    if _is_dir_writable(p):
                        return p
        except OSError:
            continue
    return None


def resolve_runtime_storage_root(
    custom_dir: Optional[str] = None,
    prefer_non_c: bool = True,
) -> Path:
    """Pick writable directory for accounting SQLite DB, backups, and Edge profile.

    Prioritizes explicit CLI/env overrides, persisted installer non-C: location, and
    non-system fixed drives (e.g. D:\\AlgoriseBooksOS) over OS C: AppData when safe.
    """
    if custom_dir:
        root = Path(custom_dir).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root

    if os.environ.get("ALGORISE_BOOKS_HOME"):
        root = Path(os.environ["ALGORISE_BOOKS_HOME"]).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root

    persisted = _read_persisted_storage_root()
    if persisted is not None:
        return persisted

    repo_root = Path(__file__).resolve().parent
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    legacy_c_root = Path(local_app) / "AlgoriseBooksOS"

    if getattr(sys, "frozen", False):
        if (legacy_c_root / "data" / "accounting" / "books_os.db").is_file():
            legacy_c_root.mkdir(parents=True, exist_ok=True)
            return legacy_c_root
        if prefer_non_c and not os.environ.get("PYTEST_CURRENT_TEST"):
            for drv in detect_non_system_fixed_drives():
                candidate = Path(drv) / "AlgoriseBooksOS"
                if _is_dir_writable(candidate):
                    return candidate
        legacy_c_root.mkdir(parents=True, exist_ok=True)
        return legacy_c_root

    if (repo_root / "data" / "accounting" / "books_os.db").is_file():
        repo_root.mkdir(parents=True, exist_ok=True)
        return repo_root

    if prefer_non_c and not os.environ.get("PYTEST_CURRENT_TEST"):
        for drv in detect_non_system_fixed_drives():
            candidate = Path(drv) / "AlgoriseBooksOS"
            if _is_dir_writable(candidate):
                return candidate

    repo_root.mkdir(parents=True, exist_ok=True)
    return repo_root


def resolve_rolling_backup_dir(acct_dir: Path) -> Path:
    """Resolve rolling SQLite hot-backup directory alongside the BooksOS storage root."""
    resolved = acct_dir.resolve()
    if resolved.name == "accounting" and resolved.parent.name == "data":
        return (resolved.parent.parent / "rolling_backups").resolve()
    return (resolved / "rolling_backups").resolve()


def create_rolling_sqlite_backup(
    acct_dir: Path,
    backup_dir: Optional[Path] = None,
    keep: int = 10,
) -> Optional[Path]:
    """Create a transaction-consistent SQLite hot backup via sqlite3.Connection.backup()."""
    db_path = Path(acct_dir).resolve() / "books_os.db"
    if not db_path.is_file() or db_path.stat().st_size == 0:
        return None
    target_dir = (backup_dir or resolve_rolling_backup_dir(acct_dir)).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    dest = target_dir / f"books_os_auto_{ts}.sqlite.bak"
    with closing(sqlite3.connect(str(db_path), timeout=15.0)) as src, closing(sqlite3.connect(str(dest), timeout=15.0)) as dst:
        src.backup(dst)
    existing = sorted(
        target_dir.glob("books_os_auto_*.sqlite.bak"),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    for stale in existing[max(1, int(keep)):]:
        try:
            stale.unlink(missing_ok=True)
        except OSError:
            pass
    return dest


def inspect_storage_protection(acct_dir: Path) -> dict[str, Any]:
    """Inspect whether local accounting data is isolated off the Windows OS C: drive."""
    resolved = Path(acct_dir).resolve()
    drive = (resolved.drive or "").upper()
    sys_drive = (os.environ.get("SystemDrive") or "C:").upper().rstrip("\\/")
    available_non_c = [d.rstrip("\\/") for d in detect_non_system_fixed_drives()]
    backup_dir = resolve_rolling_backup_dir(resolved)
    backups = (
        sorted(backup_dir.glob("books_os_auto_*.sqlite.bak"), key=lambda p: p.stat().st_mtime, reverse=True)
        if backup_dir.is_dir()
        else []
    )
    latest_iso = (
        datetime.fromtimestamp(backups[0].stat().st_mtime, tz=timezone.utc).isoformat()
        if backups
        else ""
    )
    is_protected = bool(os.name == "nt" and drive and drive != sys_drive)
    return {
        "accounting_dir": str(resolved),
        "storage_drive": drive or str(resolved.anchor or "/"),
        "system_drive": sys_drive if os.name == "nt" else "/",
        "is_protected_non_c": is_protected,
        "available_non_c_drives": available_non_c,
        "backup_dir": str(backup_dir),
        "rolling_backup_count": len(backups),
        "latest_backup_at": latest_iso,
    }


def configure_offline_environment(
    custom_data_dir: Optional[str] = None,
    prefer_non_c: bool = True,
) -> dict[str, str]:
    """Ensure local SQLite + offline accounting env vars are set before engine import."""
    if custom_data_dir:
        acct_dir = Path(custom_data_dir).expanduser().resolve()
        storage_root = acct_dir.parent.parent if (acct_dir.name == "accounting" and acct_dir.parent.name == "data") else acct_dir
    else:
        storage_root = resolve_runtime_storage_root(None, prefer_non_c=prefer_non_c)
        acct_dir = (
            Path(os.environ["ALGORISE_ACCOUNTING_DIR"]).expanduser().resolve()
            if os.environ.get("ALGORISE_ACCOUNTING_DIR")
            else (storage_root / "data" / "accounting")
        )
    acct_dir.mkdir(parents=True, exist_ok=True)
    backup_dir = resolve_rolling_backup_dir(acct_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)

    os.environ["ALGORISE_ACCOUNTING_DIR"] = str(acct_dir)
    os.environ["ENVIRONMENT"] = os.environ.get("ALGORISE_DESKTOP_ENV", "development")
    os.environ.setdefault("MIGRATE_ON_START", "false")
    os.environ.setdefault("REDIS_REQUIRED", "false")
    os.environ.setdefault("ENABLE_EMBEDDED_SCHEDULER", "false")
    if getattr(sys, "frozen", False):
        db_file = (storage_root / "algorise_prod.db").as_posix()
        os.environ.setdefault("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")

    info = inspect_storage_protection(acct_dir)
    return {
        "storage_root": str(storage_root),
        "accounting_dir": str(acct_dir),
        "backup_dir": str(backup_dir),
        "storage_drive": str(info["storage_drive"]),
        "is_protected_non_c": "true" if info["is_protected_non_c"] else "false",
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


def _ensure_maximized_profile_prefs(profile_dir: str) -> None:
    """Persist maximized window state in Chromium/Edge app profile preferences."""
    try:
        pref_path = Path(profile_dir) / "Default" / "Preferences"
        if not pref_path.is_file():
            return
        data = json.loads(pref_path.read_text(encoding="utf-8"))
        browser_sec = data.setdefault("browser", {})
        for key in ("window_placement", "window_placement_popup"):
            sec = browser_sec.get(key)
            if isinstance(sec, dict):
                sec["maximized"] = True
            else:
                browser_sec[key] = {"maximized": True}
        pref_path.write_text(json.dumps(data), encoding="utf-8")
    except (OSError, ValueError, TypeError):
        pass


def launch_desktop_window(url: str, profile_dir: str) -> Optional[subprocess.Popen]:
    """Open BooksOS in a full-screen maximized standalone app window or OS browser."""
    exe = find_app_browser_executable()
    if exe:
        Path(profile_dir).mkdir(parents=True, exist_ok=True)
        _ensure_maximized_profile_prefs(profile_dir)
        cmd = [
            str(exe),
            f"--app={url}",
            f"--user-data-dir={profile_dir}",
            "--start-maximized",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        popen_kwargs: dict[str, Any] = {}
        if os.name == "nt" and hasattr(subprocess, "STARTUPINFO"):
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 3  # SW_SHOWMAXIMIZED
            popen_kwargs["startupinfo"] = si
        try:
            return subprocess.Popen(cmd, **popen_kwargs)
        except OSError:
            pass
    webbrowser.open(url, new=1)
    return None


def _start_launch_splash(app_root: Path, vault_dir: str) -> threading.Event:
    """Show a sleek borderless splash window while the offline engine boots on Windows."""
    done_ev = threading.Event()
    if os.name != "nt" or os.environ.get("PYTEST_CURRENT_TEST"):
        done_ev.set()
        return done_ev

    def _run_splash() -> None:
        try:
            import tkinter as tk

            root = tk.Tk()
            root.overrideredirect(True)
            w, h = 440, 196
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            root.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")
            root.configure(bg="#2563EB")
            root.attributes("-topmost", True)

            card = tk.Frame(root, bg="#0F172A", bd=0)
            card.place(x=2, y=2, width=w - 4, height=h - 4)

            top_row = tk.Frame(card, bg="#0F172A")
            top_row.pack(fill="x", padx=22, pady=(22, 10))

            for cand in (
                app_root / "assets" / "booksos-icon-64.png",
                app_root / "dist" / "assets" / "booksos-icon-64.png",
            ):
                if cand.is_file():
                    try:
                        img = tk.PhotoImage(file=str(cand))
                        lbl_img = tk.Label(top_row, image=img, bg="#0F172A", bd=0)
                        lbl_img.image = img  # prevent GC
                        lbl_img.pack(side="left", padx=(0, 14))
                    except Exception:
                        pass
                    break

            titles = tk.Frame(top_row, bg="#0F172A")
            titles.pack(side="left", fill="x", expand=True)
            tk.Label(
                titles,
                text="Algorise BooksOS",
                fg="#FFFFFF",
                bg="#0F172A",
                font=("Segoe UI", 16, "bold"),
                anchor="w",
            ).pack(fill="x")
            tk.Label(
                titles,
                text="Offline GST & Tally Accounting Engine",
                fg="#38BDF8",
                bg="#0F172A",
                font=("Segoe UI", 10),
                anchor="w",
            ).pack(fill="x", pady=(2, 0))

            tk.Label(
                card,
                text="Opening encrypted SQLite WAL workspace & desktop window...",
                fg="#CBD5E1",
                bg="#0F172A",
                font=("Segoe UI", 9),
                anchor="w",
            ).pack(fill="x", padx=22, pady=(4, 10))

            bar_bg = tk.Canvas(card, height=8, width=w - 48, bg="#1E293B", highlightthickness=0)
            bar_bg.pack(padx=22)
            bar_fg = bar_bg.create_rectangle(0, 0, 120, 8, fill="#10B981", outline="")

            vault_disp = vault_dir if len(vault_dir) <= 52 else "..." + vault_dir[-49:]
            tk.Label(
                card,
                text=f"Vault: {vault_disp}",
                fg="#94A3B8",
                bg="#0F172A",
                font=("Consolas", 8),
                anchor="w",
            ).pack(fill="x", padx=22, pady=(12, 0))

            pos = [0]

            def _tick() -> None:
                if done_ev.is_set():
                    try:
                        root.destroy()
                    except Exception:
                        pass
                    return
                pos[0] = (pos[0] + 18) % (w - 48)
                x0 = pos[0]
                x1 = min(x0 + 135, w - 48)
                bar_bg.coords(bar_fg, x0, 0, x1, 8)
                root.after(45, _tick)

            root.after(45, _tick)
            root.after(15000, lambda: done_ev.set())
            root.mainloop()
        except Exception:
            pass

    t = threading.Thread(target=_run_splash, daemon=True)
    t.start()
    return done_ev


def wait_for_server(host: str, port: int, timeout_s: float = 25.0) -> bool:
    """Wait until local FastAPI server answers /health."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if is_server_healthy(host, port, timeout=0.6):
            return True
        time.sleep(0.25)
    return False


def _ensure_windowless_stdio(log_file: str) -> None:
    """Attach safe line-buffered log streams when running under consoleless pythonw.exe."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        stream = open(log_path, "a", encoding="utf-8", buffering=1)
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def _notify_launch_error(message: str) -> None:
    """Display a clear native Windows alert when windowless startup fails."""
    if os.name == "nt" and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            ctypes.windll.user32.MessageBoxW(None, message, "Algorise BooksOS — Launch Error", 0x10)
        except Exception:
            pass


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Algorise BooksOS Offline Desktop App")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--data-dir", default=None, help="Override local SQLite data directory")
    parser.add_argument("--no-browser", action="store_true", help="Start offline server only")
    parser.add_argument("--no-splash", action="store_true", help="Disable desktop launch splash")
    parser.add_argument(
        "--no-prefer-non-c",
        action="store_true",
        help="Disable automatic non-C: fixed drive selection",
    )
    args = parser.parse_args(argv)

    paths = configure_offline_environment(args.data_dir, prefer_non_c=not args.no_prefer_non_c)
    _ensure_windowless_stdio(paths["log_file"])
    app_root = resolve_app_root()
    if str(app_root) not in sys.path:
        sys.path.insert(0, str(app_root))
    os.chdir(app_root)

    splash_done: Optional[threading.Event] = None
    if not args.no_browser and not args.no_splash:
        splash_done = _start_launch_splash(app_root, paths["accounting_dir"])

    try:
        create_rolling_sqlite_backup(Path(paths["accounting_dir"]), Path(paths["backup_dir"]))
    except OSError:
        pass

    allow_reuse = args.data_dir is None and not os.environ.get("ALGORISE_BOOKS_HOME")
    port, already_running = choose_port(args.host, args.port, allow_reuse=allow_reuse)
    url = f"http://{args.host}:{port}{APP_PATH}"

    server = None
    server_thread = None

    if not already_running:
        try:
            import uvicorn

            config = uvicorn.Config(
                "engine.booksos_desktop_app:app",
                host=args.host,
                port=port,
                log_level="warning",
                use_colors=False,
                workers=1,
            )
            server = uvicorn.Server(config)
        except Exception as exc:
            if splash_done is not None:
                splash_done.set()
            msg = f"Failed to initialize BooksOS engine: {exc}\nLog: {paths['log_file']}"
            print(msg, file=sys.stderr, flush=True)
            _notify_launch_error(msg)
            return 1

        def _run_server() -> None:
            try:
                server.run()
            except Exception as exc:
                msg = f"BooksOS server error: {exc}\n"
                print(msg, file=sys.stderr, flush=True)
                try:
                    with open(paths["log_file"], "a", encoding="utf-8") as lf:
                        lf.write(msg)
                except OSError:
                    pass

        server_thread = threading.Thread(target=_run_server, daemon=True)
        server_thread.start()
        if not wait_for_server(args.host, port):
            if splash_done is not None:
                splash_done.set()
            msg = f"Timed out waiting for Algorise BooksOS offline engine.\nCheck log: {paths['log_file']}"
            print(f"ERROR: {msg}", flush=True)
            _notify_launch_error(msg)
            return 1

    drive_label = (
        f"PROTECTED (Non-OS Drive {paths['storage_drive']})"
        if paths.get("is_protected_non_c") == "true"
        else f"OS Drive {paths['storage_drive']} (Run Install_BooksOS_Other_Drive.bat or sync Cloud Mirror)"
    )
    print("============================================================")
    print("  Algorise BooksOS — Offline Desktop Accounting Engine")
    print(f"  Workspace URL : {url}")
    print(f"  Local Vault   : {paths['accounting_dir']}")
    print(f"  Rolling Back  : {paths['backup_dir']}")
    print(f"  Drive Guard   : {drive_label}")
    print("  Trial Policy  : 7-Day Full Free Trial")
    print("============================================================")

    proc = None
    if not args.no_browser:
        t0 = time.monotonic()
        proc = launch_desktop_window(url, paths["profile_dir"])
        if splash_done is not None:
            threading.Timer(0.6, splash_done.set).start()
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
