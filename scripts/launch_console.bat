@echo off
rem ===========================================================================
rem EtGym console launcher (ADR-052)
rem   Resolves repo root relative to this script, so it works from any cwd
rem   and on any drive. Double-click or bind to a desktop shortcut HotKey
rem   (Ctrl+Alt+C by default).
rem   Extra args are forwarded to console.py (e.g. --window-pos 60,40).
rem   This only starts the read-only telemetry console; no training, no game.
rem ===========================================================================
setlocal
set "SCRIPT_DIR=%~dp0"
set "REPO_ROOT=%SCRIPT_DIR%.."
pushd "%REPO_ROOT%" >nul 2>&1
if errorlevel 1 (
    echo [EtGym] ERROR: cannot enter repo root: %REPO_ROOT%
    pause
    exit /b 1
)

title [EtGym] console
echo [EtGym] repo : %CD%
echo [EtGym] run  : .venv\Scripts\python.exe scripts\console.py %*

if not exist ".venv\Scripts\python.exe" (
    echo [EtGym] ERROR: .venv not found. Create it first, see RUNBOOK setup.
    pause
    popd
    exit /b 1
)

".venv\Scripts\python.exe" "scripts\console.py" %*
set "RC=%ERRORLEVEL%"
popd
if errorlevel 1 exit /b %RC%
exit /b %RC%
