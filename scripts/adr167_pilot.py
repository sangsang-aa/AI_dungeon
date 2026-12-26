"""Isolated live-only PPO pilot. Verify or resume a prefix without importing any rollout."""
import argparse
from copy import deepcopy
from pathlib import Path
import subprocess

import torch

from etg_gym import roll_gate
from etg_gym.ipc import check_shot_velocity
from etg_gym.roll_credit_audit import audit_windows
from etg_gym.roll_loop import (DirectionLoop, Learner, SOURCE, WEIGHTS, check_file,
                               require, rp, state_equal)

ARMS = ("original", "distance", "gate")


def schedule():
    for i in range(8):
        mode = "train" if i < 6 else ("det" if i == 6 else "sample")
        name = f"train{i+1:02d}" if i < 6 else mode
        for arm in ARMS[i % 3:]+ARMS[:i % 3]:
            yield arm, name, mode, 16701+i


class Pilot(DirectionLoop):
    def __init__(self, arm, experiment):
        require(arm in ARMS and experiment, "Invalid pilot identity")
        self.learner_type = roll_gate.GateLearner if arm == "gate" else Learner
        super().__init__("original" if arm == "original" else "distance", horizon=30., synthetic=False)
        self.setup.update(schema="adr167", arm=arm, experiment=experiment, game_seed=20261108,
                          script=rp.sha256(Path(__file__)), gate=arm == "gate")
        self.setup["sources"]["roll_gate"] = rp.sha256(Path(roll_gate.__file__))

    @torch.no_grad()
    def verify(self, folder, mode, seed):
        stats, buf, bases, lp = super().verify(folder, mode, seed)
        rows = rp.read_rows(folder/"episode.jsonl")
        steps = rows[1:]
        require(all(0 < r["info"]["dt"] <= .2 for r in steps), "Invalid clock")
        x = torch.from_numpy(buf.observations[:, 0])
        train = mode == "train"
        base = bases[int(train)]
        dist = self.trial.distribution(self.learner.head, x, base, training=train)
        plain = self.learner.head.distribution(x, base)
        free = torch.tensor([r["lock"] == 0 for r in steps])
        changed = free & ((dist.roll.exp()-plain.roll.exp()).abs().amax(1) > 1e-10)
        require(torch.equal(plain.walk, dist.walk) and torch.equal(plain.branch, dist.branch),
                "Exploration changed walk or gate")
        if not train or self.trial.prior == "original":
            require(not changed.any(), "Unexpected exploration")
        a = torch.from_numpy(buf.actions[:, 0]).long()
        require(float(((dist.log_prob(a)-lp).exp()-1).abs().max()) <= 1e-5, "Ratio mismatch")
        if mode == "det":
            require(torch.equal(a, dist.mode()), "Deterministic drift")
        launches = [r for r in steps if r["info"]["roll_started"]]
        stops = [r for r in steps if r["action"] == [0, 0]]
        require(len(launches) == stats["starts"] == int(a[:, 1].sum()), "Launch mismatch")
        stats.update(free=int(free.sum()), modified=int(changed.sum()),
                     modified_rolls=int(a[changed, 1].sum()), stops=len(stops),
                     stop_hits=sum(r["info"]["damage_taken"] > 0 for r in stops),
                     threatened=sum(r["raw"]["events"]["roll"]["threats"] > 0 for r in launches),
                     matched=len(audit_windows(rows)), max_dt=max(r["info"]["dt"] for r in steps))
        return stats, buf, bases, lp


