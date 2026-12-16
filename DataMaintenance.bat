@echo off
rem DataMaintenance.exe supports --archive-configs
setlocal
cd /d "%~dp0"
if exist ".maxvision-update-rollback\pending.json" (
    echo Incomplete update. Run update.bat first.
    pause
    exit /b 1
)
set "MV_MAINT_BAT=%~f0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; if (([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { exit 0 }; try { $p=Start-Process -FilePath $env:MV_MAINT_BAT -Verb RunAs -Wait -PassThru; if ($p.ExitCode -eq 0) { exit 10 } } catch { Write-Host $_.Exception.Message }; exit 1"
if "%errorlevel%"=="10" exit /b 0
if errorlevel 1 (
    pause
    exit /b 1
)
"%~dp0DataMaintenance.exe"
set "result=%errorlevel%"
pause
exit /b %result%
