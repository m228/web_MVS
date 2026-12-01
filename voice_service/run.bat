@echo off
REM ==== Start Voice_Service (camera sound -> PT classification model) ====
REM Port 18775 (localhost). Model: the last uploaded one (model\last_model.json), else model\best.pt if present.
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo venv not found. Run setup.bat first.
  pause & exit /b 1
)

set "VOICE_PORT=18775"
set "VOICE_HOST=127.0.0.1"
.venv\Scripts\python.exe server.py
pause
