@echo off
setlocal EnableExtensions
title Algorise BooksOS - First-Time Offline Desktop Setup
cd /d "%~dp0"

echo ============================================================
echo   Algorise BooksOS - Offline Desktop Edition Setup
echo   (Zero-Loss SQLite WAL + Non-C: Drive Vault Protection)
echo ============================================================
echo.

set "PY_CMD="
where py >nul 2>&1
if %errorlevel%==0 set "PY_CMD=py -3"
if not defined PY_CMD (
  where python >nul 2>&1
  if %errorlevel%==0 set "PY_CMD=python"
)

if not defined PY_CMD (
  echo Python 3.11+ not found. Attempting automatic install via Windows winget...
  where winget >nul 2>&1
  if %errorlevel%==0 (
    winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements
  )
  echo Please reopen Setup_Offline_Desktop.bat after Python finishes installing.
  pause
  exit /b 1
)

if not exist "%~dp0.venv\Scripts\python.exe" (
  echo [1/4] Creating isolated local runtime environment...
  %PY_CMD% -m venv "%~dp0.venv"
  if errorlevel 1 (
    echo Failed to create virtual environment.
    pause
    exit /b 1
  )
)

echo [2/4] Installing BooksOS offline backend engine dependencies...
"%~dp0.venv\Scripts\python.exe" -m pip install --upgrade pip >nul
"%~dp0.venv\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
  echo Dependency installation failed. Check internet connection for initial setup.
  pause
  exit /b 1
)

echo [3/4] Configuring Non-C: Protected Drive (D:\AlgoriseBooksOS) & Desktop Shortcut...
if exist "%~dp0Install_BooksOS_Other_Drive.bat" (
  call "%~dp0Install_BooksOS_Other_Drive.bat" /AUTO
) else (
  call "%~dp0Create_Desktop_Shortcut.bat"
)

echo [4/4] Setup complete! Launching Algorise BooksOS Offline Desktop App...
call "%~dp0Launch_BooksOS.bat"
endlocal
