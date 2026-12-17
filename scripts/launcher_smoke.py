"""Offline acceptance for ADR-052 launchers.

No COM, no game, no training, no TCP: only static checks on the batch files
and the PowerShell shortcut script's -Preview output. Run with the venv python:

    .venv\\Scripts\\python.exe scripts\\launcher_smoke.py --out artifacts/launcher_smoke.json

The real .lnk creation needs WScript.Shell COM, which sandboxed agents cannot
instantiate; the user runs create_shortcuts.ps1 once on their own desktop.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
CONSOLE_BAT = SCRIPTS / "launch_console.bat"
TRAIN_BAT = SCRIPTS / "launch_train.bat"
CREATE_PS1 = SCRIPTS / "create_shortcuts.ps1"


def check(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "pass": bool(ok), "detail": detail}


def exec_lines(text: str) -> list[str]:
    """Real python invocations (start with the quoted venv python), not echo/rem."""
    return [
        ln.strip()
        for ln in text.splitlines()
        if re.match(r'^\s*"\.venv\\Scripts\\python\.exe"', ln)
    ]


def main() -> int:
    checks: list[dict] = []

    # 1) launchers exist
    checks.append(check(
        "launchers_exist",
        CONSOLE_BAT.exists() and TRAIN_BAT.exists(),
        f"console={CONSOLE_BAT.exists()} train={TRAIN_BAT.exists()}",
    ))

    console = CONSOLE_BAT.read_text(encoding="utf-8") if CONSOLE_BAT.exists() else ""
    train = TRAIN_BAT.read_text(encoding="utf-8") if TRAIN_BAT.exists() else ""

    # 2) console exec line wraps console.py only (no train args)
    c_exec = exec_lines(console)
    c_ok = len(c_exec) == 1 and "console.py" in c_exec[0] and "train_ppo.py" not in c_exec[0]
    checks.append(check("console_wraps_console_only", c_ok, str(c_exec)))

    # 3) train exec line has fixed ADR-051 args and NO --resume
    t_exec = exec_lines(train)
    t_line = t_exec[0] if t_exec else ""
    fixed = ["--timesteps 100000", "--out artifacts\\ppo_retrain", "--seed 20261108",
             "--timescale 2", "--record"]
    args_ok = all(f in t_line for f in fixed)
    no_resume = "--resume" not in t_line
    no_stopfile = "--stop-file" not in t_line
    checks.append(check(
        "train_fixed_args",
        len(t_exec) == 1 and args_ok and no_resume and no_stopfile and "train_ppo.py" in t_line,
        f"line={t_line!r} args_ok={args_ok} no_resume={no_resume} no_stopfile={no_stopfile}",
    ))

    # 4) both launchers resolve repo root relative to script (%~dp0..)
    checks.append(check(
        "relative_repo_root",
        "%~dp0" in console and "%~dp0" in train and ".venv\\Scripts\\python.exe" in console
        and ".venv\\Scripts\\python.exe" in train,
        "both use %~dp0-relative repo root and .venv python",
    ))

    # 5) create_shortcuts.ps1 -Preview output has correct HotKey/Target/WorkDir
    preview = ""
    ps_ok = False
    if CREATE_PS1.exists():
        try:
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(CREATE_PS1), "-Preview"],
                capture_output=True, text=True, timeout=30,
            )
            preview = (proc.stdout or "") + (proc.stderr or "")
            ps_ok = proc.returncode == 0
        except Exception as exc:  # noqa: BLE001
            preview = f"subprocess error: {exc}"
    checks.append(check("preview_runs", ps_ok, preview[:400].replace("\n", " | ")))
    checks.append(check(
        "preview_hotkeys",
        "EtGym Console.lnk | HotKey=Ctrl+Alt+C" in preview
        and "EtGym Train.lnk | HotKey=Ctrl+Alt+T" in preview,
        "both HotKeys present",
    ))
    preview_flat = preview.replace("\r\n", "\n")
    checks.append(check(
        "preview_targets",
        "launch_console.bat" in preview_flat
        and "launch_train.bat" in preview_flat
        and f"WorkDir={ROOT}" in preview_flat,
        "targets + workdir present",
    ))

    passed = sum(1 for c in checks if c["pass"])
    result = {
        "pass": passed == len(checks),
        "passed": passed,
        "total": len(checks),
        "checks": checks,
        "note": "Real .lnk creation requires WScript.Shell COM on the user's desktop "
                "(create_shortcuts.ps1 without -Preview); smoke does not invoke COM.",
    }

    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
