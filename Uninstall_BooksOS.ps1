[CmdletBinding()]
param(
    [switch]$Silent
)

$ErrorActionPreference = "SilentlyContinue"
$AppRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$LocalApp = Join-Path $env:LOCALAPPDATA "AlgoriseBooksOS"
$VaultPath = if (Test-Path (Join-Path $LocalApp "storage_root.txt")) {
    (Get-Content (Join-Path $LocalApp "storage_root.txt") -Raw).Trim()
} else {
    "D:\AlgoriseBooksOS"
}

if (-not $Silent) {
    Add-Type -AssemblyName System.Windows.Forms
    $msg = "Remove Algorise BooksOS desktop shortcuts & local Python runtime (.venv)?`n`nYour accounting database and backups in:`n$VaultPath`nwill be PRESERVED safely (never deleted)."
    $ans = [System.Windows.Forms.MessageBox]::Show($msg, "Uninstall Algorise BooksOS", "YesNo", "Question")
    if ($ans -ne [System.Windows.Forms.DialogResult]::Yes) {
        exit 0
    }
}

$desktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "Algorise BooksOS.lnk"
Remove-Item -LiteralPath $desktopLnk -Force

$startMenuRoot = [Environment]::GetFolderPath("Programs")
Remove-Item -LiteralPath (Join-Path $startMenuRoot "Algorise BooksOS") -Recurse -Force
Remove-Item -LiteralPath (Join-Path $startMenuRoot "Algorise BooksOS.lnk") -Force

$venvDir = Join-Path $AppRoot ".venv"
if (Test-Path $venvDir) {
    Remove-Item -LiteralPath $venvDir -Recurse -Force
}

Remove-Item -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\AlgoriseBooksOS" -Recurse -Force

if (-not $Silent) {
    [System.Windows.Forms.MessageBox]::Show("Algorise BooksOS app components removed.`n`nYour accounting vault remains safely intact at:`n$VaultPath", "Uninstall Complete", "OK", "Information") | Out-Null
}
