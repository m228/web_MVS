@echo off
rem Network diagnostic: why the monitor pulse does not reach the receiver. Report is saved as net_diag_*.txt next to this file.
cd /d "%~dp0"
set "EXE=MaxVision.exe"
for %%D in ("%~dp0..") do if /I "%%~nxD"=="_internal" cd /d "%~dp0..\.."
if not exist "%EXE%" (
    echo [net-diag] MaxVision.exe not found in the MaxVision folder.
    pause
    exit /b 1
)
"%CD%\%EXE%" --net-diag %*
