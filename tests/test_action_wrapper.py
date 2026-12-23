"""ADR-039 roll-only fallback tests (8 cases).

Run: .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
No game, no TCP, no pytest needed.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from typing import Any

import gymnasium as gym

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.wrappers import (  # noqa: E402
    DIR8_VECTORS,
    DemoAActionWrapper,
    _dominant_dir8,
    _safe_roll_dir8,
)


def make_raw(px: float, py: float, *, base: tuple[int, int] = (0, 0),
             dims: tuple[int, int] = (20, 20), walls: list[list[int]] | None = None
             ) -> dict[str, Any]:
    """Build a minimal C#-v2-shaped observation for pure wrapper tests."""
    return {
        "player": {"x": px, "y": py},
        "room": {
            "base_x": base[0], "base_y": base[1],
            "dims_x": dims[0], "dims_y": dims[1],
            "walls": walls if walls is not None else [],
        },
    }


class StubEnv(gym.Env):
    """Minimal gym env: only reset() is needed for wrapper reset tests."""

    def __init__(self, raw: dict[str, Any] | None = None) -> None:
        super().__init__()
        self._raw = raw
        self.reset_calls = 0

    @property
    def last_raw_obs(self) -> dict[str, Any] | None:
        return self._raw

    def reset(self, **kwargs: Any):
        self.reset_calls += 1
        return None, {}

    def step(self, action):
        self.last_action = list(action)
        return None, 0.0, False, False, {}


