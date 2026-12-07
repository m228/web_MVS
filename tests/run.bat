@echo off
rem Прогон тестов (из любой папки; .venv ищется в корне репозитория, иначе системный python):
rem   tests\run.bat fast      без дорогих (slow), на каждый коммит: ~1,5-2 мин
rem   tests\run.bat full      всё: ~6 мин
rem   tests\run.bat release   ПЕРЕД РЕЛИЗОМ: full + SelfCheck из исходников (115+ проверок) ~7 мин;
rem                           потом ещё SelfCheck.exe из собранного архива (dist\web_MVS\)
rem   tests\run.bat           то же, что fast
rem Один раз:  pip install -r requirements-dev.txt  и  python -m playwright install chromium  (браузерные тесты;
rem без них test_browser_smoke.py пропускается, а не падает).
rem --dist loadfile: файл целиком на одном воркере (в тестах есть фиксированные порты, например OPC UA, и перезапуск обновления),
rem                  --dist load ломает 4 теста. Воркеров не больше 8: тесты на видео упираются в процессор.
setlocal
cd /d "%~dp0\.."
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set "MODE=%~1"
if "%MODE%"=="" set "MODE=fast"
if /i "%MODE%"=="fast" (
  "%PY%" -X utf8 -m pytest -q -n auto --maxprocesses 8 --dist loadfile -m "not slow"
  exit /b %errorlevel%
)
"%PY%" -X utf8 -m pytest -q -n auto --maxprocesses 8 --dist loadfile
if errorlevel 1 exit /b %errorlevel%
if /i "%MODE%"=="release" (
  "%PY%" -X utf8 selfcheck.py --no-pause
  exit /b %errorlevel%
)
exit /b 0
