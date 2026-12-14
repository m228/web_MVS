@echo off
rem ==== Work start: app (port 8000) + motion service (port 8768) from THIS folder ====
rem Stops old python servers on those ports, starts both fresh, opens the trainer.
rem No .venv in this folder: uses the system Python (same as the dev servers before).
cd /d "%~dp0"
set PYTHONUTF8=1
set "APP_PORT=8000"
set "MOTION_PORT=8768"

echo [1/3] Stopping old servers on %APP_PORT% and %MOTION_PORT% ...
powershell -NoProfile -Command "Get-NetTCPConnection -State Listen -LocalPort %APP_PORT%,%MOTION_PORT% -ErrorAction SilentlyContinue | ForEach-Object { $p = Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue; if ($p -and $p.ProcessName -like 'python*') { Stop-Process -Id $p.Id -Force; 'stopped ' + $p.Id } }"
timeout /t 2 /nobreak >nul

echo [2/3] Starting motion service (window "motion") ...
start "motion" /min python -X utf8 "%~dp0motion_service\server.py"
timeout /t 4 /nobreak >nul

echo [3/3] Starting app (this window). Close it to stop the app.
start "" /b cmd /c "timeout /t 5 /nobreak >nul & start http://localhost:%APP_PORT%/trainer"
python -X utf8 -m uvicorn app:app --host 127.0.0.1 --port %APP_PORT%

echo.
echo App stopped. Motion service window "motion" is still running: close it by hand if not needed.
pause
