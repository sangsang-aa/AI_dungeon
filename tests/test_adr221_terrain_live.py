"""ADR-221: offline checks for the terrain_probe live reader."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("adr221_terrain_live", ROOT / "scripts" / "adr221_terrain_live.py")
live = importlib.util.module_from_spec(spec)
spec.loader.exec_module(live)


def room(boxes, pits=()):
    return dict(fixed=True, dims_x=20, dims_y=20, wall_boxes=list(boxes), pits=list(pits))


class TerrainLiveTests(unittest.TestCase):
    def test_boxes_match_measured_reach(self):
        # Left, right and bottom walls protrude into the floor; the top wall sits inside its cell.
        limits = live.reachable(room([[0, 1, 1.088, 18], [18.913, 1, 1.087, 18],
                                      [0, 0, 20, 1.775], [0, 19.725, 20, 1]]))
        self.assertAlmostEqual(limits["left"], 1.438, places=3)
        self.assertAlmostEqual(limits["right"], 18.563, places=3)
        self.assertAlmostEqual(limits["bottom"], 2.125, places=3)
        self.assertAlmostEqual(limits["top"], 19.375, places=3)
        self.assertTrue(live.compare(limits)["passed"])
        self.assertEqual((limits["boxes"], limits["pits"]), (4, 0))

    def test_offset_box_fails(self):
        limits = live.reachable(room([[0, 1, 1.3, 18], [18.913, 1, 1.087, 18], [0, 0, 20, 1.775], [0, 19.725, 20, 1]]))
        self.assertFalse(live.compare(limits)["passed"])

    def test_null_and_invalid(self):
        with self.assertRaises(ValueError):
            live.reachable(dict(fixed=True, wall_boxes=None, pits=None))
        with self.assertRaises(ValueError):
            live.reachable(room([]))
        with self.assertRaises(ValueError):
            live.reachable(room([[0, 0, 0, 1]]))


if __name__ == "__main__":
    unittest.main()
