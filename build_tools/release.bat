@echo off
rem Stage one MaxVision build at Gitea and GitHub, verify both copies, then confirm publication.
setlocal
cd /d "%~dp0.." || exit /b 1
if not defined MV_GITEA_REPO set "MV_GITEA_REPO=lab-admin/web_MVS"
if not defined MV_GITHUB_REPO set "MV_GITHUB_REPO=m228/web_MVS"
set "TUNNEL="
if /i "%MV_GITEA_API%"=="http://127.0.0.1:3002/api/v1" set "TUNNEL=--ssh-tunnel"
set "REL="
set /p REL=<RELEASE
set "PYTHON_EXE=python"
if exist ".venv\Scripts\python.exe" set "PYTHON_EXE=.venv\Scripts\python.exe"
if not defined REL exit /b 1
if /i "%~1"=="dry" goto dry
if /i "%~1"=="stage" goto stage
if /i "%~1"=="recover" goto recover
if not "%~1"=="" (echo Usage: release.bat [dry^|stage^|recover TAG] & exit /b 2)
call :dual --dry
if errorlevel 1 exit /b 1
choice /c YN /n /m "Publish v%REL% to GitHub and Gitea after verifying both copies? [Y/N] "
if not "%errorlevel%"=="1" exit /b 0
call :dual --publish-tag "v%REL%"
if not errorlevel 1 exit /b 0
echo [release] Incomplete or unverified. Keep dist and build-receipt.json. Fix the issue and repeat release.bat without rebuilding.
exit /b 1
:dry
call :dual --dry
exit /b %errorlevel%
:stage
call :dual --stage
exit /b %errorlevel%
:recover
if not "%~2"=="v%REL%" (echo Supply the original exact tag after recover. & exit /b 2)
call :dual --recover-tag "v%REL%"
exit /b %errorlevel%
:dual
"%PYTHON_EXE%" -B -u "%~dp0scripts\stage_release.py" "." --github-repo "%MV_GITHUB_REPO%" --gitea-repo "%MV_GITEA_REPO%" %TUNNEL% %*
exit /b %errorlevel%
