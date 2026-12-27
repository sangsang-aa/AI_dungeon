"""Stationary fixture from ADR-181 plus deterministic movement and collision receipts."""
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts.adr182_routes import ORDER, RouteSession, action, replay, run, track, trial
from tests.test_adr181_wall_probe import Synthetic

XS = tuple(round((1.5+.65*i)*16)/16 for i in range(27))


class Routes(Synthetic):
    def __init__(self, stream, edit=None, allow_walk=False, matched=True, protected=True):
        super().__init__(stream, mutate=self.physics)
        self.edit, self.allow_walk, self.matched, self.protected = edit, allow_walk, matched, protected
        self.y = 17.125
        self.hit = False

    def clear(self, disconnect):
        proof = super().clear(disconnect)
        if self.hit:
            proof["removed"] -= 1
        self.y, self.launch, self.hit, self.cross = 17.125, None, False, False
        return proof

    def send_action(self, **kwargs):
        a = super().send_action(**kwargs)
        self.move = a["move"]
        if a["roll"]:
            self.launch = deepcopy(self.current)
            self.launch.update(frame=self.launch["frame"]+1, incoming=[16] if self.matched else [])
            self.start = self.tick
        return a

    def physics(self, raw):
        if self.mode != 2:
            return
        q, p, c, g = raw["shot_probe"], raw["player"], raw["course"], raw["projectiles"]
        self.current = b = q["current"]
        for x, shot, s in zip(XS, b["shots"], reversed(g["items"])):
            shot["box"][0][0] = x+263
        if not self.ids:
            return
        if self.launch:
            age = self.tick-self.start
            self.y = 17.125+min(5.5, age*.72)
            p.update(rolling=age<8, invuln=age<5)
            q["launch"] = self.launch if age == 1 else None
        else:
            self.y += {0:0, 1:.525, 5:-.525}[self.move]
        b["player"][0][1] = p["y"] = self.y
        gap = b["shots"][15]["box"][0][1]-self.y
        if gap <= .5:
            if self.launch:
                self.cross = self.protected
            elif not self.allow_walk:
                self.hit = True
        if self.hit:
            c["hits"] = [self.ids[15]]
            p.update(hp=2.5, invuln=True)
            b["shots"].pop(15)
            g["items"].pop(11)
            g["count"] -= 1
        if self.cross:
            c["crossings"] = [self.ids[15]]
            q["crossed"] = [16]
        raw["events"]["roll"].update(id=int(bool(self.launch)), vulnerable=bool(self.launch),
                threats=int(bool(self.launch) and self.matched), crossed=self.cross,
                matched=self.cross and self.matched)
        if self.edit:
            self.edit(raw)


def simulate(folder):
    path = folder / "wire.jsonl"
    with path.open("x", encoding="utf8") as stream:
        result = run(Routes(stream), XS)
    data = dict(source="synthetic", result=result, sha256=sha256(path.read_bytes()).hexdigest())
    (folder/"report.json").write_text(json.dumps(data, indent=2), encoding="utf8")
    return result


