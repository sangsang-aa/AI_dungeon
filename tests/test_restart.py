import unittest

from scripts.adr089_restart import decisions


def frame(seq, move, vx=None, episode=1):
    bullets = [] if vx is None else [dict(x=7., y=10., vx=vx, vy=0., radius=.15)]
    return dict(seq=seq, episode=episode, action=[move, 0], player=dict(x=10., y=10., invuln=False),
                room=dict(base_x=0, base_y=0, dims_x=20, dims_y=20), projectiles=bullets)


class RestartTiming(unittest.TestCase):
    def test_current_threat_next_command(self):
        rows = [frame(1, 0, -10), frame(2, 1), frame(3, 0, 5), frame(4, 0, 10),
                frame(5, 2), frame(6, 0)]
        self.assertEqual(list(decisions(rows)), [
            (1, "far", 1, False), (1, "near", 0, True), (2, "contact", 1, True)])

    def test_episode_boundary(self):
        with self.assertRaises(AssertionError):
            list(decisions([frame(1, 0), frame(2, 1, episode=2)]))
