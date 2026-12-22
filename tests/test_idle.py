import unittest

from scripts.adr105_idle import verify_idle


class IdleTraceTests(unittest.TestCase):
    header = """decision clock started hz=15 interval=0.0667 timescale=2.00
    room tag=setup fixed=True escape=0 fallback=none
    [idle] tcp-disconnect paused=True frame=12
    client gone; cleared TCP action overrides
    """

    @staticmethod
    def sample(frame, utc):
        return (f"[arena-perf] utc=2026-12-22T01:{utc}.0000000Z frame={frame} game=15.0000 "
                "train=False paused=True owned=True scale=0.00 resets=1 deaths=0\n")

    def setUp(self):
        self.start = self.header + self.sample(14, "30:00")
        self.end = self.sample(5000, "31:45")

    def test_wall_clock_advances_with_frozen_game(self):
        self.assertEqual(verify_idle(self.start + self.end, 101)["span"], 105)

    def test_active_or_interrupted_interval_rejected(self):
        for event in ("after-spawn", "TCP client connected", "executing queued soft reset",
                      "soft reset done"):
            with self.subTest(event=event), self.assertRaises(AssertionError):
                verify_idle(self.start + event + "\n" + self.end, 101)

    def test_changed_clock_or_lost_pause_rejected(self):
        for before, after in (("game=15", "game=16"), ("owned=True", "owned=False"),
                              ("resets=1", "resets=2"), ("deaths=0", "deaths=1"),
                              ("frame=5000", "frame=14"), ("31:45", "30:05")):
            with self.subTest(field=before), self.assertRaises(AssertionError):
                verify_idle(self.start + self.end.replace(before, after), 101)
