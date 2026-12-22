"""Compare recorded human and sampled play, then score the same held-out states."""
import argparse
from collections import Counter, defaultdict
import json
from math import hypot

import numpy as np
import torch

if __package__:
    from .adr109_human import move, reconstruct_raw, validate
    from .adr110_clean import SESSIONS, excluded_pairs, source_hashes
    from .adr112_starts import heldout
    from .adr116_sampling import ORIGINAL, PREFIX, ROOT, REPORTS, load, prepare, read_rows, schedule, sha
    from .adr118_behavior import decisions, responses
else:
    from adr109_human import move, reconstruct_raw, validate
    from adr110_clean import SESSIONS, excluded_pairs, source_hashes
    from adr112_starts import heldout
    from adr116_sampling import ORIGINAL, PREFIX, ROOT, REPORTS, load, prepare, read_rows, schedule, sha
    from adr118_behavior import decisions, responses

from etg_gym.mpc import paths, threat_gaps


def human_events(rows, skip):
    """The first kept state already includes a command. Do not manufacture a reset."""
    history = [move(r) for r in rows[:skip+1]]
    age = next((i for i, a in enumerate(reversed(history)) if a), len(history))
    tape = [dict(raw=reconstruct_raw(rows[skip]))]
    for a, b in zip(rows[skip:], rows[skip+1:]):
        p, q = a["player"], b["player"]
        info = dict(damage_taken=p["hp"]-q["hp"],
                    displacement=hypot(q["x"]-p["x"], q["y"]-p["y"]))
        tape.append(dict(raw=reconstruct_raw(b), action=move(b), info=info))
    return list(decisions(tape, previous=history[-1], age=age))


def clear(e):
    return e["label"] != "invulnerable" and e["source"] is None


def measure(games):
    totals, transitions, risk, directions = Counter(), Counter(), Counter(), Counter()
    labels = defaultdict(Counter)
    per_game = []
    for name, initial, events in games:
        c = Counter()
        prev = initial
        for e in events:
            a, label = e["action"], e["label"]
            labels[label]["steps"] += 1
            labels[label]["hits"] += int(e["hit"])
            c["steps"] += 1
            c["hits"] += int(e["hit"])
            c["stops"] += int(a == 0)
            c["stop_hits"] += int(a == 0 and e["hit"])
            c["starts"] += int(prev == 0 and a != 0)
            c["switches"] += int(prev is not None and a != prev)
            if e["prior"] >= 6:
                c["long_steps"] += int(a == 0)
                c["near"] += int(e["urgent"])
                c["near_starts"] += int(e["urgent"] and a != 0)
            if e["risk"]:
                risk[label] += 1
                if a:
                    directions[str(a)] += 1
            if clear(e) and prev is not None:
                if prev:
                    c["clear_moving"] += 1
                    c["same"] += int(a == prev)
                    c["turn"] += int(a != prev and a != 0)
                    c["brake_clear"] += int(a == 0)
                else:
                    c["clear_still"] += 1
                    c["stay"] += int(a == 0)
            prev = a
        assert c["same"] + c["turn"] + c["brake_clear"] == c["clear_moving"]
        for response, d in responses(events):
            transitions[response] += 1
            transitions["displaced"] += int(d is not None and d > 0)
        totals.update(c)
        per_game.append(dict(name=name, counts=c))
    assert totals["steps"] == sum(v["steps"] for v in labels.values())
    assert sum(directions.values()) == risk["escape"] + risk["exposed_move"]
    return dict(totals=totals, labels=dict(labels), observation_to_risk=transitions,
                risk_actions=risk, risk_directions=directions, games=per_game)


def compare(prob, prev, target, mask):
    """Expected counts on a fixed set of states, not a rollout."""
    p, prev, target = prob[mask], prev[mask], target[mask]
    best = p.argmax(1)
    idx = np.arange(len(p))
    return dict(n=len(p), human_stop=int((target == 0).sum()), top_stop=int((best == 0).sum()),
                top_exact=int((best == target).sum()), expected_stop=round(float(p[:, 0].sum()), 4),
                expected_exact=round(float(p[idx, target].sum()), 4),
                human_repeat=int((prev == target).sum()), top_repeat=int((best == prev).sum()),
                expected_repeat=round(float(p[idx, prev].sum()), 4))


