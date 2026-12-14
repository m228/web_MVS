@echo off
cd /d "%~dp0"
"%~dp0DataMaintenance.exe"
set "result=%errorlevel%"
pause
exit /b %result%
