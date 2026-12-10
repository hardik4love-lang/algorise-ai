@echo off
setlocal EnableExtensions
title Algorise BooksOS - Protected Non-C: Drive Installer
cd /d "%~dp0"

for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "$sys = ($env:SystemDrive + '\'); $d = [System.IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq 'Fixed' -and $_.IsReady -and $_.Name -ne $sys } | Select-Object -First 1 -ExpandProperty Name; if ($d) { $d.TrimEnd('\') }"`) do set "NONC_DRV=%%D"

if defined NONC_DRV (
  set "DEFAULT_VAULT=%NONC_DRV%\AlgoriseBooksOS"
) else (
  set "DEFAULT_VAULT=%LOCALAPPDATA%\AlgoriseBooksOS"
  echo [WARNING] Only %SystemDrive% fixed drive detected. Connect a D:/E: partition or enable Cloud Mirror for OS-wipe protection.
)

if /i "%~1"=="/AUTO" (
  set "TARGET_VAULT=%DEFAULT_VAULT%"
) else (
  echo Detected Protected Non-OS Vault Folder: %DEFAULT_VAULT%
  set /p "TARGET_VAULT=Install BooksOS data folder [Press Enter for %DEFAULT_VAULT%]: "
  if "%TARGET_VAULT%"=="" set "TARGET_VAULT=%DEFAULT_VAULT%"
)

mkdir "%TARGET_VAULT%\data\accounting" >nul 2>&1
mkdir "%TARGET_VAULT%\rolling_backups" >nul 2>&1
mkdir "%LOCALAPPDATA%\AlgoriseBooksOS" >nul 2>&1

set "SRC_DB="
if exist "%~dp0data\accounting\books_os.db" set "SRC_DB=%~dp0data\accounting\books_os.db"
if not defined SRC_DB if exist "%LOCALAPPDATA%\AlgoriseBooksOS\data\accounting\books_os.db" set "SRC_DB=%LOCALAPPDATA%\AlgoriseBooksOS\data\accounting\books_os.db"

if not exist "%TARGET_VAULT%\data\accounting\books_os.db" if defined SRC_DB (
  where python >nul 2>&1
  if %errorlevel%==0 (
    python -c "import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" "%SRC_DB%" "%TARGET_VAULT%\data\accounting\books_os.db"
  ) else (
    copy /Y "%SRC_DB%" "%TARGET_VAULT%\data\accounting\books_os.db" >nul
  )
  echo Migrated existing BooksOS database safely to %TARGET_VAULT%\data\accounting\books_os.db
)

> "%LOCALAPPDATA%\AlgoriseBooksOS\storage_root.txt" echo %TARGET_VAULT%

set "BOOKS_ROOT=%~dp0"
set "BOOKS_TARGET_VAULT=%TARGET_VAULT%"
powershell -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; $lnk = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\Algorise BooksOS.lnk'); $lnk.TargetPath = Join-Path $env:BOOKS_ROOT 'Launch_BooksOS.bat'; $lnk.WorkingDirectory = $env:BOOKS_ROOT; $lnk.Arguments = '--data-dir ""' + (Join-Path $env:BOOKS_TARGET_VAULT 'data\accounting') + '""'; $lnk.Description = 'Algorise BooksOS (Protected Vault: ' + $env:BOOKS_TARGET_VAULT + ')'; $lnk.Save()"
if errorlevel 1 (
  echo [WARNING] Could not create Desktop shortcut automatically.
) else (
  echo [OK] Desktop shortcut "Algorise BooksOS.lnk" now points to %TARGET_VAULT%
)

echo.
echo ============================================================
echo   Algorise BooksOS Protected Drive Configured!
echo   Vault Folder : %TARGET_VAULT%\data\accounting
echo   Backups Dir  : %TARGET_VAULT%\rolling_backups
echo ============================================================
if /i not "%~1"=="/AUTO" pause
endlocal
