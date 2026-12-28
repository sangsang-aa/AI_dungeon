import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import adr220_timescale_survival as m


class TestStatsAndCfg(unittest.TestCase):
    def test_km_rmst_median_with_censoring(self):
        # Events at 1 and 3, censor at 2 and 4:
        # t=1: n=4, d=1 -> S=0.75; t=2 censored leaves risk set 2 at t=3 -> S(3)=0.75*0.5=0.375
        pts = m.kaplan_meier([2.0, 1.0, 4.0, 3.0], [0, 1, 0, 1])
        self.assertAlmostEqual(pts[0][1], 0.75, places=9)
        self.assertAlmostEqual(pts[1][1], 0.375, places=9)
        self.assertAlmostEqual(m.km_median(pts), 3.0, places=9)

    def test_km_median_and_rmst_exact(self):
        times = [1.0, 2.0, 3.0, 4.0]
        ev = [1, 1, 1, 1]
        pts = m.kaplan_meier(times, ev)
        self.assertAlmostEqual(m.km_median(pts), 2.0, places=9)
        # S on [0,1)=1, [1,2)=0.75, [2,3)=0.5, [3,4)=0.25, [4,5)=0 -> RMST(5)=1+0.75+0.5+0.25=2.5
        self.assertAlmostEqual(m.restricted_mean_survival(pts, 5.0), 2.5, places=9)
        self.assertAlmostEqual(m.restricted_mean_survival(pts, 1.5), 1.375, places=9)
        # median case where S crosses 0.5 exactly at 2.0
        # t=1 d=1 risk=5 -> 0.8; t=2 d=1 risk=4 (t=2 has 1 censored + 1 event) -> 0.6;
        # t=3 is censored (no event point); t=4 risk=1 d=1 -> 0.0. Median first reached at t=4.
        pts2 = m.kaplan_meier([1, 2, 2, 3, 4], [1, 0, 1, 0, 1])
        self.assertEqual(len(pts2), 3)
        self.assertAlmostEqual(pts2[0][1], 0.8, places=9)
        self.assertAlmostEqual(pts2[1][1], 0.6, places=9)
        self.assertAlmostEqual(pts2[2][0], 4.0, places=9)
        self.assertAlmostEqual(pts2[2][1], 0.0, places=9)
        self.assertAlmostEqual(m.km_median(pts2), 4.0, places=9)

    def test_logrank_identical_and_separated(self):
        t = [1.0, 2.0, 3.0, 4.0]
        e = [1, 1, 1, 1]
        _, _, stat = m.logrank_stat(t, e, t, e)
        self.assertAlmostEqual(stat, 0.0, places=9)
        self.assertAlmostEqual(m.logrank_pvalue(t, e, t, e), 1.0, places=9)
        ta = [1, 1.5, 2, 2.5]
        tb = [10, 11, 12, 13]
        self.assertLess(m.logrank_pvalue(ta, e, tb, e), 0.05)

    def test_compare_groups_deterministic(self):
        ta = [20, 25, 30, 22, 28, 26, 24, 29]
        ea = [1] * 8
        tb = [100, 120, 240, 90, 150, 110, 240, 130]
        eb = [1, 1, 0, 1, 1, 1, 0, 1]
        r1 = m.compare_groups(ta, ea, tb, eb, horizon=240.0, n_boot=200)
        r2 = m.compare_groups(ta, ea, tb, eb, horizon=240.0, n_boot=200)
        self.assertEqual(r1["rmst_diff_A_minus_B"], r2["rmst_diff_A_minus_B"])
        self.assertLess(r1["rmst_diff_A_minus_B"], 0)  # ts1 - ts2 negative here

    def test_patch_cfg_bytes_only_touches_two_lines_and_roundtrip(self):
        orig = b"## header\r\nTimescale = 2\r\nOther = abc\r\nAutoBoot = false\r\nTail = 1\r\n"
        p1 = m.patch_cfg_bytes(orig, 1, True)
        self.assertEqual(m.sha256_bytes(m.patch_cfg_bytes(orig, 2, False)), m.sha256_bytes(orig))
        self.assertIn(b"Timescale = 1\r\n", p1)
        self.assertIn(b"AutoBoot = true\r\n", p1)
        self.assertIn(b"Other = abc\r\nAutoBoot = true\r\nTail = 1\r\n", p1)
        bad = b"Timescale = 2\nOnly = 1\n"
        with self.assertRaises(AssertionError):
            m.patch_cfg_bytes(bad, 1, True)


