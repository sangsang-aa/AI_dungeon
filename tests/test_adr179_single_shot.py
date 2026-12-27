import json
import unittest
from unittest.mock import Mock, patch

from etg_gym.env import TWO_RED_ROSTER
from etg_gym.course_ipc import CourseClient
from scripts.adr179_single_shot import Session, run, validate


class Fake(CourseClient):
    """100 ms per receipt. Two wait frames after damage, six rolling frames."""
    def __init__(self):
        super().__init__()
        self.sock = Mock()
        self.tick = self.invuln = 0
        self.reset = self.fire = self.launch = 0
        self.red = False

    def send_action(self, **kwargs):
        a = super().send_action(**kwargs)
        if a["reset"]:
            self.reset = self.seq
            self.fire = self.launch = 0
            self.red = a.get("red_shotgun") == 3
        if a.get("course_fire") and not self.fire:
            self.fire = self.seq
        if a["roll"]:
            self.launch = self.tick + 1
        return a

    def recv_obs(self):
        self.tick += 1
        age = self.seq - self.fire
        hit = bool(self.fire and not self.launch and age >= 11)
        if hit:
            self.invuln = 3
        cross = bool(self.launch and self.tick >= self.launch + 1)
        rolling = bool(self.launch and self.tick < self.launch + 6)
        invuln = self.invuln > 0
        self.invuln = max(0, self.invuln - 1)
        items = [dict(x=0, y=6-age*.5, vx=0, vy=-5, course_id=self.fire)] if self.fire and not hit else []
        enemies = [dict(guid=g) for g in TWO_RED_ROSTER] if self.red else []
        raw = dict(seq=self.tick, time=self.tick/10, last_action_seq=self.seq,
                   reset_ack_seq=self.reset, reset_ok=True,
                   player=dict(x=0, y=5 if cross else 0, hp=2.5 if hit else 3, max_hp=3,
                               rolling=rolling, invuln=invuln),
                   room=dict(fixed=True, escape_count=0, dims_x=20, dims_y=20,
                             all=len(enemies), clear=len(enemies), enemies=enemies),
                   projectiles=dict(velocity_version=1, velocity_ok=True, count=len(items),
                                    enemy=0, items=items),
                   events=dict(roll=dict(id=int(bool(self.launch)), contact=False, matched=cross,
                                         crossed=cross, threats=1, vulnerable=True)))
        if not self.red:
            raw["course"] = dict(version=1, reset=self.reset, id=self.fire, fire=self.fire,
                                 failed=False, hit=hit, cross=cross)
            shots = [dict(id=1, owner="", scripted=False)] if items else []
            raw["shot_probe"] = dict(current=dict(shots=shots), crossed=[1] if cross else [],
                                     launch=dict(incoming=[1]) if self.launch == self.tick else None)
        return raw


class CourseTests(unittest.TestCase):
    def test_legacy_payload(self):
        client = CourseClient()
        client.sock = Mock()
        with patch("etg_gym.ipc.time.time", return_value=1):
            client.send_action(reset=1, red_shotgun=3, shot_velocity=1)
        client.sock.sendall.assert_called_once_with(
            b'{"seq":1,"move":0,"aim":0,"shoot":0,"roll":0,"reload":0,"interact":0,'
            b'"reset":1,"client_time":1000,"red_shotgun":3,"shot_velocity":1}\n')

    def test_protocol(self):
        client = CourseClient()
        client.sock = Mock()
        for kwargs in [dict(single_shot=True), dict(single_shot=True, reset=1),
                       dict(course_fire=True, reset=1), dict(course_fire=True, human=1),
                       dict(course_fire=True, roll=1), dict(course_fire=True, move=1),
                       dict(single_shot=True, reset=1, shot_velocity=1, red_shotgun=0)]:
            with self.assertRaises(ValueError):
                client.send_action(**kwargs)
        client.sock.sendall.assert_not_called()
        client.send_action(reset=1, single_shot=True, shot_velocity=1)
        client.send_action(course_fire=True)
        sent = [json.loads(call.args[0]) for call in client.sock.sendall.call_args_list]
        self.assertEqual([sent[0]["single_shot"], sent[1]["course_fire"]], [1, 1])

    def test_complete(self):
        result = run(Fake())
        self.assertEqual(result["restored"], 2)
        self.assertEqual(result["waits"], 2)
        self.assertTrue(result["roll"]["matched"])
        self.assertEqual(result["hit"]["hp"], 2.5)

    def test_rolling_reset(self):
        client = Fake()
        client.launch = 1
        client.tick = 1
        session = Session(client)
        original = client.recv_obs

        def busy():
            raw = original()
            raw["player"]["rolling"] = client.tick < 4
            return raw

        client.recv_obs = busy
        self.assertEqual(session.start()["reset_ack_seq"], 2)
        self.assertEqual(session.waits, 2)

    def test_room_and_shot(self):
        session = Session(Fake())
        raw = session.start()
        del raw["room"]["enemies"]
        with self.assertRaises(KeyError):
            validate(raw, 1)
        raw = session.step(course_fire=True)
        for field in ["vy", "course_id"]:
            with self.assertRaises(RuntimeError):
                session_shot = json.loads(json.dumps(raw))
                session_shot["projectiles"]["items"][0][field] = 999
                validate(session_shot, 1)

    def test_corrupted_receipts(self):
        for scenario in ("clock", "ack", "seq", "replacement", "no_damage", "wrong_cross",
                         "roster", "old_shot", "wrong_speed", "fake_landing", "missing_shot"):
            client = Fake()
            original = client.recv_obs

            def corrupt():
                raw = original()
                if scenario in ("clock", "ack", "seq") and client.tick == 3:
                    raw[dict(clock="time", ack="last_action_seq", seq="seq")[scenario]] += 1
                if scenario == "replacement" and client.seq == 3:
                    raw["course"]["fire"] = 3
                if scenario == "no_damage":
                    raw["player"]["hp"] = 3
                if scenario == "wrong_cross":
                    raw["events"]["roll"]["matched"] = False
                if scenario == "roster" and client.red:
                    raw["room"]["enemies"][0]["guid"] = "other"
                if scenario == "old_shot" and client.reset > 1 and not client.red:
                    raw["course"]["id"] = 1
                if scenario == "wrong_speed" and raw["projectiles"]["items"]:
                    raw["projectiles"]["items"][0]["y"] *= .7
                if scenario == "fake_landing":
                    raw["player"]["y"] = 0
                if scenario == "missing_shot" and client.seq == 3:
                    raw["projectiles"].update(count=0, items=[])
                    raw["shot_probe"]["current"]["shots"] = []
                return raw

            client.recv_obs = corrupt
            with self.subTest(scenario=scenario), self.assertRaises(RuntimeError):
                run(client)
