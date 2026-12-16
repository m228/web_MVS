@echo off
rem Build the MaxVision bundle on the build machine (needs isolated Python 3.12.0 + .venv with approved deps).
rem Partial release: only components whose version is higher than in the previous release manifest are published
rem (VERSION = main app, component_versions.json = cv/video/motion/level/voice). The main app (PyInstaller, ~90 MB) is built only if its VERSION was raised.
rem Output: dist\<component>_v<its version>.zip + dist\components.json + dist\release_files.txt (what release.bat publishes).
rem After the build release.bat checks the tree and, after a Y/N question, publishes the release. "build.bat nopush" skips that.
rem run.bat is bundled INTO the archive so the zip is self-sufficient to run.
setlocal
cd /d "%~dp0.." || exit /b 1

if not exist ".venv\Scripts\activate.bat" (
    echo [build] No .venv found. Create it and install deps:
    echo         py -3.12 -m venv .venv  ^(Python 3.12.0 required^)
    echo         Use an isolated Python 3.12.0 environment with the approved packages.
    exit /b 1
)
call ".venv\Scripts\activate.bat"
set "PATH=%CD%\.venv\Scripts;%PATH%"

".venv\Scripts\python.exe" -c "import sys; from pathlib import Path; from importlib.metadata import version; cfg = dict(line.split(' = ', 1) for line in (Path(sys.prefix) / 'pyvenv.cfg').read_text(encoding='utf-8').splitlines() if ' = ' in line); sys.exit(0 if sys.version_info[:3] == (3, 12, 0) and cfg.get('include-system-site-packages', '').lower() == 'false' and version('pyinstaller') == '6.22.3' and version('pyinstaller-hooks-contrib') == '2026.10' and version('opencv-python') == '4.13.0.92' else 1)" || (
    echo [build] STOP: expected isolated Python 3.12.0, OpenCV 4.13.0.92, PyInstaller 6.22.3 and hooks 2026.10.
    exit /b 1
)

if not exist "dist" mkdir "dist"
".venv\Scripts\python.exe" build_tools\scripts\stage_release.py "." --begin-build || (echo [build] STOP: build requires a clean source checkout & exit /b 1)
rem leftovers of an earlier build must not reach the release
del /q "dist\*.zip" "dist\components.json" "dist\release_files.txt" "dist\release_notes.txt" "dist\plan.cmd" "dist\prev_components.json" >nul 2>&1

rem Preserve version comparisons even when one release host is unavailable.
".venv\Scripts\python.exe" build_tools\scripts\make_manifest.py --fetch-prev "dist\prev_components.json" || (echo [build] STOP: both previous manifests unavailable & exit /b 1)
".venv\Scripts\python.exe" build_tools\scripts\make_manifest.py --plan "dist\plan.cmd" --prev "dist\prev_components.json" || (echo [build] PLAN FAILED & exit /b 1)
call "dist\plan.cmd"
set /p REL=<RELEASE

if "%BUILD_main%"=="0" (
    echo [build] Main app %VER_main% is unchanged - PyInstaller build and main archive skipped.
    goto services
)

echo [build] Building MaxVision %VER_main% ...
".venv\Scripts\python.exe" -m PyInstaller --noconfirm build_tools\web_MVS.spec || (echo [build] BUILD FAILED & exit /b 1)

echo [build] Adding run.bat + update + UpdaterCV + UpdaterVideo + UpdaterMotion + UpdaterLevel + UpdaterVoice to the bundle ...
copy /Y data_layout.py "dist\web_MVS\" >nul || exit /b 1
copy /Y DataMaintenance.bat "dist\web_MVS\" >nul || exit /b 1
copy /Y run.bat "dist\web_MVS\" >nul
copy /Y UpdaterCV.bat "dist\web_MVS\" >nul
copy /Y UpdaterCV.ps1 "dist\web_MVS\" >nul
copy /Y UpdaterVideo.bat "dist\web_MVS\" >nul
copy /Y UpdaterVideo.ps1 "dist\web_MVS\" >nul
copy /Y UpdaterMotion.bat "dist\web_MVS\" >nul
copy /Y UpdaterMotion.ps1 "dist\web_MVS\" >nul
copy /Y UpdaterLevel.bat "dist\web_MVS\" >nul
copy /Y UpdaterLevel.ps1 "dist\web_MVS\" >nul
copy /Y UpdaterVoice.bat "dist\web_MVS\" >nul
copy /Y UpdaterVoice.ps1 "dist\web_MVS\" >nul
copy /Y SelfCheck_HW.bat "dist\web_MVS\" >nul
copy /Y NetDiag.bat "dist\web_MVS\" >nul
copy /Y UpdateDiag.bat "dist\web_MVS\" >nul
copy /Y UpdateDiag.ps1 "dist\web_MVS\" >nul
copy /Y update.bat "dist\web_MVS\" >nul
copy /Y update.ps1 "dist\web_MVS\" >nul
copy /Y Uninstall.bat "dist\web_MVS\" >nul
copy /Y Uninstall.ps1 "dist\web_MVS\" >nul

