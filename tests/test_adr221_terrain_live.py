"""ADR-221: offline checks for the terrain_probe live reader."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("adr221_terrain_live", ROOT / "scripts" / "adr221_terrain_live.py")
live = importlib.util.module_from_spec(spec)
spec.loader.exec_module(live)

# Pilot movement collider measured in the fixed room: 0.875 x 0.25 at offset (0, -0.5) below (player.x, player.y).
OFFSETS = (-0.4375, -0.625, 0.4375, -0.375)


def room(boxes, pits=()):
    return dict(fixed=True, dims_x=20, dims_y=20, wall_boxes=list(boxes), pits=list(pits))


def observation(boxes, px=10.0, py=10.0):
    r = room(boxes)
    r.update(base_x=100, base_y=50)
    lo = [100 + px + OFFSETS[0], 50 + py + OFFSETS[1]]
    return {"room": r, "player": {"x": 100 + px, "y": 50 + py,
            "body": [{"layer": 1, "enabled": True, "trigger": False, "min": lo, "size": [0.875, 0.25]},
                     {"layer": 0, "enabled": True, "trigger": False, "min": [100, 50], "size": [0.5, 0.625]}]}}


# Ring matching the engine tiles of the fixed room: left/right inner edges 1.0 and 19.0,
# bottom row of full boxes plus a half-height strip (inner edge 1.5), top inner edge 19.0.
RING = [[-2, -2, 3, 24], [19, -2, 3, 24], [1, -2, 18, 3], [1, 1, 18, 0.5], [1, 19, 18, 3]]


class TerrainLiveTests(unittest.TestCase):
    def test_boxes_match_measured_reach(self):
        limits = live.reachable(room(RING), OFFSETS)
        self.assertAlmostEqual(limits["left"], 1.4375, places=4)
        self.assertAlmostEqual(limits["right"], 18.5625, places=4)
        self.assertAlmostEqual(limits["bottom"], 2.125, places=4)
        self.assertAlmostEqual(limits["top"], 19.375, places=4)
        self.assertTrue(live.compare(limits)["passed"])

    def test_player_offsets_from_observation(self):
        got = live.player_offsets(observation(RING))
        for a, b in zip(got, OFFSETS):
            self.assertAlmostEqual(a, b, places=6)

    def test_bottom_strip_and_off_axis_boxes(self):
        # A box at x in [3, 4] along the bottom wall must not push the left limit.
        boxes = RING + [[3.0, -2.0, 1.0, 3.5]]
        limits = live.reachable(room(boxes), OFFSETS)
        self.assertAlmostEqual(limits["left"], 1.4375, places=4)
        # Half-height bottom strip removed -> bottom limit follows the full row below it.
        limits2 = live.reachable(room([b for b in RING if b[3] != 0.5]), OFFSETS)
        self.assertAlmostEqual(limits2["bottom"], 1.625, places=4)

    def test_offset_box_fails(self):
        boxes = [list(b) for b in RING]
        boxes[0] = [-2, -2, 3.3, 24]
        limits = live.reachable(room(boxes), OFFSETS)
        self.assertFalse(live.compare(limits)["passed"])

    def test_null_and_invalid(self):
        with self.assertRaises(ValueError):
            live.reachable(dict(fixed=True, wall_boxes=None, pits=None), OFFSETS)
        with self.assertRaises(ValueError):
            live.reachable(room([]), OFFSETS)
        with self.assertRaises(ValueError):
            live.reachable(room([[0, 0, 0, 1]]), OFFSETS)
        with self.assertRaises(ValueError):
            live.player_offsets({"room": {"base_x": 0, "base_y": 0}, "player": {"x": 1, "y": 1, "body": []}})


if __name__ == "__main__":
    unittest.main()
