@echo off
REM One command to set up, refresh the review queue, and open the review app (Windows).
REM   run.bat            -> setup (first time only) + run pipeline + start app
REM   run.bat --no-sync  -> just start the app
cd /d "%~dp0"

if not exist .venv (
  echo Setting up Python environment ^(first run only^)...
  python -m venv .venv || goto :error
  .venv\Scripts\pip install -q -r requirements.txt || goto :error
)
set PY=.venv\Scripts\python

if "%CRM_TOKEN%"=="" (
  findstr /b "CRM_TOKEN=" .env >nul 2>&1 || (
    set /p TOKEN=Paste your CRM API token:
    call echo CRM_TOKEN=%%TOKEN%%>> .env
  )
)

if not "%1"=="--no-sync" (
  %PY% pipeline.py || goto :error
)

start "" http://127.0.0.1:5000
echo Review app running at http://127.0.0.1:5000  (Ctrl+C to stop)
%PY% app.py
goto :eof

:error
echo Something failed above. Fix it and run again.
pause
