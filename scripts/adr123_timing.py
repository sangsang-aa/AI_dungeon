"""Episode-wise timing and out-of-fold action surprise, training sources only."""
import argparse
from collections import Counter
import json

import numpy as np
import torch

if __package__:
    from .adr119_human_behavior import (REPORTS, ROOT, SESSIONS, excluded_pairs, human_events,
                                        load, measure, move, prepare, read_rows, sha, validate)
else:
    from adr119_human_behavior import (REPORTS, ROOT, SESSIONS, excluded_pairs, human_events,
                                       load, measure, move, prepare, read_rows, sha, validate)


def surprise(prev, target, game):
    """Every row uses counts from other games, including when numbering repeats."""
    prev, target, game = map(np.asarray, (prev, target, game))
    assert prev.shape == target.shape == game.shape and len(np.unique(game)) > 1
    age = np.ones(len(prev), dtype=int)
    for i in range(1, len(prev)):
        if game[i] == game[i-1]:
            assert prev[i] == target[i-1]
            if prev[i] == prev[i-1]:
                age[i] = min(age[i-1]+1, 6)
    key = 6*prev + age-1
    p = np.empty((len(key), 9))
    for g in np.unique(game):
        test = game == g
        counts = np.ones((54, 9))
        np.add.at(counts, (key[~test], target[~test]), 1.)
        p[test] = (counts/counts.sum(1, keepdims=True))[key[test]]
    return -np.log(p[np.arange(len(key)), target]), p.argmax(1)


def stop_runs(prev, events, pred):
    """Indices refer to decision pairs within one recording."""
    assert len(prev) == len(events) == len(pred)
    i = 0
    while i < len(prev):
        if prev[i]:
            i += 1
            continue
        start = i
        while i < len(prev) and not prev[i]:
            i += 1
        exit_at = i-1 if events[i-1]["action"] else None
        risk = next((j for j in range(start, i) if events[j]["risk"]), None)
        first = next((j for j in range(start, i) if pred[j]), None)
        response = None if risk is None else next((j for j in range(risk, i) if pred[j]), None)
        displacement = None
        if exit_at is not None:
            for j in range(exit_at, len(events)):
                if not events[j]["action"]:
                    break
                if events[j]["displacement"] > 0:
                    displacement = j
                    break
        yield dict(start=start, risk=risk, first=first, response=response, exit=exit_at,
                   displacement=displacement, missed=exit_at is not None and not pred[exit_at],
                   risk_exit=exit_at is not None and events[exit_at]["risk"],
                   hits=sum(e["hit"] for e in events[start:i]))


def delay(a, b):
    if a is None:
        return "none"
    assert a >= b
    return str(a-b) if a-b <= 2 else "3+"


def summarize(runs):
    closed = [r for r in runs if r["exit"] is not None]
    risk = [r for r in closed if r["risk"] is not None]
    def counts(group, last, first):
        return dict(Counter(delay(r[last], r[first]) if r[first] is not None else "none" for r in group))
    def leads(group):
        return counts(group, "exit", "first")
    return dict(total=len(runs), opening=sum(r["start"] == 0 for r in runs),
                censored=len(runs)-len(closed), closed=len(closed), risk=len(risk),
                censored_risk=sum(r["risk"] is not None and r["exit"] is None for r in runs),
                all_leads=leads(closed), risk_leads=leads(risk),
                risk_to_exit=counts(risk, "exit", "risk"),
                risk_to_suggestion=counts(risk, "response", "risk"),
                before_risk=sum(r["first"] is not None and r["first"] < r["risk"] for r in risk),
                risk_exit_leads=leads([r for r in risk if r["risk_exit"]]),
                missed_leads=leads([r for r in risk if r["risk_exit"] and r["missed"]]),
                exit_to_displacement=counts(risk, "displacement", "exit"),
                hits=sum(r["hits"] for r in risk))


