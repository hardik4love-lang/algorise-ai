@echo off
setlocal EnableExtensions
title Algorise BooksOS - First-Time Offline Desktop Setup
cd /d "%~dp0"

echo ============================================================
echo   Algorise BooksOS - Offline Desktop Edition Setup
echo   (Zero-Loss SQLite WAL + Non-C: Drive Vault Protection)
echo ============================================================
echo.

if exist "%~dp0booksos_desktop.py" goto :already_extracted

echo [INFO] Detected launch directly inside un-extracted ZIP folder.
echo [INFO] Searching Downloads/Desktop/Documents for Algorise-BooksOS-Offline-Desktop*.zip...

set "EXTRACTED_SETUP="
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "$srcDirs = @((Join-Path $env:USERPROFILE 'Downloads'), (Join-Path $env:USERPROFILE 'Desktop'), (Join-Path $env:USERPROFILE 'Documents'), 'D:\'); if ($env:BOOKS_TEST_ZIP_DIR) { $srcDirs = @($env:BOOKS_TEST_ZIP_DIR) + $srcDirs }; $zip = $srcDirs | Where-Object { Test-Path $_ } | ForEach-Object { Get-ChildItem $_ -Filter 'Algorise-BooksOS-Offline-Desktop*.zip' -File -ErrorAction SilentlyContinue } | Sort-Object LastWriteTime -Descending | Select-Object -First 1; if (-not $zip) { exit 2 }; $sys = ($env:SystemDrive + '\'); $drv = [System.IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq 'Fixed' -and $_.IsReady -and $_.Name -ne $sys } | Select-Object -First 1 -ExpandProperty Name; $base = if ($env:BOOKS_TEST_EXTRACT_DEST) { $env:BOOKS_TEST_EXTRACT_DEST } elseif ($drv) { Join-Path ($drv.TrimEnd('\') + '\') 'AlgoriseBooksOS_App' } else { Join-Path $env:LOCALAPPDATA 'AlgoriseBooksOS_App' }; New-Item -ItemType Directory -Force -Path $base | Out-Null; Expand-Archive -Path $zip.FullName -DestinationPath $base -Force; $target = Join-Path $base 'AlgoriseBooksOS\Setup_Offline_Desktop.bat'; if (-not (Test-Path $target)) { $target = Join-Path $base 'Setup_Offline_Desktop.bat' }; if (Test-Path $target) { Write-Output $target } else { exit 3 }"`) do set "EXTRACTED_SETUP=%%P"

if not defined EXTRACTED_SETUP goto :zip_not_found
echo [OK] Extracted safely! Launching from: "%EXTRACTED_SETUP%"
echo.
if "%BOOKS_DRY_RUN_EXTRACT%"=="1" exit /b 0
call "%EXTRACTED_SETUP%"
exit /b %errorlevel%

:zip_not_found
echo.
echo [ACTION REQUIRED] Windows cannot run installers directly inside a .zip preview.
echo 1. Right-click "Algorise-BooksOS-Offline-Desktop.zip"
echo 2. Click "Extract All..." and extract to D:\AlgoriseBooksOS_App
echo 3. Open the extracted folder and double-click Setup_Offline_Desktop.bat
echo.
pause
exit /b 1

:already_extracted
set "PY_CMD="
where py >nul 2>&1
if %errorlevel%==0 set "PY_CMD=py -3"
if defined PY_CMD goto :have_python
where python >nul 2>&1
if %errorlevel%==0 set "PY_CMD=python"
if defined PY_CMD goto :have_python

echo Python 3.11+ was not found. Attempting automatic install via Windows winget...
where winget >nul 2>&1
if %errorlevel%==0 winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements
echo Please reopen Setup_Offline_Desktop.bat after Python finishes installing.
pause
exit /b 1

:have_python
if exist "%~dp0.venv\Scripts\python.exe" goto :check_deps
echo [1/4] Creating isolated local runtime environment...
%PY_CMD% -m venv "%~dp0.venv"
if errorlevel 1 (
  echo Failed to create virtual environment.
  pause
  exit /b 1
)

:check_deps
"%~dp0.venv\Scripts\python.exe" -c "import importlib.util, fastapi, uvicorn, cryptography, httpx, pydantic_settings; assert importlib.util.find_spec('python_multipart') or importlib.util.find_spec('multipart')" >nul 2>&1
if %errorlevel%==0 (
  echo [2/4] Offline runtime dependencies already installed - skipping download.
  goto :setup_drive
)

echo [2/4] Installing compact BooksOS offline engine dependencies...
set "REQ_FILE=%~dp0requirements_desktop.txt"
if not exist "%REQ_FILE%" set "REQ_FILE=%~dp0requirements.txt"
"%~dp0.venv\Scripts\python.exe" -m pip install --prefer-binary -r "%REQ_FILE%"
if errorlevel 1 (
  echo Dependency installation failed. Check internet connection for initial setup.
  pause
  exit /b 1
)

:setup_drive
echo [3/4] Configuring Non-C: Protected Drive and Desktop Shortcut...
if exist "%~dp0Install_BooksOS_Other_Drive.bat" (
  call "%~dp0Install_BooksOS_Other_Drive.bat" /AUTO
) else (
  call "%~dp0Create_Desktop_Shortcut.bat"
)

echo [4/4] Setup complete! Launching Algorise BooksOS Offline Desktop App...
call "%~dp0Launch_BooksOS.bat"
endlocal