def rejection(loop, folder, mode, seed):
    """Replay only the valid prefix. Inspect stale ACKs separately, never in a valid buffer."""
    failure = rp.load_json(folder/"failure.json")
    require(failure["parent"] == loop.parent and failure["episodes"] == loop.learner.episodes
            and not (folder/"accepted.json").exists() and not (folder/"checkpoint.pt").exists(),
            "Wrong rejected predecessor")
    error = failure["error"]
    if failure["phase"] == "preflight" and error == "ValueError('Game not ready')":
        require(not (folder/"setup.json").exists() and not (folder/"episode.wire.jsonl").exists(),
                "Unexpected capture")
        return "readiness"
    require(failure["phase"] == "capture" and rp.recoverable(error), "Not retryable: "+error)
    require(rp.load_json(folder/"setup.json") == loop._metadata(mode, seed), "Wrong rejection setup")
    rows = rp.read_rows(folder/"episode.jsonl")
    events = rp.read_rows(folder/"episode.wire.jsonl")
    timeout = error == rp.RESET_TIMEOUT
    if not rows:
        require(timeout and events and events[0]["kind"] == "send" and
                all(e["kind"] == "send" and e["request"]["reset"] or
                    e["kind"] == "recv" and e["status"] == "reset" for e in events[:-1])
                and events[-1]["kind"] == "read_error" and
                events[-1]["error"] == "TimeoutError('timed out')", "Bad reset timeout")
        return "reset_timeout"
    last = rows[-1]["raw"]
    cut = next(i+1 for i, e in enumerate(events) if e["kind"] == "recv" and e["raw"] == last)
    wire = rp.Wire(events[:cut])
    env = loop.trial.replay_env(wire, loop.cfg, training=mode == "train")
    try:
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(seed)
            for i, r in enumerate(rows):
                if not i:
                    x, info = env.reset()
                    require(r["action"] is None and not r["reward"], "Bad reset row")
                else:
                    a, value, lp = loop.decide(x, env.lock, mode)
                    require((a, value, lp, env.lock) == (r["action"], r["value"], r["logp"], r["lock"]),
                            "Wrong prefix action")
                    env.origin_native = True
                    x, rew, done, trunc, info = env.step(a)
                    require(not done and not trunc and rew == r["reward"], "Bad prefix outcome")
                require(x.tolist() == r["obs"] and info == r["info"] and env.last_raw == r["raw"]
                        and not r["terminated"] and not r["truncated"] and r["seq"] == wire.seq,
                        "Wrong prefix state")
            wire.finish()
            a = loop.decide(x, env.lock, mode)[0]
            sent = env.action_6d(a).tolist()
    finally:
        env.close()
    send, *tail = events[cut:]
    req = send["request"]
    require(send["kind"] == "send" and not req["reset"] and req["seq"] == rows[-1]["seq"]+1
            and sent == [req[k] for k in ("move", "aim", "shoot", "roll", "reload", "interact")],
            "Wrong rejected request")
    if timeout:
        require(len(tail) == 1 and tail[0]["kind"] == "read_error"
                and tail[0]["error"] == "TimeoutError('timed out')", "Bad timeout")
        return "timeout"
    require(tail, "Missing rejected receipt")
    for i, e in enumerate(tail, 1):
        raw = e["raw"]
        old = i < len(tail)
        require(e["kind"] == "recv" and e["requested"] == req["seq"] and not e["gap"]
                and raw["seq"] == last["seq"]+i and e["status"] == ("old" if old else "match")
                and raw["last_action_seq"] == req["seq"]-int(old)
                and raw["reset_ack_seq"] == last["reset_ack_seq"]
                and raw["room"]["fixed"] and not raw["room"]["escape_count"], "Bad clock tail")
        rp.frame_ok(raw, rp.roster_guids(loop.cfg.roster))
        check_shot_velocity(raw, 1)
    require(raw["time"]-last["time"] > .2, "Missing clock jump")
    return "clock"


