import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from etg_gym.red_layout import RedClient, replay_events, FIXED
from etg_gym.red_trap import TimedRows
from scripts.adr190_audit import trap_events
from scripts.adr190_timing import trap_context


def frame(seq=1,t=0,slot=0,fire=0,skip=0,cleanup=None,**kw):
    ids = list(range(fire*100,fire*100+27)) if fire else []
    shots = [dict(course_id=i,vx=0,vy=-5,x=n*.65+1.5,y=17.125,radius=.188)
             for n,i in enumerate(ids)]
    course = dict(slot=slot,fire=fire,skipped=skip,version=2,reset=1,failed=False,
                  ids=ids,crossings=[],hits=[],cleanup=cleanup)
    course.update(kw)
    return dict(seq=seq,time=t,last_action_seq=seq,reset_ack_seq=1,course=course,
                projectiles=dict(enemy=1,count=len(shots)+1,items=shots+[{}]))


class TestTrap(unittest.TestCase):
    def test_same_wave_and_roll(self):
        raw = frame(2,5,1,2)
        rolls = [dict(seq=2),dict(seq=3)]
        crossing = dict(kind="crossings",slot=1,roll=2,clean=True)
        for slot,roll,clean in ((1,2,True),(1,1,False),(2,2,False)):
            with patch("scripts.adr190_timing.predict",side_effect=[dict(group="C"),dict(group="B")]) as pred:
                result = trap_context(raw,rolls[1],rolls,[dict(crossing,slot=slot,roll=roll)])
                self.assertEqual(result["clean"],clean)
                self.assertTrue(result["walk_restored"])
                self.assertEqual(pred.call_args.args[0]["projectiles"],dict(count=1,enemy=1,items=[{}]))
                self.assertEqual(raw["projectiles"]["count"],28)

    def test_registration_at_next_ack_only(self):
        def spawn():
            f = frame(2,5,1,2,frame=100)
            f.update(frame=100,projectiles=dict(enemy=1,count=1,items=[{}]))
            return f
        ready = dict(frame(3,5.08,1,2,frame=100),frame=104)
        rows = TimedRows(frame())
        rows.observe(spawn())
        with self.assertRaises(ValueError):
            rows.finish()
        rows.observe(ready)
        rows.finish()
        self.assertEqual(rows.waves[0]["visible_seq"],3)
        partial = spawn()
        partial["projectiles"]["items"].append(ready["projectiles"]["items"][0])
        partial["projectiles"]["count"] += 1
        for f in (partial,dict(spawn(),frame=101),frame(2,5,1,2,ids=[])):
            with self.assertRaises(ValueError):
                TimedRows(frame()).observe(f)
        for f in (dict(ready,seq=4),dict(ready,frame=100),dict(spawn(),seq=3,frame=104)):
            rows = TimedRows(frame())
            rows.observe(spawn())
            with self.assertRaises(ValueError):
                rows.observe(f)

    def test_recount_events(self):
        f = frame(2,5,1,2,hits=[201],crossings=[202])
        f["events"] = dict(roll=dict(id=1,crossed=True))
        cleanup = dict(reset=1,fire=2,remaining=0,ids=f["course"]["ids"])
        with TemporaryDirectory() as d:
            path = Path(d)/"plugin.log"
            path.write_text("[wall] cleanup "+json.dumps(cleanup))
            events = trap_events([frame(),f,dict(f,seq=3)],[f["course"]],
                                 {1:dict(clean_cross=False)},[dict(seq=2,amount=.5)],path)
            self.assertEqual(len(events),2)
            self.assertEqual(events[0]["damage"],.5)
            self.assertFalse(events[1]["clean"])
            path.write_text("")
            with self.assertRaises(ValueError):
                trap_events([frame(),f],[f["course"]],{},[],path)

    def test_protocol(self):
        with self.assertRaises(ValueError):
            RedClient((1,2),True)
        client = RedClient(FIXED,True)
        client.sock = Mock()
        a = client.send_action(reset=1,red_shotgun=3,shot_velocity=1)
        self.assertEqual(a["red_trap"],1)
        self.assertNotIn("red_trap",client.send_action(move=1))
        with TemporaryDirectory() as temp:
            path = Path(temp)/"wire.jsonl"
            path.write_text(json.dumps(dict(kind="send",request=a)))
            with self.assertRaises(ValueError):
                list(replay_events(path,FIXED))
            self.assertNotIn("red_trap",next(replay_events(path,FIXED,True))["request"])

    def test_held_action_and_cleanup(self):
        rows = TimedRows(frame())
        rows.observe(frame(2,4.97))
        rows.observe(frame(3,5.05,1,2))
        rows.observe(frame(4,5.12,1,2,hits=[200],crossings=[201]))
        clean = dict(reset=1,fire=2,disconnect=False,remaining=0,ids=list(range(200,227)))
        rows.observe(frame(5,15,2,0,1,clean))
        rows.observe(frame(6,25,3,6,1,clean))
        self.assertEqual(rows.waves[0]["hits"],[200])
        self.assertEqual(rows.waves[0]["crossings"],[201])
        self.assertEqual(rows.waves[0]["enemy_peak"],1)
        self.assertEqual(rows.skips,1)
        self.assertEqual(rows.slot,3)

    def test_invalid_start(self):
        for f in (frame(failed=True),frame(2,5,1,2),frame(version=1),frame(ids=[1])):
            with self.assertRaises(ValueError):
                TimedRows(f)

    def test_invalid_wave(self):
        for f in (frame(2,3,1,2),frame(2,5,1,2,1),frame(2,5,1,1),frame(2,5,1,2,hits=[17]),
                  frame(2,5,1,2,ids=[200]*27),frame(2,5,1,0)):
            with self.assertRaises(ValueError):
                TimedRows(frame()).observe(f)
        for key,val in (("vy",0),("vx",1),("radius",.25),("x",float("nan"))):
            f=frame(2,5,1,2)
            f["projectiles"]["items"][0][key]=val
            with self.assertRaises(ValueError):
                TimedRows(frame()).observe(f)

    def test_incomplete_cleanup_or_events(self):
        for f in (frame(3,5.12,1,2),frame(3,15,2,3,0,dict(fire=2,ids=list(range(200,227)),
                  reset=1,disconnect=False,remaining=1))):
            rows=TimedRows(frame())
            rows.observe(frame(2,5,1,2,hits=[201]))
            with self.assertRaises(ValueError):
                rows.observe(f)