echo [build] Packing main archive ...
powershell -NoProfile -Command "Compress-Archive -Path 'dist\web_MVS\*' -DestinationPath 'dist\web_MVS_v%VER_main%.zip' -Force" || exit /b 1

:services
rem Services are packed every time (cheap): the manifest step compares their content with the previous release and stops if the code
rem changed but the version was not raised. Archives of unchanged services are then dropped from dist\ and are not published.
rem service versions come from component_versions.json (not from VERSION): write them into the service folders before packing
".venv\Scripts\python.exe" build_tools\scripts\make_manifest.py --write-versions || (echo [build] write-versions FAILED & exit /b 1)
echo [build] Packing CV add-on (cv_service, code only) ...
powershell -NoProfile -Command "$f=Get-ChildItem 'cv_service' -Recurse -File | Where-Object { $_.FullName -notmatch '\\\.venv\\' -and $_.FullName -notmatch '\\model\\' -and $_.FullName -notmatch '__pycache__' -and $_.Name -notlike 'service.log*' }; Compress-Archive -Path $f.FullName -DestinationPath 'dist\cv_service_v%VER_cv%.zip' -Force" || exit /b 1

rem top-level items, not a flat file list: assets\ must keep its folder in the zip
echo [build] Packing video add-on (video_service, code only) ...
powershell -NoProfile -Command "$f=Get-ChildItem 'video_service' | Where-Object { $_.Name -notin @('.venv','venv','video','__pycache__') -and $_.Name -notlike 'service.log*' }; Compress-Archive -Path $f.FullName -DestinationPath 'dist\video_service_v%VER_video%.zip' -Force" || exit /b 1

rem same: top-level items; data\ (camera settings) and .venv must never go into the zip
echo [build] Packing motion add-on (motion_service, code only) ...
powershell -NoProfile -Command "$f=Get-ChildItem 'motion_service' | Where-Object { $_.Name -notin @('.venv','venv','data','__pycache__','tests') -and $_.Name -notlike 'service.log*' }; Compress-Archive -Path $f.FullName -DestinationPath 'dist\motion_service_v%VER_motion%.zip' -Force" || exit /b 1

rem same: top-level items; .venv, model\ (uploaded YOLO models) and logs must never go into the zip
echo [build] Packing level add-on (level_service, code only) ...
powershell -NoProfile -Command "$f=Get-ChildItem 'level_service' | Where-Object { $_.Name -notin @('.venv','venv','model','__pycache__','bench_ov','bench_result.txt') -and $_.Name -notlike 'service.log*' }; Compress-Archive -Path $f.FullName -DestinationPath 'dist\level_service_v%VER_level%.zip' -Force" || exit /b 1

rem same: top-level items; .venv, model\ (uploaded PT models), data\ (recognized sounds) and logs must never go into the zip
echo [build] Packing voice add-on (voice_service, code only) ...
powershell -NoProfile -Command "$f=Get-ChildItem 'voice_service' | Where-Object { $_.Name -notin @('.venv','venv','model','data','__pycache__') -and $_.Name -notlike 'service.log*' }; Compress-Archive -Path $f.FullName -DestinationPath 'dist\voice_service_v%VER_voice%.zip' -Force" || exit /b 1

rem manifest: per-component versions (+ tag/asset: which release holds each archive), check that a changed service got a new version, list of files to publish
".venv\Scripts\python.exe" build_tools\scripts\make_manifest.py --dist dist --prev "dist\prev_components.json" || (echo [build] MANIFEST CHECK FAILED & exit /b 1)
rem unchanged components point to archives in older releases: they must still exist there (never delete releases that components.json refers to)
".venv\Scripts\python.exe" build_tools\scripts\make_manifest.py --verify --dist dist || (echo [build] MANIFEST VERIFY FAILED & exit /b 1)
".venv\Scripts\python.exe" build_tools\scripts\stage_release.py "." --finish-build || (echo [build] STOP: could not verify build origin and artifacts & exit /b 1)
echo.
echo [build] Done. Release v%REL% will publish only the changed components:
type "dist\release_files.txt"
echo [build] (components.json lists the version and the release of every component: clients update only what is behind)
if /i "%~1"=="nopush" (
    echo [build] nopush: release not published. Publish later with release.bat
    endlocal
    exit /b 0
)
echo [build] Publishing release (checks + confirmation) ...
call "%~dp0release.bat"
set RC=%errorlevel%
endlocal & exit /b %RC%
