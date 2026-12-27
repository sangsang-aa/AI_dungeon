"""Offline only. Synthetic receipts exercise the real serializer and replay checks."""
from contextlib import contextmanager
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from etg_gym.env import TWO_RED_ROSTER
from scripts.adr181_wall_probe import (Recording, WallSession, WALL, XS, coverage, execute,
                                       run, volley)


class Synthetic(Recording):
    def __init__(self, stream, cleanup=None, mutate=None):
        super().__init__(stream)
        self.sock = Mock()
        self.tick = self.reset = self.fire = 0
        self.cleanup, self.mutate = cleanup, mutate
        self.ids = []
        self.mode = 0

    def clear(self, disconnect):
        if self.mode == 2 and self.ids:
            self.cleanup = dict(reset=self.reset, fire=self.fire, ids=self.ids,
                                disconnect=disconnect, removed=len(self.ids), remaining=0)
        self.ids = []
        self.fire = 0
        return self.cleanup

    def send_action(self, **options):
        a = super().send_action(**options)
        if a["reset"]:
            self.clear(False)
            self.reset = self.seq
            self.mode = 2 if a.get("wall_row") else 1 if a.get("single_shot") else 0
        if not self.fire and (a.get("wall_fire") or a.get("course_fire")):
            self.fire = self.seq
            self.born = self.tick+1
            self.ids = [-100*self.fire-i for i in range(27 if self.mode == 2 else 1)]
        return a

    def recv_obs(self):
        self.tick += 1
        t, frame = round(.075*self.tick, 3), 6*self.tick
        enemies = [] if self.mode else [dict(guid=g) for g in TWO_RED_ROSTER]
        items, shots = [], []
        for i, identity in enumerate(self.ids):
            x = 263+(1.5+i*.65 if self.mode == 2 else 11.25)
            y = 23.125-.375*(self.tick-self.born)
            items.append(dict(x=x, y=y, vx=0, vy=-5, radius=.188, course_id=identity))
            q = dict(id=1+i, owner="", scripted=False, local=1, pos=[x, y], nominal=[0, -5],
                     body=[0, -5], box=[[x, y], [.375, .375]])
            if self.mode == 2:
                q["course_id"] = identity
            shots.append(q)
        raw = dict(seq=self.tick, time=t, frame=frame, reset_ok=True, reset_ack_seq=self.reset,
                   last_action_seq=self.seq, player=dict(x=274.25, y=17.125, hp=3, max_hp=3,
                                                        rolling=False, invuln=False),
                   room=dict(all=len(enemies), clear=len(enemies), enemies=enemies, fixed=True,
                             escape_count=0, base_x=263, base_y=6, dims_x=20, dims_y=20),
                   projectiles=dict(count=len(items), enemy=0, items=items[::-1],
                                    velocity_ok=True, velocity_version=1),
                   events=dict(death_count=0, roll=dict(id=0, contact=False, crossed=False,
                                                       matched=False)))
        if self.mode:
            c = dict(version=self.mode, reset=self.reset, fire=self.fire, failed=False)
            if self.mode == 2:
                c.update(frame=6*self.born-1 if self.fire else 0, ids=self.ids.copy(),
                         hits=[], crossings=[], cleanup=self.cleanup)
            else:
                c.update(id=self.ids[0] if self.ids else 0, hit=False, cross=False)
            raw["course"] = c
            current = dict(frame=frame, time=t, mult=1, shots=shots,
                           player=[[274.25, 17.125], [.5, .625]])
            raw["shot_probe"] = dict(current=current, launch=None, crossed=[])
        if self.mutate:
            self.mutate(raw)
        return self.record("recv", raw)


def simulate(folder, mutate=None):
    cleanup = None

    @contextmanager
    def open_session(i):
        nonlocal cleanup
        with (folder / f"wire{i}.jsonl").open("x", encoding="utf8") as stream:
            wire = Synthetic(stream, cleanup, mutate)
            yield wire
            cleanup = wire.clear(True)

    result = run(open_session)
    (folder/"report.json").write_text(json.dumps(dict(source="synthetic", result=result),
                                                indent=2), encoding="utf8")
    return result


