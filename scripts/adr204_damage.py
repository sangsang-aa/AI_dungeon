"""ADR-204. Replay by default. Six deterministic trials, no optimization or retries."""
import argparse
from collections import Counter
from dataclasses import asdict
import gc
import json
from pathlib import Path
import traceback

import numpy as np
import torch

from etg_gym.attack_probe import inspect_frame
from etg_gym.damage_probe import DamageAudit, DamageClient
from etg_gym.red_layout import arena, replay_events, validate
from etg_gym.red_trap import TimedRows
from etg_gym.roll_env import TraceClient, Wire
from scripts.adr190_red import (CONFIG, DLL, LOG, check, decide, decode, episode, read,
                                save, sha, wait_for_pause)
from scripts.adr196_ppo import confirm
from scripts.adr197_mixed import ARCHIVE, DIGEST, MODEL, frozen

PLUGIN = "e2f3246aad07e69eb6df80a5d9be19460aab33e63dc24baab76b2c40fe326ae8"


def plan():
    setup = read(ARCHIVE/"setup.json")
    return [dict(name=f"{group}{i+1}", sites=sites,
                 sides=setup["eval_sides"][i] if group == "sides" else False)
            for group in ("ordinary", "sides") for i, sites in enumerate(setup["eval_sites"][:3])]


def playback(path, sites, sides):
    for item in replay_events(path, sites, sides, True):
        if item["kind"] == "send":
            req = item["request"]
            if req["reset"]:
                check(type(req.get("damage_probe")) is int and req.pop("damage_probe") == 1, "missing probe")
            else:
                check("damage_probe" not in req, "probe outside reset")
        yield item


def receipt(raw, audit, info, counts, incidents):
    data = raw["damage_probe"]
    losses = audit.step(raw)
    check(sum(loss.amount for loss in losses) == info["damage_taken"], "damage accounting")
    actors, _ = inspect_frame(raw, timed="course" in raw)
    counts["visible"] += len(data["shots"])
    counts["generation_unknown"] += sum(g == 0 for _, g in data["shots"])
    paid = {loss.call for loss in losses}
    for event in data["events"]:
        kind = event["kind"]
        counts[kind] += 1
        if kind in ("contact", "hit") and event["call"] not in paid:
            counts[kind+"_no_loss"] += 1
    for loss in losses:
        src = loss.source
        if src and src.actor is not None:
            check(src.actor in actors, "unrecognized actor")
        if src and src.kind == "trap_bullet":
            check(src.shot in raw["course"]["ids"], "unrecognized trap shot")
        counts["loss_"+(src.kind if src else "unknown")] += 1
    if data["events"] or losses:
        incidents.append(dict(seq=raw["seq"], time=raw["time"], events=data["events"],
                              losses=[asdict(loss) for loss in losses]))


@torch.no_grad()
def play(net, client, sites, sides):
    # Keep the archived environment construction and the original red roster checks.
    env = arena(sites, trap=sides, attack=True)
    env.base.client = client
    trace, incidents, counts = [], [], Counter()
    damage = dt = 0.
    try:
        _, start = env.reset()
        first = env.last_raw
        validate(first, sites)
        inspect_frame(first, timed=bool(sides))
        audit = DamageAudit(first)
        waves = TimedRows(first, sides) if sides else None
        while True:
            prev = env.last_raw
            policy = {k:v for k,v in prev.items() if k != "damage_probe"}
            a, choice = decide(net, policy, 3, env.lock, env.button, None)
            if choice is not None:
                # ADR-190 records the residual critic plus the remaining survival return.
                choice["v"] += .1 * max(0., 60. - (prev["time"] - start["game_time"]))
            _, reward, done, trunc, info = env.step(np.array(decode(a)))
            raw = env.last_raw
            check(not trunc and not info["death_delta"] and not info["applied_bonus"]
                  and reward == info["survival_reward"] and 0 < info["dt"] <= .200001
                  and not info["nonfinite_obs_fields"] and ("course" in raw) == bool(sides),
                  "invalid step or death")
            receipt(raw, audit, info, counts, incidents)
            if waves:
                waves.observe(raw)
            damage += info["damage_taken"]
            dt = max(dt, info["dt"])
            trace.append([info["seq"], a, reward, None if choice is None else [choice["v"], choice["logp"]]])
            if done:
                break
        seconds = info["game_time"] - start["game_time"]
        check(seconds >= 60-1e-8 and damage == 3 - audit.ledger.hp and
              abs(sum(t[2] for t in trace) - (6 - damage)) < 1e-6, "episode mismatch")
        if waves:
            waves.finish()
            check(waves.slot == 6, "incomplete timed course")
        if isinstance(client, Wire):
            client.finish()
        return dict(trace=trace, incidents=incidents, row=dict(
            first=first["seq"], last=raw["seq"], episode=first["damage_probe"]["episode"],
            steps=len(trace), seconds=round(seconds, 4), damage=damage,
            max_dt=round(dt, 4), counts=dict(counts), waves=waves.waves if waves else []))
    finally:
        env.close()


