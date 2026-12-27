import unittest
import torch
from etg_gym.course_survival import Survival,project,WIDTH


def scene():
    return dict(player=dict(x=10,y=10,hp=3,invuln=False),
                room=dict(fixed=True,dims_x=20,dims_y=20,base_x=0,base_y=0,
                          enemies=[dict(x=i,y=10,vx=0,vy=0,radius=.375) for i in [4,16]]),
                projectiles=dict(velocity_ok=True,velocity_version=1,count=0,items=[]))


class Test(unittest.TestCase):
    def test_geometry(self):
        r = scene()
        x,g = project(r)
        self.assertEqual(g.shape,(17,WIDTH))
        self.assertEqual(x[:2].tolist(),[0.,0.])
        r["room"]["enemies"][0]["y"] = 17
        self.assertFalse(torch.equal(g,project(r)[1]))
        r["projectiles"].update(count=2,items=[dict(x=10,y=13,vx=0,vy=-5,radius=.188),
                                             dict(x=7,y=10,vx=5,vy=0,radius=.188)])
        self.assertLess(float(project(r)[1][0,4]),0)
        r["projectiles"]["count"] = 1
        with self.assertRaises(ValueError):
            project(r)

    def test_lock(self):
        net = Survival()
        self.assertEqual(net.action(scene(),4,1),4)
        self.assertLess(net.action(scene(),0,1),9)
        self.assertTrue(all(not p.requires_grad for p in net.course.parameters()))