class WallTests(unittest.TestCase):
    def test_round_trip(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            summary = simulate(path)
            self.assertEqual(summary, execute(path))
            self.assertEqual(summary["reds"], 2)
            self.assertTrue(summary["single"]["live_at_reset"])
            self.assertEqual(summary["idle"], [1.5, 1.5])
            for key in ("reset", "disconnect"):
                self.assertEqual(summary[key]["speeds"], [5]*27)
                self.assertEqual(summary[key]["min_margin"], .1125)
                self.assertEqual(summary[key]["cleanup"]["disconnect"], key == "disconnect")
            data = (path/"wire1.jsonl").read_text()
            self.assertEqual(data.count('"wall_fire":1'), 4)
            (path/"wire1.jsonl").write_text(data.replace('"wall_fire":1', '"course_fire":1', 1))
            with self.assertRaisesRegex(RuntimeError, "action differs"):
                execute(path)

    def test_commands(self):
        client = Synthetic(StringIO())
        for options in [dict(wall_row=True), dict(WALL, shot_probe=False), dict(WALL, reset=0),
                        dict(WALL, shot_velocity=0), dict(WALL, single_shot=True),
                        dict(WALL, wall_fire=True), dict(WALL, red_shotgun=3),
                        dict(wall_fire=True, roll=1), dict(wall_fire=True, course_fire=True),
                        dict(wall_fire=1), dict(wall_fire=True, move=1)]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                client.send_action(**options)
        client.sock.sendall.assert_not_called()

    def test_wait_then_reset(self):
        def busy(raw):
            raw["player"]["invuln"] = raw["seq"] < 3
        s = WallSession(Synthetic(StringIO(), mutate=busy))
        self.assertEqual(s.start_wall()["reset_ack_seq"], 2)
        self.assertEqual(s.waits, 2)

    def test_no_edge_or_inner_gap(self):
        for xs in (XS[1:], XS[:-1], XS[:5]+XS[6:]):
            with self.assertRaisesRegex(RuntimeError, "open lane"):
                coverage(xs, .4375)

    def test_invalid_volley(self):
        def corrupt(raw):
            if raw["seq"] != 3:
                return
            c, group = raw["course"], raw["projectiles"]
            probe = raw["shot_probe"]["current"]
            q = probe["shots"][0]
            cases = {
                "velocity": lambda: q.update(body=[0, -3]),
                "wrong source": lambda: q.update(owner="enemy"),
                "wrong box": lambda: q.update(box=[q["pos"], [.3, .3]]),
                "moved": lambda: q["box"][0].__setitem__(0, 266),
                "lost edge": lambda: group["items"].pop(),
                "duplicate": lambda: q.update(course_id=c["ids"][1]),
                "id change": lambda: q.update(id=999),
                "wrong id": lambda: group["items"][3].update(course_id=4),
                "refire": lambda: c.update(fire=3),
                "reordered": lambda: c["ids"].reverse(),
                "failed": lambda: c.update(failed=True),
                "injured": lambda: raw["player"].update(hp=2.5),
                "invulnerable": lambda: raw["player"].update(invuln=True),
                "clock": lambda: raw.update(time=.5),
                "frame": lambda: raw.update(frame=12),
                "sequence": lambda: raw.update(seq=5),
                "room": lambda: raw["room"].update(base_y=7),
                "version": lambda: c.update(version=1),
                "timing": lambda: probe.update(mult=.5),
            }
            cases[name]()

        for name in ("velocity", "wrong source", "wrong box", "moved", "lost edge", "duplicate",
                     "id change", "wrong id", "refire", "reordered", "failed", "injured",
                     "invulnerable", "clock", "frame", "sequence", "room", "version", "timing"):
            s = WallSession(Synthetic(StringIO(), mutate=corrupt))
            s.start_wall()
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                volley(s, False)

    def test_cleanup(self):
        def corrupt(raw):
            c = raw.get("course", {})
            proof = c.get("cleanup")
            if proof and proof["disconnect"] == disconnect:
                if residual:
                    raw["projectiles"]["count"] = 1
                else:
                    c["cleanup"] = dict(proof, remaining=1)
        for disconnect in (True, False):
            for residual in (True, False):
                with self.subTest(disconnect=disconnect, residual=residual), TemporaryDirectory() as folder:
                    with self.assertRaises(RuntimeError):
                        simulate(Path(folder), corrupt)