def replay(loop, folder, mode, seed):
    """Verify accepted evidence and recompute the update on a disposable copy only."""
    record = rp.load_json(folder/"accepted.json")
    require((record["mode"], record["seed"], record["parent"]) == (mode, seed, loop.parent),
            "Wrong schedule or parent")
    for name in ("setup.json", "episode.jsonl", "episode.wire.jsonl"):
        check_file(folder/name, record["files"][name])
    stats, buf, bases, lp = loop.verify(folder, mode, seed)
    require(stats == record["stats"], "Statistics mismatch")
    if mode == "train":
        clone = deepcopy(loop.learner)
        update = clone.optimize(loop.trial, buf, bases, lp, seed)
        require(update == record["update"], "PPO replay mismatch")
        loop.restore(folder, expected=record["checkpoint"])
        require(state_equal(clone.state(), loop.learner.state()), "Optimizer replay mismatch")
    else:
        require(record["update"] is None and record["checkpoint"] is None
                and not (folder/"checkpoint.pt").exists(), "Evaluation updated policy")
    return record


def focus():
    # One activation at launch or after a verified failure. No continuous focus stealing.
    subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                    "$p=Get-Process EtG -ErrorAction Stop; "
                    "if(!$p.Responding){exit 1}; "
                    "(New-Object -ComObject WScript.Shell).AppActivate([int]$p.Id) | Out-Null"],
                   check=True, creationflags=subprocess.CREATE_NO_WINDOW)


def run(root, action):
    live = action != "verify"
    if action == "live":
        root.mkdir(parents=True, exist_ok=False)
    identity = root.resolve().as_posix()
    loops = {arm: Pilot(arm, identity) for arm in ARMS}
    plan = dict(schedule=[list(item) for item in schedule()], setups={k: v.setup for k, v in loops.items()})
    if action == "live":
        rp.save_new_json(root/"plan.json", plan)
    require(rp.load_json(root/"plan.json") == plan, "Pilot manifest mismatch")
    if action == "resume":
        require(not (root/"final.json").exists(), "Already complete")
    summary = {}
    activate = live
    for arm, name, mode, seed in schedule():
        loop = loops[arm]
        key = arm+"/"+name
        rejected = []
        for attempt in range(3):
            folder = root/key/str(attempt)
            if (folder/"failure.json").exists():
                rejected.append(rejection(loop, folder, mode, seed))
                continue
            if folder.exists():
                record = replay(loop, folder, mode, seed)
            else:
                require(live, "Missing episode: "+key)
                check_file(SOURCE, WEIGHTS)
                if activate:
                    focus()
                    activate = False
                print("Collecting", key, attempt, seed, flush=True)
                before = deepcopy(loop.learner.state())
                try:
                    record = loop.run(folder, mode, seed)
                except Exception:
                    require(state_equal(before, loop.learner.state()), "State drift after failure")
                    if not (folder/"failure.json").is_file():
                        raise
                    rejected.append(rejection(loop, folder, mode, seed))
                    print("Rejected", key, attempt, rejected[-1], flush=True)
                    activate = True
                    continue
                if mode != "train":
                    require(state_equal(before, loop.learner.state()), "Evaluation drift")
            break
        else:
            raise RuntimeError("Attempt limit: "+key)
        stats = {k: v for k, v in record["stats"].items() if k not in ("rolls", "transfers")}
        summary[key] = dict(attempt=attempt, rejected=rejected, stats=stats, update=record["update"],
                            checkpoint=record["checkpoint"], digest=rp.sha256(folder/"accepted.json"))
        print("Accepted", key, stats["steps"], stats["starts"], stats["effective"], stats["damage"],
              record["update"] and record["update"]["raw_kl"], flush=True)
    if live:
        rp.save_new_json(root/"final.json", summary)
    require(rp.load_json(root/"final.json") == summary, "Summary mismatch")
    print("Verified", len(summary), "episodes", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    for flag in ("live", "resume", "verify"):
        group.add_argument("--"+flag, action="store_const", dest="action", const=flag)
    args = parser.parse_args()
    if not __debug__ or not args.output.resolve().is_relative_to((rp.ROOT/"artifacts/adr167_pilot").resolve()):
        parser.error("Require assertions and an ADR-167 output folder")
    run(args.output.resolve(), args.action)
