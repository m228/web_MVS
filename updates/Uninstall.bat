@echo off
rem Remove add-on environments and/or Python (to re-test a clean install via update.bat). The main app (MaxVision.exe) is never touched.
rem Without options it shows a menu. Options: -Venvs  -Python  -Addons  -All  -Yes  (see Uninstall.ps1)
cd /d "%~dp0"
if exist "%~dp0..\run.py" cd /d "%~dp0.."
for %%D in ("%~dp0..") do if /I "%%~nxD"=="_internal" cd /d "%~dp0..\.."
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Uninstall.ps1" %*
pause