@torch.no_grad()
def score(model, data, games):
    rows, (x, prev, target) = heldout(data["sessions"][2], data["files"])
    times = [1-(r["t"]-game[0]["t"])/60 for game in rows for r in game[:-1]]
    clock = torch.tensor(times, dtype=torch.float32)[:, None, None].expand(-1, 9, 1)
    p = model.policy.get_distribution(torch.cat((x, clock), dim=-1)).distribution.probs.numpy().astype(float)
    assert p.shape == (4367, 9) and np.allclose(p.sum(1), 1.)
    events = [e for _, _, group in games for e in group]
    prev, target = prev.numpy(), target.numpy()
    assert np.array_equal(target, [e["action"] for e in events])
    assert np.array_equal(prev, [move(r) for game in rows for r in game[:-1]])
    free = np.array([clear(e) for e in events])
    risk = np.array([e["risk"] for e in events])
    masks = dict(all=np.ones(len(p), bool), starts=(prev == 0) & (target != 0),
                 holds=(prev == 0) & (target == 0), clear_still=free & (prev == 0),
                 clear_moving=free & (prev != 0), risk=risk, risk_still=risk & (prev == 0),
                 risk_moving=risk & (prev != 0), risk_starts=risk & (prev == 0) & (target != 0))
    result = {k: compare(p, prev, target, mask) for k, mask in masks.items()}
    assert result["all"]["top_exact"] == 2975
    assert (result["starts"]["n"], result["starts"]["top_stop"], result["starts"]["top_exact"]) == (235, 200, 17)
    assert result["holds"]["n"] - result["holds"]["top_stop"] == 47
    # Compare all feasible directions, not just the target the player chose.
    feasible = np.zeros_like(p, dtype=bool)
    for i, r in enumerate(r for game in rows for r in game[:-1]):
        if risk[i]:
            raw = reconstruct_raw(r)
            gaps = np.minimum(*threat_gaps(raw, paths(raw)[1]))
            feasible[i, 1:] = gaps[1:].min(-1).max(-1) > 0
            assert feasible[i, target[i]] == (events[i]["label"] == "escape")
    for key in ("risk", "risk_still", "risk_moving", "risk_starts"):
        ids = np.flatnonzero(masks[key])
        result[key].update(human_clear=int(feasible[ids, target[ids]].sum()),
                           top_clear=int(feasible[ids, p[ids].argmax(1)].sum()),
                           expected_clear=round(float((p[ids]*feasible[ids]).sum()), 4))
    return result


def humans(data, model):
    clean = ROOT / "artifacts/adr110_clean_bc/train.npz"
    assert sha(clean) == data["train_sha256"] and source_hashes() == data["files"]
    train, test, pairs = [], [], []
    for batch, session in enumerate(data["sessions"], 1):
        for number in range(1, 6):
            name = f"{session}/episode_{number:04d}.jsonl"
            rows = read_rows(SESSIONS / name)
            validate(rows)
            assert rows[0]["episode"] == number
            skip = excluded_pairs(session, number, list(map(move, rows)))
            events = human_events(rows, skip)
            game = (name, move(rows[skip]), events)
            if batch == 3:
                assert not skip
                test.append(game)
            else:
                train.append(game)
                pairs.extend((batch, number, r["seq"], move(r), e["action"])
                             for r, e in zip(rows[skip:-1], events, strict=True))
    with np.load(clean, allow_pickle=False) as saved:
        np.testing.assert_array_equal(pairs, np.column_stack([saved[k] for k in ("source", "prev", "target")]))
    result = dict(training=measure(train), heldout=measure(test), same_states=score(model, data, test))
    for split, n, near in (("training", 8388, 13), ("heldout", 4367, 2)):
        c = result[split]["totals"]
        assert c["steps"] == n and c["near"] == near
    assert result["training"]["totals"]["near_starts"] == 10
    return result


def sampled():
    first = load(REPORTS / "adr116-sampling.json")["summary"]
    extra = load(REPORTS / "adr117-sampling.json")["supplement"]["summary"]
    games = []
    for i, (job, entry) in enumerate(zip(schedule(), first["records"]+extra["records"], strict=True)):
        name, seed = job
        folder = ORIGINAL if i < PREFIX else ROOT / "artifacts/adr117_live"
        path = folder / (name+".json")
        assert sha(path) == entry["sha256"] and entry["name"] == name
        info = load(path)
        assert sha(path.with_suffix(".jsonl")) == info["tape_sha256"] and seed == info["seed"]
        games.append((name, None, list(decisions(read_rows(path.with_suffix(".jsonl"))))))
    result = measure(games)
    ref = load(REPORTS / "adr118-behavior.json")["sampled"]
    assert result["observation_to_risk"] == ref["observation_to_risk"]
    assert result["risk_actions"] == {k: v["steps"] for k, v in ref["risk_actions"].items()}
    assert result["labels"] == {k: dict(steps=v["steps"], hits=v["hits"]) for k, v in ref["groups"].items()}
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    model, digest = prepare()
    data = load(REPORTS / "adr110-clean-bc.json")["data"]
    result = humans(data, model)
    result.update(checkpoint=digest, train_sha256=data["train_sha256"], sampled=sampled())
    out = REPORTS / "adr119-human-behavior.json"
    if args.write:
        out.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    assert load(out) == result
    for k in ("training", "heldout", "sampled"):
        print(k, json.dumps({key: v for key, v in result[k].items() if key != "games"}))
    print(json.dumps(result["same_states"], indent=2))
