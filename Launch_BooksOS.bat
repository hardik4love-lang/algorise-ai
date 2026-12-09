@echo off
setlocal
title Algorise BooksOS - Offline Desktop App
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" "%~dp0booksos_desktop.py" %*
  if errorlevel 1 pause
  goto :done
)

where python >nul 2>&1
if %errorlevel%==0 (
  python "%~dp0booksos_desktop.py" %*
  if errorlevel 1 pause
  goto :done
)

where py >nul 2>&1
if %errorlevel%==0 (
  py -3 "%~dp0booksos_desktop.py" %*
  if errorlevel 1 pause
  goto :done
)

echo Python 3.11+ was not found in PATH. Install Python or build dist_exe\AlgoriseBooksOS.exe.
pause

:done
endlocal
