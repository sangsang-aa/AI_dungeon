from contextlib import redirect_stdout
from dataclasses import replace
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from etg_gym import ipc
from scripts import adr167_pilot as pilot
from scripts import adr167_report as report
from scripts.adr164_loop import SyntheticClient


class PilotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)/"pilot"
        self.real = pilot.Pilot

        def short(arm, experiment):
            loop = self.real(arm, experiment)
            loop.cfg = replace(loop.cfg, horizon=2.8)
            return loop

        for obj, key, value in ((pilot, "focus", lambda: None),
                                (pilot.rp, "wait_ready", lambda *_: True),
                                (ipc, "EtgClient", SyntheticClient),
                                (pilot, "Pilot", short)):
            p = patch.object(obj, key, value)
            p.start()
            self.addCleanup(p.stop)

    def test_interleave_seeds_and_limits(self):
        schedule = list(pilot.schedule())
        self.assertEqual(len(schedule), 24)
        for arm in pilot.ARMS:
            group = [(m, s) for a, _, m, s in schedule if arm == a]
            self.assertEqual(group, list(zip(["train"]*6+["det", "sample"], range(16701, 16709))))
        self.assertEqual([row[0] for row in schedule[:3]], list(pilot.ARMS))
        self.assertEqual(schedule[3][0], "distance")
        self.assertEqual(schedule[6][0], "gate")

    def test_screen_requires_both_modes_and_strict_idle_reduction(self):
        from collections import Counter
        def record(**kwargs):
            stats = Counter(end="timeout", starts=12, idle=10, effective=1, damage=.5)
            for key, value in kwargs.items():
                stats[key] = value
            return dict(stats=stats, rejected=[])
        self.assertTrue(report.candidate([record(), record()]))
        for kwargs in (dict(idle=11), dict(end="death"), dict(effective=0),
                       dict(stop_hits=1), dict(contacts=1), dict(damage=1.)):
            self.assertFalse(report.candidate([record(), record(**kwargs)]))

    def test_clock_timeout_and_failed_tail(self):
        loop = pilot.Pilot("gate", "fixture")
        for fault in ("clock", "timeout", "version"):
            folder = self.root/fault
            with patch.object(ipc, "EtgClient", lambda: SyntheticClient(fault)):
                with self.assertRaises(RuntimeError):
                    loop.run(folder, "train", 16701)
            if fault == "version":
                with self.assertRaisesRegex(ValueError, "Not retryable"):
                    pilot.rejection(loop, folder, "train", 16701)
            else:
                self.assertEqual(pilot.rejection(loop, folder, "train", 16701), fault)
        self.assertEqual(loop.learner.episodes, 0)
        with self.assertRaises(ValueError):
            pilot.rejection(loop, self.root/"clock", "train", 16702)

    def test_trial_and_experiment_isolation(self):
        source = pilot.Pilot("gate", "fixture")
        r = source.run(self.root, "train", 16701)
        self.assertGreater(r["update"]["gate_steps"], 0)
        for arm, tag in (("distance", "fixture"), ("gate", "other")):
            with self.assertRaisesRegex(ValueError, "experiment"):
                pilot.Pilot(arm, tag).restore(self.root, expected=r["checkpoint"])

    def test_resume_replays_updates_and_retries_only_verified_failures(self):
        schedule = list(pilot.schedule())[:4]+list(pilot.schedule())[-2:]
        with patch.object(pilot, "schedule", return_value=schedule), redirect_stdout(io.StringIO()):
            with patch.object(ipc, "EtgClient", side_effect=[SyntheticClient(), SyntheticClient("clock"),
                                                             SyntheticClient(), SyntheticClient()]):
                with self.assertRaises(StopIteration):
                    # Stop before the fourth capture without creating an ambiguous attempt.
                    calls = iter([True]*4)
                    original = pilot.Pilot
                    def limited(arm, tag):
                        loop = original(arm, tag)
                        run = loop.run
                        def run_counted(*args, **kwargs):
                            next(calls)
                            return run(*args, **kwargs)
                        loop.run = run_counted
                        return loop
                    with patch.object(pilot, "Pilot", limited):
                        pilot.run(self.root, "live")
            pilot.run(self.root, "resume")
            results = pilot.rp.load_json(self.root/"final.json")
            self.assertEqual(results["distance/train01"]["rejected"], ["clock"])
            with patch.object(ipc, "EtgClient", side_effect=AssertionError("Connected during verify")):
                pilot.run(self.root, "verify")
            with self.assertRaisesRegex(ValueError, "Already complete"):
                pilot.run(self.root, "resume")
