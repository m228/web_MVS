@echo off
rem Прогон тестов:   tests\run.bat fast   - без дорогих (slow), на каждый коммит
rem                  tests\run.bat full   - всё, перед релизом
rem                  tests\run.bat        - то же, что fast
rem Нужен pytest-xdist (pip install -r requirements-dev.txt). Запускать откуда угодно, .venv ищется в корне репозитория.
setlocal
cd /d "%~dp0\.."
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
set "MODE=%~1"
if "%MODE%"=="" set "MODE=fast"
rem --dist loadfile: файл целиком на одном воркере (в тестах есть фиксированные порты, например OPC UA, и перезапуск обновления),
rem                  --dist load ломает 4 теста. Воркеров не больше 8: тесты на видео упираются в процессор.
if /i "%MODE%"=="full" (
  "%PY%" -X utf8 -m pytest -q -n auto --maxprocesses 8 --dist loadfile
) else (
  "%PY%" -X utf8 -m pytest -q -n auto --maxprocesses 8 --dist loadfile -m "not slow"
)
exit /b %errorlevel%
