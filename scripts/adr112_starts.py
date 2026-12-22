"""Read-only paired first departures on the third human recording session."""
import argparse
from collections import Counter
import json

import torch

if __package__:
    from .adr085_mpc import Arena, assess, features, reconstruct_raw, tensors
    from .adr102_coverage import hazard, read_rows
    from .adr109_human import follow, move, outcome, validate
    from .adr110_bc import LEARNED_OUT, PPO, ROOT, SEED, action_groups, restart_metrics
    from .adr110_clean import REPORTS, SESSIONS, sha
else:
    from adr085_mpc import Arena, assess, features, reconstruct_raw, tensors
    from adr102_coverage import hazard, read_rows
    from adr109_human import follow, move, outcome, validate
    from adr110_bc import LEARNED_OUT, PPO, ROOT, SEED, action_groups, restart_metrics
    from adr110_clean import REPORTS, SESSIONS, sha


def paired(old, new):
    if old:
        return "both" if new else "removed"
    return "added" if new else "neither"


def counts(labels):
    values = Counter(dict.fromkeys(("both", "added", "removed", "neither"), 0))
    values.update(labels)
    return dict(values)


def direction(action, human):
    if not action or not human:
        return None
    d = abs(action - human)
    return "same" if d == 0 else "adjacent" if d in (1, 7) else "other"


def departures(rows, original, zero):
    """Retain all human exits and the union of false starts, keyed by the observation."""
    events = []
    for i, (a, b, old, new) in enumerate(zip(rows[:-1], rows[1:], original, zero, strict=True)):
        if move(a):
            continue
        if not i or move(rows[i-1]):
            start = a["seq"]
        if not (move(b) or old or new):
            continue
        future = follow(rows, i)
        offset = future["command"]
        human = move(rows[i+offset]) if offset else None
        data = {k: v for k, v in future.items() if k != "trace"}
        data.update(episode=a["episode"], seq=a["seq"], start=start, target=move(b),
                    original=old, zero=new, group=paired(old, new), human=human,
                    lead=offset-1 if offset else None,
                    lead_ms=round(1000*(rows[i+offset]["t"]-b["t"])) if offset else None,
                    original_direction=direction(old, human), zero_direction=direction(new, human),
                    observed=len(future["trace"]), three=outcome(future, 3), six=outcome(future, 6))
        events.append(data)
    return events


def run_key(e):
    return e["episode"], e["start"]


def firsts(events, windows=False):
    prev = None
    for e in events:
        if (prev is None or run_key(prev) != run_key(e)
                or (windows and e["seq"] != prev["seq"]+1)):
            yield e
        prev = e


def summary(events, model):
    def directions(group):
        return dict(Counter(e[model+"_direction"] for e in group))

    return dict(n=len(events), three=dict(Counter(e["three"] for e in events)),
                six=dict(Counter(e["six"] for e in events)),
                lead_1_2=directions(e for e in events if e["lead"] in (1, 2)),
                lead_3_5=directions(e for e in events if e["lead"] in (3, 4, 5)),
                held_unhurt_stationary=sum(e["six"] == "held_unhurt" and
                                           (e["displacement"] or 7) > 6 for e in events),
                near=sum(e["near"] for e in events), risk=sum(e["risk"] for e in events),
                unique_hits=len({(e["episode"], e["seq"]+e["hit"]) for e in events
                                 if e["hit"] and e["hit"] <= 6}))


def timing(exits, errors, model):
    """Evaluate the first prediction per human stop, even if later predictions improve."""
    early = {run_key(e): e for e in firsts([e for e in errors if e[model]])}
    selected = [e for e in exits if e[model]]
    first = [early.get(run_key(e), e) for e in exits if e[model] or run_key(e) in early]
    added = [e for e in selected if e["group"] == "added"]
    tolerances = {}
    for limit in range(3):
        matched = [e for e in first if e["lead"] <= limit]
        tolerances[str(limit)] = dict(n=len(matched), same=sum(e[model] == e["human"] for e in matched),
                                      adjacent=sum(e[model+"_direction"] == "adjacent" for e in matched))
    return dict(followed=len(selected), correct=sum(e[model] == e["target"] for e in selected),
                earlier_prediction=sum(run_key(e) in early for e in selected),
                added_with_earlier_prediction=sum(run_key(e) in early for e in added),
                first_by_max_lead=tolerances)


