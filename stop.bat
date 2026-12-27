@echo off
REM Stops the HERMES API (8765) and frontend (5173). Close the Daemon window yourself.
powershell -NoProfile -Command "foreach ($p in 8765,5173) { Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue } }"
echo HERMES API and frontend stopped.
