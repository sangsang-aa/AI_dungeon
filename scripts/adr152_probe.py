"""Opt-in geometry probe. No model, optimizer, reward shaping, or training."""
import argparse
import time
from pathlib import Path

import numpy as np

from etg_gym import roll_ppo as rp
from etg_gym.ipc import EtgClient
from etg_gym.roll_env import TraceClient, Wire, make_roll_env, roster_guids
from etg_gym.roll_guide import score_rolls, threat_bullets


PLAN = {"legacy": (0, False, 2.), "kin": (0, True, 45.),
        "red": (3, True, 45.), "mixed": (2, True, 45.), "off": (0, False, 2.)}


class ProbeClient(EtgClient):
    def send_action(self, **kw):
        return super().send_action(**kw, shot_probe=bool(kw.get("reset")))


def verify_wire(events, enabled):
    for e in events:
        if e["kind"] == "send":
            request = e["request"]
            expected = enabled and request["reset"]
            assert request.get("shot_probe") == (1 if expected else None)
            request.pop("shot_probe", None)
    return Wire(events)


def choose(raw, obs, lock):
    if lock:
        return [lock, 0]
    if not raw["player"]["invuln"] and threat_bullets(raw):
        scores = score_rolls(raw)
        choices = [d for d, v in scores.items() if v["matched"]]
        if choices:
            best = max(choices, key=lambda d: (scores[d]["good_match"], -obs[d, 69],
                                               -obs[d, 70], obs[d, 67]))
            return [best, 1]
    # Keep near the center, with a preference for observing distant volleys.
    cost = obs[:, 0] + .35 * obs[:, 1] + .2 * obs[:, 9] - .12 * obs[:, 8]
    cost[0] -= .05
    return [int(np.argmin(cost)), 0]


def episode(folder, name, live):
    roster, enabled, horizon = PLAN[name]
    path = folder/"wire.jsonl"
    if live:
        folder.mkdir(parents=True, exist_ok=False)
        client = TraceClient(ProbeClient() if enabled else EtgClient())
    else:
        client = verify_wire(rp.read_rows(path), enabled)
    env = make_roll_env(client, roster=roster, bonus=False, horizon=horizon,
                        bullet_geometry=True, independent_settlement=True,
                        effective_bonus=.5, effective_max_paid=None)
    rows = []
    try:
        obs, info = env.reset()
        for i in range(rp.step_cap(horizon)+1):
            if i:
                a = choose(env.last_raw, obs, env.lock)
                obs, reward, done, trunc, info = env.step(a)
                assert not trunc and reward == info["survival_reward"]
            raw = env.last_raw
            rp.frame_ok(raw, roster_guids(roster))
            assert ("shot_probe" in raw) == enabled
            assert obs.shape == (9, 71)
            rows.append(dict(raw=raw, action=a if i else None, info=info,
                             terminated=bool(i and done)))
            if i and done:
                break
        else:
            raise RuntimeError("Episode did not terminate")
        if not live:
            client.finish()
    except Exception as exc:
        if live:
            rp.save_new_json(folder/"failure.json", dict(step=len(rows), error=repr(exc)))
        raise
    finally:
        env.close()
        if live:
            client.save(path)
    info = rows[-1]["info"]
    summary = dict(steps=len(rows)-1, seconds=round(sum(r["info"]["credited_dt"] for r in rows[1:]), 5),
                   end=info["episode_reason"], starts=sum(r["info"]["roll_started"] for r in rows[1:]),
                   effective=sum(r["info"]["effective_dodge"] for r in rows[1:]),
                   max_dt=max(r["info"]["dt"] for r in rows), wire=rp.sha256(path))
    if live:
        rp.save_new_json(folder/"summary.json", summary)
    else:
        assert summary == rp.load_json(folder/"summary.json")
    return rows, summary


def run(root, live, name):
    if live:
        dll = rp.PERF_LOG.parent/"plugins/EtgGym/EtgGym.dll"
        assert rp.sha256(dll) == rp.sha256(rp.ROOT/"game/EtgGym/bin/Release/EtgGym.dll")
        if name == "legacy":
            root.mkdir(parents=True, exist_ok=False)
            rp.save_new_json(root/"setup.json", dict(dll=rp.sha256(dll), script=rp.sha256(Path(__file__))))
        assert rp.load_json(root/"setup.json")["dll"] == rp.sha256(dll)
    for label in ([name] if name else PLAN):
        if live:
            for k in range(3):
                folder = root/label/str(k)
                if folder.exists():
                    if (folder/"summary.json").exists():
                        raise ValueError("Already completed")
                    if not rp.recoverable(rp.load_json(folder/"failure.json")["error"]):
                        raise ValueError("Non-recoverable attempt")
                    continue
                if label != "legacy" and not rp.wait_ready(rp.PERF_LOG, 35):
                    raise RuntimeError("Game not ready")
                print("Capturing", label, k, flush=True)
                with rp.bounded_capture():
                    _, saved = episode(folder, label, True)
                print("Captured", saved, flush=True)
                break
            else:
                raise RuntimeError("Attempt limit")
        else:
            folders = list((root/label).glob("*/summary.json"))
            assert len(folders) == 1
            folder = folders[0].parent
        rows, summary = episode(folder, label, False)
        print("Verified", label, summary, flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--live", choices=PLAN)
    group.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    run(args.root, bool(args.live), args.live)
