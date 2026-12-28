"""Unit tests for ADR-198 offline injury review. No network, read-only on historical data."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import socket

import numpy as np
import torch

from etg_gym.ipc import EtgClient
from scripts import adr198_injury_review as m


def make_frame(seq, t, px=275.0, py=15.0, hp=3.0, rolling=False, contact=False, shots=None, enemies=None, hits=None):
    pl = dict(x=px, y=py, hp=hp, rolling=rolling, invuln=False, dodge_cd=0.0, vx=0.0, vy=0.0, speed=0.0)
    enemies = enemies if enemies is not None else [dict(actor_id=1, x=280.0, y=15.0, vx=0.0, vy=0.0, radius=0.375, hp=30.0,
                                                     gun=dict(x=279.0, y=15.0, prefire=False, firing=False))]
    return dict(seq=seq, time=t, player=pl, room=dict(enemies=enemies), projectiles=dict(items=shots or [], count=len(shots or [])),
                events=dict(death_count=0, roll=dict(id=1 if rolling or contact else 0, contact=contact, crossed=False)),
                course=dict(hits=list(hits or []), fire=1, slot=1, side=1, ids=[]))


def fake_pg(a, chosen_safe=False, safe_walks=(), safe_rolls=(), safe_stop=False, button_blocked=False, all_borderline=False):
    geom = np.zeros((17, 14), dtype=float)
    for i in range(17):
        geom[i, 4] = 0.8
        geom[i, 5] = 0.8
        geom[i, 6] = 0.8
    if not chosen_safe:
        geom[a, 4] = -0.5
    if not safe_stop:
        geom[0, 4] = -0.4
    return dict(
        geom=geom, stop_safe_conservative=safe_stop, stop_only_safe=safe_stop,
        walk_safe_dirs=list(safe_walks), walk_borderline_dirs=[],
        roll_safe_dirs_conservative=list(safe_rolls),
        roll_bullet_safe_landing_risk_dirs=[], borderline_action_count=0,
        all_borderline=all_borderline, predict_group="A", predict_escape=4, predict_walk_cells=20,
        predict_safe_rolls=len(safe_rolls), _pr={})


class TestAdr198InjuryReview(unittest.TestCase):
    def test_01_lock_button_and_trace_timing(self):
        first = 1000
        # frames seq 1000..1004; last_action_seq deliberately offset (e.g. 40) to catch seq confusion.
        frames = []
        for k in range(5):
            f = make_frame(first + k, 10.0 + k * 0.07, rolling=(k in (1, 2)))
            f["last_action_seq"] = 40 + k
            frames.append(f)
        # j=0 free a=11 (roll dir 3 -> move=3): cur rolling True -> lock=3, button=1 next.
        # j=1 locked (choice None) a=3; cur still rolling True -> lock stays 3, button=0.
        # j=2 locked a=3; cur rolling False -> lock=0, button=0.
        # j=3 free a=0 stop.
        trace = [
            [1001, 11, 0.01, (0.0, -2.0)],
            [1002, 3, 0.01, None],
            [1003, 3, 0.01, None],
            [1004, 0, 0.01, (0.0, -1.0)],
        ]
        lb = m.reconstruct_lock_button(first, frames, trace)
        self.assertEqual([x["lock"] for x in lb], [0, 3, 3, 0])
        self.assertEqual([x["button"] for x in lb], [0, 1, 0, 0])
        self.assertEqual([x["locked"] for x in lb], [False, True, True, False])
        # Mismatch detection: claim j=1 is free while lock=3.
        bad = copy.deepcopy(trace)
        bad[1][3] = (0.0, -2.0)
        with self.assertRaises(ValueError):
            m.reconstruct_lock_button(first, frames, bad)
        # Mismatch detection: non-contiguous seq.
        bad2 = copy.deepcopy(frames)
        bad2[2]["seq"] += 5
        with self.assertRaises(ValueError):
            m.reconstruct_lock_button(first, bad2, trace)

    def test_02_fresh_out_and_protected_readonly_guards(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            fresh = m.check_fresh_out(base / "newdir")
            self.assertTrue(fresh.is_dir())
            (fresh / "run.log").write_text("log\n", encoding="utf-8")
            # Existing dir with only run.log is allowed (shell redirection case).
            again = m.check_fresh_out(fresh)
            self.assertEqual(again, fresh)
            # Any other file is rejected (no overwrite of old evidence).
            (fresh / "injuries.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                m.check_fresh_out(fresh)

    def test_03_source_attribution_evidence_levels(self):
        e_far = [dict(actor_id=1, x=285.0, y=15.0, vx=0.0, vy=0.0, radius=0.375, hp=30.0,
                      gun=dict(x=284.0, y=15.0, prefire=False, firing=False))]
        # A: new trap course.hits callback id -> trap_bullet.
        prev = make_frame(10, 1.0, shots=[], hits=[], enemies=e_far)
        cur = make_frame(11, 1.07, hp=2.5, hits=[-999], enemies=e_far)
        a = m.attribute_source(prev, cur, set())
        self.assertEqual(a["source"], "trap_bullet")
        self.assertEqual(a["source_confidence"], "high")
        self.assertEqual(a["new_trap_hits"], [-999])

        # B: removed enemy bullet whose trajectory crosses the player -> enemy_bullet (gone).
        b0 = dict(x=272.0, y=15.0, vx=60.0, vy=0.0, radius=0.188, shot_id=777)
        prev = make_frame(10, 1.0, px=275.0, py=15.0, shots=[b0], enemies=e_far)
        cur = make_frame(11, 1.07, px=275.0, py=15.0, hp=2.5, shots=[], enemies=e_far)
        a = m.attribute_source(prev, cur, set())
        self.assertEqual(a["source"], "enemy_bullet")
        self.assertEqual(a["candidates"]["enemy_bullet_removed"][0]["id"], 777)

        # C: new enemy bullet spawning point-blank on player -> enemy_bullet (new).
        bnew = dict(x=275.2, y=15.1, vx=-5.0, vy=0.0, radius=0.188, shot_id=888)
        prev = make_frame(10, 1.0, px=275.0, py=15.0, shots=[], enemies=e_far)
        cur = make_frame(11, 1.07, px=275.0, py=15.0, hp=2.5, shots=[bnew], enemies=e_far)
        a = m.attribute_source(prev, cur, set())
        self.assertEqual(a["source"], "enemy_bullet")
        self.assertEqual(a["candidates"]["enemy_bullet_new"][0]["state"], "new_in_interval")

        # D: body contact latch flip without bullets -> enemy_body_contact.
        prev = make_frame(10, 1.0, px=275.0, py=15.0, rolling=True, contact=False, shots=[], enemies=e_far)
        e_hurt = copy.deepcopy(e_far)
        e_hurt[0]["hp"] = 27.0
        cur = make_frame(11, 1.07, px=275.0, py=15.0, hp=2.5, rolling=True, contact=True, shots=[], enemies=e_hurt)
        a = m.attribute_source(prev, cur, set())
        self.assertEqual(a["source"], "enemy_body_contact")

        # E: unknown stays unknown even when standing near a prefire muzzle (no forced attribution).
        e_near_gun = [dict(actor_id=1, x=276.2, y=15.0, vx=0.0, vy=0.0, radius=0.375, hp=30.0,
                           gun=dict(x=275.8, y=15.0, prefire=True, firing=False))]
        prev = make_frame(10, 1.0, px=275.0, py=15.0, shots=[], enemies=e_near_gun)
        cur = make_frame(11, 1.07, px=275.0, py=15.0, hp=2.5, shots=[], enemies=e_near_gun)
        a = m.attribute_source(prev, cur, set())
        self.assertEqual(a["source"], "unknown")
        self.assertEqual(a["source_confidence"], "unknown")
        self.assertTrue(a["suspected_if_unknown"])

    def test_04_classify_four_buckets_and_button_lock(self):
        # Non-locked, chosen unsafe stop with safe walk 3 -> has_alternative.
        pg = fake_pg(0, chosen_safe=False, safe_walks=[3], safe_stop=False)
        cat, sub, s = m.classify_injury(False, 5, pg, 0, False)
        self.assertEqual((cat, sub), ("has_alternative", "chosen_unsafe_alternative_available"))
        self.assertIn("walk", s["alt_kinds"])

        # Button lock blocks roll alternatives: only safe roll 10 existed -> no_alternative/all_paths_risky.
        pg_r = fake_pg(0, chosen_safe=False, safe_rolls=[10], safe_stop=False)
        cat, sub, s = m.classify_injury(False, 5, pg_r, 0, True)
        self.assertEqual((cat, sub), ("no_alternative", "all_paths_risky"))
        self.assertEqual(s["roll_safe_exec_dirs"], [])
        self.assertEqual(s["roll_safe_dirs_conservative"], [10])

        # Locked injury is bucketed 'locked' independently of alternatives.
        cat, sub, _ = m.classify_injury(True, 5, pg, 0, False)
        self.assertEqual((cat, sub), ("locked", "locked_interval"))

        # Missing free decision or all-borderline -> evidence_insufficient.
        cat, sub, _ = m.classify_injury(False, None, pg, 0, False)
        self.assertEqual(cat, "evidence_insufficient")
        pg_b = fake_pg(0, chosen_safe=False, all_borderline=True)
        cat, sub, _ = m.classify_injury(False, 5, pg_b, 0, False)
        self.assertEqual((cat, sub), ("evidence_insufficient", "all_paths_borderline"))

        # Chosen stop predicted safe by both models -> no_alternative / chosen_predicted_safe.
        pg_safe = fake_pg(0, chosen_safe=True, safe_stop=True, safe_walks=[2])
        cat, sub, s = m.classify_injury(False, 5, pg_safe, 0, False)
        self.assertEqual((cat, sub), ("no_alternative", "chosen_predicted_safe"))
        self.assertTrue(s["chosen_safe_conservative"])
        self.assertIn(2, s["executable_safe_actions"])

        # P1 roll sub-tags constants and labels sanity.
        self.assertEqual(m.action_label(0), "停步")
        self.assertTrue(m.action_label(9).startswith("滚"))
        self.assertTrue(m.action_label(3).startswith("走"))
        for a in range(9, 17):
            m_idx, r_bit = m.decode(a)
            self.assertEqual(r_bit, 1)
            self.assertEqual(m.action_label(a).split("·")[1], m.action_label(m_idx).split("·")[1])

    def test_05_geometry_and_control_window_math(self):
        # Head-on crossing trajectories -> min dist 0.
        d = m.moving_point_min_dist((0, 0), (2, 0), (2, 0), (0, 0))
        self.assertAlmostEqual(d, 0.0, places=6)
        # Parallel tracks offset by 1.5 -> min dist 1.5.
        d2 = m.moving_point_min_dist((0, 0), (1, 0), (0, 1.5), (1, 1.5))
        self.assertAlmostEqual(d2, 1.5, places=6)
        # Window boundary inclusive of t_dec + 0.4.
        self.assertFalse(m.stop_window_clean([10.2, 10.41], 10.0))
        self.assertFalse(m.stop_window_clean([10.4], 10.0 + 1e-12))
        self.assertFalse(m.stop_window_clean([10.4], 10.0))
        self.assertTrue(m.stop_window_clean([9.9, 10.40001], 10.0))
        # Clean landing truth table.
        self.assertTrue(m.clean_landing(dict(complete=True, hit=False, contact=False)))
        self.assertFalse(m.clean_landing(dict(complete=False, hit=False, contact=False)))
        self.assertFalse(m.clean_landing(dict(complete=True, hit=True, contact=False)))
        self.assertFalse(m.clean_landing(dict(complete=True, hit=False, contact=True)))

    def test_06_real_episode_offline_replay_smoke_network_forbidden(self):
        root = Path("artifacts/adr196_ppo/run01")
        if not (root / "train/update32.pt").exists():
            self.skipTest("local frozen artifacts not present")
        torch.set_num_threads(1)
        with mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")), \
                mock.patch.object(socket, "create_connection", side_effect=AssertionError("create_connection forbidden")), \
                mock.patch.object(EtgClient, "connect", side_effect=AssertionError("EtgClient.connect forbidden")):
            net = m.initial()
            cp = torch.load(root / "train/update32.pt", weights_only=True)
            net.load_state_dict(cp["net"])
            net.eval()
            home = root / "attack/01"
            entry = m.read_json(home / "accepted.json")
            folder = home / str(entry["attempt"])
            before_wire = m.sha256_file(folder / "wire.jsonl")
            row, choices, pressure = m.verify(net, entry["row"]["sites"], folder, entry["row"]["seed"], False, False, True)
            self.assertEqual(row, entry["row"])
            self.assertEqual(pressure, m.read_json(folder / "pressure.json"))
            trace = m.read_json(folder / "live.json")["trace"]
            frames = []
            with (folder / "wire.jsonl").open(encoding="utf-8") as f:
                import json
                for line in f:
                    e = json.loads(line)
                    if e["kind"] == "recv" and entry["row"]["first"] <= e["raw"]["seq"] <= entry["row"]["last"]:
                        frames.append(e["raw"])
            injuries, stops_c, rolls_c, summary_row = m.scan_episode_frames(
                net, "attack", "三红探针", 1, home, entry, frames, trace)
            self.assertEqual(len(injuries), 1)
            self.assertAlmostEqual(sum(x["amount"] for x in injuries), 0.5)
            rec = injuries[0]
            self.assertIn(rec["source"], m.SOURCES)
            self.assertIn(rec["category"], m.CATEGORIES)
            self.assertEqual(rec["hit_seq"], rec["interval_seq"][1])
            if not rec["hit_locked"]:
                self.assertIsNotNone(rec["last_free"])
                self.assertLess(rec["last_free"]["seq"], rec["hit_seq"])
            self.assertIsNotNone(rec["last_free"])
            self.assertGreaterEqual(rec["last_free"]["lead_s"], 0.0)
            self.assertLess(rec["last_free"]["lead_s"], 2.0)
            self.assertTrue(all(s["clean04"] == s["clean04"] for s in stops_c))
            self.assertEqual(summary_row["damage"], 0.5)
            self.assertTrue(stops_c and rolls_c is not None)
            self.assertEqual(m.sha256_file(folder / "wire.jsonl"), before_wire)
            # Pin signals() interface: raw_gun_vec must equal observe(raw)[2] shape and values.
            from etg_gym.attack_obs import observe as atk_observe
            from etg_gym.course_survival import project as proj
            from scripts.adr194_obs import signals as ref_signals
            raw0 = frames[len(frames) // 2]
            g_ref = atk_observe(raw0)[2]
            self.assertEqual(tuple(m.raw_gun_vec(raw0).shape), tuple(g_ref.shape))
            ctx_t, geom_t = proj(raw0, red_count=3)
            self.assertEqual(m.signals(raw0, geom_t.numpy(), m.raw_gun_vec(raw0)),
                             ref_signals(raw0, geom_t.numpy(), g_ref))
            # Also cover a zero-damage episode (ordinary/00 has 0.5; find a clean one from accepted rows).
            clean_idx = next(i for i in range(10)
                             if m.read_json(root / f"ordinary/{i:02}/accepted.json")["row"]["damage"] == 0)
            chome = root / f"ordinary/{clean_idx:02}"
            centry = m.read_json(chome / "accepted.json")
            cfolder = chome / str(centry["attempt"])
            crow, _, cpressure = m.verify(net, centry["row"]["sites"], cfolder, None, False, False, True)
            self.assertEqual(crow["damage"], 0)
            ctrace = m.read_json(cfolder / "live.json")["trace"]
            cframes = []
            import json as _json
            with (cfolder / "wire.jsonl").open(encoding="utf-8") as f:
                for line in f:
                    e = _json.loads(line)
                    if e["kind"] == "recv" and centry["row"]["first"] <= e["raw"]["seq"] <= centry["row"]["last"]:
                        cframes.append(e["raw"])
            ci, cs, cr, csumm = m.scan_episode_frames(net, "ordinary", "普通三红", clean_idx, chome, centry, cframes, ctrace)
            self.assertEqual(ci, [])
            self.assertEqual(csumm["hits"], 0)
            self.assertEqual(csumm["damage"], 0)


    def test_07_global_ids_sequential_across_multi_hit_episodes(self):
        all_inj = []
        # Episodes with 2, 2, 0, 3 injuries must get global_id 1..7, not repeated per-episode start ids.
        for ep, n in enumerate([2, 2, 0, 3], start=1):
            batch = [dict(group="sides", episode=ep, hit_seq=1000 + ep * 10 + k) for k in range(n)]
            m.append_global_injuries(all_inj, batch)
        self.assertEqual([r["global_id"] for r in all_inj], list(range(1, 8)))
        # Even if two events share an origin, injury-level dedup uses (group, episode, hit_seq).
        keys = {(r["group"], r["episode"], r["hit_seq"]) for r in all_inj}
        self.assertEqual(len(keys), 7)


if __name__ == "__main__":
    unittest.main()
