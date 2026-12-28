"""Frozen collision capture. Default is strict offline replay without the body extension."""
import argparse
from collections import Counter
import json
from pathlib import Path
import traceback

import torch

from etg_gym.body_collision import _pairs
from scripts import adr204_damage as d
from scripts.adr190_red import check, read, sha

PLUGIN = "1bf8789a7275ffd91ac0bd1c3a4cdb397f4aa6cf255a1844499883e9ba43d014"
FIELDS = ("body", "body_center", "body_id", "center_box", "body_pairs")


def plan():
    setup = read(d.ARCHIVE/"setup.json")
    return [dict(name=f"{group}{i+1}", sites=setup["eval_sites"][i],
                 sides=setup["eval_sides"][i] if group == "sides" else False)
            for group in ("ordinary", "sides") for i in range(6)]


def validate_snapshot(raw):
    version = raw.get("body_version")
    check(type(version) is int and version == 1, "body version")
    p, enemies = raw["player"], raw["room"]["enemies"]
    check(len(enemies) == raw["room"]["all"] == 3, "truncated enemies")
    check(p.get("body_id") == raw["damage_probe"]["player"], "wrong player")
    check(all(e.get("body_id") == e["actor_id"] for e in enemies)
          and len({e["body_id"] for e in enemies}) == 3, "wrong enemy")
    for obj in [p, *enemies]:
        check(all(key in obj for key in FIELDS[:-1]) and obj["body"], "unknown collider data")
    _pairs(raw)


def playback(path, sites, sides):
    for item in d.playback(path, sites, sides):
        if item["kind"] == "send":
            req = item["request"]
            if req["reset"]:
                check(type(req.get("body_probe")) is int and req.pop("body_probe") == 1, "missing body probe")
            else:
                check("body_probe" not in req, "body probe outside reset")
        elif item["kind"] == "recv":
            raw = item["raw"]
            validate_snapshot(raw)
            del raw["body_version"]
            for actor in [raw["player"], *raw["room"]["enemies"]]:
                for key in FIELDS:
                    actor.pop(key, None)
        yield item


def restore(net, folder, live):
    seq = d.restore(net, folder, live)
    attempt = folder/str(read(folder/"accepted.json")["attempt"])
    with (attempt/"wire.jsonl").open(encoding="utf8") as stream:
        raw = json.loads(list(stream)[-1])["raw"]
    check("body_version" not in raw and not raw["projectiles"]["count"]
          and len(raw["room"]["enemies"]) == 2 and not raw["player"]["rolling"]
          and not raw["player"]["invuln"] and all(
              not set(FIELDS).intersection(actor) for actor in [raw["player"], *raw["room"]["enemies"]]),
          "unclean body restore")
    check("[idle] tcp-disconnect paused=True" in (attempt/"plugin.log").read_text(
          encoding="utf8", errors="replace"), "restore not paused")
    return seq


def execute(root, live=False):
    torch.set_num_threads(1)
    net = d.frozen()
    cfg = read(d.ARCHIVE/"setup.json")["cfg"]
    if live:
        check(sha(d.DLL) == PLUGIN and sha(d.CONFIG) == cfg, "wrong plugin or config")
        root.mkdir(parents=True, exist_ok=False)
    trials = plan()
    d.confirm(root/"setup.json", dict(model=d.DIGEST, dll=PLUGIN, cfg=cfg, plan=trials), live)
    rows = []
    for case in trials:
        folder = root/case["name"]
        try:
            row = d.trial(net, folder, case["sites"], case["sides"], live, body=True, replay=playback)
            check(not rows or row["episode"] > rows[-1]["episode"], "episode reused")
            rows.append(row)
        except Exception:
            if live:
                (root/"failure.txt").write_text(traceback.format_exc(), encoding="utf8")
                if (folder/"paused").is_file():
                    restore(net, root/"restore", True)
            raise
    seq = restore(net, root/"restore", live)
    check(sha(d.MODEL) == d.DIGEST, "model changed")
    total = sum((Counter(r["counts"]) for r in rows), Counter())
    report = dict(episodes=len(rows), restore_seq=seq, counts=dict(total),
                  steps=sum(r["steps"] for r in rows), damage=sum(r["damage"] for r in rows))
    d.confirm(root/"report.json", report, live)
    print(report, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    execute(args.root, args.live)
