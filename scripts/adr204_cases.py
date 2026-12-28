"""Read-only cross-check of event time, actual command, prior visible source and policy input."""
import argparse
import json
import math
from pathlib import Path

from etg_gym.course_survival import project
from scripts.adr204_damage import check, read, sha


def review(root):
    cases = []
    for trial in read(root/"setup.json")["plan"]:
        folder = root/trial["name"]
        accepted = read(folder/"accepted.json")
        check(sha(folder/"wire.jsonl") == accepted["wire"], "wire changed")
        with (folder/"wire.jsonl").open(encoding="utf8") as f:
            wire = [json.loads(line) for line in f]
        raw = {e["raw"]["seq"]:e["raw"] for e in wire if e["kind"] == "recv"}
        sent = {e["request"]["seq"]:e["request"] for e in wire if e["kind"] == "send"}
        data = read(folder/"live.json")
        cmds = {raw[q]["last_action_seq"]:(q, a, choice is None) for q,a,_,choice in data["trace"]}
        identities = {}
        for q in range(accepted["first"], accepted["last"]+1):
            frame = raw[q]
            ids = dict(frame["damage_probe"]["shots"])
            for b in frame["projectiles"]["items"]:
                uid = b.get("shot_id", b.get("course_id"))
                gen = ids[uid]
                if gen:
                    key = (uid, b.get("source_id"))
                    check(identities.setdefault(gen, key) == key, "generation changed owner")
        for incident in data["incidents"]:
            seq = incident["seq"]
            pre = raw[seq-1]
            for loss in incident["losses"]:
                event = next(e for e in incident["events"] if e["call"] == loss["call"] and e["kind"] == "damaged")
                src = loss["source"] or {}
                action = event["action"]
                ack, a, locked = cmds[action]
                decision = raw[ack-1]
                _, geom = project(decision, red_count=3)
                row = dict(trial=trial["name"], seq=seq, loss=loss, event_action=action,
                           receipt_action=raw[seq]["last_action_seq"], move=sent[action]["move"],
                           locked=locked, rolling=event["rolling"], decision_seq=ack-1,
                           prior_rolling=pre["player"]["rolling"], chosen_body_margin=float(geom[a,5]))
                if src.get("shot"):
                    key = [src["shot"], src["generation"]]
                    check(key[1] not in identities or identities[key[1]] == (key[0], src["actor"]),
                          "source contradicts visible identity")
                    row.update(visible_before=key in pre["damage_probe"]["shots"],
                               visible_after=key in raw[seq]["damage_probe"]["shots"])
                if src.get("actor"):
                    history = []
                    for q in range(max(accepted["first"], seq-8), seq):
                        r = raw[q]
                        enemy = next(e for e in r["room"]["enemies"] if e["actor_id"] == src["actor"])
                        p, gun = r["player"], enemy["gun"]
                        def distance(obj):
                            return round(math.hypot(obj["x"]-p["x"], obj["y"]-p["y"]), 4)
                        history.append(dict(seq=q, lead_s=round(event["time"]-r["time"], 4),
                                            center=distance(enemy), muzzle=distance(gun) if gun else None,
                                            prefire=gun and gun["prefire"], shots=r["projectiles"]["count"],
                                            move=sent[r["last_action_seq"]]["move"]))
                    row["history"] = history
                cases.append(row)
    check(sum(x["loss"]["amount"] for x in cases) == read(root/"report.json")["damage"], "missing loss")
    return cases


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    print(json.dumps(review(parser.parse_args().root), indent=2, allow_nan=False))
