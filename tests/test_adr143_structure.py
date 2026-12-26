"""ADR-143 structural refactor equivalence tests (offline, never touch game TCP)."""
from __future__ import annotations

import ast
from pathlib import Path
import unittest

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
P142 = ROOT / "artifacts/adr142_symmetric_roll/train_20261225_102828/redonly"

from etg_gym import roll_ppo as rp  # noqa: E402
from etg_gym.directed import RollPolicy  # noqa: E402
from etg_gym.roll_env import Wire, make_roll_env  # noqa: E402


class StructureDependencyTests(unittest.TestCase):
    NEW_FILES = [
        ROOT / "python/etg_gym/roll_env.py",
        ROOT / "python/etg_gym/roll_ppo.py",
        ROOT / "python/etg_gym/roll_metrics.py",
        ROOT / "python/etg_gym/directed.py",
        ROOT / "python/etg_gym/roll_guide.py",
        ROOT / "python/etg_gym/roll_prediction.py",
        ROOT / "scripts/roll_train.py",
    ]

    def test_no_adr_script_imports_in_new_code(self):
        bad = []
        for f in self.NEW_FILES:
            tree = ast.parse(f.read_text(encoding="utf8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        if a.name.startswith("adr") and a.name[3:5].isdigit():
                            bad.append((f.name, node.lineno, a.name))
                elif isinstance(node, ast.ImportFrom):
                    names = []
                    if node.module and node.module.split(".")[-1].startswith("adr"):
                        mod = node.module.split(".")[-1]
                        if mod[3:5].isdigit():
                            bad.append((f.name, node.lineno, node.module))
                    if node.module is None or not node.module.endswith("."):
                        names.extend(a.name for a in node.names)
                    for name in names:
                        if name.startswith("adr") and name[3:5].isdigit():
                            bad.append((f.name, node.lineno, name))
        self.assertEqual(bad, [], f"Forbidden scripts/adr* imports: {bad}")


class EnvAndPolicyEquivalenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)

    def test_single_layer_env_matches_legacy_5_layer(self):
        import adr135_ppo as joint
        for name, bonus in (("train01", True), ("det1", False)):
            rows = rp.read_rows(P142 / name / "0" / f"{name}.jsonl")
            events = rp.read_rows(P142 / name / "0" / f"{name}.wire.jsonl")
            old = joint.arena(joint.Wire(events), bonus=bonus, directed=True, landing=True,
                              roster=3, horizon=180.0, attempt_bonus=0.0,
                              effective_bonus=0.5, effective_max_paid=None)
            new = make_roll_env(Wire(events), bonus=bonus, roster=3, horizon=180.0,
                                effective_bonus=0.5, effective_max_paid=None)
            try:
                xo, io = old.reset()
                xn, in_ = new.reset()
                np.testing.assert_array_equal(xo, xn)
                self.assertEqual(io, in_)
                for i, r in enumerate(rows):
                    if i:
                        self.assertEqual(old.env.lock, new.lock)
                        xo, ro, do, to, io = old.step(r["action"])
                        xn, rn, dn, tn, in_ = new.step(r["action"])
                        np.testing.assert_array_equal(xo, xn)
                        self.assertEqual((ro, do, to), (rn, dn, tn))
                        self.assertEqual(io, in_)
            finally:
                old.close()
                new.close()

    def test_roll_policy_explicit_mix_matches_legacy_hook(self):
        import adr135_ppo as joint
        old = joint.p.PPO.load(P142 / "train24.zip", device="cpu")
        old.policy.set_training_mode(False)
        ref_env = make_roll_env(Wire([]), roster=3, horizon=180.0)
        new = joint.p.PPO(RollPolicy, ref_env, device="cpu", seed=joint.p.SEED, n_steps=512,
                          **joint.PARAMS,
                          policy_kwargs=dict(
                              features_extractor_class=type(old.policy.features_extractor),
                              share_features_extractor=False, ortho_init=False, net_arch=[],
                              features_extractor_kwargs=dict(fixed_penalty=False),
                              optimizer_kwargs=dict(eps=1e-5)))
        ref_env.close()
        new.policy.load_state_dict(old.policy.state_dict())
        new.policy.set_training_mode(False)
        rows = rp.read_rows(P142 / "train17" / "0" / "train17.jsonl")
        xs = torch.tensor(np.stack([r["obs"] for r in rows[1:250]]), dtype=torch.float32)
        a = torch.tensor([r["action"] for r in rows[1:250]], dtype=torch.long)
        locks = torch.zeros(len(xs), dtype=torch.long)
        try:
            for mix in (False, True):
                with torch.no_grad():
                    with joint.sampling(old.policy, mix, 0.0), old.policy.locked(locks):
                        v1, lp1, e1 = old.policy.evaluate_actions(xs, a)
                    with new.policy.mixed(mix, 0.0), new.policy.locked(locks):
                        v2, lp2, e2 = new.policy.evaluate_actions(xs, a)
                self.assertTrue(torch.equal(v1, v2))
                self.assertTrue(torch.equal(lp1, lp2))
                self.assertTrue(torch.equal(e1, e2))
        finally:
            if old.env is not None:
                old.env.close()
            if new.env is not None:
                new.env.close()


class CaptureReplaySeedTests(unittest.TestCase):
    """Regression test: capture_episode must seed torch RNG identically to replay_episode."""

    def test_offline_capture_then_replay_zero_diff(self):
        src_dir = (ROOT / "artifacts/adr144_bullet_native_aux"
                   / "train_20261225_121503/redonly/train01/0")
        if not (src_dir / "train01.jsonl").exists():
            self.skipTest("First ADR-144 live attempt tape not present")
        import json
        import tempfile
        from unittest import mock

        import copy
        cfg = rp.preset_config("adr144")
        rows = rp.read_rows(src_dir / "train01.jsonl")
        wire_rows = rp.read_rows(src_dir / "train01.wire.jsonl")
        wire_for_replay = copy.deepcopy(wire_rows)
        send_indices = [j for j, e in enumerate(wire_for_replay) if e["kind"] == "send"]
        self.assertEqual(len(send_indices), len(rows))

        # Collect exact per-frame locks from a true offline env playback.
        env = make_roll_env(Wire(wire_rows), **rp._env_kwargs(cfg, True))
        lock_seq = []
        try:
            x, _ = env.reset()
            lock_seq.append(env.lock)
            for t in range(1, len(rows)):
                x, _, _, _, _ = env.step(rows[t]["action"])
                lock_seq.append(env.lock)
        finally:
            env.close()

        class FakeClient:
            def __init__(self):
                self.events = []
                self.sock = object()
                self.idx = 0

            @property
            def seq(self):
                return rows[self.idx]["seq"]

            def save(self, path):
                with Path(path).open("x", encoding="utf8") as f:
                    for ev in wire_for_replay:
                        f.write(json.dumps(ev, allow_nan=False) + "\n")

        class FakeLiveEnv:
            def __init__(self, wire_ref=None):
                self.client = FakeClient()
                self.base = type("B", (), {"client": self.client})()
                self.lock = 0
                self.last_raw = None
                self.native_effective = 0
                self.wire_ref = wire_ref

            def _sync_seq(self, i):
                if self.wire_ref is not None:
                    next(self.wire_ref.events)
                    next(self.wire_ref.events)
                    self.wire_ref.seq = rows[i]["seq"]

            def reset(self):
                self.client.idx = 0
                self._sync_seq(0)
                self.client.events.append({})
                self.lock = lock_seq[0]
                self.last_raw = rows[0]["raw"]
                return np.asarray(rows[0]["obs"], dtype=np.float32), rows[0]["info"]

            def step(self, a):
                self.client.idx += 1
                i = self.client.idx
                self._sync_seq(i)
                self.client.events.append({})
                self.lock = lock_seq[i]
                self.last_raw = rows[i]["raw"]
                return (np.asarray(rows[i]["obs"], dtype=np.float32), rows[i]["reward"],
                        rows[i]["terminated"], False, rows[i]["info"])

            def close(self):
                pass

        real_make = rp.make_roll_env

        def fake_make(client, **kwargs):
            return FakeLiveEnv(wire_ref=client)

        seed = rp.SEED + cfg.seed_offset + 0
        model_cap, _ = rp.build_roll_model(cfg)
        model_rep, _ = rp.build_roll_model(cfg)
        try:
            with tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(rp, "make_roll_env", side_effect=fake_make):
                # Deliberately scramble global RNG state before capture (as model init does).
                torch.manual_seed(777)
                torch.rand(5000)
                folder = Path(tmp) / "train01" / "0"
                rp.capture_episode(folder, "train01", model_cap, seed, False, True, True, cfg, 0.8)
                stats, buf, replay_rows = rp.replay_episode(
                    folder, "train01", model_rep, seed, False, True, True, cfg, 0.8)
            self.assertEqual(len(replay_rows), len(rows))
            self.assertGreater(stats["seconds"], 1.0)
        finally:
            model_cap.env.close()
            model_rep.env.close()


if __name__ == "__main__":
    unittest.main()
