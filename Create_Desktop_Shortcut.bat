@echo off
setlocal
set "BOOKS_ROOT=%~dp0"
if not exist "%BOOKS_ROOT%Launch_BooksOS.bat" (
  echo ERROR: Launch_BooksOS.bat not found in "%BOOKS_ROOT%"
  exit /b 1
)
powershell -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; $lnk = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\Algorise BooksOS.lnk'); $lnk.TargetPath = Join-Path $env:BOOKS_ROOT 'Launch_BooksOS.bat'; $lnk.WorkingDirectory = $env:BOOKS_ROOT; $lnk.Description = 'Algorise BooksOS - Offline GST & Tally Accounting'; $lnk.Save()"
if errorlevel 1 (
  echo ERROR: Failed to create Desktop shortcut.
  exit /b 1
)
echo Desktop shortcut "Algorise BooksOS.lnk" created on your Windows Desktop.
endlocal
