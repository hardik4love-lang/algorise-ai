"""
Build a single-click Windows native SFX installer (`Algorise-BooksOS-Setup.exe`)
using built-in Windows `iexpress.exe` and optionally bundle offline `.whl` dependencies
so merchants can install with 0 unzip steps (and optionally 0 internet).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZIP_SRC = ROOT / "dist" / "algorise-accounting" / "downloads" / "Algorise-BooksOS-Offline-Desktop.zip"
ICO_SRC = ROOT / "assets" / "booksos.ico"


def build_setup_exe(out_dir: Path, include_wheels: bool = False) -> Path:
    if os.name != "nt":
        raise RuntimeError("Windows native SFX installer builder must run on Windows.")
    iexpress = shutil.which("iexpress.exe") or r"C:\Windows\System32\iexpress.exe"
    if not Path(iexpress).is_file():
        raise FileNotFoundError(f"iexpress.exe not found at {iexpress}")
    if not ZIP_SRC.is_file():
        raise FileNotFoundError(f"Offline desktop ZIP not built yet: {ZIP_SRC}")

    out_dir.mkdir(parents=True, exist_ok=True)
    exe_out = out_dir / "Algorise-BooksOS-Setup.exe"

    with tempfile.TemporaryDirectory(prefix="booksos_sfx_") as tmp:
        tmp_p = Path(tmp)
        bundle_zip = tmp_p / "BooksOS_Kit.zip"
        shutil.copy2(ZIP_SRC, bundle_zip)

        # Optionally include pre-downloaded wheels archive in same SFX if requested
        extra_files = []
        if include_wheels:
            whl_dir = tmp_p / "wheels_stage"
            whl_dir.mkdir()
            req_txt = ROOT / "requirements.txt"
            subprocess.run(
                [
                    "python", "-m", "pip", "download", "--only-binary=:all:",
                    "-d", str(whl_dir),
                    "fastapi>=0.115,<1.0", "uvicorn[standard]>=0.30,<1.0",
                    "pydantic>=2.7,<3.0", "pydantic-settings>=2.2,<3.0",
                    "python-dotenv>=1.0", "python-multipart>=0.0.9",
                    "httpx>=0.27", "cryptography>=42.0", "redis>=5.0",
                    "structlog>=24.1", "python-json-logger>=2.0",
                    "prometheus-client>=0.20", "colorama>=0.4.6",
                ],
                check=False,
            )
            whl_zip = shutil.make_archive(str(tmp_p / "BooksOS_Wheels"), "zip", str(whl_dir))
            extra_files.append(Path(whl_zip).name)

        bootstrap_ps1 = tmp_p / "Bootstrap_Install.ps1"
        bootstrap_ps1.write_text(
            "param([Parameter(Mandatory=$true)][string]$KitZip)\r\n"
            "$ErrorActionPreference = 'Stop'\r\n"
            "$sysDrive = ($env:SystemDrive.TrimEnd('\\') + '\\')\r\n"
            "$nonSys = [System.IO.DriveInfo]::GetDrives() | Where-Object {\r\n"
            "    $_.DriveType -eq 'Fixed' -and $_.IsReady -and ($_.Name -ne $sysDrive)\r\n"
            "} | Select-Object -First 1 -ExpandProperty Name\r\n"
            "$root = if ($nonSys) { $nonSys.TrimEnd('\\') + '\\' } else { $env:LOCALAPPDATA }\r\n"
            "$appDest = if ($env:BOOKSOS_TEST_APP_DEST) { $env:BOOKSOS_TEST_APP_DEST } else { Join-Path $root 'AlgoriseBooksOS_App' }\r\n"
            "New-Item -ItemType Directory -Path $appDest -Force | Out-Null\r\n"
            "Expand-Archive -Path $KitZip -DestinationPath $appDest -Force\r\n"
            "$kitDir = Split-Path -Parent $KitZip\r\n"
            "$whlZip = Join-Path $kitDir 'BooksOS_Wheels.zip'\r\n"
            "if (Test-Path $whlZip) {\r\n"
            "    $whlDest = Join-Path $appDest 'AlgoriseBooksOS\\wheels'\r\n"
            "    New-Item -ItemType Directory -Path $whlDest -Force | Out-Null\r\n"
            "    Expand-Archive -Path $whlZip -DestinationPath $whlDest -Force\r\n"
            "}\r\n"
            "if ($env:BOOKSOS_BOOTSTRAP_DRY_RUN -eq '1') {\r\n"
            "    Write-Output ('BOOTSTRAP_OK:' + $appDest)\r\n"
            "    exit 0\r\n"
            "}\r\n"
            "$wiz = Join-Path $appDest 'AlgoriseBooksOS\\Setup_Wizard.ps1'\r\n"
            "if (Test-Path $wiz) {\r\n"
            "    Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile','-STA','-WindowStyle','Hidden','-ExecutionPolicy','Bypass','-File',$wiz) -Wait\r\n"
            "} else {\r\n"
            "    Start-Process -FilePath (Join-Path $appDest 'AlgoriseBooksOS\\Setup_Offline_Desktop.bat') -Wait\r\n"
            "}\r\n",
            encoding="ascii",
        )

        install_cmd = tmp_p / "Install_BooksOS.cmd"
        install_cmd.write_text(
            "@echo off\r\n"
            "powershell.exe -NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File \"%~dp0Bootstrap_Install.ps1\" -KitZip \"%~dp0BooksOS_Kit.zip\"\r\n",
            encoding="ascii",
        )

        sed_path = tmp_p / "booksos_setup.sed"
        src_files_lines = [
            "%FILE0%=",
            "%FILE1%=",
            "%FILE2%=",
        ]
        strings_lines = [
            f'FILE0="{bundle_zip.name}"',
            f'FILE1="{install_cmd.name}"',
            f'FILE2="{bootstrap_ps1.name}"',
        ]
        if include_wheels and extra_files:
            src_files_lines.append("%FILE3%=")
            strings_lines.append(f'FILE3="{extra_files[0]}"')

        sed_body = (
            "[Version]\n"
            "Class=IEXPRESS\n"
            "SEDVersion=3\n"
            "[Options]\n"
            "PackagePurpose=InstallApp\n"
            "ShowInstallProgramWindow=1\n"
            "HideExtractAnimation=0\n"
            "UseLongFileName=1\n"
            "InsideCompressed=0\n"
            "CAB_FixedSize=0\n"
            "CAB_ResvCodeSigning=0\n"
            "RebootMode=N\n"
            "InstallPrompt=\n"
            "DisplayLicense=\n"
            "FinishMessage=\n"
            f"TargetName={exe_out}\n"
            "FriendlyName=Algorise BooksOS Setup\n"
            "AppLaunched=cmd.exe /c Install_BooksOS.cmd\n"
            "PostInstallCmd=<None>\n"
            "AdminQuietInstCmd=\n"
            "UserQuietInstCmd=\n"
            "SourceFiles=SourceFiles\n"
            "[Strings]\n"
            + "\n".join(strings_lines)
            + "\n[SourceFiles]\n"
            + f"SourceFiles0={tmp_p}\n"
            + "[SourceFiles0]\n"
            + "\n".join(src_files_lines)
            + "\n"
        )
        sed_path.write_text(sed_body, encoding="ascii")
        res = subprocess.run([iexpress, "/N", "/Q", str(sed_path)], cwd=tmp_p, capture_output=True, text=True, timeout=180)
        if res.returncode != 0 or not exe_out.is_file():
            raise RuntimeError(f"iexpress failed (rc={res.returncode}): {res.stdout} {res.stderr}")
    return exe_out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default=r"D:\AlgoriseBooksOS_Installer")
    parser.add_argument("--with-wheels", action="store_true")
    args = parser.parse_args()
    out = build_setup_exe(Path(args.out_dir), include_wheels=args.with_wheels)
    print(f"BUILT_NATIVE_EXE: {out} ({out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
