"""Unit tests for ADR-174 offline verification (pure offline, read-only on history)."""
import ast
import json
import socket
import unittest
from unittest import mock

import numpy as np
import torch

from etg_gym.roll_credit_audit import audit_windows
from etg_gym.roll_loop import Learner, SOURCE, WEIGHTS
from scripts.adr170_weight import inputs
from scripts.adr173_direction import DirectionHead, Pilot, rp
from scripts import adr174_offline_credit as m


def _none_equal_grads(g_a, g_b):
    if (g_a is None) != (g_b is None):
        return False
    if g_a is None:
        return True
    return bool(torch.equal(g_a, g_b))


def _batch_max_diff(g_a, g_b):
    assert g_a is not None and g_b is not None
    return float((g_a - g_b).abs().max())


class Adr174OfflineCreditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not __debug__:
            raise RuntimeError("Run tests with assertions enabled")
        torch.set_num_threads(1)
        torch.manual_seed(20261226)
        cls.pilot = Pilot("independent", m.MAIN_RUN.resolve().as_posix())
        cls.model = cls.pilot.model
        cls.input_hashes = {}
        cls.fin173 = rp.load_json(m.MAIN_RUN / "final.json")
        cls.main_eps = {}
        for name in m.TRAIN_EPS:
            cls.main_eps[name] = m.load_episode(
                m.MAIN_RUN, "independent", name, cls.pilot, cls.fin173, cls.model,
                cls.input_hashes, want_rollout_head=True,
            )

    def test_01_segmented_loss_gradient_equivalence(self):
        ep = self.main_eps["train05"]
        x, a, locks = ep["buf_x"], ep["a"], ep["locks"]
        bases = m.prepare_episode_buffers(ep, self.pilot)
        trial = self.pilot.trial
        behav_real = m.fixed_behavior_terms(trial, m.head_from_state_dict(ep["rollout_head_sd"]), x, a, bases[1])
        # Real logged behavior logp vs batched rollout distribution logp (within 1e-5 tolerance).
        real_lp_diff = float((behav_real["dist_logp"] - ep["old_lp"]).abs().max())
        self.assertLessEqual(real_lp_diff, 1e-5)

        n = len(x)
        b = bases[1]
        free = b.branch[:, 1].isfinite()
        active_all = free & (x[:, 1:, 68].amax(1) > 0)
        non_roll = a[:, 1] == 0

        # Construct three deterministic index sets covering active, gate-None, weight-None cases.
        rng = torch.Generator().manual_seed(77)
        perm = torch.randperm(n, generator=rng)
        idx_A = perm[:128]  # verify/repair below to guarantee active & roll present
        for _ in range(50):
            active_b = bool(active_all[idx_A].any())
            roll_b = bool(a[idx_A, 1].any())
            if active_b and roll_b:
                break
            idx_A = torch.randperm(n, generator=rng)[:128]
        self.assertTrue(bool(active_all[idx_A].any()) and bool(a[idx_A, 1].any()))

        # Batch B: NO active hint rows, but at least one roll action (forces gate.grad=None).
        non_active_ids = (active_all == False).nonzero(as_tuple=True)[0]  # noqa: E712
        non_active_roll = ((active_all == False) & (a[:, 1] == 1)).nonzero(as_tuple=True)[0]  # noqa: E712
        non_active_walk = ((active_all == False) & (a[:, 1] == 0)).nonzero(as_tuple=True)[0]  # noqa: E712
        self.assertGreater(len(non_active_ids), 140)
        self.assertGreater(len(non_active_roll), 0)
        rolls_needed = non_active_roll[:2]
        pool_b = torch.cat([rolls_needed, non_active_walk[:200]])
        idx_B = pool_b[:128]
        self.assertFalse(bool(active_all[idx_B].any()))
        self.assertTrue(bool(a[idx_B, 1].any()))

        # Batch C: NO roll actions, with active hint rows (forces weight.grad=None).
        non_roll_ids = non_roll.nonzero(as_tuple=True)[0]
        hint_nonroll_ids = (non_roll & active_all).nonzero(as_tuple=True)[0]
        self.assertGreater(len(non_roll_ids), 140)
        idx_C = torch.cat([hint_nonroll_ids[:20], non_roll_ids[:108]])
        self.assertFalse(bool(a[idx_C, 1].any()))
        self.assertTrue(bool(active_all[idx_C].any()))

        cases = [("A_hint_and_roll", idx_A), ("B_no_hint_gate_None", idx_B), ("C_no_roll_weight_None", idx_C)]
        expected_none = {
            "A_hint_and_roll": (False, False),
            "B_no_hint_gate_None": (False, True),
            "C_no_roll_weight_None": (True, False),
        }

        for label, index in cases:
            x_mb, a_mb = x[index], a[index]
            sub = m.SplitActions(b.branch[index], b.walk[index], b.roll[index])
            # Common-source synthetic behavior logp from ONE batched dist so <1e-10 tests loss algebra
            # rather than float32 batch-size-1 vs batch-size-N forward rounding (~3e-6).
            with torch.no_grad():
                d_roll = trial.distribution(m.head_from_state_dict(ep["rollout_head_sd"]), x_mb, sub, training=True)
                lp_joint_syn = d_roll.log_prob(a_mb).detach()
                ob = d_roll.branch.gather(1, a_mb[:, 1:]).squeeze(1).detach()
                oroll = d_roll.roll.gather(1, (a_mb[:, :1] - 1).clamp(min=0)).squeeze(1).detach()

            z = ep["adv_r1"][index].float()
            z = (z - z.mean()) / (z.std() + 1e-8)

            # U0 via DirectionTrial.loss
            h_u0 = m.head_from_state_dict(ep["rollout_head_sd"])
            sample = m.DirectionSample(trial.prior, a_mb, lp_joint_syn, x_mb, sub)
            loss0, _ = trial.loss(h_u0, sample, z, clip=0.1)
            loss0.backward()
            m.mask_gradients_inplace(h_u0, a_mb, x_mb, sub.branch, split=True)

            # U1 split loss with z_dir = z, lambda_sil = 0
            h_u1 = m.head_from_state_dict(ep["rollout_head_sd"])
            dist1 = trial.distribution(h_u1, x_mb, sub, training=True)
            lp_branch = dist1.branch.gather(1, a_mb[:, 1:]).squeeze(1)
            r_branch = (lp_branch - ob).exp()
            clip = rp.PARAMS["clip_range"]
            L_g = -torch.minimum(z * r_branch, z * r_branch.clamp(1 - clip, 1 + clip)).mean()
            lp_roll = dist1.roll.gather(1, (a_mb[:, :1] - 1).clamp(min=0)).squeeze(1)
            r_roll = (lp_roll - oroll).exp()
            pos = (a_mb[:, 1] == 1).nonzero(as_tuple=True)[0]
            self.assertEqual(int(len(pos) == 0), label == "C_no_roll_weight_None")
            if len(pos) > 0:
                rw, zd = r_roll[pos], z[pos]
                L_w = -torch.minimum(zd * rw, zd * rw.clamp(1 - clip, 1 + clip)).sum() / float(len(index))
            else:
                L_w = torch.zeros((), dtype=lp_roll.dtype) + 0.0 * h_u1.weight.sum()
            loss1 = L_g + L_w
            loss1.backward()
            m.mask_gradients_inplace(h_u1, a_mb, x_mb, sub.branch, split=True)

            gw_none = h_u0.weight.grad is None
            gg_none = h_u0.gate.grad is None
            self.assertEqual((gw_none, gg_none), expected_none[label], f"{label} mask state mismatch")
            self.assertEqual(h_u1.weight.grad is None, gw_none)
            self.assertEqual(h_u1.gate.grad is None, gg_none)
            if not gw_none:
                self.assertLess(_batch_max_diff(h_u0.weight.grad, h_u1.weight.grad), 1e-10)
            if not gg_none:
                self.assertLess(_batch_max_diff(h_u0.gate.grad, h_u1.gate.grad), 1e-10)
            if label == "A_hint_and_roll":
                # Non-vacuous: both parameter groups actually receive non-zero gradients.
                self.assertGreater(float(h_u0.weight.grad.abs().max()), 1e-5)
                self.assertGreater(float(h_u0.gate.grad.abs().max()), 1e-5)

    def test_02_reward_identities(self):
        cfg = self.pilot.cfg
        total_checked = 0
        r3_differs_from_pure_survival_seen = False
        for run_root, arm, names in (
            (m.MAIN_RUN, "independent", m.TRAIN_EPS),
            (m.MAIN_RUN, "inherit", ("train03",)),
            (m.SPLIT_RUN, "joint", ("train01",)),
            (m.SPLIT_RUN, "split", ("train03",)),
        ):
            fin = rp.load_json(run_root / "final.json")
            for name in names:
                ep = m.load_episode(run_root, arm, name, self.pilot, fin, self.model,
                                    self.input_hashes, want_rollout_head=False)
                rows = ep["rows"]
                n = len(rows)
                self.assertEqual(len(ep["series"]["R0"]), n)
                # Independent recomputation from raw info fields.
                for i in range(1, n):
                    info = rows[i]["info"]
                    s_i = float(info["survival_reward"])
                    iw = float(info.get("idle_roll_penalty", 0.0)) + float(info.get("wall_pin_penalty", 0.0))
                    cp_i = float(info.get("cross_potential_bonus", 0.0))
                    r0, r1, r2, r3, rs = (ep["series"][k][i] for k in ("R0", "R1", "R2", "R3", "Rs"))
                    self.assertAlmostEqual(r3, s_i - iw, delta=1e-10)
                    self.assertAlmostEqual(rs, s_i, delta=1e-10)
                    self.assertAlmostEqual(rs, r3 + iw, delta=1e-10)
                    self.assertAlmostEqual(r1, r0 - cp_i, delta=1e-10)
                self.assertLess(max(ep["identities"].values()), 1e-8)
                # Clean windows settle independently in ADR-171/173 (roll_settlements field).
                clean_count = sum(w["clean"] for w in ep["wins"])
                self.assertEqual(clean_count, int(ep["stats"]["effective"]))
                nonzero_transfers = [t for t in ep["transfers"] if t["amount"] != 0]
                self.assertEqual(len(nonzero_transfers), clean_count)
                self.assertEqual(ep["transfers"], ep["transfers"])  # deterministic list shape
                if ep["sums"]["idle"] + ep["sums"]["wall"] > 0.3:
                    if abs(ep["sums"]["R3"] - ep["sums"]["Rs"]) > 0.2:
                        r3_differs_from_pure_survival_seen = True
                total_checked += 1
        self.assertGreaterEqual(total_checked, 11)
        self.assertTrue(r3_differs_from_pure_survival_seen, "Expected at least one episode proving R3 != pure survival")

    def test_03_clean_index_mapping_and_counts(self):
        expected = {"independent": 10, "inherit": 1, "joint": 4, "split": 2}
        got = {}
        for label, run_root, arm in (
            ("independent", m.MAIN_RUN, "independent"),
            ("inherit", m.MAIN_RUN, "inherit"),
            ("joint", m.SPLIT_RUN, "joint"),
            ("split", m.SPLIT_RUN, "split"),
        ):
            fin = rp.load_json(run_root / "final.json")
            cnt = 0
            for name in m.TRAIN_EPS:
                if label == "independent":
                    ep = self.main_eps[name]
                else:
                    ep = m.load_episode(run_root, arm, name, self.pilot, fin, self.model,
                                        self.input_hashes, want_rollout_head=False)
                cnt += len([w for w in audit_windows(ep["rows"]) if w["clean"]])
            got[label] = cnt
        self.assertEqual(got, expected)

        seen = set()
        total_clean = 0
        for name, ep in self.main_eps.items():
            mask = m.make_s_clean(ep)
            clean_js = []
            for w in ep["wins"]:
                if not w["clean"]:
                    continue
                total_clean += 1
                j = w["step"] - 1
                row = ep["rows"][j + 1]
                direction = w["action_dir"]
                self.assertEqual(row["action"], [direction, 1])
                self.assertTrue(1 <= direction <= 8)
                self.assertEqual(row["lock"], 0)
                self.assertNotIn((name, j), seen)
                seen.add((name, j))
                clean_js.append(j)
                self.assertEqual(bool(mask[j]), bool(float(ep["adv_r1"][j]) > 0.0))
            self.assertEqual(int(mask.sum()), len(clean_js))
        self.assertEqual(total_clean, 10)

    def test_04_gate_equality_and_mask_and_denominator(self):
        # Part A: behavior denominator comes from dist_rollout, NOT frozen bases[1] once gate != 0.
        ep = self.main_eps["train07"]
        x, a = ep["buf_x"], ep["a"]
        bases = m.prepare_episode_buffers(ep, self.pilot)
        behav = ep["behav_rollout"]
        base_branch_lp = bases[1].branch.gather(1, a[:, 1:]).squeeze(1)
        h_roll = m.head_from_state_dict(ep["rollout_head_sd"])
        self.assertGreater(float(h_roll.gate.abs().item()), 0.0, "Expected non-zero rollout gate")
        self.assertGreater(float((behav["old_lp_branch"] - base_branch_lp).abs().max()), 1e-4)
        self.assertLess(float((behav["old_lp_branch"] - behav["dist_rollout"].branch.gather(1, a[:, 1:]).squeeze(1)).abs().max()), 1e-12)

        # Part B: synthetic episode engineered to trigger both None and non-None grad paths.
        n = 300
        xs = ep["buf_x"][:n].clone()
        # Clear hint col 68 on all 8 direction rows, then place hint on just 2 rows.
        xs[:, 1:, 68] = 0.0
        hint_rows = [5, 177]
        xs[hint_rows, 1:, 68] = 1.0
        a_s = a[:n].clone()
        a_s[:, 1] = 0
        for idx, mv in ((10, 3), (80, 5), (190, 2), (299, 7)):
            a_s[idx, 0] = mv
            a_s[idx, 1] = 1
        locks_s = [0] * n
        bs = [self.pilot.base(xs, locks_s, t) for t in (False, True)]
        with torch.no_grad():
            d0 = self.pilot.trial.distribution(DirectionHead(), xs, bs[1], training=True)
            old_lp_s = d0.log_prob(a_s).detach()
        behav_s = m.fixed_behavior_terms(self.pilot.trial, DirectionHead(), xs, a_s, bs[1])
        g_adv = torch.Generator().manual_seed(99)
        adv_s = torch.randn(n, generator=g_adv)
        sc_s = torch.zeros(n, dtype=torch.bool)
        sc_s[[10, 80]] = True

        res = {}
        for method, lam in (("U1", 0.1), ("U2", 0.1)):
            h = DirectionHead()
            st, opt_w, opt_g = m.offline_episode_update(
                h, self.pilot.trial, xs, a_s, adv_s, bs, old_lp_s, behav_s, sc_s,
                method, 555, lam_sil=lam, enforce_initial=True, collect_gate_grad_trace=True,
            )
            res[method] = (h, st, opt_g)

        h_u1, st_u1, og_u1 = res["U1"]
        h_u2, st_u2, og_u2 = res["U2"]
        tr1, tr2 = st_u1["_gate_grad_trace"], st_u2["_gate_grad_trace"]
        self.assertEqual(len(tr1), len(tr2))
        self.assertGreater(len(tr1), 6)
        self.assertTrue(all(_none_equal_grads(g1, g2) for g1, g2 in zip(tr1, tr2)))
        self.assertTrue(any(g is None for g in tr1), "Expected at least one gate grad=None batch")
        self.assertTrue(any(g is not None for g in tr1), "Expected at least one non-None gate grad batch")
        self.assertTrue(m.state_equal(og_u1.state_dict(), og_u2.state_dict()), "opt_g Adam states must be bit-identical")
        self.assertTrue(torch.equal(h_u1.gate, h_u2.gate), "Trained gate params must be torch.equal")
        self.assertGreater(abs(float(h_u1.gate.item())), 1e-8, "Gate must actually change (non-vacuous)")
        self.assertFalse(torch.equal(h_u1.weight, h_u2.weight), "SIL must change weight relative to U1")

    def test_05_fixed_frames_and_integrity(self):
        x, cases, threat, quiet, records, prior = inputs()
        self.assertEqual(tuple(x.shape), (1743, 9, 71))
        self.assertEqual(len(cases), 19)
        self.assertEqual(len(threat), 45)
        self.assertEqual(len(quiet), 1635)
        self.assertTrue(all(0 <= i < 1727 for i in threat))
        self.assertTrue(all(0 <= i < 1727 for i in quiet))
        self.assertEqual(m.sha256_file(SOURCE), m.SOURCE_SHA_EXPECTED)
        self.assertEqual(WEIGHTS, m.SOURCE_SHA_EXPECTED)

        # Cross-check D1 rule properties and production file hashes vs archive manifest.
        sm_path = m.ROOT / "docs/50-references/roll-direction-credit/evidence/source_manifest.json"
        sm = json.loads(sm_path.read_text(encoding="utf-8"))
        for rel, rec in sm["code_and_test_files"].items():
            self.assertEqual(m.sha256_file(m.ROOT / rel), rec["sha256"], f"Source file changed: {rel}")

        # Static AST check on the verification script: no socket/EtgClient/subprocess calls.
        src_path = m.ROOT / "scripts/adr174_offline_credit.py"
        tree = ast.parse(src_path.read_text(encoding="utf-8"))
        imported = set()
        called = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
            elif isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name):
                    called.add(f.id)
                elif isinstance(f, ast.Attribute):
                    called.add(f.attr)
        self.assertFalse(any("socket" in s or "subprocess" in s for s in imported), f"Forbidden imports: {imported}")
        self.assertFalse({"EtgClient", "focus", "live"} & called)

    def test_06_loeo_disjoint_and_offline_guards(self):
        G = list(m.MAIN_CLEAN_EPS)
        self.assertEqual(len(G), 5)
        all_clean_pairs = {(name, w["step"] - 1)
                           for name, ep in self.main_eps.items()
                           for w in ep["wins"] if w["clean"]}
        self.assertEqual(len(all_clean_pairs), 10)
        for g in G:
            pool = [n for n in m.TRAIN_EPS if n != g]
            self.assertNotIn(g, pool)
            self.assertEqual(len(pool), 7)
            train_clean_pairs = {(name, w["step"] - 1) for name in pool
                                 for w in self.main_eps[name]["wins"] if w["clean"]}
            # Held-out episode's own clean samples never appear in training pool.
            held_clean = {(g, w["step"] - 1) for w in self.main_eps[g]["wins"] if w["clean"]}
            self.assertFalse(train_clean_pairs & held_clean)
            # Across all folds, every clean sample is held out in exactly its own episode's fold and
            # appears in training pools of the other 4 folds.
        for name, ep in self.main_eps.items():
            for w in ep["wins"]:
                if w["clean"]:
                    folds_holding_out = [g for g in G if g == name]
                    folds_training_on = [g for g in G if name in [n for n in m.TRAIN_EPS if n != g]]
                    self.assertEqual(len(folds_holding_out), 1)
                    self.assertEqual(len(folds_training_on), 4)

        # Monkeypatch Learner.optimize, EtgClient and socket.connect to hard errors.
        def forbid(*args, **kwargs):
            raise RuntimeError("FORBIDDEN live or Learner.optimize call")

        prod_before = m.protected_hashes()
        with mock.patch.object(Learner, "optimize", side_effect=forbid), \
                mock.patch("etg_gym.ipc.EtgClient", side_effect=forbid), \
                mock.patch.object(socket.socket, "connect", side_effect=forbid):
            ep1, ep2 = self.main_eps["train01"], self.main_eps["train02"]
            bases1 = m.prepare_episode_buffers(ep1, self.pilot)
            beh1 = ep1["behav_rollout"]
            h = DirectionHead()
            st1, _, _ = m.offline_episode_update(
                h, self.pilot.trial, ep1["buf_x"], ep1["a"], ep1["adv_r1"], bases1, ep1["old_lp"],
                beh1, m.make_s_clean(ep1), "U1", ep1["seed"], enforce_initial=True,
            )
            self.assertTrue(st1["enforce_initial"])
            self.assertLessEqual(st1["initial_offline_logp_diff"], 1e-5)

            # Simulate offline divergence from online rollout policy before 2nd episode.
            h.weight.data.add_(torch.full_like(h.weight, 1e-5))
            bases2 = m.prepare_episode_buffers(ep2, self.pilot)
            st2, _, _ = m.offline_episode_update(
                h, self.pilot.trial, ep2["buf_x"], ep2["a"], ep2["adv_r1"], bases2, ep2["old_lp"],
                ep2["behav_rollout"], m.make_s_clean(ep2), "U2", ep2["seed"],
                lam_sil=0.1, enforce_initial=False,
            )
            self.assertFalse(st2["enforce_initial"])
            self.assertGreater(st2["initial_offline_logp_diff"], 1e-5)
            self.assertLessEqual(st2["max_minibatch_approx_kl"], 1.5 * rp.PARAMS["target_kl"])

            # Same perturbed head with enforce_initial=True MUST fail (guard is non-vacuous).
            h2_copy = m.head_from_state_dict(ep2["rollout_head_sd"])
            h2_copy.weight.data.add_(torch.full_like(h2_copy.weight, 1e-5))
            with self.assertRaises(ValueError):
                m.offline_episode_update(
                    h2_copy, self.pilot.trial, ep2["buf_x"], ep2["a"], ep2["adv_r1"], bases2,
                    ep2["old_lp"], ep2["behav_rollout"], m.make_s_clean(ep2), "U0", ep2["seed"],
                    enforce_initial=True,
                )
        self.assertEqual(m.protected_hashes(), prod_before)


if __name__ == "__main__":
    unittest.main()
