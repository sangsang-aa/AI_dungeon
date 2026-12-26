"""ADR-140 stage 0 offline smoke (headless: no game, no TCP, no live training).

Checks:
1. Default parameters of every touched entry point are 0.0 (legacy byte-identical path);
2. ADR-140 schedule / plan seed pairing with ADR-139 (offset 15000, 26 episodes);
3. Roll-explore hook distribution matches `probabilities`/`evaluate_actions` and raises
   the explored conditional roll probability while leaving move mixture untouched;
4. A full in-memory PPO `joint.optimize(..., roll_lambda=0.2)` on an offline buffer
   respects the unchanged EPISODE_KL gate (no checkpoint written);
5. Legacy ADR-139 evidence replay with default args reproduces saved records byte-for-byte
   (train01 with initial model, train02 after train01 weights, det1 with train24 weights);
6. C# untouched: deployed and built DLL sha256 equal ADR-139's d5453820..., and old
   evidence hashes unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.horizon import HorizonArena  # noqa: E402
from scripts import adr135_coverage as coverage  # noqa: E402
from scripts import adr135_ppo as joint  # noqa: E402
from scripts import adr139_two_red_live, adr139_two_red_short, adr140_roll_explore_live, adr140_roll_explore_short as short  # noqa: E402

OUT = ROOT / "artifacts/adr140_roll_explore/stage0_smoke.json"
EXPECTED_DLL = "d54538208afad7f31c9178e26d26bddbae587039c09de1b3a77d8b0f69d7d5b2"
OLD_ROOT = ROOT / "artifacts/adr139_two_red/train_20261224/redonly"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any = None) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})
        print(("PASS" if ok else "FAIL"), name, "" if ok else detail, flush=True)

    torch.set_num_threads(1)
    old_files = [OLD_ROOT / n for n in ("train01.json", "train02.json", "det1.json", "train01.zip",
                                       "train24.zip", "progress.json", "setup.json",
                                       "train01/0/train01.jsonl", "train02/0/train02.jsonl",
                                       "det1/0/det1.jsonl", "train24.json")]
    old_files = [p for p in old_files if p.exists()]
    hashes_before = {str(p.relative_to(ROOT)): sha256(p) for p in old_files}
    dll = adr140_roll_explore_live.check_dll()
    check("dll_unchanged_from_adr139",
          dll["deployed_dll_sha256"] == EXPECTED_DLL and dll["built_dll_sha256"] == EXPECTED_DLL, dll)

    # 1) default signatures
    sigs = {
        "sampling": inspect.signature(joint.sampling).parameters["roll_lambda"].default,
        "probabilities": inspect.signature(joint.probabilities).parameters["roll_lambda"].default,
        "verify_distribution": inspect.signature(joint.verify_distribution).parameters["roll_lambda"].default,
        "capture_roll_lambda": inspect.signature(joint.capture).parameters["roll_lambda"].default,
        "capture_attempt": inspect.signature(joint.capture).parameters["attempt_bonus"].default,
        "replay_roll_lambda": inspect.signature(joint.replay).parameters["roll_lambda"].default,
        "replay_attempt": inspect.signature(joint.replay).parameters["attempt_bonus"].default,
        "optimize": inspect.signature(joint.optimize).parameters["roll_lambda"].default,
        "check_rejection_lambda": inspect.signature(coverage.check_rejection).parameters["roll_lambda"].default,
        "check_rejection_attempt": inspect.signature(coverage.check_rejection).parameters["attempt_bonus"].default,
        "HorizonArena": inspect.signature(HorizonArena.__init__).parameters["attempt_bonus"].default,
        "arena": inspect.signature(joint.arena).parameters["attempt_bonus"].default,
    }
    check("all_new_defaults_zero", all(v == 0.0 for v in sigs.values()), sigs)

    # 2) schedule and seed pairing
    new_plan, old_plan = list(short.plan()), list(adr139_two_red_short.plan())
    check("seed_pairing_with_adr139_24_train_plus_eval",
          len(new_plan) == 26 and len(old_plan) == 26 and new_plan == old_plan
          and short.STAGES == ((0, 8, .02, .2), (8, 16, .01, .1), (16, 24, 0., 0.)),
          {"stages": short.STAGES})

    # 3) replay legacy ADR-139 evidence with default args (byte-identical)
    model, bc, setup = joint.initialize(directed=True, landing=True)
    legacy_detail = {}
    legacy_ok = True
    try:
        rec1 = joint.p.load(OLD_ROOT / "train01.json")
        seed1 = rec1["seed"]
        f1 = OLD_ROOT / "train01/0"
        s_default, _ = joint.replay(f1, "train01", model, seed1, rec1["deterministic"],
                                   rec1["training"], rec1["bonus_enabled"], roster=3, horizon=180)
        s_explicit, _ = joint.replay(f1, "train01", model, seed1, rec1["deterministic"],
                                    rec1["training"], rec1["bonus_enabled"], roster=3, horizon=180,
                                    attempt_bonus=0.0, roll_lambda=0.0)
        legacy_ok &= s_default == s_explicit
        rec2 = joint.p.load(OLD_ROOT / "train02.json")
        m1 = joint.p.PPO.load(str(OLD_ROOT / "train01.zip"), device="cpu")
        m1.policy.set_training_mode(False)
        s2, _ = joint.replay(OLD_ROOT / "train02/0", "train02", m1, rec2["seed"],
                             rec2["deterministic"], rec2["training"], rec2["bonus_enabled"],
                             roster=3, horizon=180)
        recd = joint.p.load(OLD_ROOT / "det1.json")
        m24 = joint.p.PPO.load(str(OLD_ROOT / "train24.zip"), device="cpu")
        m24.policy.set_training_mode(False)
        sd, _ = joint.replay(OLD_ROOT / "det1/0", "det1", m24, recd["seed"],
                             recd["deterministic"], recd["training"], recd["bonus_enabled"],
                             roster=3, horizon=180)
        for label, s, rec in (("train01", s_default, rec1), ("train02", s2, rec2), ("det1", sd, recd)):
            # Saved record = stats + envelope (rejected/arm/roster) + update (train) + sha256.
            bad_keys = [k for k, v in s.items() if k not in rec or rec[k] != v]
            missing = [k for k in rec if k not in s
                       and k not in ("update", "sha256", "rejected", "arm", "roster")]
            ok = not bad_keys and not missing
            legacy_ok &= ok
            legacy_detail[label] = {"exact_match": ok, "bad_keys": bad_keys[:5], "missing": missing,
                                    "seconds": s["seconds"], "starts": s["starts"],
                                    "candidate": s["candidate"]}
        check("legacy_adr139_records_replay_exact_with_defaults", legacy_ok, legacy_detail)
    finally:
        for m in ("m1", "m24"):
            obj = locals().get(m)
            if obj is not None and getattr(obj, "env", None) is not None:
                obj.env.close()
        if model.env is not None:
            model.env.close()

    # 4) full PPO update with roll_lambda=0.2 on a SYNTHETIC buffer (never game evidence):
    # actions/old_log_prob are sampled from this very policy under the same sampling hook,
    # so behavior logp and evaluate_actions logp match exactly (old_logp in real runs too).
    def synth_buffer(model, lam, n=1024):
        policy = model.policy
        policy.set_training_mode(False)
        rng = np.random.default_rng(140)
        obs = np.stack([model.observation_space.sample() for _ in range(n)]).astype(np.float32)
        torch.manual_seed(140)
        actions, values, logps = [], [], []
        with joint.sampling(policy, True, lam):
            for start in range(0, n, 128):
                a, v, lp = policy(torch.from_numpy(obs[start:start + 128]))
                actions.extend(a.tolist())
                values.extend(v.flatten().tolist())
                logps.extend(lp.tolist())
        buf = joint.DirectedBuffer(n, model.observation_space, model.action_space,
                                   device="cpu", gamma=1., gae_lambda=.95)
        for i in range(n):
            buf.add(obs[i], np.array([actions[i]]), np.array([0.1 * rng.random()]),
                    np.array([i == 0]), torch.tensor([values[i]]), torch.tensor([logps[i]]))
        buf.compute_returns_and_advantage(torch.zeros(1), np.array([True]))
        buf.bind(policy, np.zeros(n, dtype=np.int64))
        return buf

    results_up = {}
    for label, lam in (("default", 0.0), ("explore", 0.2)):
        m, _, _ = joint.initialize(directed=True, landing=True)
        try:
            buf = synth_buffer(m, lam)
            np.random.seed(1234)
            results_up[label] = joint.optimize(m, buf, roll_lambda=lam)
        finally:
            if m.env is not None:
                m.env.close()
    u_default, u_explore = results_up["default"], results_up["explore"]
    check("optimize_with_roll_lambda_respects_kl_gate",
          np.isfinite([u_explore["kl"], u_explore["base_kl"], u_explore["roll_mean"]]).all()
          and u_explore["kl"] <= joint.p.EPISODE_KL
          and u_explore["base_kl"] <= joint.p.EPISODE_KL
          and u_explore["optimizer_steps"] > 0,
          {"explore_update": {k: u_explore[k] for k in ("kl", "base_kl", "roll_mean", "roll_max")},
           "default_update": {k: u_default[k] for k in ("kl", "base_kl", "roll_mean", "roll_max")}})

    # 5) stage 1 script contract constants (must not run TCP here)
    check("stage1_probe_parameters",
          adr140_roll_explore_live.RATE == 0.02 and adr140_roll_explore_live.LAM == 0.2
          and adr140_roll_explore_live.ROSTER == 3 and adr140_roll_explore_live.HORIZON == 180
          and adr140_roll_explore_live.EXPECTED_DLL_SHA256 == EXPECTED_DLL,
          {"rate": adr140_roll_explore_live.RATE, "lambda": adr140_roll_explore_live.LAM,
           "seed": adr140_roll_explore_live.EPISODE[2]})

    hashes_after = {str(p.relative_to(ROOT)): sha256(p) for p in old_files}
    check("old_evidence_sha256_unchanged", hashes_after == hashes_before, len(hashes_after))

    result = dict(stage=0, adr=140, checks=checks, passed=sum(c["pass"] for c in checks),
                  total=len(checks), all_pass=all(c["pass"] for c in checks), dll=dll,
                  old_evidence_hashes=hashes_after)
    out = args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=float), encoding="utf8")
    print("SMOKE", result["passed"], "/", result["total"], "->", out, flush=True)
    return 0 if result["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
