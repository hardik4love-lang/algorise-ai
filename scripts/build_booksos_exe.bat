@echo off
setlocal
echo Building standalone Windows executable for Algorise BooksOS (no Python required on client PC)...
cd /d "%~dp0.."

python scripts\build.py
if errorlevel 1 (
  echo Failed to sync dist assets before packaging.
  exit /b 1
)

python -m PyInstaller --noconfirm --clean ^
  --name "AlgoriseBooksOS" ^
  --icon "assets\icon-192.png" ^
  --add-data "dist;dist" ^
  --add-data "algorise-accounting\samples;algorise-accounting\samples" ^
  --hidden-import "engine.main" ^
  --hidden-import "uvicorn.logging" ^
  --hidden-import "uvicorn.loops.auto" ^
  --hidden-import "uvicorn.protocols.http.auto" ^
  --hidden-import "uvicorn.lifespan.on" ^
  --distpath "dist_exe" ^
  booksos_desktop.py

echo.
echo Built standalone folder: dist_exe\AlgoriseBooksOS\AlgoriseBooksOS.exe
endlocal