class RouteTests(unittest.TestCase):
    def test_record_and_replay(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            result = simulate(path)
            self.assertEqual(result, replay(path/"wire.jsonl", XS))
            self.assertEqual(result["decision"], "repeatable_roll")
            self.assertEqual(result["verified_clean"], dict(direct=0, wait=0, roll=3))
            self.assertEqual(tuple(r["mode"] for r in result["rows"]), ORDER)
            for row in result["rows"]:
                self.assertIn("line", row["events"])
                if row["mode"] == "roll":
                    self.assertGreater(row["last"], row["events"]["land"]+2)
                else:
                    self.assertEqual(row["end"], "arrived_hurt")
            self.assertEqual(result["reds"], 2)

    def test_walking_counterexample(self):
        result = run(Routes(StringIO(), allow_walk=True), XS)
        self.assertEqual(result["decision"], "walking_counterexample")

    def test_restart_checks_cleanup_and_only_runs_remaining_routes(self):
        rows = run(Routes(StringIO()), XS)["rows"][:2]
        proof = dict(reset=45, fire=46, disconnect=True, ids=list(range(27)), removed=27, remaining=0)
        prior = dict(rows=rows, base=(263, 6), cleanup=proof, actions=57, waits=4,
                     max_dt=.079, sha256="synthetic")
        with self.assertRaisesRegex(RuntimeError, "missing prior cleanup"):
            run(Routes(StringIO()), XS, prior)
        stream = StringIO()
        client = Routes(stream)
        client.cleanup = proof
        result = run(client, XS, prior)
        self.assertEqual(stream.getvalue().count('"wall_fire":1'), 7)
        self.assertEqual([v["mode"] for v in result["rows"]], list(ORDER))
        self.assertEqual(result["interrupted"], ["roll"])

    def test_protection_and_prediction_are_distinct(self):
        row, _ = trial(RouteSession(Routes(StringIO(), matched=False)), "roll", XS, None)
        self.assertFalse(row["matched"])
        self.assertTrue(row["verified_clean"])
        row, _ = trial(RouteSession(Routes(StringIO(), protected=False)), "roll", XS, None)
        self.assertEqual(row["end"], "arrived_clean")
        self.assertFalse(row["verified_clean"])

    def test_same_decision_point(self):
        for gap in [2.51, 2.5, 2.125]:
            wait = action("wait", gap, 11.125, False, False)
            roll = action("roll", gap, 11.125, False, False)
            self.assertEqual(wait[0], roll[0])
            self.assertEqual(roll[1], int(gap <= 2.5))
        self.assertEqual(action("roll", .2, 12, True, True), (1,0))
        with self.assertRaises(RuntimeError):
            action("roll", .2, 11.125, False, False)

    def test_only_accept_complete_exit_after_landing_near_lower_bound(self):
        client = Routes(StringIO())
        s = RouteSession(client)
        s.start_wall()
        first = s.step(wall_fire=True)
        raw = deepcopy(first)
        raw["time"] += 3.05
        raw["course"]["crossings"] = [client.ids[15]]
        raw["projectiles"].update(count=0, items=[])
        raw["shot_probe"]["current"]["shots"] = []
        events = dict(protected=10, line=11, land=18)
        args = first, XS, list(range(1,28)), [17.125]*27, False
        for bad in ("early", "no_land", "partial", "probe"):
            packet, e = deepcopy(raw), events.copy()
            if bad == "early":
                packet["time"] -= .5
            elif bad == "no_land":
                del e["land"]
            elif bad == "partial":
                packet["projectiles"]["count"] = 26
            else:
                packet["shot_probe"]["current"]["shots"] = [{}]
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                track(packet, *args, e)
        self.assertEqual(track(raw, *args, events), (None, False))
        with self.assertRaisesRegex(RuntimeError, "reappeared"):
            track(first, *args, events)

    def test_bad_packets(self):
        def corrupt(raw):
            c, p = raw["course"], raw["player"]
            probe, r = raw["shot_probe"], raw["events"]["roll"]
            if raw["seq"] == 4:
                callbacks = {
                    "edge": lambda: raw["projectiles"]["items"].pop(),
                    "shock": lambda: p.update(invuln=True),
                    "death": lambda: raw["events"].update(death_count=1),
                    "clock": lambda: raw.update(time=.55),
                    "refire": lambda: c.update(fire=3),
                    "roll": lambda: r.update(id=1),
                    "probe": lambda: probe["current"]["shots"][2].update(id=1234),
                }
                if case in callbacks:
                    callbacks[case]()
            if c["hits"] and case == "source":
                c["hits"] = [c["ids"][0]]
            if c["hits"] and case == "hp":
                p["hp"] = 3
            if c["crossings"] and case == "other":
                probe["crossed"] = [17]
            if c["crossings"] and case == "matched":
                r["matched"] = False
            if c["crossings"] and case == "contact":
                r["contact"] = True
            if c["crossings"] and case == "stale_launch":
                probe["launch"] = {"frame":1}

        for case in ("edge", "shock", "death", "clock", "refire", "roll", "probe",
                     "source", "hp", "other", "matched", "contact", "stale_launch"):
            mode = "direct" if case in ("hp", "source") else "roll"
            with self.subTest(case=case), self.assertRaises(RuntimeError):
                trial(RouteSession(Routes(StringIO(), edit=corrupt)), mode, XS, None)
