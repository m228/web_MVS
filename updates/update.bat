@echo off
rem Update MaxVision from the latest GitHub release (also first-time install).
rem Shows installed and latest version, stops the app, replaces files, starts it again and waits until it answers.
rem Tools are shipped in _internal\updates. User data (dataset\, Videos\, cv_history\, plate_config.json ...) is kept.
rem Without options it shows a menu: main app + add-ons (CV microscope, microscope video, CV RTSP / motion); the last choice is remembered.
rem Options (pass after the name): -NoBrowser (start the app with --no-open) -Components main,cv,video,motion  -ZipDir "D:\release_zips"  -Yes  -Force  -ZipPath "D:\MaxVision_v3.0.165.zip"  -NoRestart  -Port 8000
cd /d "%~dp0"
if exist "%~dp0..\run.py" cd /d "%~dp0.."
for %%D in ("%~dp0..") do if /I "%%~nxD"=="_internal" cd /d "%~dp0..\.."
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update.ps1" %*
pause
