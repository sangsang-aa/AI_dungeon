"""Collect a fixed batch of unmodified, stochastic ADR-115 episodes without learning."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from .adr103_temperature import inspect
    from .adr115_ppo import (REPORTS, ROOT, SEED, check_stats, describe, frozen_final,
                             load, play, read_rows, save_json, sha)
else:
    from adr103_temperature import inspect
    from adr115_ppo import (REPORTS, ROOT, SEED, check_stats, describe, frozen_final,
                            load, play, read_rows, save_json, sha)


SOURCE = ROOT / "artifacts/adr115_ppo"
N = 64
PREFIX = 34
ORIGINAL = ROOT / "artifacts/adr116_sampling"


def schedule(supplement=False):
    start = PREFIX if supplement else 0
    return [(f"ep{i+1:03d}", SEED+3000+i) for i in range(start, N)]


def check_sample(game, supplement):
    if supplement and game["complete"] and game["reason"] == "death":
        assert "survival" in game["behavior_flags"]
        game = dict(game, behavior_flags=[f for f in game["behavior_flags"] if f != "survival"])
    check_stats(game, True)


def prepare():
    torch.set_num_threads(1)
    ref = load(REPORTS / "adr115-ppo.json")
    assert ref == load(SOURCE / "summary.json") and ref["setup"]["seed"] == SEED == 20261221
    model = frozen_final(SOURCE, ref["setup"])
    assert model.num_timesteps == 3320 and model.seed == SEED
    assert not model.policy.pi_features_extractor.fixed_penalty
    assert not any(p.requires_grad for p in model.policy.parameters())
    return model, ref["frozen_sha256"]


def follow(d, i, displacement):
    """Offsets include the selected action. Stop attribution ends at first movement."""
    end = min(i+3, len(d["action"]))
    move = next((j for j in range(i, end) if d["action"][j]), None)
    hits = [j+1 for j in range(i, end) if d["loss"][j] > 0]
    return dict(step=i+1, start=i-int(d["age"][i])+1, prior=int(d["age"][i]),
                action=int(d["action"][i]), displacement=displacement[i], observed=end-i,
                first_move=move+1 if move is not None else None, hits=hits,
                held_hits=[j for j in hits if move is None or j < move+1])


@torch.no_grad()
def details(rows, model):
    x, d = describe(rows)
    displacement = [r["info"]["displacement"] for r in rows[1:]]
    ids = np.flatnonzero((d["age"] >= 6) & d["near"]).tolist()
    events = []
    if ids:
        probs = model.policy.get_distribution(x[ids]).distribution.probs
        for i, p in zip(ids, probs, strict=True):
            event = follow(d, i, displacement)
            events.append(dict(event, top=int(p.argmax()), p_stop=float(p[0])))
    return events


def total(games):
    valid = [g for g in games if g["complete"]]
    steps = sum(g["steps"] for g in valid)
    events = [(g["name"], e) for g in valid for e in g["events"]]
    moved = [(name, e) for name, e in events if e["action"]]
    held = [(name, e) for name, e in events if not e["action"]]
    hit_steps = {(name, h) for name, e in held for h in e["held_hits"]}
    games_near = len({name for name, e in events})
    def count(key):
        return sum(g[key] for g in valid)
    return dict(episodes=len(valid), steps=steps, timeouts=sum(g["reason"] == "timeout" for g in valid),
                damage=count("damage"), hits=count("hits"), stop_hits=count("stop_hits"),
                long_hits=count("long_hits"), long_steps=count("long_steps"),
                max_dt_ms=max((g["max_dt_ms"] for g in valid), default=None),
                risk=sum(g["groups"]["risk"]["steps"] for g in valid),
                near=len(events), near_per_1000=1000*len(events)/steps if steps else None,
                near_games=games_near, near_runs=len({(n, e["start"]) for n, e in events}),
                moved=len(moved), moved_displaced=sum(e["displacement"] > 0 for _, e in moved),
                held=len(held), top_stop=sum(e["top"] == 0 for _, e in events),
                incomplete_three=sum(e["observed"] < 3 for _, e in events),
                held_then_moved=sum(e["first_move"] is not None for _, e in held),
                held_hit_steps=[list(v) for v in sorted(hit_steps)],
                held_hit_runs=len({(n, e["start"]) for n, e in held if e["held_hits"]}),
                coverage=bool(games_near >= 2 and moved and held))


def verify_one(folder, name, seed, model):
    path = folder / (name+".jsonl")
    rows = read_rows(path)
    result = inspect(folder, name, seed, 1., model)
    result.update(name=name, tape_sha256=sha(path), wire_sha256=sha(folder / (name+".wire.jsonl")),
                  events=details(rows, model),
                  max_dt_ms=round(max(r["info"]["dt"] for r in rows[1:])*1000, 3))
    assert result["max_dt_ms"] <= 200
    assert result["groups"]["near"]["steps"] == len(result["events"])
    return result


def first_decisions(games):
    """Use one index per stop. The 3-step window includes the sampled decision."""
    first = {}
    for game in games:
        if game["complete"]:
            for event in game["events"]:
                first.setdefault((game["name"], event["start"]), event)
    runs = []
    for (name, start), e in first.items():
        hit = next(iter(e["hits"]), None)
        move = e["first_move"]
        if hit is not None:
            if move is None or hit < move:
                status = "hit_held"
            else:
                status = "hit_at_start" if move == hit else "hit_after_start"
        elif e["observed"] < 3:
            status = "incomplete"
        else:
            status = "moved_unhurt" if move is not None else "held_unhurt"
        runs.append(dict(name=name, start=start, step=e["step"], top=e["top"],
                         action=e["action"], first_move=move, hit=hit, outcome=status))
    return runs


def verify_stop(games, error, failure, supplement=False):
    """Distinguish interrupted collection from a rejected complete terminal episode."""
    complete = [g for g in games if g["complete"]]
    assert games[:len(complete)] == complete
    if failure is not None:
        assert error and failure["error"] == error
        assert failure["name"] == schedule(supplement)[len(complete)][0]
        assert len(games) <= len(complete) + 1
    else:
        assert games and len(complete) == len(games)
    for i, game in enumerate(complete):
        try:
            check_sample(game, supplement)
        except RuntimeError as exc:
            assert i == len(games)-1 and failure is None and repr(exc) == error
            return
    assert failure is not None or (not error and len(games) == len(schedule(supplement)))


def report(folder, supplement=False):
    """Verify the saved chain of digests without replaying the full policy."""
    summary = load(folder / "summary.json")
    plan = load(folder / "plan.json")
    jobs = schedule(supplement)
    assert plan == summary["plan"] and plan["action_seeds"] == dict(jobs)
    assert plan["episodes"] == len(jobs) and plan["training_seed"] == SEED and plan["temperature"] == 1.
    if supplement:
        assert plan["accept_natural_death"] is True
        assert plan["parent"] == sha(ORIGINAL / "summary.json")
    assert plan["checkpoint"] == sha(SOURCE / "train4.zip") == load(REPORTS / "adr115-ppo.json")["frozen_sha256"]
    games = []
    for i, record in enumerate(summary["records"]):
        name, seed = jobs[i]
        path = folder / (name+".json")
        assert record == dict(name=name, sha256=sha(path))
        g = load(path)
        assert g["name"] == name and g["seed"] == seed and g["temperature"] == 1.
        assert sha(folder / (name+".jsonl")) == g["tape_sha256"]
        assert sha(folder / (name+".wire.jsonl")) == g["wire_sha256"]
        games.append(g)
    assert summary["totals"] == total(games)
    assert summary["complete"] == (not summary["error"] and len(games) == len(jobs))
    assert summary["error"] or summary["complete"]
    failure = folder / "failure.json"
    verify_stop(games, summary["error"], load(failure) if failure.exists() else None, supplement)
    runs = first_decisions(games)
    assert len(runs) == summary["totals"]["near_runs"]
    keys = ("name", "steps", "complete", "reason", "damage", "stop_hits", "long_hits", "max_dt_ms",
            "switches_s", "long_steps", "events", "behavior_flags")
    return dict(summary=summary, first_decisions=runs, games=[{k: g[k] for k in keys} for g in games])


def run(folder, live, supplement=False):
    model, digest = prepare()
    original = {k: v.clone() for k, v in model.policy.state_dict().items()}
    jobs = schedule(supplement)
    plan = dict(training_seed=SEED, checkpoint=digest, temperature=1., episodes=len(jobs),
                action_seeds=dict(jobs))
    if supplement:
        plan.update(parent=sha(ORIGINAL / "summary.json"), accept_natural_death=True)
    if live:
        folder.mkdir(parents=True, exist_ok=False)
        save_json(folder / "plan.json", plan)
    else:
        assert plan == load(folder / "plan.json")
    games = []
    error = None
    try:
        for name, seed in jobs:
            path = folder / (name+".json")
            if live:
                print("Starting", name, seed, flush=True)
                try:
                    play(folder, model, name, seed, det=False, train=False)
                except Exception as exc:
                    error = repr(exc)
                    tape = folder / (name+".jsonl")
                    if tape.exists() and len(read_rows(tape)) >= 2:
                        partial = verify_one(folder, name, seed, model)
                        assert not partial["complete"]
                        save_json(path, partial)
                        games.append(partial)
                    raise
            elif not path.exists():
                break
            result = verify_one(folder, name, seed, model)
            if live:
                save_json(path, result)
            else:
                assert result == load(path)
            games.append(result)
            print(name, result["steps"], result["damage"], total(games)["near"], flush=True)
            if not result["complete"]:
                break
            if live:
                check_sample(result, supplement)
    except Exception as exc:
        error = error or repr(exc)
        raise
    finally:
        assert sha(SOURCE / "train4.zip") == digest and model.num_timesteps == 3320
        assert all(torch.equal(original[k], v) for k, v in model.policy.state_dict().items())
        summary = folder / "summary.json"
        if not live:
            error = load(summary)["error"]
        counts = total(games)
        data = dict(plan=plan, totals=counts, error=error, complete=not error and counts["episodes"] == len(jobs),
                    records=[dict(name=g["name"], sha256=sha(folder / (g["name"]+".json"))) for g in games])
        if live:
            save_json(summary, data)
        else:
            assert data == load(summary)
        print(json.dumps(counts), flush=True)


def verify_parent():
    original = report(ORIGINAL)
    assert original == load(REPORTS / "adr116-sampling.json")
    assert original["summary"]["totals"]["episodes"] == len(original["games"]) == PREFIX
    assert original["games"][-1]["reason"] == "death"
    assert original["games"][-1]["behavior_flags"] == ["survival"]


def combined_report(folder):
    extra = report(folder, True)
    records = load(ORIGINAL / "summary.json")["records"] + extra["summary"]["records"]
    games = []
    for i, record in enumerate(records):
        name, seed = schedule()[i]
        path = (ORIGINAL if i < PREFIX else folder) / (name + ".json")
        assert record == dict(name=name, sha256=sha(path))
        game = load(path)
        assert game["name"] == name and game["seed"] == seed
        games.append(game)
    counts = total(games)
    runs = first_decisions(games)
    assert len(runs) == counts["near_runs"]
    deaths = [g["name"] for g in games if g["complete"] and g["reason"] == "death"]
    assert counts["episodes"] == len(deaths) + counts["timeouts"]
    return dict(supplement=extra, complete=extra["summary"]["complete"] and counts["episodes"] == N,
                totals=counts, deaths=deaths, first_decisions=runs)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--supplement", action="store_true", help="ADR-117 only, episodes 35-64")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--capture", action="store_true")
    mode.add_argument("--report", action="store_true")
    opts = parser.parse_args()
    if opts.supplement:
        verify_parent()
    if not opts.report:
        run(opts.folder, opts.capture, opts.supplement)
    if not opts.capture:
        evidence = combined_report(opts.folder) if opts.supplement else report(opts.folder)
        archive = REPORTS / ("adr117-sampling.json" if opts.supplement else "adr116-sampling.json")
        if opts.report and not archive.exists():
            save_json(archive, evidence)
        if archive.exists():
            assert load(archive) == evidence
        print(evidence["totals"] if opts.supplement else evidence["summary"]["totals"])
