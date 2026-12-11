@echo off
REM ==== Update Voice - download/update Voice_Service (camera sound -> PT model) ====
REM Run manually. Downloads voice_service from the latest GitHub release; first run also
REM installs its venv (FastAPI, ultralytics + torch CPU - setup.bat; about 1-2 GB, takes a while).
REM Needs Python 3.10+ in PATH. For a PC with an NVIDIA GPU run voice_service\setup.bat gpu afterwards.
REM GitHub file downloads blocked here? Get voice_service_v*.zip on another PC and run:
REM   UpdaterVoice.bat -ZipPath "D:\voice_service_v3.0.0.zip"
cd /d "%~dp0"
if exist "%~dp0..\run.py" cd /d "%~dp0.."
for %%D in ("%~dp0..") do if /I "%%~nxD"=="_internal" cd /d "%~dp0..\.."

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0UpdaterVoice.ps1" %*
if errorlevel 1 (
  echo.
  echo ERROR: voice update failed. Check internet / GitHub access from this machine.
  pause & exit /b 1
)

if not exist "voice_service\.venv\Scripts\python.exe" (
  echo.
  echo First-time voice install ^(venv + FastAPI + ultralytics + torch^)...
  call "voice_service\setup.bat"
) else (
  echo.
  echo venv already present. If dependencies changed, run voice_service\setup.bat manually.
)

echo.
echo === Done. MaxVision starts the service itself; upload the PT model in the KZ panel, Sound column. ===
echo Manual start: voice_service\run.bat. If the service is already running, close its window and start run.bat again.
pause
