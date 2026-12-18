r"""ADR-076 stage 0 offline smoke: v3 obs + RuleBot relabel of v3 policy replays.

Verifies:
- ADR-075 eval replays can be relabelled by RuleBot under obs v3;
- obs shapes are v3 ((4,64,64)/(16,)/(80,)) and labels are valid Dir8;
- relabel labels match a fresh RuleBot recomputation; low agreement with the
  recorded policy actions (real DAgger correction signal);
- reconstructed v3 obs does not depend on player vx/vy in the replay row;
- bc_train wires obs_version through to load_bot_relabel_dataset;
- old evidence SHA256 unchanged.
No TCP, no training, no game control.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.bc_data import (  # noqa: E402
    N_ACTIONS,
    episode_files,
    load_bot_relabel_dataset,
    reconstruct_obs,
    reconstruct_raw,
)
from etg_gym.rule_bot import RuleBot  # noqa: E402

OUT = ROOT / "artifacts" / "adr076_dagger_v3" / "stage0_smoke.json"
REPLAY_ROOT = ROOT / "artifacts" / "adr075_obs_v3" / "sessions" / "eval_20ep"
BOT_ROOT = ROOT / "artifacts" / "adr071_rule_bot" / "sessions" / "eval_20ep"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr075_obs_v3" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr075_obs_v3" / "stage0_smoke.json",
    ROOT / "artifacts" / "adr073_dagger_offline" / "bc_eval_20ep.json",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    eps = load_bot_relabel_dataset(REPLAY_ROOT, obs_version="v3")
    steps = sum(int(e["steps"]) for e in eps)
    files = episode_files(REPLAY_ROOT)
    check("relabel_v3_dataset_loaded",
          len(eps) == 20 and steps > 3000 and len(files) == 20,
          {"episodes": len(eps), "steps": steps, "source_files": len(files)})

    if eps:
        acts = np.concatenate([e["actions"] for e in eps])
        obs0 = eps[0]["obs"]
        shapes_ok = (obs0["grid"].shape[1:] == (4, 64, 64)
                     and obs0["scalars"].shape[1:] == (16,)
                     and obs0["rays"].shape[1:] == (80,))
        finite_ok = all(bool(np.isfinite(obs0[k]).all()) for k in ("grid", "scalars", "rays"))
        act_ok = bool(((acts >= 0) & (acts < N_ACTIONS)).all())
        check("relabel_v3_obs_and_actions_valid", shapes_ok and finite_ok and act_ok,
              {"shapes": {k: list(obs0[k].shape) for k in ("grid", "scalars", "rays")},
               "actions_unique": sorted(set(acts.tolist()))})

        first_row = json.loads(
            [l for l in files[0].read_text(encoding="utf-8").splitlines() if l.strip()][0]
        )
        bot_label = RuleBot().select(reconstruct_raw(first_row))
        check("relabel_v3_label_matches_rulebot",
              int(eps[0]["actions"][0]) == int(bot_label),
              {"dataset_label": int(eps[0]["actions"][0]), "recomputed": int(bot_label)})

        recorded = []
        for path in files:
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    recorded.append(int(json.loads(line)["action"][0]))
        agree = float(np.mean(np.asarray(recorded) == acts))
        check("relabel_v3_disagrees_with_policy_replay", agree < 0.35,
              {"agreement": round(agree, 4), "n": int(len(acts))})

        # v3 obs must not depend on the replay row's player vx/vy
        row_a = json.loads(json.dumps(first_row))
        row_b = json.loads(json.dumps(first_row))
        row_b.setdefault("player", {})["vx"] = 9.0
        row_b["player"]["vy"] = -7.0
        oa = reconstruct_obs(row_a, obs_version="v3")
        ob = reconstruct_obs(row_b, obs_version="v3")
        no_vel = all(np.array_equal(oa[k], ob[k]) for k in ("grid", "scalars", "rays"))
        check("relabel_v3_obs_ignores_player_velocity", no_vel, {"equal": no_vel})

    train_src = (ROOT / "scripts" / "bc_train.py").read_text(encoding="utf-8")
    src_checks = {
        "train_passes_obs_version_to_relabel":
            "for relabel_root in args.bot_relabel_root:" in train_src
            and "load_bot_relabel_dataset(relabel_root, obs_version=obs_version)" in train_src,
        "train_relabel_flag": "--bot-relabel-root" in train_src,
        "train_obs_version_flag": "--obs-version" in train_src,
    }
    check("script_contract", all(src_checks.values()), src_checks)

    new_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_sha256_unchanged", old_hashes == new_hashes,
          {"count": len(old_hashes), "equal": old_hashes == new_hashes})

    result = {
        "stage": "ADR-076 stage 0 offline smoke (v3 + DAgger relabel)",
        "pass": all(item["pass"] for item in checks),
        "checks": checks,
        "tcp_used": False,
        "game_control_used": False,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[adr076_smoke] {sum(c['pass'] for c in checks)}/{len(checks)} pass -> {OUT}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
