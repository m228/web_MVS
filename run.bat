@echo off
rem Launch MaxVision. The exe carries a requireAdministrator manifest, so Windows
rem elevates it automatically (one UAC prompt). Double-clicking MaxVision.exe works too.
cd /d "%~dp0"
set "EXE=MaxVision.exe"
if not exist "%EXE%" set "EXE=web_MVS.exe"
if not exist "%EXE%" (
    echo [run] MaxVision.exe not found next to this script. Unzip the release here first.
    pause
    exit /b 1
)
start "" "%~dp0%EXE%"
