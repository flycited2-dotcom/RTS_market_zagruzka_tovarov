@echo off
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".catalog-venv\Scripts\python.exe" (
  python -m venv .catalog-venv
  if errorlevel 1 goto failed
)
".catalog-venv\Scripts\python.exe" -c "import flask, waitress, openpyxl, xlrd, defusedxml" >nul 2>&1
if errorlevel 1 (
  ".catalog-venv\Scripts\python.exe" -m pip install -r catalog\requirements.txt
  if errorlevel 1 goto failed
)
".catalog-venv\Scripts\python.exe" -m catalog --open
if not errorlevel 1 exit /b 0
:failed
pause
exit /b 1