def compare(events, holds):
    errors = [e for e in events if not e["target"]]
    exits = [e for e in events if e["target"]]
    assert len({run_key(e) for e in exits}) == len(exits)
    frames = counts(e["group"] for e in errors)
    frames["neither"] = holds-len(errors)
    assert frames["neither"] >= 0
    runs = {m: {run_key(e) for e in errors if e[m]} for m in ("original", "zero")}
    affected = {k: paired(k in runs["original"], k in runs["zero"]) for k in set.union(*runs.values())}
    groups = {}
    for name, model in (("added", "zero"), ("removed", "original"), ("both", "original"),
                        ("both", "zero"), (None, "original"), (None, "zero")):
        subset = [e for e in errors if e[model] and (name is None or e["group"] == name)]
        key = "both_"+model if name == "both" else name or model
        groups[key] = dict(
            frames=summary(subset, model), windows=summary(list(firsts(subset, True)), model),
            runs=summary(list(firsts(subset)), model))
    starts = {m: timing(exits, errors, m) for m in runs}
    new_runs = [e for e in firsts(errors) if affected[run_key(e)] == "added"]
    lost_runs = [e for e in firsts(errors) if affected[run_key(e)] == "removed"]
    return dict(holds=holds, frames=frames, affected_runs=dict(Counter(affected.values())),
                new_runs=summary(new_runs, "zero"), lost_runs=summary(lost_runs, "original"),
                groups=groups, exits=len(exits), starts=starts,
                paired_follow=counts(e["group"] for e in exits),
                paired_correct=counts(paired(e["original"] == e["target"],
                                             e["zero"] == e["target"]) for e in exits))


def heldout(session, files):
    """Match ADR-085 demos() action age exactly, loading only the held-out games."""
    games, samples = [], []
    for number in range(1, 6):
        key = f"{session}/episode_{number:04d}.jsonl"
        path = SESSIONS / key
        assert sha(path) == files[key]
        rows = read_rows(path)
        validate(rows)
        assert rows[0]["episode"] == number
        games.append(rows)
        age = 0.
        for i, (a, b) in enumerate(zip(rows, rows[1:])):
            if i:
                if move(a) != move(rows[i-1]):
                    age = 0.
                age += min(.2, a["t"] - rows[i-1]["t"])
            obs = features(reconstruct_raw(a), move(a), age)
            assert Arena.observation_space.contains(obs)
            samples.append((obs, move(a), move(b)))
    return games, tensors(samples)


@torch.no_grad()
def audit():
    torch.set_num_threads(1)
    data = json.loads((REPORTS / "adr110-clean-bc.json").read_text(encoding="utf8"))["data"]
    ref = json.loads((REPORTS / "adr111-paired-bc.json").read_text(encoding="utf8"))
    assert SEED == ref["seed"] == 20261221
    session = data["sessions"][2]
    games, held = heldout(session, data["files"])
    x, prev, y = held
    assert x.shape == (4367, 9, 16)
    predictions = {}
    for m, path in (("original", LEARNED_OUT / "learned.zip"),
                    ("zero", ROOT / "artifacts/adr111_paired_bc/zero_bc.zip")):
        assert sha(path) == ref[m+"_sha256"]
        model = PPO.load(path, device="cpu")
        assert model.seed == SEED and model.num_timesteps == 0
        assert not model.policy.features_extractor.fixed_penalty
        model.policy.set_training_mode(False)
        pred = torch.from_numpy(model.predict(x.numpy(), deterministic=True)[0])
        assert assess(model.policy, held) == ref[m]["metrics"]["heldout"]
        assert action_groups(pred, prev, y) == ref[m]["groups"]
        assert restart_metrics(pred, prev, y) == ref[m]["metrics"]["restart"]
        predictions[m] = pred.tolist()
    events = []
    lo = 0
    for rows in games:
        hi = lo+len(rows)-1
        for e in departures(rows, predictions["original"][lo:hi], predictions["zero"][lo:hi]):
            row = rows[e["seq"]-rows[0]["seq"]]
            e["risk"], e["near"] = map(bool, hazard(reconstruct_raw(row)))
            events.append(e)
        lo = hi
    assert lo == len(x)
    metrics = compare(events, int(((prev == 0) & (y == 0)).sum()))
    assert metrics["holds"] == 979 and metrics["exits"] == 235
    for m, errors, starts, correct in (("original", 25, 22, 11), ("zero", 47, 34, 17)):
        assert metrics["groups"][m]["frames"]["n"] == errors
        assert metrics["starts"][m]["followed"] == starts and metrics["starts"][m]["correct"] == correct
    return dict(seed=SEED, session=session, pairs=len(x), original_sha256=ref["original_sha256"],
                zero_sha256=ref["zero_sha256"], metrics=metrics,
                errors=[e for e in events if not e["target"]],
                selected_or_near_exits=[
                    {k: e[k] for k in ("episode", "seq", "start", "target", "original", "zero",
                                        "three", "six", "risk", "near")}
                    for e in events if e["target"] and (e["original"] or e["zero"] or e["near"])])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = audit()
    output = REPORTS / "adr112-starts.json"
    if args.verify:
        assert result == json.loads(output.read_text(encoding="utf8"))
    else:
        encoded = json.dumps(result, indent=2, allow_nan=False)
        with output.open("x", encoding="utf8") as f:
            f.write(encoded+"\n")
    print({k: result["metrics"][k] for k in ("frames", "affected_runs", "starts")})
