import unittest
from unittest.mock import Mock

import numpy as np

from etg_gym.ipc import EtgClient
from scripts.adr152_probe import ProbeClient, verify_wire
from scripts.adr152_audit import RED_SHOTGUN_GUID, candidate, entry_time, incoming, rolls, threats, tracks, window_clean


PLAYER = [[0., 0.], [1., 1.]]


def shot():
    return dict(id=4, owner="test", local=1., scripted=True, nominal=[8., 0.],
                box=[[-4., 0.], [1., 1.]], script=dict(
                    manual=False, disabled=False, scale=1., speed=5., v=[0., 0.]))


def exchange(client):
    client.sock = Mock()
    return [dict(kind="send", request=client.send_action(reset=r, move=0, roll=0))
            for r in (1, 0)]


def row(t, rolling=False):
    event = dict(id=1, vulnerable=True, crossed=True, contact=False, threats=1, matched=True)
    return dict(raw=dict(time=t, frame=round(t*60), player=dict(rolling=rolling, invuln=True),
                         events=dict(roll=event), shot_probe=dict(launch=None, crossed=[4])),
                action=[1, 0], terminated=False, info=dict(damage_taken=0., effective_dodge=False,
                                                         roll_settlements=[]))


class ProbeTests(unittest.TestCase):
    def test_opt_in_reset_only(self):
        for client, enabled in ((EtgClient(), False), (ProbeClient(), True)):
            events = exchange(client)
            self.assertEqual(events[0]["request"].get("shot_probe"), 1 if enabled else None)
            self.assertNotIn("shot_probe", events[1]["request"])
            wire = verify_wire(events, enabled)
            for r in (1, 0):
                wire.send_action(reset=r, move=0, roll=0)
            wire.finish()
        with self.assertRaises(ValueError):
            EtgClient().send_action(shot_probe=True)

    def test_reject_wrong_mode_and_leak(self):
        for client, enabled in ((EtgClient(), True), (ProbeClient(), False)):
            with self.assertRaises(AssertionError):
                verify_wire(exchange(client), enabled)
        events = exchange(ProbeClient())
        events[1]["request"]["shot_probe"] = 1
        with self.assertRaises(AssertionError):
            verify_wire(events, True)

    def test_velocity_sources(self):
        s = shot()
        np.testing.assert_array_equal(candidate(s), [5., 0.])
        s["script"]["v"] = [3., 4.]
        np.testing.assert_array_equal(candidate(s), [3., 4.])
        s.update(scripted=False, script=None, body=[0., 0.])
        np.testing.assert_array_equal(candidate(s), [8., 0.])

    def test_unsupported_shots(self):
        for fields in (dict(local=.5), dict(script=None), dict(nominal=[0., 0.])):
            with self.assertRaises(ValueError):
                candidate({**shot(), **fields})
        for fields in (dict(scale=2.), dict(manual=True), dict(disabled=True),
                       dict(v=[np.nan, 0.]), dict(speed=None), dict(speed=-1.)):
            s = shot()
            s["script"].update(fields)
            with self.assertRaises(ValueError):
                candidate(s)

    def test_stationary_box_boundary(self):
        v = np.array([5., 0.])
        box = [[-3., 1.], [1., 1.]]
        self.assertTrue(incoming(PLAYER, box, v))
        self.assertFalse(incoming(PLAYER, box, -v))
        self.assertFalse(incoming(PLAYER, box, v*0))
        box[0][1] += .001
        self.assertIsNone(entry_time(PLAYER, box, v))
        box = shot()["box"]
        self.assertEqual(entry_time(PLAYER, box, v), .6)
        self.assertFalse(incoming(PLAYER, box, v))

    def test_duplicate_launch_ids(self):
        with self.assertRaises(AssertionError):
            threats(dict(player=PLAYER, shots=[shot(), shot()], mult=1.), candidate)

    def test_position_and_box_have_separate_errors(self):
        rows = []
        for i in range(2):
            s = shot()
            x = -4. + i*.5
            s.update(owner=RED_SHOTGUN_GUID, body=[5., 0.], pos=[x, 0.])
            s["box"][0][0] = x + i*.02
            frame = dict(time=i*.1, frame=i, mult=1., player=PLAYER, shots=[s])
            item = dict(vx=8., vy=0., x=x, y=0.)
            rows.append(dict(raw=dict(frame=i, time=i*.1, projectiles=dict(items=[item]),
                                      shot_probe=dict(current=frame))))
        result = tracks(rows)
        self.assertAlmostEqual(result["errors"]["red_first_1"]["candidate"]["p50"], 0.)
        self.assertAlmostEqual(result["box_errors"]["red_first_1"]["candidate"]["p50"], .02)
        frame["shots"][0]["owner"] = "changed"
        with self.assertRaises(AssertionError):
            tracks(rows)

    def test_crossed_outside_stationary_window(self):
        rows = [row(0.), row(.1, True), row(.6), row(.8)]
        rows[1]["info"]["roll_started"] = True
        rows[1]["action"] = [1, 1]
        rows[1]["raw"]["shot_probe"]["launch"] = dict(
            frame=2, mult=1., player=PLAYER, shots=[shot()], incoming=[4])
        rows[-1]["info"].update(effective_dodge=True, roll_settlements=[dict(roll_id=1)])
        result = rolls(rows)
        self.assertEqual(result["stats"]["crossed"], 1)
        self.assertEqual(result["stats"]["old_effective"], 1)
        self.assertEqual(result["stats"]["trial_effective"], 0)
        self.assertEqual(result["events"][0]["changed_hits"][0]["old_s"], .375)
        rows[1]["raw"]["shot_probe"]["crossed"] = [7]
        with self.assertRaises(AssertionError):
            rolls(rows)

    def test_landing_inclusive_and_overlap(self):
        rows = [row(.1, True), row(.6), row(.79, True), row(.8, True)]
        self.assertTrue(window_clean(rows, 0, 2))
        self.assertFalse(window_clean(rows[:-1], 0, 2))
        self.assertFalse(window_clean(rows, 0, 1))
        rows[-1]["info"]["damage_taken"] = .5
        self.assertFalse(window_clean(rows, 0, 2))
        rows[-1]["info"]["damage_taken"] = 0.
        rows[-1]["raw"]["events"]["roll"]["contact"] = True
        self.assertFalse(window_clean(rows, 0, 2))
        rows[-1]["raw"]["events"]["roll"]["contact"] = False
        rows[-1]["terminated"] = True
        self.assertFalse(window_clean(rows, 0, 2))
