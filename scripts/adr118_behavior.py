"""Read-only movement diagnostics on recorded fixed-room decisions."""
import argparse
from collections import Counter, defaultdict
import json

import numpy as np

if __package__:
    from .adr116_sampling import ROOT, REPORTS, load, read_rows, sha, schedule
else:
    from adr116_sampling import ROOT, REPORTS, load, read_rows, sha, schedule

from etg_gym.mpc import paths, threat_gaps


def classify(bullet, enemy, invulnerable, previous, action):
    """Use only the pre-action path forecasts and the two commands."""
    if invulnerable:
        return "invulnerable", None, False, False
    gaps = np.minimum(bullet, enemy)
    exposed = gaps[0, 0].min() <= 0
    feasible = gaps.min(-1).max(-1) > 0
    risk = bool(exposed and feasible[1:].any())
    urgent = bool(risk and gaps[0, 0, :3].min() <= 0)
    # When staying is clear, continuing the last heading may still be unsafe.
    ref = 0 if exposed else previous
    sources = [k for k, g in (("bullet", bullet), ("enemy", enemy)) if g[ref, ref].min() <= 0]
    source = "+".join(sources) or None
    if exposed and not risk:
        label = "no_clear_move"
    elif action == 0:
        if exposed:
            label = "exposed_stop"
        else:
            label = "brake" if source else "observe"
    elif not feasible[action]:
        label = "exposed_move"
    elif exposed:
        label = "escape"
    elif source and action != previous:
        label = "redirect"
    else:
        label = "other_move"
    return label, source, risk, urgent


def decisions(rows, *, previous=0, age=0):
    """Human recordings can have an executed command before the first pair."""
    for step, (before, after) in enumerate(zip(rows, rows[1:]), 1):
        raw = before["raw"]
        action = after["action"]
        _, curve = paths(raw)
        bullet, enemy = threat_gaps(raw, curve)
        label, source, risk, urgent = classify(bullet, enemy, raw["player"]["invuln"], previous, action)
        enemies = raw["room"]["enemies"]
        yield dict(step=step, prior=age, action=action, label=label, source=source,
                   risk=risk, urgent=urgent, hit=after["info"]["damage_taken"] > 0,
                   enemies=len(enemies), enemy_moving=any(o["vx"] or o["vy"] for o in enemies),
                   enemy_at_stop=bool(enemy[0, 0].min() <= 0),
                   enemy_on_path=bool(enemy[action, action].min() <= 0),
                   displacement=after["info"]["displacement"])
        age = 0 if action else age+1
        previous = action


def responses(events):
    """One observation-to-risk transition per stop, including its restart decision."""
    seen = set()
    for i in range(1, len(events)):
        event = events[i]
        start = i-event["prior"]
        if start in seen or events[i-1]["label"] != "observe" or not event["risk"]:
            continue
        seen.add(start)
        window = events[i:i+3]
        move = next((j for j, e in enumerate(window) if e["action"]), None)
        if move is not None:
            yield ("immediate" if move == 0 else "delayed"), window[move]["displacement"]
        else:
            yield ("held" if len(window) == 3 else "truncated"), None


def summarize(tapes):
    groups = defaultdict(Counter)
    risk_actions = defaultdict(Counter)
    enemies = Counter()
    counts, transitions, sources = Counter(), Counter(), Counter()
    examples = {}
    for name, path in tapes:
        events = list(decisions(read_rows(path)))
        counts["tapes"] += 1
        for e in events:
            group = groups[e["label"]]
            for c in (counts, group):
                c["steps"] += 1
                c["hits"] += int(e["hit"])
                c["stops"] += int(not e["action"])
                c["stop_hits"] += int(not e["action"] and e["hit"])
            if e["risk"]:
                sources[e["source"]] += 1
                risk_actions[e["label"]]["steps"] += 1
                risk_actions[e["label"]]["hits"] += int(e["hit"])
            enemies["present"] += int(e["enemies"] > 0)
            for k in ("enemy_moving", "enemy_at_stop", "enemy_on_path"):
                enemies[k] += int(e[k])
            if e["prior"] >= 6:
                counts["risk"] += int(e["risk"])
                counts["near"] += int(e["urgent"])
                counts["long_steps"] += int(not e["action"])
                counts["long_hits"] += int(not e["action"] and e["hit"])
        for response, displacement in responses(events):
            transitions[response] += 1
            if displacement is not None and displacement > 0:
                transitions["displaced"] += 1
        if name in ("ep014", "det01"):
            examples[name] = [e for e in events if (e["urgent"] and e["prior"] >= 6) or e["hit"]]
    assert counts["steps"] == sum(g["steps"] for g in groups.values())
    assert sum(sources.values()) == sum(r["steps"] for r in risk_actions.values())
    return dict(counts=counts, groups=dict(groups), risk_sources=sources,
                risk_actions=dict(risk_actions), enemy_diagnostics=enemies,
                observation_to_risk=transitions, examples=examples)


def audit():
    combined = load(REPORTS / "adr117-sampling.json")
    first = load(REPORTS / "adr116-sampling.json")["summary"]
    extra = combined["supplement"]["summary"]
    assert combined["complete"] and extra["complete"]
    tapes = []
    for summary, folder in ((first, "adr116_sampling"), (extra, "adr117_live")):
        for record in summary["records"]:
            name = record["name"]
            path = ROOT / "artifacts" / folder / (name+".jsonl")
            assert sha(path.with_suffix(".json")) == record["sha256"]
            assert sha(path) == load(path.with_suffix(".json"))["tape_sha256"]
            tapes.append((name, path))
    assert [n for n, _ in tapes] == [n for n, _ in schedule()]
    sampled = summarize(tapes)
    det_path = ROOT / "artifacts/adr115_ppo/formal/det01.jsonl"
    det = summarize([("det01", det_path)])
    ref = load(REPORTS / "adr115-stop.json")
    for key in ("steps", "hits", "stop_hits", "long_hits", "long_steps"):
        assert sampled["counts"][key] == combined["totals"][key]
        assert det["counts"][key] == ref["stats"][key]
    for key in ("risk", "near"):
        assert sampled["counts"][key] == combined["totals"][key]
        assert det["counts"][key] == ref["groups"][key]["steps"]
    assert sampled["counts"]["stops"] == 17666
    assert [e["step"] for e in sampled["examples"]["ep014"] if e["hit"]] == [150]
    assert [e["step"] for e in det["examples"]["det01"] if e["hit"]] == [143, 596]
    return dict(sampled=sampled, deterministic_prefix=det, det_sha256=sha(det_path))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = audit()
    out = REPORTS / "adr118-behavior.json"
    if args.write:
        out.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    assert load(out) == result
    print(json.dumps(result, indent=2))
