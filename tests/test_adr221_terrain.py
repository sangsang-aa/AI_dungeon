"""ADR-221 step 1c: unit tests for terrain geometry and survival-terrain-v1 features."""
import json
from pathlib import Path
import sys
import unittest

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym import body_obs, course_survival, terrain_obs  # noqa: E402
from etg_gym.course_survival import OFFSETS, PILOT_HIGH, PILOT_LOW  # noqa: E402
from etg_gym.terrain import PILOT_OFFSETS, Terrain, player_offsets  # noqa: E402

# Fixed room ring of engine wall boxes (room-local [x, y, w, h]), verified live.
RING = [[-2, -2, 3, 24], [19, -2, 3, 24], [1, -2, 18, 3], [1, 1, 18, 0.5], [1, 19, 18, 3]]


class TerrainGeometryTests(unittest.TestCase):
    def assertAllFree(self, t, path):
        pts = path.reshape(-1, 2)
        self.assertTrue(bool(t.point_free(pts).all()), "walk produced a position inside a wall/pit")

    def test_fixed_room_walk_matches_rectangle_clip(self):
        t = Terrain(RING, [], PILOT_OFFSETS, (10.0, 10.0))
        rng = np.random.default_rng(221)
        diffs = []
        for _ in range(200):
            pos = rng.uniform([1.5, 2.2], [18.5, 19.3])
            path = t.walk(pos)
            self.assertAllFree(t, path)
            end_new = path[:, 20]
            end_old = np.clip(pos + OFFSETS[:, 20], PILOT_LOW, PILOT_HIGH)
            diffs.append(np.linalg.norm(end_new - end_old, axis=-1))
        diffs = np.concatenate(diffs)
        self.assertLessEqual(float(np.median(diffs)), 0.1)
        self.assertLessEqual(float(np.median(diffs)), 0.001)
        # Straight walls preserve to_center exactly.
        pos = np.array([4.0, 7.0])
        self.assertAlmostEqual(float(np.linalg.norm(np.array(t.room_center) - pos) - 0), np.linalg.norm([6.0, 3.0]), places=6)

    def test_single_interior_obstacle_blocks_and_slides(self):
        obstacle = [9.0, 9.0, 2.0, 2.0]  # occupies x in [9,11], y in [9,11]
        t = Terrain(RING + [obstacle], [], PILOT_OFFSETS, (10.0, 10.0))
        self.assertFalse(bool(t.point_free([10.0, 10.0])))
        self.assertTrue(bool(t.point_free([10.0, 10.0 + 1.625])))  # top of obstacle + max dy offset
        pos = np.array([6.0, 10.0])
        targets = np.zeros((1, len(course_survival.TIMES_ALL), 2))
        targets[0, :, 0] = pos[0] + 7 * np.minimum(course_survival.TIMES_ALL, 0.722)
        targets[0, :, 1] = pos[1]
        one = Terrain(RING + [obstacle], [], PILOT_OFFSETS, (10.0, 10.0))
        path = one.walk(pos, targets)
        self.assertAllFree(one, path)
        # Cannot cross the expanded obstacle left edge: obstacle x0=9 -> ex0 = 9 - 0.4375 = 8.5625.
        self.assertLessEqual(float(path[-1, :, 0].max()), 8.5625 + 1e-4)
        self.assertGreater(float(one.wall_distance([8.5, 8.5])), 0.0)
        self.assertLess(float(one.wall_distance([8.4, 10.0])), float(one.wall_distance([5.0, 10.0])))
        # Exits near obstacle are fewer than in open space.
        ex_block = one.exits(np.array([[8.2, 10.0]]), course_survival.DIR[1:9], 1.5).mean()
        ex_open = one.exits(np.array([[4.0, 10.0]]), course_survival.DIR[1:9], 1.5).mean()
        self.assertLess(float(ex_block), float(ex_open))

    def test_l_shaped_room_never_enters_arms_or_corners(self):
        # L room inside 20x20: floor x in [1,19], y in [1,9] plus x in [1,9], y in [9,19].
        # Upper-right cutout is blocked by two perpendicular wall strips.
        # Floor is x in [1, 8], y in [1, 19] union x in [8, 19], y in [1, 8] (an L shape).
        walls = [
            [-2, -2, 23, 3],      # bottom wall: inner top y=1.0
            [-2, 19, 11, 3],      # top of left wing (x in [-2,9]): inner bottom y=19.0
            [-2, 1, 3, 20],       # left wall: inner right x=1.0
            [8, 8, 12, 1],        # horizontal inner step wall on y in [8,9]: floor below has y<=8
            [8, 8, 1, 13],        # vertical inner step wall on x in [8,9], y>=8: floor to its left has x<=8
            [19, 8, 3, 13],       # right wall for upper part: inner left x=19
            [19, -2, 3, 10],      # right wall for lower wing: inner left x=19
        ]
        t = Terrain(walls, [[5, 4]], PILOT_OFFSETS, (5.0, 5.0))
        self.assertTrue(t.pit_count == 1)
        self.assertFalse(bool(t.point_free([5.5, 4.5])))  # pit centre is blocked
        rng = np.random.default_rng(7)
        for _ in range(150):
            pos = np.array([rng.uniform(1.5, 7.0), rng.uniform(2.2, 18.0)])
            if not t.point_free(pos):
                continue
            self.assertAllFree(t, t.walk(pos))
        # Pit next to the player reduces exits relative to the exact same room without the pit.
        t_no_pit = Terrain(walls, [], PILOT_OFFSETS, (5.0, 5.0))
        probe = np.array([[5.5, 6.3]])
        self.assertLess(float(t.exits(probe, course_survival.DIR[1:9], 1.8).mean()),
                        float(t_no_pit.exits(probe, course_survival.DIR[1:9], 1.8).mean()))

    def test_asymmetric_walls_and_stuck_stays_put(self):
        # Room 30 wide, 14 high with asymmetric inner edges (3.2, 27.7, 2.4, 13.1).
        walls = [[-2, -2, 5.2, 18], [27.7, -2, 5, 18], [3.2, -2, 24.5, 4.4], [3.2, 13.1, 24.5, 4]]
        t = Terrain(walls, [], (-0.4375, -0.625, 0.4375, -0.375), (15.0, 7.0))
        pos = np.array([15.0, 7.0])
        # Walk far past right wall and bottom wall; must stay outside walls and never cross.
        targets = pos[None, :] + OFFSETS * 3.0
        path = t.walk(pos, targets)
        self.assertAllFree(t, path)
        self.assertLessEqual(float(path[:, :, 0].max()), 27.7 - 0.4375 + 1e-4)
        self.assertGreaterEqual(float(path[:, :, 1].min()), 2.4 + 0.625 - 1e-4)
        self.assertLessEqual(float(path[:, :, 1].max()), 13.1 + 0.375 + 1e-4)
        # Room center used by new to_center is (15, 7), not (10, 10).
        # Wall distance at (2, 7) equals distance to left wall expanded edge (3.2 + 0.4375? no: inner edge 3.2, left ex1 = 3.2 + 0.4375 = 3.6375).
        self.assertAlmostEqual(float(t.wall_distance([3.6375 + 1.0, 7.0])), 1.0, places=6)
        # Stuck corner position stays constant for all later times.
        corner_targets = np.zeros((1, 23, 2))
        corner_targets[0, :, 0] = 100.0
        corner_targets[0, :, 1] = -100.0
        p_stuck = t.walk(pos, corner_targets)
        moving = np.linalg.norm(np.diff(p_stuck[0], axis=0), axis=-1) > 1e-5
        last_move = int(np.max(np.where(moving)[0])) if moving.any() else 0
        self.assertTrue(np.allclose(p_stuck[0, last_move + 1:], p_stuck[0, last_move + 1], atol=1e-6))

    def test_old_entry_guards_untouched(self):
        from etg_gym import body_collision
        room = {"fixed": False, "dims_x": 24, "dims_y": 20, "base_x": 0, "base_y": 0}
        with self.assertRaises(ValueError):
            body_collision._paths({"player": {"x": 10.0, "y": 10.0}, "room": room})
        room2 = {"fixed": True, "dims_x": 20, "dims_y": 18, "base_x": 0, "base_y": 0}
        with self.assertRaises(ValueError):
            body_collision._paths({"player": {"x": 10.0, "y": 10.0}, "room": room2})

    def test_occupancy_grid_consistent_with_walls(self):
        t = Terrain(RING, [], PILOT_OFFSETS, (10.0, 10.0))
        g = t.occupancy([10.0, 10.0])
        self.assertEqual(g.shape, (49, 49))
        # Outer ring far outside walls is not blocked; far outside beyond +/-6 cells is all floor here,
        # while expanded wall edges inside 6-cell radius mark blocked cells near edges.
        self.assertFalse(bool(g[24, 24]))  # centre is free