def profile(prev, target, game, risk, pred):
    scores, history = surprise(prev, target, game)
    starts = (prev == 0) & (target != 0)
    change = prev != target
    groups = dict(stay=(prev == 0) & ~change, keep=(prev != 0) & ~change, start=starts,
                  stop=(prev != 0) & (target == 0), turn=(prev != 0) & (target != 0) & change,
                  risk_start=starts & risk, other_start=starts & ~risk,
                  missed=starts & risk & (pred == 0), followed=starts & risk & (pred != 0),
                  risk_wait=risk & (prev == 0) & ~change)
    assert sum(int(m.sum()) for m in list(groups.values())[:5]) == len(prev)
    q = float(np.quantile(scores, .9))
    high = scores >= q
    result = {}
    for name, m in groups.items():
        result[name] = dict(n=int(m.sum()), mean=round(float(scores[m].mean()), 5),
                            high=int(high[m].sum()), history_exact=int((history[m] == target[m]).sum()),
                            ppo_exact=int((pred[m] == target[m]).sum()))
    return dict(groups=result, cutoff=round(q, 5), high=int(high.sum()),
                high_switches=int((high & change).sum()), history_exact=int((history == target).sum()))


@torch.no_grad()
def audit():
    model, digest = prepare()
    ref = load(REPORTS / "adr119-human-behavior.json")
    data = load(REPORTS / "adr110-clean-bc.json")["data"]
    path = ROOT / "artifacts/adr110_clean_bc/train.npz"
    assert digest == ref["checkpoint"] and sha(path) == data["train_sha256"] == ref["train_sha256"]
    with np.load(path, allow_pickle=False) as saved:
        x, prev, target, ids = (saved[k] for k in ("obs", "prev", "target", "source"))
    games, times, pairs = [], [], []
    for b, session in enumerate(data["sessions"][:2], 1):
        for n in range(1, 6):
            name = f"{session}/episode_{n:04d}.jsonl"
            assert sha(SESSIONS / name) == data["files"][name]
            rows = read_rows(SESSIONS / name)
            validate(rows)
            skip = excluded_pairs(session, n, list(map(move, rows)))
            events = human_events(rows, skip)
            games.append((name, move(rows[skip]), events))
            for row, e in zip(rows[skip:-1], events, strict=True):
                pairs.append((b, n, row["seq"], move(row), e["action"]))
                times.append(1-(row["t"]-rows[0]["t"])/60)
    assert measure(games) == ref["training"] and len(pairs) == 8388
    np.testing.assert_array_equal(pairs, np.column_stack((ids, prev, target)))
    clock = torch.tensor(times, dtype=torch.float32)[:, None, None].expand(-1, 9, 1)
    obs = torch.cat((torch.from_numpy(x), clock), dim=-1)
    pred = model.policy.get_distribution(obs).distribution.logits.argmax(1).numpy()
    risk = np.array([e["risk"] for _, _, events in games for e in events])
    waiting = risk & (prev == 0)
    assert waiting.sum() == 227 and (waiting & (target != 0)).sum() == 112
    assert (waiting & (target != 0) & (pred == 0)).sum() == 31
    assert (waiting & (target == 0) & (pred != 0)).sum() == 63
    runs = []
    offset = 0
    for index, (_, _, events) in enumerate(games):
        s = slice(offset, offset+len(events))
        for r in stop_runs(prev[s], events, pred[s]):
            runs.append(dict(game=index+1, **r))
        offset += len(events)
    summary = summarize(runs)
    assert summary["closed"] == ref["training"]["totals"]["starts"]
    assert sum(summary["missed_leads"].values()) == 31
    game = (ids[:, 0]-1)*5 + ids[:, 1]
    assert len(np.unique(game)) == 10
    return dict(checkpoint=digest, train_sha256=sha(path), timing=summary,
                history=profile(prev, target, game, risk, pred),
                risk_runs=[r for r in runs if r["risk"] is not None])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    result = audit()
    out = REPORTS / "adr123-timing.json"
    if parser.parse_args().write:
        out.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    assert load(out) == result
    print(result["timing"], result["history"])