class SafeRollFallbackTests(unittest.TestCase):
    def test_01_right_wall_roll_only_not_right(self) -> None:
        # Player pinned to right wall; dominant direction is left (7), never 3.
        raw = make_raw(19.0, 10.0, walls=[[20, y] for y in range(-2, 23)])
        out = _safe_roll_dir8(raw, 0)
        self.assertNotEqual(out, 3)
        self.assertEqual(out, 7)

    def test_02_left_wall_roll_only_not_left(self) -> None:
        raw = make_raw(1.0, 10.0, walls=[[-1, y] for y in range(-2, 23)])
        out = _safe_roll_dir8(raw, 0)
        self.assertNotEqual(out, 7)
        self.assertEqual(out, 3)

    def test_03_top_wall_roll_only_not_up(self) -> None:
        raw = make_raw(10.0, 19.0, walls=[[x, 20] for x in range(-2, 23)])
        out = _safe_roll_dir8(raw, 0)
        self.assertNotEqual(out, 1)
        self.assertEqual(out, 5)

    def test_04_bottom_wall_roll_only_not_down(self) -> None:
        raw = make_raw(10.0, 1.0, walls=[[x, -1] for x in range(-2, 23)])
        out = _safe_roll_dir8(raw, 0)
        self.assertNotEqual(out, 5)
        self.assertEqual(out, 1)

    def test_05_room_center_uses_last_nonzero_move(self) -> None:
        raw = make_raw(10.0, 10.0)  # exact centre -> zero vector
        self.assertEqual(_safe_roll_dir8(raw, 6), 6)
        self.assertEqual(_safe_roll_dir8(raw, 0), 3)

    def test_06_no_obs_uses_last_nonzero_move(self) -> None:
        self.assertEqual(_safe_roll_dir8(None, 8), 8)
        self.assertEqual(_safe_roll_dir8({}, 0), 3)

    def test_07_reset_clears_last_nonzero_move_and_action_uses_safe_dir(self) -> None:
        stub = StubEnv(make_raw(19.0, 10.0, walls=[[20, y] for y in range(-2, 23)]))
        wrapper = DemoAActionWrapper(stub)  # type: ignore[arg-type]

        wrapper.action([6, 0])  # update last_nonzero_move via non-roll action
        self.assertEqual(wrapper._last_nonzero_move, 6)

        out = wrapper.action([0, 1])
        self.assertEqual(out.tolist(), [7, 0, 0, 1, 0, 0])  # centre-directed left

        wrapper.reset()
        self.assertEqual(wrapper._last_nonzero_move, 0)
        self.assertEqual(stub.reset_calls, 1)
        # After reset with no remembered move, right wall should still avoid 3.
        self.assertNotEqual(wrapper.action([0, 1])[0], 3)

    def test_08_train_eval_share_same_wrapper_chain(self) -> None:
        """ADR-039: fallback must be environment semantics, not eval-only."""
        scripts = ROOT / "scripts"
        train = (scripts / "train_ppo.py").read_text(encoding="utf-8")
        eval_ = (scripts / "eval_ppo.py").read_text(encoding="utf-8")
        # ADR-053/060: eval_ppo may pass roll_enabled=...; the base env must
        # still be wrapped before telemetry so additive info fields are
        # recorded. ADR-060 inserts an optional WallEscapeActionWrapper
        # between Telemetry and DemoA (default off), so both chains are legal.
        pattern = re.compile(
            r"TelemetryWrapper\s*\(\s*(?:WallEscapeActionWrapper\s*\(\s*)?"
            r"DemoAActionWrapper\s*\(\s*base\b"
        )
        self.assertIsNotNone(pattern.search(train), "train_ppo.py wrapper chain changed")
        self.assertIsNotNone(pattern.search(eval_), "eval_ppo.py wrapper chain changed")

    def test_09_dominant_dir8_frozen_mapping(self) -> None:
        expected = {
            (0.0, 1.0): 1, (1.0, 1.0): 2, (1.0, 0.0): 3,
            (1.0, -1.0): 4, (0.0, -1.0): 5, (-1.0, -1.0): 6,
            (-1.0, 0.0): 7, (-1.0, 1.0): 8,
        }
        for (dx, dy), direction in expected.items():
            self.assertEqual(_dominant_dir8(dx, dy), direction)
            self.assertIn(direction, DIR8_VECTORS)
        self.assertEqual(_dominant_dir8(0.0, 0.0), 0)

    def test_10_eval_default_out_is_unique(self) -> None:
        """ADR-041 follow-up: default output must not overwrite evidence."""
        sys.path.insert(0, str(ROOT / "scripts"))
        from eval_ppo import default_out_path
        p = default_out_path(Path("ckpt_1501789.zip"), "20261130_204826")
        self.assertEqual(p.name, "s3_eval_ckpt_1501789_20261130_204826.json")
        self.assertNotIn("500k", p.name)
        # 同一 ckpt 不同时间戳必须不同
        p2 = default_out_path(Path("ckpt_1501789.zip"), "20261130_204900")
        self.assertNotEqual(p, p2)
        # 源码里不能残留固定证据默认值
        src = (ROOT / "scripts" / "eval_ppo.py").read_text(encoding="utf-8")
        self.assertNotIn('default=ROOT / "artifacts" / "ppo" / "s3_eval_500k.json"', src)

    def test_11_roll_off_suppresses_delivered_roll(self) -> None:
        """ADR-053: policy roll is ignored while the action space stays [9,2]."""
        stub = StubEnv(make_raw(10.0, 10.0))
        wrapper = DemoAActionWrapper(stub, roll_enabled=False)  # type: ignore[arg-type]
        self.assertEqual(wrapper.action_space.nvec.tolist(), [9, 2])
        self.assertEqual(wrapper.action([5, 1]).tolist(), [5, 0, 0, 0, 0, 0])

    def test_12_roll_off_does_not_inject_move_fallback(self) -> None:
        stub = StubEnv(make_raw(19.0, 10.0, walls=[[20, y] for y in range(-2, 23)]))
        wrapper = DemoAActionWrapper(stub, roll_enabled=False)  # type: ignore[arg-type]
        self.assertEqual(wrapper.action([0, 1]).tolist(), [0, 0, 0, 0, 0, 0])

    def test_13_roll_on_default_unchanged(self) -> None:
        stub = StubEnv(make_raw(19.0, 10.0, walls=[[20, y] for y in range(-2, 23)]))
        wrapper = DemoAActionWrapper(stub)  # type: ignore[arg-type]
        self.assertEqual(wrapper.action([0, 1]).tolist(), [7, 0, 0, 1, 0, 0])

    def test_14_step_exposes_requested_vs_effective_roll(self) -> None:
        stub = StubEnv(make_raw(10.0, 10.0))
        wrapper = DemoAActionWrapper(stub, roll_enabled=False)  # type: ignore[arg-type]
        _, _, _, _, info = wrapper.step([5, 1])
        self.assertEqual(info["requested_roll"], 1)
        self.assertEqual(info["effective_roll"], 0)
        self.assertTrue(info["roll_disabled"])
        self.assertEqual(stub.last_action, [5, 0, 0, 0, 0, 0])

    # -- ADR-055: structural move-only [9,1] policy -----------------------
    def test_15_move_only_action_space_is_9_by_1(self) -> None:
        stub = StubEnv(make_raw(10.0, 10.0))
        wrapper = DemoAActionWrapper(stub, move_only=True)  # type: ignore[arg-type]
        self.assertEqual(wrapper.action_space.nvec.tolist(), [9, 1])
        self.assertTrue(wrapper.move_only)
        self.assertFalse(wrapper.roll_enabled)

    def test_16_move_only_maps_to_6d_with_zero_roll(self) -> None:
        stub = StubEnv(make_raw(10.0, 10.0))
        wrapper = DemoAActionWrapper(stub, move_only=True)  # type: ignore[arg-type]
        self.assertEqual(wrapper.action([5, 0]).tolist(), [5, 0, 0, 0, 0, 0])
        self.assertEqual(wrapper.action([0, 0]).tolist(), [0, 0, 0, 0, 0, 0])

    def test_17_move_only_rejects_roll_dimension_value(self) -> None:
        stub = StubEnv(make_raw(10.0, 10.0))
        wrapper = DemoAActionWrapper(stub, move_only=True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            wrapper.action([5, 1])  # nvec=1 cannot represent roll=1

    def test_18_move_only_step_info_and_no_fallback(self) -> None:
        stub = StubEnv(make_raw(19.0, 10.0, walls=[[20, y] for y in range(-2, 23)]))
        wrapper = DemoAActionWrapper(stub, move_only=True)  # type: ignore[arg-type]
        _, _, _, _, info = wrapper.step([0, 0])
        self.assertTrue(info["move_only"])
        self.assertTrue(info["roll_disabled"])
        self.assertEqual(info["requested_roll"], 0)
        self.assertEqual(info["effective_roll"], 0)
        # no roll => no injected movement direction even next to a wall
        self.assertEqual(stub.last_action, [0, 0, 0, 0, 0, 0])


class RollDirectionTests(unittest.TestCase):
    def setUp(self):
        self.raw = make_raw(10., 10.)
        self.base = StubEnv(self.raw)
        self.wrapper = DemoAActionWrapper(self.base)

    def send(self, pair, rolling, expected, locked):
        self.raw["player"]["rolling"] = rolling
        info = self.wrapper.step(pair)[-1]
        self.assertEqual(self.base.last_action, [expected, 0, 0, pair[1], 0, 0])
        self.assertEqual(info["effective_move"], expected)
        self.assertIs(info["roll_direction_locked"], locked)
        self.assertEqual(info["requested_roll"], pair[1])
        self.assertEqual(info["effective_roll"], pair[1])

    def test_all_directions_survive_stop_reverse_release_and_repress(self):
        for d in range(1, 9):
            opposite = (d + 3) % 8 + 1
            self.send([d, 1], True, d, False)
            self.send([0, 1], True, d, True)
            self.send([opposite, 0], True, d, True)
            self.send([opposite, 1], True, d, True)
            self.send([0, 0], False, d, True)
            self.send([opposite, 0], False, opposite, False)

    def test_fallback_is_latched_and_reset_discards_it(self):
        self.send([6, 0], False, 6, False)
        self.send([0, 1], True, 6, False)
        self.raw["player"]["x"] = 19.
        self.send([0, 1], True, 6, True)
        self.wrapper.reset()
        self.send([0, 0], False, 0, False)

    def test_failed_roll_does_not_lock(self):
        self.send([3, 1], False, 3, False)
        self.send([7, 0], False, 7, False)

    def test_disabled_modes_keep_original_actions_and_info(self):
        self.raw["player"]["rolling"] = True
        for move_only in (False, True):
            wrapper = DemoAActionWrapper(self.base, move_only=move_only, roll_enabled=False)
            wrapper.step([3, int(not move_only)])
            info = wrapper.step([7, 0])[-1]
            self.assertEqual(self.base.last_action, [7, 0, 0, 0, 0, 0])
            self.assertNotIn("roll_direction_locked", info)
            self.assertNotIn("effective_move", info)


if __name__ == "__main__":
    unittest.main()