def capture(net, folder, sites, sides, *, body=False):
    client = TraceClient(DamageClient(sites, sides, body=body))
    offset = LOG.stat().st_size
    enabled = gc.isenabled()
    gc.collect()
    gc.disable()
    try:
        result = play(net, client, sites, sides)
        save(folder/"live.json", result)
    finally:
        if enabled:
            gc.enable()
        client.close()
        client.save(folder/"wire.jsonl")
        try:
            wait_for_pause(offset)
            (folder/"paused").touch(exist_ok=False)
        finally:
            with LOG.open("rb") as f:
                f.seek(offset)
                (folder/"plugin.log").write_bytes(f.read())


def trial(net, folder, sites, sides, live, *, body=False, replay=playback):
    if live:
        folder.mkdir()
        capture(net, folder, sites, sides, body=body)
    path = folder/"wire.jsonl"
    log = (folder/"plugin.log").read_text(encoding="utf8", errors="replace")
    check("[idle] tcp-disconnect paused=True" in log and "[damage]" not in log, "plugin or pause")
    result = play(net, Wire(replay(path, sites, sides)), sites, sides)
    check(result == read(folder/"live.json"), "offline divergence")
    row = result["row"]
    if row["waves"] and row["waves"][-1]["fire"]:
        last = row["waves"][-1]
        cleanups = [json.loads(s.split("[wall] cleanup ")[1]) for s in log.splitlines() if "[wall] cleanup " in s]
        check(any(c["ids"] == last["ids"] and c["fire"] == last["fire"] and not c["remaining"]
                  for c in cleanups), "missing cleanup")
    with path.open(encoding="utf8") as stream:
        sent = json.loads(next(stream))
        ack = next(e for line in stream if (e:=json.loads(line))["kind"] == "recv"
                   and e["raw"]["reset_ack_seq"] == sent["request"]["seq"])
    row.update(wire=sha(path), reset_ms=round((ack["at_ns"]-sent["at_ns"])/1e6, 2))
    confirm(folder/"accepted.json", row, live)
    print(folder.name, row["seconds"], "s", row["damage"], "damage", row["counts"], flush=True)
    return row


def restore(net, folder, live):
    row, _ = episode(net.base, MODEL, (), folder, live=live, probe=True)
    path = folder/str(read(folder/"accepted.json")["attempt"])/"wire.jsonl"
    with path.open(encoding="utf8") as stream:
        raw = json.loads(list(stream)[-1])["raw"]
    check(raw["seq"] == row["first"] and raw["player"]["hp"] == 3 and
          not any(k in raw for k in ("damage_probe", "attack_version", "course")), "unclean restore")
    return row["first"]


def execute(root, live=False):
    torch.set_num_threads(1)
    net = frozen()
    cfg = read(ARCHIVE/"setup.json")["cfg"]
    if live:
        check(sha(DLL) == PLUGIN and sha(CONFIG) == cfg, "wrong plugin or config")
        root.mkdir(parents=True, exist_ok=False)
    trials = plan()
    confirm(root/"setup.json", dict(model=DIGEST, dll=PLUGIN, cfg=cfg, plan=trials), live)
    rows = []
    try:
        for case in trials:
            folder = root/case["name"]
            row = trial(net, folder, case["sites"], case["sides"], live)
            check(not rows or row["episode"] > rows[-1]["episode"], "episode reused")
            rows.append(row)
    except Exception:
        if live:
            (root/"failure.txt").write_text(traceback.format_exc(), encoding="utf8")
            if (folder/"paused").is_file():
                restore(net, root/"restore", True)
        raise
    seq = restore(net, root/"restore", live)
    check(sha(MODEL) == DIGEST, "model changed")
    total = sum((Counter(r["counts"]) for r in rows), Counter())
    report = dict(episodes=len(rows), restore_seq=seq, counts=dict(total),
                  steps=sum(r["steps"] for r in rows), damage=sum(r["damage"] for r in rows))
    confirm(root/"report.json", report, live)
    print(report, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    execute(args.root, args.live)
