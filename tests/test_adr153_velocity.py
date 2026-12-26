import unittest
from unittest.mock import Mock

from etg_gym.ipc import EtgClient, check_shot_velocity
from etg_gym.roll_env import Wire, make_roll_env
from scripts.adr153_velocity import check_samples, virtual_wire
from collections import Counter


class VelocityTests(unittest.TestCase):
    def test_reset_negotiation(self):
        client = EtgClient()
        client.sock = Mock()
        for version in (0, 1):
            request = client.send_action(reset=1, shot_velocity=version)
            self.assertEqual(request.get("shot_velocity"), version or None)
            self.assertNotIn("shot_probe", request)
            self.assertNotIn("shot_velocity", client.send_action())
        for invalid in (-1, True, 1., 2, "1"):
            with self.assertRaises(ValueError):
                make_roll_env(shot_velocity=invalid)
            with self.assertRaises(ValueError):
                client.send_action(reset=1, shot_velocity=invalid)
        with self.assertRaises(ValueError):
            client.send_action(shot_velocity=1)

    def test_version_and_status_required(self):
        check_shot_velocity({}, 0)
        good = dict(velocity_version=1, velocity_ok=True)
        check_shot_velocity(dict(projectiles=good), 1)
        with self.assertRaises(RuntimeError):
            check_shot_velocity(dict(projectiles=good), 0)
        for shots in ({}, dict(velocity_version=1), dict(good, velocity_ok=False),
                      dict(good, velocity_version=True), dict(good, velocity_ok=1),
                      dict(good, velocity_version=2)):
            with self.assertRaises(RuntimeError):
                check_shot_velocity(dict(projectiles=shots), 1)

    def test_old_server_rejected_before_packing(self):
        client = Mock(seq=1)
        client.send_action.return_value = dict(seq=1)
        client.recv_obs.return_value = dict(reset_ack_seq=1, last_action_seq=1, reset_ok=True)
        env = make_roll_env(client, shot_velocity=1)
        try:
            with self.assertRaisesRegex(RuntimeError, "Invalid projectile velocity"):
                env.reset()
            self.assertEqual(client.send_action.call_args.kwargs["shot_velocity"], 1)
            self.assertFalse(env.active)
        finally:
            env.close()

    def test_wire_version_mismatch(self):
        client = EtgClient()
        client.sock = Mock()
        request = client.send_action(reset=1, shot_velocity=1)
        events = [dict(kind="send", request=request)]
        with self.assertRaisesRegex(ValueError, "Command mismatch"):
            Wire(events).send_action(move=0, roll=0, reset=1)
        Wire(events).send_action(move=0, roll=0, reset=1, shot_velocity=1)

    def test_mixed_same_nominal_and_launch_only(self):
        s = dict(id=1, scripted=False, local=1, nominal=[8., 0.], pos=[0., 1.],
                 box=[[-4., 0.], [1., 1.]])
        t = dict(s, id=2, scripted=True, script=dict(
            v=[0., 0.], speed=5., scale=1, manual=False, disabled=False))
        items = [dict(x=0., y=1., vx=8., vy=0.) for _ in range(2)]
        launch = dict(mult=1, player=[[0., 0.], [1., 1.]], shots=[s, t], incoming=[1, 2])
        probe = dict(current=dict(frame=1, mult=1, shots=[s, t]), launch=launch, crossed=[2])
        raw = dict(frame=1, shot_probe=probe, projectiles=dict(items=items),
                   events=dict(roll=dict(threats=2, matched=True)))
        virtual_wire([dict(kind="recv", raw=raw)])
        self.assertEqual([x["vx"] for x in items], [8., 5.])
        self.assertEqual(launch["incoming"], [1])
        self.assertFalse(raw["events"]["roll"]["matched"])
        check_samples(raw, Counter())
        items[1]["vx"] = 8.
        with self.assertRaises(AssertionError):
            check_samples(raw, Counter())
