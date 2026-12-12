@echo off
setlocal
set "BOOKS_ROOT=%~dp0"
if not exist "%BOOKS_ROOT%booksos_desktop.py" (
  echo ERROR: booksos_desktop.py not found in "%BOOKS_ROOT%"
  exit /b 1
)
if exist "%BOOKS_ROOT%Setup_Wizard.ps1" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%BOOKS_ROOT%Setup_Wizard.ps1" -ShortcutsOnly
) else (
  echo ERROR: Setup_Wizard.ps1 not found in "%BOOKS_ROOT%"
  exit /b 1
)
if errorlevel 1 (
  echo ERROR: Failed to create Desktop shortcut.
  exit /b 1
)
echo Desktop & Start Menu shortcuts "Algorise BooksOS.lnk" created with branded logo.
endlocal
