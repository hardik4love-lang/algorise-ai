@echo off
setlocal EnableExtensions
title Algorise BooksOS - Offline Desktop Setup
cd /d "%~dp0"

if "%BOOKS_DRY_RUN_EXTRACT%"=="1" goto :dry_run_extract
if /i "%~1"=="/SILENT" goto :cli_silent
if /i "%~1"=="/AUTO" goto :cli_silent
if "%BOOKS_NONINTERACTIVE%"=="1" goto :cli_silent

if exist "%~dp0Setup_Wizard.ps1" goto :launch_gui_wizard

REM Launched from inside un-extracted ZIP preview: show clean borderless GUI extractor, hide cmd.exe
set "VBS_TRAMP=%TEMP%\booksos_hid_%RANDOM%.vbs"
set "PS_EXTR=%TEMP%\booksos_extract_%RANDOM%.ps1"

> "%PS_EXTR%" echo $ErrorActionPreference = 'Stop'
>> "%PS_EXTR%" echo Add-Type -AssemblyName System.Windows.Forms, System.Drawing, System.IO.Compression.FileSystem
>> "%PS_EXTR%" echo $srcDirs = @((Join-Path $env:USERPROFILE 'Downloads'), (Join-Path $env:USERPROFILE 'Desktop'), (Join-Path $env:USERPROFILE 'Documents'), 'D:\')
>> "%PS_EXTR%" echo if ($env:BOOKS_TEST_ZIP_DIR) { $srcDirs = @($env:BOOKS_TEST_ZIP_DIR) + $srcDirs }
>> "%PS_EXTR%" echo $candidates = @()
>> "%PS_EXTR%" echo foreach ($d in $srcDirs) { if (Test-Path $d) { foreach ($f in (Get-ChildItem $d -Filter 'Algorise-BooksOS-Offline-Desktop*.zip' -File -ErrorAction SilentlyContinue)) { $candidates += $f } } }
>> "%PS_EXTR%" echo $zip = $null
>> "%PS_EXTR%" echo foreach ($c in $candidates) { if ($null -eq $zip -or $c.LastWriteTime -gt $zip.LastWriteTime) { $zip = $c } }
>> "%PS_EXTR%" echo if ($null -eq $zip) {
>> "%PS_EXTR%" echo   [System.Windows.Forms.MessageBox]::Show('Please right-click Algorise-BooksOS-Offline-Desktop.zip, choose Extract All, and double-click Setup_Offline_Desktop.bat in the extracted folder.', 'Algorise BooksOS Setup', 'OK', 'Information')
>> "%PS_EXTR%" echo   exit 2
>> "%PS_EXTR%" echo }
>> "%PS_EXTR%" echo $sys = ($env:SystemDrive + '\').ToUpperInvariant()
>> "%PS_EXTR%" echo $nonSys = $null
>> "%PS_EXTR%" echo foreach ($di in [System.IO.DriveInfo]::GetDrives()) { if ($di.DriveType -eq 'Fixed' -and $di.IsReady -and $di.Name.ToUpperInvariant() -ne $sys) { $nonSys = $di.Name; break } }
>> "%PS_EXTR%" echo if ($env:BOOKS_TEST_EXTRACT_DEST) { $base = $env:BOOKS_TEST_EXTRACT_DEST } elseif ($nonSys) { $base = Join-Path ($nonSys.TrimEnd('\') + '\') 'AlgoriseBooksOS_App' } else { $base = Join-Path $env:LOCALAPPDATA 'AlgoriseBooksOS_App' }
>> "%PS_EXTR%" echo New-Item -ItemType Directory -Force -Path $base ^| Out-Null
>> "%PS_EXTR%" echo $frm = New-Object System.Windows.Forms.Form
>> "%PS_EXTR%" echo $frm.FormBorderStyle = 'None'
>> "%PS_EXTR%" echo $frm.StartPosition = 'CenterScreen'
>> "%PS_EXTR%" echo $frm.Size = New-Object System.Drawing.Size(480, 175)
>> "%PS_EXTR%" echo $frm.BackColor = [System.Drawing.Color]::FromArgb(15, 23, 42)
>> "%PS_EXTR%" echo $lblTitle = New-Object System.Windows.Forms.Label
>> "%PS_EXTR%" echo $lblTitle.Text = 'Algorise BooksOS - Preparing Desktop Setup'
>> "%PS_EXTR%" echo $lblTitle.ForeColor = [System.Drawing.Color]::White
>> "%PS_EXTR%" echo $lblTitle.Font = New-Object System.Drawing.Font('Segoe UI', 13, [System.Drawing.FontStyle]::Bold)
>> "%PS_EXTR%" echo $lblTitle.Location = New-Object System.Drawing.Point(24, 24)
>> "%PS_EXTR%" echo $lblTitle.AutoSize = $true
>> "%PS_EXTR%" echo $lblSub = New-Object System.Windows.Forms.Label
>> "%PS_EXTR%" echo $lblSub.Text = "Extracting package safely to $base ..."
>> "%PS_EXTR%" echo $lblSub.ForeColor = [System.Drawing.Color]::FromArgb(148, 163, 184)
>> "%PS_EXTR%" echo $lblSub.Font = New-Object System.Drawing.Font('Segoe UI', 9.5)
>> "%PS_EXTR%" echo $lblSub.Location = New-Object System.Drawing.Point(24, 58)
>> "%PS_EXTR%" echo $lblSub.Size = New-Object System.Drawing.Size(432, 24)
>> "%PS_EXTR%" echo $pb = New-Object System.Windows.Forms.ProgressBar
>> "%PS_EXTR%" echo $pb.Location = New-Object System.Drawing.Point(24, 96)
>> "%PS_EXTR%" echo $pb.Size = New-Object System.Drawing.Size(432, 14)
>> "%PS_EXTR%" echo $pb.Style = 'Marquee'
>> "%PS_EXTR%" echo $lblFoot = New-Object System.Windows.Forms.Label
>> "%PS_EXTR%" echo $lblFoot.Text = 'Launching graphical Setup Wizard next...'
>> "%PS_EXTR%" echo $lblFoot.ForeColor = [System.Drawing.Color]::FromArgb(52, 211, 153)
>> "%PS_EXTR%" echo $lblFoot.Font = New-Object System.Drawing.Font('Segoe UI', 9)
>> "%PS_EXTR%" echo $lblFoot.Location = New-Object System.Drawing.Point(24, 126)
>> "%PS_EXTR%" echo $lblFoot.AutoSize = $true
>> "%PS_EXTR%" echo $frm.Controls.AddRange(@($lblTitle, $lblSub, $pb, $lblFoot))
>> "%PS_EXTR%" echo $tmr = New-Object System.Windows.Forms.Timer
>> "%PS_EXTR%" echo $tmr.Interval = 120
>> "%PS_EXTR%" echo $tmr.Add_Tick({ $tmr.Stop(); try { Expand-Archive -Path $zip.FullName -DestinationPath $base -Force } catch { [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, 'Extract Error') }; $wiz = Join-Path $base 'AlgoriseBooksOS\Setup_Wizard.ps1'; if (-not (Test-Path $wiz)) { $wiz = Join-Path $base 'Setup_Wizard.ps1' }; if (Test-Path $wiz) { Start-Process powershell.exe -WindowStyle Hidden -ArgumentList "-NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$wiz`"" }; $frm.Close() })
>> "%PS_EXTR%" echo $frm.Add_Shown({ $tmr.Start() })
>> "%PS_EXTR%" echo [void]$frm.ShowDialog()

> "%VBS_TRAMP%" echo CreateObject("WScript.Shell").Run "powershell.exe -NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & WScript.Arguments(0) & """", 0, False
start "" wscript.exe //nologo "%VBS_TRAMP%" "%PS_EXTR%"
exit /b 0

:launch_gui_wizard
set "VBS_TRAMP=%TEMP%\booksos_wiz_%RANDOM%.vbs"
> "%VBS_TRAMP%" echo CreateObject("WScript.Shell").Run "powershell.exe -NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File """ & WScript.Arguments(0) & """", 0, False
start "" wscript.exe //nologo "%VBS_TRAMP%" "%~dp0Setup_Wizard.ps1"
exit /b 0

:dry_run_extract
if exist "%~dp0booksos_desktop.py" exit /b 0
for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "$srcDirs = @((Join-Path $env:USERPROFILE 'Downloads'), (Join-Path $env:USERPROFILE 'Desktop'), (Join-Path $env:USERPROFILE 'Documents'), 'D:\'); if ($env:BOOKS_TEST_ZIP_DIR) { $srcDirs = @($env:BOOKS_TEST_ZIP_DIR) + $srcDirs }; $zip = $srcDirs | Where-Object { Test-Path $_ } | ForEach-Object { Get-ChildItem $_ -Filter 'Algorise-BooksOS-Offline-Desktop*.zip' -File -ErrorAction SilentlyContinue } | Sort-Object LastWriteTime -Descending | Select-Object -First 1; if (-not $zip) { exit 2 }; $sys = ($env:SystemDrive + '\'); $drv = [System.IO.DriveInfo]::GetDrives() | Where-Object { $_.DriveType -eq 'Fixed' -and $_.IsReady -and $_.Name -ne $sys } | Select-Object -First 1 -ExpandProperty Name; $base = if ($env:BOOKS_TEST_EXTRACT_DEST) { $env:BOOKS_TEST_EXTRACT_DEST } elseif ($drv) { Join-Path ($drv.TrimEnd('\') + '\') 'AlgoriseBooksOS_App' } else { Join-Path $env:LOCALAPPDATA 'AlgoriseBooksOS_App' }; New-Item -ItemType Directory -Force -Path $base | Out-Null; Expand-Archive -Path $zip.FullName -DestinationPath $base -Force; $target = Join-Path $base 'AlgoriseBooksOS\Setup_Offline_Desktop.bat'; if (-not (Test-Path $target)) { $target = Join-Path $base 'Setup_Offline_Desktop.bat' }; if (Test-Path $target) { Write-Output $target } else { exit 3 }"`) do set "EXTRACTED_SETUP=%%P"
if not defined EXTRACTED_SETUP exit /b 1
exit /b 0

:cli_silent
set "PY_CMD="
where py >nul 2>&1
if %errorlevel%==0 set "PY_CMD=py -3"
if not defined PY_CMD (
  where python >nul 2>&1
  if %errorlevel%==0 set "PY_CMD=python"
)
if not defined PY_CMD exit /b 1
if not exist "%~dp0.venv\Scripts\python.exe" %PY_CMD% -m venv "%~dp0.venv"
"%~dp0.venv\Scripts\python.exe" -c "import importlib.util, fastapi, uvicorn, cryptography, httpx, pydantic_settings; assert importlib.util.find_spec('python_multipart') or importlib.util.find_spec('multipart')" >nul 2>&1
if not %errorlevel%==0 (
  set "REQ_FILE=%~dp0requirements_desktop.txt"
  if not exist "%REQ_FILE%" set "REQ_FILE=%~dp0requirements.txt"
  if exist "%~dp0wheels" (
    "%~dp0.venv\Scripts\python.exe" -m pip install --no-index --find-links "%~dp0wheels" --no-input -r "%REQ_FILE%" >nul 2>&1
  )
  "%~dp0.venv\Scripts\python.exe" -c "import importlib.util, fastapi, uvicorn, cryptography, httpx, pydantic_settings; assert importlib.util.find_spec('python_multipart') or importlib.util.find_spec('multipart')" >nul 2>&1
  if not %errorlevel%==0 (
    "%~dp0.venv\Scripts\python.exe" -m pip install --prefer-binary --no-input -r "%REQ_FILE%"
  )
)
if exist "%~dp0Install_BooksOS_Other_Drive.bat" call "%~dp0Install_BooksOS_Other_Drive.bat" /AUTO
endlocal