class TestAttemptVerificationAndQuirks(unittest.TestCase):
    def make_attempt(self, root, ts, name="0", with_failure=False, action_packets=1):
        d = Path(root) / name
        d.mkdir(parents=True)
        (d / "plugin.log").write_text(
            f"[Info   :    EtgGym] [S3-A] decision clock started hz=15 interval=0.0667 timescale={ts:.2f}\n",
            encoding="utf-8")
        lines = []
        # reset receipt then 40 subsequent receipts
        t_game = 100.0
        at_ns = 1_000_000_000
        dt_wall = 0.0666667 if ts == 1 else 0.0333333
        for i in range(41):
            at_ns += int(dt_wall * 1e9)
            r = dict(seq=500 + i, time=t_game, last_action_seq=i + 1, last_action_latency_ms=20.0 + i * 0.1,
                     player=dict(hp=3.0), room=dict(enemies=[{"x": 1}]))
            t_game += 0.0666667
            lines.append(json.dumps(dict(kind="recv", at_ns=at_ns, raw=r)))
        # inject action sends count (only counted when non-reset)
        send_lines = [json.dumps(dict(kind="send", request=dict(seq=500 + k, reset=0, move=0))) for k in range(action_packets)]
        (d / "wire.jsonl").write_text("\n".join(lines[:1] + send_lines + lines[1:]) + "\n", encoding="utf-8")
        if with_failure:
            (d / "failure.txt").write_text("RuntimeError: Inconsistent transition ...\n", encoding="utf-8")
            with (d / "plugin.log").open("a", encoding="utf-8") as f:
                f.write("[idle] tcp-disconnect paused=True\n")
        return d

    def test_verify_timescale_ok_and_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            d1 = self.make_attempt(Path(tmp) / "a", 1)
            r1 = m.verify_attempt_timescale(d1, 1)
            self.assertTrue(r1["log_timescale_verified"])
            self.assertAlmostEqual(r1["wire_median_ratio"], 1.0, delta=0.05)
            with self.assertRaises(RuntimeError):
                m.verify_attempt_timescale(d1, 2)
            d2 = self.make_attempt(Path(tmp) / "b", 2)
            r2 = m.verify_attempt_timescale(d2, 2)
            self.assertAlmostEqual(r2["wire_median_ratio"], 2.0, delta=0.08)

    def test_startup_only_quirk_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "h"
            self.make_attempt(home, 2, "0", with_failure=True, action_packets=2)
            ok, sends, _ = m.startup_only_transition_quirk(home)
            self.assertTrue(ok)
            self.assertEqual(sends, 2)
            # mid-run failure (>3 action packets) must NOT be treated as startup quirk
            self.make_attempt(home, 2, "1", with_failure=True, action_packets=20)
            ok2, _, _ = m.startup_only_transition_quirk(home)
            self.assertFalse(ok2)

    def test_zero_gameplay_packets_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "h"
            d = home / "0"
            d.mkdir(parents=True)
            (d / "wire.jsonl").write_text(
                json.dumps(dict(kind="send", request=dict(seq=1, reset=1, move=0))) + "\n", encoding="utf-8")
            self.assertTrue(m.zero_gameplay_packets(home))
            with (d / "wire.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(dict(kind="send", request=dict(seq=2, reset=0, move=3))) + "\n")
            self.assertFalse(m.zero_gameplay_packets(home))
            # empty home (no send at all) also has zero gameplay actions
            self.assertTrue(m.zero_gameplay_packets(Path(tmp) / "empty" if not (Path(tmp)/"empty").mkdir() else Path(tmp)/"empty"))

    def test_network_forbidden_for_pure_functions(self):
        import socket
        with mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")), \
             mock.patch.object(socket, "create_connection", side_effect=AssertionError("network forbidden")):
            pts = m.kaplan_meier([1, 2, 3], [1, 0, 1])
            self.assertGreater(m.restricted_mean_survival(pts, 10), 0)


if __name__ == "__main__":
    unittest.main()
