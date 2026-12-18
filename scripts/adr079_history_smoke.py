r"""ADR-079 stage 0 offline smoke: obs v3h history windows (K=8).

Verifies:
- HistoryBuffer(8) pads episode start with the first frame and keeps the last 8
  vector frames in order, leaving the current-frame grid untouched;
- training apply_history() and online HistoryBuffer() produce identical
  stacked obs for the same replay episode, frame by frame;
- windows never cross episode boundaries;
- bc_train --history-k and eval_bc ckpt-meta wiring is present;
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

from etg_gym.bc_data import load_bot_relabel_dataset  # noqa: E402
from etg_gym.history import HistoryBuffer, apply_history  # noqa: E402

K = 8
OUT = ROOT / "artifacts" / "adr079_history_v3" / "stage0_smoke.json"
REPLAY = ROOT / "artifacts" / "adr075_obs_v3" / "sessions" / "eval_20ep"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr078_dagger_v3_round3" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr078_dagger_v3_round3" / "bc_train_evidence.json",
    ROOT / "artifacts" / "adr077_dagger_v3_round2" / "bc_eval_20ep.json",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    eps = load_bot_relabel_dataset(REPLAY, obs_version="v3")[:2]
    ep0 = eps[0]
    n = int(ep0["steps"])
    check("replay_loaded", len(eps) == 2 and n > 100,
          {"episodes": len(eps), "steps_ep0": n})

    # Online buffer must equal offline training windows on the same episode.
    buf = HistoryBuffer(K)
    online_rows: list[dict[str, np.ndarray]] = []
    for i in range(n):
        online_rows.append(buf.push({
            "grid": ep0["obs"]["grid"][i],
            "scalars": ep0["obs"]["scalars"][i],
            "rays": ep0["obs"]["rays"][i],
        }))
    stacked = apply_history(eps, K)
    st0 = stacked[0]
    same = (
        st0["obs"]["scalars"].shape == (n, 16 * K)
        and st0["obs"]["rays"].shape == (n, 80 * K)
        and st0["obs"]["grid"].shape == ep0["obs"]["grid"].shape
        and all(np.array_equal(st0["obs"]["scalars"][i], online_rows[i]["scalars"])
                and np.array_equal(st0["obs"]["rays"][i], online_rows[i]["rays"])
                and np.array_equal(st0["obs"]["grid"][i], online_rows[i]["grid"])
                for i in range(n))
    )
    check("train_online_windows_identical", bool(same),
          {"n": n, "scalars_shape": list(st0["obs"]["scalars"].shape),
           "rays_shape": list(st0["obs"]["rays"].shape)})

    # Padding: first frame repeated at episode start; order last K after warmup.
    first_s = np.tile(np.asarray(ep0["obs"]["scalars"][0], dtype=np.float32), K)
    pad_ok = np.array_equal(st0["obs"]["scalars"][0], first_s) and np.array_equal(
        st0["obs"]["scalars"][K - 1],
        np.concatenate([np.asarray(ep0["obs"]["scalars"][j], dtype=np.float32)
                        for j in range(K)]),
    )
    i = min(n - 1, K + 3)
    expect = np.concatenate([np.asarray(ep0["obs"]["scalars"][j], dtype=np.float32)
                             for j in range(i - K + 1, i + 1)])
    check("pad_and_order", bool(pad_ok and np.array_equal(st0["obs"]["scalars"][i], expect)),
          {"k": K, "first_frame_repeated": bool(pad_ok), "sample_i": i})

    # No cross-episode leakage: episode 1 first window must use only its own frames.
    first_s1 = np.tile(np.asarray(eps[1]["obs"]["scalars"][0], dtype=np.float32), K)
    check("no_cross_episode_leak",
          bool(np.array_equal(stacked[1]["obs"]["scalars"][0], first_s1)
               and not np.array_equal(stacked[1]["obs"]["scalars"][0], st0["obs"]["scalars"][0])),
          {"ep0_first": float(st0["obs"]["scalars"][0][0]), "ep1_first": float(stacked[1]["obs"]["scalars"][0][0])})

    check("labels_unchanged",
          bool(np.array_equal(st0["actions"], ep0["actions"])
               and int(st0["steps"]) == n),
          {"steps": n, "actions_equal": bool(np.array_equal(st0["actions"], ep0["actions"]))})

    train_src = (ROOT / "scripts" / "bc_train.py").read_text(encoding="utf-8")
    eval_src = (ROOT / "scripts" / "eval_bc.py").read_text(encoding="utf-8")
    src_checks = {
        "train_flag": '"--history-k"' in train_src and '"history_k"' in train_src,
        "train_apply": "apply_history(episodes, history_k)" in train_src,
        "train_obs_access": "episodes[0]['obs']['scalars']" in train_src
                            and "episodes[0]['scalars']" not in train_src,
        "eval_buffer": "HistoryBuffer(history_k)" in eval_src,
        "eval_reset": "history.reset()" in eval_src,
        "eval_meta": '"history_k"' in eval_src and "history_k" in eval_src,
        "no_action_history": "--history-k and --prev-action-feature" in train_src,
    }
    check("script_contract", all(src_checks.values()), src_checks)

    new_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_sha256_unchanged", old_hashes == new_hashes,
          {"count": len(old_hashes), "equal": old_hashes == new_hashes})

    result = {
        "stage": "ADR-079 stage 0 offline smoke (obs v3h history K=8)",
        "pass": all(item["pass"] for item in checks),
        "checks": checks,
        "tcp_used": False,
        "game_control_used": False,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[adr079_smoke] {sum(c['pass'] for c in checks)}/{len(checks)} pass -> {OUT}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
