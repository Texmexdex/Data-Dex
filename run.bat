@echo off
cd /d "%~dp0"
title Data-Dex (Local)
set ANONYMIZED_TELEMETRY=False
set HF_HUB_DISABLE_TELEMETRY=1
set STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
set FASTEMBED_CACHE_PATH=%CD%\models

echo.
echo ============================================================
echo  Data-Dex - Your Data Index
echo  Taking your data back from the man, to make it work
echo  for YOU... man.   ^| 100%% local
echo ============================================================
echo.

if exist "python\python.exe" goto have_python
echo [1/3] No private Python found. Setting one up now.
echo       This one-time step needs an internet connection.
powershell -NoProfile -ExecutionPolicy Bypass -File "bootstrap.ps1"
if errorlevel 1 goto bootstrap_failed
:have_python
echo [1/3] Private Python is ready.
set "PYEXE=python\python.exe"

echo [2/3] Checking setup status...
"%PYEXE%" -c "import json,os,sys; c=json.load(open('config.json')) if os.path.exists('config.json') else {}; sys.exit(0 if (c.get('configured') and os.path.exists('conversation_archive.db')) else 1)"
if errorlevel 1 goto run_wizard
goto ready

:run_wizard
echo [2/3] Starting the guided setup wizard...
"%PYEXE%" setup_wizard.py
if errorlevel 1 goto wizard_incomplete
goto ready

:wizard_incomplete
echo.
echo Setup is not finished. Add your export folder(s) to the "exports"
echo folder, then run this again.
pause
exit /b 1

:ready
echo [3/3] Opening the app at http://127.0.0.1:8501
set HF_HUB_OFFLINE=1
set TRANSFORMERS_OFFLINE=1
start /b cmd /c "timeout /t 5 >nul && start http://127.0.0.1:8501"
"%PYEXE%" -m streamlit run app.py --server.address 127.0.0.1 --server.port 8501 --server.headless true --browser.gatherUsageStats false
pause
exit /b 0

:bootstrap_failed
echo.
echo ERROR: Could not set up the private Python environment.
echo Check your internet connection and try again.
pause
exit /b 1
