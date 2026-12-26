"""Unified roll training entry (ADR-143/144).

Live run (requires explicit user approval):
  PYTHONPATH="D:/AI_dungen/python;D:/AI_dungen/scripts;D:/AI_dungen" \
    .venv/Scripts/python.exe -B -X utf8 -u scripts/roll_train.py ROOT --preset adr144 --live
Offline independent replay verification of a saved run (read-only on evidence):
  PYTHONPATH="D:/AI_dungen/python" .venv/Scripts/python.exe -B -X utf8 scripts/roll_train.py ROOT --preset adr144 --verify-history
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT_DIR), str(ROOT_DIR / "python")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from etg_gym.roll_ppo import preset_config, run_plan, verify_saved_dir  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--preset", default="adr144")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--verify-history", action="store_true",
                        help="Read-only verify an existing ADR-141/142-format directory")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Assertions required")
    cfg = preset_config(args.preset)
    if args.verify_history:
        verify_saved_dir(args.root, cfg)
    else:
        run_plan(args.root, cfg, args.live)


if __name__ == "__main__":
    main()
