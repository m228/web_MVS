@echo off
rem Network diagnostic: why the monitor pulse does not reach the receiver. Report is saved as net_diag_*.txt next to this file.
cd /d "%~dp0"
set "EXE=MaxVision.exe"
if not exist "%EXE%" set "EXE=web_MVS.exe"
if not exist "%EXE%" (
    echo [net-diag] MaxVision.exe not found next to this script.
    pause
    exit /b 1
)
"%~dp0%EXE%" --net-diag %*