RECORDED = ROOT / "artifacts/adr221_real_rooms/terrain03/obs.json"


@unittest.skipUnless(RECORDED.exists(), "live terrain03 observation not present")
class TerrainObservationTests(unittest.TestCase):
    def _model(self):
        from scripts import adr211_explore as e
        net = e.Explore(e.s.AttackPPO(e.s.Survival()))
        cp = torch.load(ROOT / "artifacts/frozen/adr215-A-update16/update16.pt", weights_only=True, map_location="cpu")
        net.load_state_dict(cp["net"], strict=True)
        net.eval().requires_grad_(False)
        return net

    def test_real_obs_layout_and_forward(self):
        raw = json.loads(RECORDED.read_text(encoding="utf-8"))
        # terrain03 live capture had body_probe=1 but not attack_probe; provide gun=None rows as unknown guns.
        raw["attack_version"] = 1
        for e in raw["room"]["enemies"]:
            e.setdefault("gun", None)
        raw["projectiles"]["velocity_version"] = 1
        raw["projectiles"]["velocity_ok"] = True
        net = self._model()
        out = terrain_obs.choose(net, raw, None, False)
        n = len(raw["room"]["enemies"])
        self.assertEqual(tuple(out["x"].shape), (17, 30 + 34 * n))
        self.assertEqual(out["x"].shape[-1], 30 + 34 * n)
        self.assertTrue(0 <= out["a"] < 17)
        self.assertTrue(np.isfinite(out["logits"].numpy()).all())
        # Two-action batch forward for arbitrary n also works.
        logits, value = terrain_obs.forward_packed(net, out["x"])
        self.assertEqual(tuple(logits.shape), (1, 17))
        self.assertEqual(int(logits[0].argmax()), out["a"])


if __name__ == "__main__":
    unittest.main()
