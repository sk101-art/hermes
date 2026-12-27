@echo off
REM ============================================================
REM  HERMES one-click launcher
REM  Starts each component in its own terminal:
REM    1. Backend API   - FastAPI/Uvicorn on http://127.0.0.1:8765
REM    2. Daemon        - autonomous background runtime (30s poll).
REM                       On start it checks today's daily run: already done -> skip,
REM                       missed -> runs it now (ingest, claims, Claim Court, briefing).
REM    3. Frontend      - Vite dev server on http://127.0.0.1:5173
REM    4. n8n (optional) - automation on http://127.0.0.1:5678, only if installed.
REM                       HERMES pushes flagged Claim Court verdicts to its webhook.
REM ============================================================
cd /d "%~dp0"

set "PY=C:\Program Files\Python311\python.exe"
if not exist "%PY%" set "PY=python"

REM Stop any HERMES API / frontend still running from a previous start, so the NEW code is what answers.
REM (Only processes listening on ports 8765 and 5173 are stopped.)
echo  [0/4] Stopping any old HERMES API or frontend still running...
powershell -NoProfile -Command "foreach ($p in 8765,5173) { Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue } }"
timeout /t 1 /nobreak >nul

echo.
echo  [1/4] Starting HERMES Backend API (port 8765)...
start "HERMES Backend API" cmd /k ""%PY%" -m app.api.server --port 8765"

REM Wait until the API really answers (up to 60 s), and say so plainly when it does not.
powershell -NoProfile -Command "$ok=$false; for ($i=0; $i -lt 60; $i++) { try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 http://127.0.0.1:8765/v2/history?days=1 | Out-Null; $ok=$true; break } catch { Start-Sleep 1 } }; if ($ok) { Write-Host '  [ok] The API is running.' } else { Write-Host '  [PROBLEM] The API did not start. Read the last lines in the window named HERMES Backend API.' -ForegroundColor Red }"

REM n8n is optional: if it is installed, start it and point HERMES at its webhook.
set "HAVE_N8N="
where n8n >nul 2>nul && set "HAVE_N8N=1"
if defined HAVE_N8N (
  if not defined HERMES_N8N_WEBHOOK set "HERMES_N8N_WEBHOOK=http://127.0.0.1:5678/webhook/hermes-verdicts"
  if not defined HERMES_N8N_BRIEF_WEBHOOK set "HERMES_N8N_BRIEF_WEBHOOK=http://127.0.0.1:5678/webhook/hermes-brief"
)

REM API keys (all optional) live in config\llm.env; HERMES reads it itself. Nothing to set here.
if not exist "config\llm.env" echo  [info] No config\llm.env yet: HERMES runs in deterministic mode. Copy config\llm.env.example to add free keys.

echo  [2/4] Starting HERMES Background Daemon...
start "HERMES Daemon" cmd /k ""%PY%" -m app.runtime.runner"

echo  [3/4] Starting HERMES Frontend Dev Server (port 5173)...
pushd frontend
rem Install again whenever the package list changed since the last start.
fc /b package-lock.json "node_modules\.hermes-lock" >nul 2>&1
if errorlevel 1 call npm install && copy /y package-lock.json "node_modules\.hermes-lock" >nul
start "HERMES Frontend" cmd /k "npm run dev"
popd

if defined HAVE_N8N (
  echo  [4/4] Starting n8n automation (port 5678^)...
  start "HERMES n8n" cmd /k "n8n start"
) else (
  echo  [4/4] n8n not installed - skipping alerts. Install with: npm install -g n8n
)

echo.
echo  All components launched:
echo    Backend API : http://127.0.0.1:8765   (Swagger: /docs)
echo    Daemon      : continuous runtime loop (Ctrl+C in its window to stop)
echo    Frontend    : http://127.0.0.1:5173
if defined HAVE_N8N echo    n8n         : http://127.0.0.1:5678   (brief webhook: %HERMES_N8N_BRIEF_WEBHOOK%^)
echo    Health      : "%PY%" -m app.doctor
echo.
echo  Close each terminal window to stop that component.
echo.
pause
