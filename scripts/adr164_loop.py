"""Fresh synthetic integration check only. Does not open a game connection."""
import argparse
from copy import deepcopy
from pathlib import Path

import torch

from etg_gym.mpc import DIR
from etg_gym.roll_loop import (DLL, PLUGIN, SOURCE, WEIGHTS, DirectionLoop, check_file,
                                rp, state_equal)


class SyntheticClient:
    """Small protocol fixture. It responds to actions, with no recorded game trajectory."""

    def __init__(self, fault=None):
        self.seq = self.remaining = self.rid = 0
        self.sock = self
        self.x = self.y = 10.
        self.fault = fault
        self.event = dict(id=0, threats=0, vulnerable=False, crossed=False, matched=False, contact=False)

    def send_action(self, **kw):
        self.seq += 1
        req = dict(seq=self.seq, move=int(kw["move"]), roll=int(kw["roll"]),
                   reset=int(kw.get("reset", 0)), aim=0, shoot=0, reload=0, interact=0, client_time=0)
        if req["reset"]:
            req.update(red_shotgun=kw["red_shotgun"], shot_velocity=kw["shot_velocity"])
        self.request = req
        return req

    def recv_obs(self):
        i = self.seq-1
        fault = self.fault if i == 7 else None
        if fault == "timeout":
            raise TimeoutError("timed out")
        move = self.request["move"]
        if self.request["roll"]:
            assert move and not self.remaining
            self.rid += 1
            self.remaining = 5
            self.event = dict(id=self.rid, vulnerable=True, threats=int(i > 1),
                              crossed=False, matched=False, contact=False)
        rolling = self.remaining > 0
        if self.remaining == 4 and self.event["threats"]:
            self.event["crossed"] = self.event["matched"] = True
        if rolling:
            self.remaining -= 1
        dx, dy = DIR[move]
        self.x = min(14., max(6., self.x+float(dx)*.18))
        self.y = min(14., max(6., self.y+float(dy)*.18))
        player = dict(x=self.x, y=self.y, hp=3., max_hp=3., armor=0., vx=0., vy=0.,
                      dodge_cd=0., invuln=rolling, rolling=rolling, speed=0.)
        enemies = [dict(x=x, y=17., vx=0., vy=0., hp=30., max_hp=30., radius=.375, guid=g)
                   for x, g in zip((4., 16.), rp.roster_guids(3), strict=True)]
        room = dict(fixed=True, escape_count=0, all=2, clear=2, dims_x=20, dims_y=20,
                    base_x=0, base_y=0, enemies=enemies, walls=[], floor=1, sealed=False, cleared=False)
        shots = [] if i == 0 else [dict(x=self.x, y=self.y+1.8, vx=0., vy=-8., radius=.1)]
        projectiles = dict(velocity_version=1, velocity_ok=fault != "version", enemy=len(shots),
                           count=len(shots), items=shots)
        return dict(version=2, seq=self.seq, frame=i*4, time=.07*i+(.3 if fault == "clock" else 0.),
                    player=player, room=room, projectiles=projectiles, reset_ack_seq=1, reset_ok=True,
                    last_action_seq=self.seq, events=dict(death_count=0, roll=self.event.copy()))

    def close(self):
        self.sock = None


def run_arm(root, arm, *, loop_type=DirectionLoop):
    loop = loop_type(arm, horizon=10.)
    before = deepcopy(loop.model.policy.state_dict())
    first = loop.run(root/"train01", "train", 16401, client=SyntheticClient())
    restored = loop_type(arm, horizon=10.)
    restored.restore(root/"train01", expected=first["checkpoint"])
    assert state_equal(restored.learner.state(), loop.learner.state())
    two = loop.run(root/"train02", "train", 16402, client=SyntheticClient())
    again = restored.run(root/"resumed02", "train", 16402, client=SyntheticClient())
    assert two["files"]["episode.jsonl"] == again["files"]["episode.jsonl"]
    assert two["stats"] == again["stats"] and two["update"] == again["update"]
    assert state_equal(restored.learner.state(), loop.learner.state())
    assert state_equal(before, loop.model.policy.state_dict())
    assert all(r["stats"]["locks"] and r["stats"]["effective"] for r in (first, two))
    assert all(r["update"]["head_change"] > 0 and r["update"]["raw_roll_change"] > 0
               and r["update"]["value_change"] > 0 for r in (first, two))
    frozen = deepcopy(loop.learner.state())
    evals = {}
    for i, mode in enumerate(("det", "sample")):
        result = loop.run(root/mode, mode, 16403+i, client=SyntheticClient())
        assert result["update"] is None and not result["checkpoint"]
        assert state_equal(frozen, loop.learner.state())
        evals[mode] = result
    failures = {}
    for fault, message in (("clock", "dt_clipped"), ("version", "Invalid projectile velocity"),
                           ("timeout", "timed out")):
        folder = root/fault
        try:
            loop.run(folder, "train", 16405, client=SyntheticClient(fault))
        except RuntimeError as exc:
            assert message in str(exc), str(exc)
        else:
            raise AssertionError("Rejected episode unexpectedly accepted")
        assert not (folder/"accepted.json").exists() and not (folder/"checkpoint.pt").exists()
        assert state_equal(frozen, loop.learner.state())
        failures[fault] = rp.load_json(folder/"failure.json")["phase"]
    return dict(train=[first, two], resumed_identically=True, evaluation=evals, rejected=failures)


def run(root):
    if not __debug__:
        raise RuntimeError("Assertions required")
    check_file(PLUGIN, DLL)
    check_file(SOURCE, WEIGHTS)
    root.mkdir(parents=True, exist_ok=False)
    scripts = [Path(__file__).resolve(), *[rp.ROOT/"python/etg_gym"/(n+".py") for n in
               ("roll_loop", "roll_trial", "roll_residual", "roll_split", "roll_ppo", "directed",
                "roll_env", "roll_credit_audit", "roll_prediction", "roll_guide", "mpc", "dodge",
                "env", "wrappers", "ipc", "outcome", "temporal")]]
    sources = {str(p.relative_to(rp.ROOT)): rp.sha256(p) for p in scripts}
    rp.save_new_json(root/"manifest.json", dict(synthetic=True, weights=WEIGHTS, dll=DLL, scripts=sources))
    arms = {}
    for arm in ("original", "distance"):
        arms[arm] = run_arm(root/arm, arm)
        print(arm, arms[arm]["train"][-1]["update"], flush=True)
    rp.save_new_json(root/"final.json", arms)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not args.output.resolve().is_relative_to((rp.ROOT/"artifacts/adr164_loop").resolve()):
        parser.error("Use a fresh directory under artifacts/adr164_loop")
    run(args.output)
