@echo off
setlocal
title Algorise BooksOS - Offline Desktop App
cd /d "%~dp0"

if "%~1"=="--console" goto :console_run

if exist "%~dp0Launch_BooksOS.vbs" (
  where wscript >nul 2>&1
  if %errorlevel%==0 (
    start "" wscript.exe //nologo "%~dp0Launch_BooksOS.vbs" %*
    goto :done
  )
)

:console_run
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

echo Python 3.11+ was not found in PATH. Run Setup_Offline_Desktop.bat first.
pause

:done
endlocal
