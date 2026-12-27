import unittest
import torch

from etg_gym.course_policy import Policy, decode, inputs
from scripts.adr184_train import Sim
from scripts.adr183_course_obs import Course, Task
from tests.test_adr183_course_obs import frame


class Tests(unittest.TestCase):
    def test_sweep(self):
        sim = Sim(4,"wall")
        sim.state[:,4] = torch.tensor([5.75,2.5,.7,.7])
        _,_,_,hit,_ = sim.step(torch.tensor([9,9,1,9]))
        self.assertEqual(hit.tolist(),[True,False,True,True])

    def test_no_reward_for_free_roll(self):
        sim = Sim(1,"empty")
        sim.state[0,:2] = 0
        reward,done,_,hit,_ = sim.step(torch.tensor([9]))
        self.assertFalse(done or hit)
        self.assertLess(float(reward),0)

    def test_latched(self):
        model = Policy()
        logits,_ = model(torch.zeros(3,8),torch.tensor([0,3,0]),torch.tensor([1,0,0]))
        self.assertEqual(logits.isfinite().sum(1).tolist(),[9,1,17])
        self.assertEqual(decode(int(logits[1].argmax())),(3,0))
        self.assertEqual(decode(11),(3,1))

    def test_empty_start(self):
        sent, raw = frame(0,())
        sent.update(reset=1,seq=1)
        raw.update(last_action_seq=1)
        raw["course"]["fire"]=0
        obs = Course(Task("reach",(10,12)),0).feed(sent,raw)
        self.assertEqual(inputs(obs).tolist(),[0,2,0,0,0,0,0,0])
