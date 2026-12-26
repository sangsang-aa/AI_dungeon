"""Check the versioned projectile velocities. No policy updates or shaped reward."""
import argparse
from collections import Counter
from pathlib import Path

import numpy as np

from etg_gym.roll_credit_audit import audit_windows
from etg_gym.roll_env import TraceClient, make_roll_env, roster_guids
from scripts.adr151_observation import rebuild
from scripts.adr152_audit import candidate, threats, window_clean
from scripts.adr152_probe import EtgClient, PLAN, ProbeClient, choose, episode, rp, verify_wire


def virtual_wire(events):
    """Transform an in-memory copy only. Current speeds never read the launch or future."""
    incoming = set()
    for event in events:
        if event["kind"] == "send":
            if event["request"]["reset"]:
                event["request"]["shot_velocity"] = 1
                incoming.clear()
            continue
        raw = event["raw"]
        probe = raw["shot_probe"]
        shots = raw["projectiles"]
        shots.update(velocity_version=1, velocity_ok=True)
        for s, item in zip(probe["current"]["shots"], shots["items"], strict=True):
            v = candidate(s)
            if s["scripted"]:
                item.update(vx=round(float(v[0]), 3), vy=round(float(v[1]), 3))
        launch = probe["launch"]
        if launch is not None:
            incoming = threats(launch, candidate)
            launch["incoming"] = sorted(incoming)
        raw["events"]["roll"].update(threats=len(incoming), matched=bool(incoming.intersection(probe["crossed"])))
    return verify_wire(events, True)


def check_samples(raw, counts):
    probe = raw["shot_probe"]
    frame = probe["current"]
    assert frame["frame"] == raw["frame"] and frame["mult"] == 1
    for shot, item in zip(frame["shots"], raw["projectiles"]["items"], strict=True):
        assert max(abs(candidate(shot)-[item["vx"], item["vy"]])) < .0006
        assert max(abs(np.asarray(shot["pos"])-[item["x"], item["y"]])) < .0006
        if not shot["scripted"]:
            counts["ordinary"] += 1
        elif not any(shot["script"]["v"]) and shot["script"]["speed"] > 0:
            counts["first_fallback"] += 1
        else:
            counts["script"] += 1


def check_rolls(rows):
    paid = {w["step"] for w in audit_windows(rows) if w["clean"]}
    starts = [i for i, row in enumerate(rows) if row["info"].get("roll_started")]
    result = []
    for i, stop in zip(starts, starts[1:]+[len(rows)]):
        launch = rows[i]["raw"]["shot_probe"]["launch"]
        initial = threats(launch, candidate)
        assert initial == set(launch["incoming"])
        crossed = set()
        for row in rows[i:stop]:
            ev = row["raw"]["events"]["roll"]
            now = set(row["raw"]["shot_probe"]["crossed"])
            assert crossed <= now and bool(now) == ev["crossed"]
            assert ev["threats"] == len(initial) and ev["matched"] == bool(now & initial)
            crossed = now
        clean = window_clean(rows, i, stop)
        assert (i in paid) == (clean and bool(initial & crossed))
        idle = ev["vulnerable"] and not initial
        result.append(dict(step=i, incoming=sorted(initial), crossed=sorted(crossed),
                           contact=ev["contact"], clean=clean, effective=i in paid,
                           idle=idle, idle_cross=idle and bool(crossed),
                           idle_clean_cross=idle and clean and bool(crossed)))
    return result


