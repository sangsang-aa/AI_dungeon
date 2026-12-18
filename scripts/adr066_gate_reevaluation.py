r"""ADR-066: re-evaluate the ADR-065 stage 2 summary under the corrected gate.

ADR-064 wrote "at least 2 failures" which, with 5 total episodes and
"at least 3 successes", forced exactly 3+2 and rejected a 5/5-success run.
The user clarified the intended gate is "at least 3 successes, at most 2
failures". This script does not re-run anything and does not modify the
original summary; it writes a separate re-evaluation artifact.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.human_demo import compute_gate_v2  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--summary", type=Path,
                    default=ROOT / "artifacts" / "adr065_human_teleop" / "human_teleop_summary.json")
    ap.add_argument("--out", type=Path,
                    default=ROOT / "artifacts" / "adr066_gate_fix" / "reevaluation.json")
    args = ap.parse_args()

    summary = json.loads(args.summary.read_text(encoding="utf-8"))
    episodes = summary.get("episodes") or []
    corrected = compute_gate_v2(episodes)
    payload = {
        "stage": "ADR-066 gate correction re-evaluation",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "source_summary": str(args.summary),
        "rule": "5 episodes; successes>=3; failures<=2; no_interrupted; no_invalid_arena; human_roll_all_zero; nonzero_action_steps_gt_0",
        "old_gate": summary.get("gate"),
        "corrected_gate": corrected,
        "verdict": "PASS" if corrected["pass"] else "FAIL",
        "note": "Episodes were not re-run or modified; only the gate threshold semantics were corrected per user clarification (ADR-066).",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[adr066_reeval] verdict={payload['verdict']} pass={corrected['pass']} -> {args.out}")
    print(json.dumps(corrected, ensure_ascii=False))
    return 0 if corrected["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
