"""Independent post-landing windows, sampling modes and recorded rejection."""
from dataclasses import replace
import unittest

import torch

from etg_gym import roll_ppo as rp
from etg_gym.dodge import DodgeTracker, Settlement
from etg_gym.roll_credit_audit import audit_windows, payments
from etg_gym.roll_metrics import roll_breakdown
from tests.test_dodge import frame, OK, HIT
from tests.test_adr146_direction_credit import row

BASE = rp.ROOT / "artifacts/adr146_cross_potential/train_20261225_163116/redonly"


def landed(native=True, cap=None):
    tracker = DodgeTracker(frame(), independent_settlement=True, native_only_bonus=True,
                           effective_bonus=.5, effective_max_paid=cap)
    tracker.step(frame(1, .1, True), OK, native=native)
    tracker.step(frame(1, .2), OK)
    return tracker


class SettlementTests(unittest.TestCase):
    def test_same_ack_new_roll_and_origin(self):
        for native in (True, False):
            tracker = landed(native)
            result = tracker.step(frame(2, .4, True), OK, native=not native)
            self.assertEqual(result.settlements, (Settlement(1, native, .5 * native),))
            self.assertFalse(tracker.step(frame(2, .5), OK).effective)
            result = tracker.step(frame(2, .7), OK)
            self.assertEqual(result.settlements, (Settlement(2, not native, .5 * (not native)),))
            self.assertFalse(tracker.step(frame(2, .8), OK).effective)
            self.assertEqual(tracker.effective, 2)

    def test_veto_during_next_roll_including_deadline(self):
        for outcome, contact in ((OK, True), (HIT, False), (replace(OK, terminal=True), False)):
            tracker = landed()
            tracker.step(frame(2, .3, True), OK)
            result = tracker.step(frame(2, .4, True, contact=contact), outcome)
            self.assertFalse(result.effective)
            self.assertFalse(tracker.waiting)
            self.assertFalse(tracker.pending)

    def test_reset_and_overlapping_windows(self):
        tracker = landed()
        tracker.step(frame(2, .25, True), OK)
        tracker.step(frame(2, .3), OK)
        self.assertEqual(len(tracker.waiting), 2)
        self.assertFalse(DodgeTracker(frame(), independent_settlement=True).step(frame(time=.5), OK).effective)
        result = tracker.step(frame(2, .5), OK)
        self.assertEqual([s.roll_id for s in result.settlements], [1, 2])
        self.assertEqual(result.candidate_bonus, 1.)

    def test_cap_and_injected_origin(self):
        for native in (False, True):
            tracker = landed(native, cap=1)
            tracker.step(frame(2, .3, True), OK)
            self.assertEqual(tracker.step(frame(2, .4), OK).candidate_bonus, .5 * native)
            self.assertEqual(tracker.step(frame(2, .6), OK).candidate_bonus, .5 * (not native))

    def test_configs(self):
        mix, base = (rp.preset_config("adr147_" + k) for k in ("mix", "base"))
        self.assertEqual(replace(mix, name=base.name, sharpen_moves=False), base)
        self.assertTrue(base.independent_settlement)
        for cfg in (mix, base):
            self.assertEqual(rp.plan_setup_dict(cfg, "hash")["sharpen_moves"], cfg.sharpen_moves)
            self.assertTrue(cfg.setup_dict()["independent_settlement"])
        with self.assertRaises(ValueError):
            replace(base, roll_lambda=.1)
        with self.assertRaises(ValueError):
            replace(base, sharpen_moves=1)

    def test_immediate_and_delayed_payments_on_same_frame(self):
        rows = [row(0., 0), row(.1, 1, start=True, rolling=True), row(.2, 1),
                row(.4, 2, start=True, rolling=True, paid=True)]
        for r in rows[1:]:
            r["info"].update(roll_settlements=[], roll_direction_locked=False)
        rows[1]["action"][0] = 0  # Distinct group labels expose attribution to a wrong ID.
        rows[-1]["info"]["roll_settlements"] = [dict(roll_id=1, native=True, credit=.5)]
        for r in rows:
            ev = r["raw"]["events"]["roll"]
            ev.update(threats=1, crossed=ev["matched"])
        self.assertEqual(payments(rows)[1]["effective"], .5)
        self.assertEqual(payments(rows)[3]["cp"], .1)
        self.assertEqual(payments(rows)[3]["effective"], 0.)
        self.assertTrue(audit_windows(rows)[0]["recorded"])
        groups = roll_breakdown(rows)
        self.assertEqual(groups["fallback"]["effective"], 1)
        self.assertEqual(groups["directed"]["effective"], 0)

    @unittest.skipUnless((BASE / "train13.zip").exists(), "local ADR-146 evidence required")
    def test_real_rejection(self):
        cfg = rp.preset_config("adr146")
        torch.set_num_threads(1)
        model = rp.PPO.load(BASE / "train13.zip", device="cpu")
        _, name, seed, _, _ = list(cfg.plan())[13]
        folder = BASE / name / "0"
        self.assertEqual(rp.load_json(folder / "failure.json")["step"], 691)
        rows = rp.read_rows(folder / (name + ".jsonl"))
        self.assertAlmostEqual(rows[650]["info"]["cross_potential_bonus"], .2669279015146231)
        reason = rp.check_rejection(folder, name, model, seed, bonus=True, cfg=cfg)
        self.assertEqual(reason, "clock")
        rp.verify_checkpoint(model, BASE / "train13.zip")

    @unittest.skipUnless((BASE / "train01").exists(), "local ADR-146 evidence required")
    def test_real_wire_origin_and_eval(self):
        folder = BASE / "train01/0"
        rows = rp.read_rows(folder / "train01.jsonl")[:249]
        wire = rp.read_rows(folder / "train01.wire.jsonl")
        for native, bonus in ((False, True), (True, True), (True, False)):
            cfg = rp.preset_config("adr147_base")
            env = rp.make_roll_env(rp.Wire(wire.copy()), **rp._env_kwargs(cfg, bonus))
            try:
                env.reset()
                replay = [rows[0]]
                for i, r in enumerate(rows[1:], 1):
                    env.origin_native = native if i == 234 else not native
                    _, reward, _, _, info = env.step(r["action"])
                    replay.append(dict(r, info=info, reward=reward))
                rid = rows[234]["raw"]["events"]["roll"]["id"]
                info = replay[247]["info"]
                self.assertEqual(info["roll_settlements"],
                                 [dict(roll_id=rid, native=native, credit=.5 * native)])
                self.assertEqual(info["applied_bonus"], .5 * (native and bonus))
                self.assertEqual(roll_breakdown(replay)["directed"]["effective"], env.dodge.effective)
                self.assertTrue(any(w["step"] == 234 and w["recorded"] for w in audit_windows(replay)))
                if native and bonus:
                    self.assertEqual(payments(replay)[234]["delay"], 13)
            finally:
                env.close()