def replay(folder, name, *, historical=False, live=False):
    roster, enabled, horizon = PLAN[name]
    path = folder/"wire.jsonl"
    if historical:
        assert enabled and not live
        original, _ = episode(folder, name, False)
        client = virtual_wire(rp.read_rows(path))
    else:
        horizon = min(15., horizon)
        if live:
            folder.mkdir(parents=True, exist_ok=False)
            client = TraceClient(ProbeClient() if enabled else EtgClient())
        else:
            client = verify_wire(rp.read_rows(path), enabled)
    env = make_roll_env(client, roster=roster, horizon=horizon, bonus=False,
                        independent_settlement=True, bullet_geometry=True, shot_velocity=int(enabled),
                        effective_bonus=.5, effective_max_paid=None)
    rows, prior, history = [], [], []
    counts = Counter()
    changed = Counter()
    try:
        obs, info = env.reset()
        action, done = None, False
        for i in range(rp.step_cap(horizon)+1):
            if i:
                action = original[i]["action"] if historical else choose(env.last_raw, obs, env.lock)
                obs, reward, done, trunc, info = env.step(action)
                assert not trunc and reward == info["survival_reward"] and not info["applied_bonus"]
            raw = env.last_raw
            rp.frame_ok(raw, roster_guids(roster))
            assert obs.shape == (9, 71) and ("shot_probe" in raw) == enabled
            rows.append(dict(raw=raw, action=action, info=info, terminated=bool(done)))
            if not live:
                args = env.previous, env.age, info["remaining_s"]/horizon
                assert np.array_equal(obs, rebuild(raw, *args, history))
                if enabled:
                    check_samples(raw, counts)
                    assert (raw["shot_probe"]["launch"] is not None) == bool(info.get("roll_started"))
                if historical:
                    old = original[i]
                    assert done == old["terminated"] and raw["frame"] == old["raw"]["frame"]
                    if i:
                        assert reward == old["info"]["survival_reward"]
                    diff = abs(obs-rebuild(old["raw"], *args, prior)) > 1e-6
                    if diff.any():
                        counts["changed_frames"] += 1
                        changed.update(map(int, np.flatnonzero(diff.any(axis=0))))
            if done:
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
    summary = dict(steps=len(rows)-1, end=info["episode_reason"],
                   max_dt=max(r["info"]["dt"] for r in rows),
                   seconds=round(sum(r["info"]["credited_dt"] for r in rows[1:]), 5),
                   effective=sum(r["info"]["effective_dodge"] for r in rows[1:]),
                   wire=rp.sha256(path))
    if live:
        rp.save_new_json(folder/"summary.json", summary)
        return summary
    if historical:
        assert len(rows) == len(original)
        assert set(changed) <= {j+k for j in (0, 16, 32, 48) for k in range(5)} | {68, 69}
        assert bool(changed) == (name != "kin")
        assert summary["effective"] == {"kin": 7, "red": 6, "mixed": 2}[name]
    else:
        assert summary == rp.load_json(folder/"summary.json")
    events = check_rolls(rows) if enabled else []
    for event in events:
        counts["starts"] += 1
        counts.update(k for k, value in event.items() if k != "step" and value)
        counts["matched"] += int(bool(set(event["incoming"]) & set(event["crossed"])))
    assert counts["effective"] == summary["effective"]
    return dict(summary=summary, counts=dict(counts), changed_columns=dict(changed), events=events)


def sources():
    files = [Path(__file__), *[rp.ROOT/"scripts"/p for p in
             ("adr151_observation.py", "adr152_audit.py", "adr152_probe.py")],
             *[rp.ROOT/"game/EtgGym"/p for p in
             ("Plugin.cs", "Net/TcpServer.cs", "RollEvidence.cs", "ShotVelocity.cs", "ProjectileProbe.cs")],
             *[rp.ROOT/"python/etg_gym"/p for p in ("ipc.py", "env.py", "roll_env.py")]]
    return {p.name: rp.sha256(p) for p in files}


def capture(root, name):
    dll = rp.PERF_LOG.parent/"plugins/EtgGym/EtgGym.dll"
    setup = dict(dll=rp.sha256(dll), sources=sources())
    assert setup["dll"] == rp.sha256(rp.ROOT/"game/EtgGym/bin/Release/EtgGym.dll")
    if name == "legacy" and not root.exists():
        root.mkdir(parents=True)
        rp.save_new_json(root/"setup.json", setup)
    assert rp.load_json(root/"setup.json") == setup
    for attempt in range(3):
        folder = root/name/str(attempt)
        if folder.exists():
            if (folder/"summary.json").exists() or not rp.recoverable(rp.load_json(folder/"failure.json")["error"]):
                raise ValueError("Completed or non-recoverable attempt")
            continue
        if not rp.wait_ready(rp.PERF_LOG, 35):
            raise RuntimeError("Game not ready")
        with rp.bounded_capture():
            print("Captured", name, replay(folder, name, live=True), flush=True)
        print("Verified", name, replay(folder, name)["counts"], flush=True)
        return
    raise RuntimeError("Attempt limit")


def audit(root, output, historical):
    if output.exists() or output.resolve().is_relative_to(root.resolve()):
        raise ValueError("Choose a new output outside the input folder")
    results = {}
    for name, (_, enabled, _) in PLAN.items():
        if historical and not enabled:
            continue
        folder, = (p.parent for p in (root/name).glob("*/summary.json"))
        result = replay(folder, name, historical=historical)
        results[name] = result
        print(name, result["summary"], result["counts"], flush=True)
    rp.save_new_json(output, dict(setup=rp.load_json(root/"setup.json"), sources=sources(),
                                  historical=historical, results=results))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--live", choices=PLAN)
    group.add_argument("--historical", type=Path)
    group.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.live:
        capture(args.root, args.live)
    else:
        audit(args.root, args.historical or args.verify, bool(args.historical))
