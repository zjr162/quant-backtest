@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Missing .venv. Please follow README.md.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -c "from http.client import HTTPConnection; c=HTTPConnection('127.0.0.1',8765,timeout=2); c.request('GET','/'); exit(0 if b'/app.js' in c.getresponse().read() else 1)" 2>nul
if not errorlevel 1 (
  start "" "http://127.0.0.1:8765/"
  exit /b 0
)
".venv\Scripts\python.exe" -m quant_backtest.web --open
if errorlevel 1 pause
