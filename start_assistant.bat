@echo off
cd /d "%~dp0"
echo Starting BTC 5M Assistant Dashboard (Advisory Only - No Auto-Trade)...
echo Open http://127.0.0.1:8787 in your browser.
start "" http://127.0.0.1:8787
.venv\Scripts\uvicorn.exe server.dashboard:app --host 127.0.0.1 --port 8787
pause
