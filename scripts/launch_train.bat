@echo off
rem ===========================================================================
rem EtGym training launcher (ADR-052 / ADR-051 phase 3)
rem   FRESH 100k from seed 20261108 -- NOT --resume (old ckpt learned door
rem   camping; ADR-051 forbids reusing it). No --stop-file, so this is an
rem   external CLI run and is NOT controlled by the console Stop button
rem   (ADR-049): it owns TCP 8765, do not run console/train twice at once.
rem
rem   PRECHECK (user responsibility, launcher does not auto-check Unity):
rem     1) ADR-051 phase 2 live check passed: canonical F4 arena, log shows
rem        fixed=true / escape_count=0 / no NaN, no fallback.
rem     2) Player is in the 20x20 fixed arena (Foyer -> Pilot -> F4).
rem     3) No other client is holding TCP 8765 (no console / no old train).
rem   Extra args are appended after the fixed flags (e.g. --stop-file X).
rem ===========================================================================
setlocal
set "SCRIPT_DIR=%~dp0"
set "REPO_ROOT=%SCRIPT_DIR%.."
pushd "%REPO_ROOT%" >nul 2>&1 || (echo [EtGym] ERROR: repo root not found & pause & exit /b 1)

title [EtGym] train (fresh 100k)
echo [EtGym] repo : %CD%
echo [EtGym] PRECHECK: fixed arena + phase2 verified + 8765 free (see ADR-051/052)
echo [EtGym] run  : .venv\Scripts\python.exe scripts\train_ppo.py --timesteps 100000 --out artifacts\ppo_retrain --seed 20261108 --timescale 2 --record %*

if not exist ".venv\Scripts\python.exe" (
    echo [EtGym] ERROR: .venv not found. Create it first, see RUNBOOK setup.
    pause
    popd
    exit /b 1
)

".venv\Scripts\python.exe" "scripts\train_ppo.py" --timesteps 100000 --out artifacts\ppo_retrain --seed 20261108 --timescale 2 --record %*
set "RC=%ERRORLEVEL%"
popd
if errorlevel 1 exit /b %RC%
exit /b %RC%
