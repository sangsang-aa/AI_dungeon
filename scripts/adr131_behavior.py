"""Read-only diagnostics. No game connection, weight selection or optimization."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from .adr131_temporal_ppo import (capture_episode, check_wall_training, expand, p, plan,
                                      temporal_replay, training_summary, verify_rejection, wall_stats)
    from .adr118_behavior import summarize
    from .adr119_human_behavior import human_events, reconstruct_raw
else:
    from adr131_temporal_ppo import (capture_episode, check_wall_training, expand, p, plan,
                                     temporal_replay, training_summary, verify_rejection, wall_stats)
    from adr118_behavior import summarize
    from adr119_human_behavior import human_events, reconstruct_raw

from etg_gym.mpc import paths, threat_gaps


def feasible(raw):
    gaps = np.minimum(*threat_gaps(raw, paths(raw)[1]))
    return (np.flatnonzero(gaps[1:].min(-1).max(-1) > 0) + 1).tolist()


@torch.no_grad()
def choices(bc, model, x):
    return [net.policy.get_distribution(obs).distribution.probs.numpy()
            for net, obs in ((bc, x[..., :16]), (model, x))]


@torch.no_grad()
def history_effect(model, x, seconds):
    masked = x.clone()
    masked[..., 16:64] = 0.
    full, blank = [model.policy.get_distribution(t).distribution.probs.numpy() for t in (x, masked)]
    top, alt = full.argmax(1), blank.argmax(1)
    assert len(top) == len(seconds)
    return (dict(n=len(top), median_dt_ms=round(float(np.median(seconds))*1000, 3),
                 changed=int((top != alt).sum()), stop_to_move=int(((top == 0) & (alt != 0)).sum()),
                 move_to_stop=int(((top != 0) & (alt == 0)).sum())), full, blank)


def timed_history(x, times):
    times = np.asarray(times, dtype=float)
    assert len(times) == len(x) and np.all(np.diff(times) > 0)
    current = x[..., :16]
    columns = [current]
    for lag in (1, 3, 6):
        target = times - lag / 15
        right = np.minimum(np.searchsorted(times, target), np.maximum(0, np.arange(len(x))-1))
        left = np.maximum(right-1, 0)
        indices = np.where(abs(times[left]-target) <= abs(times[right]-target), left, right)
        columns.append(current-current[indices])
    return torch.cat([*columns, x[..., -1:]], -1)


@torch.no_grad()
def compare_times(model, episodes):
    x = torch.cat([data for data, _ in episodes])
    aligned = torch.cat([timed_history(data, t[:-1]) for data, t in episodes])
    intervals = np.concatenate([np.diff(t) for _, t in episodes])
    a, b = [model.policy.get_distribution(obs).distribution.probs.argmax(1).numpy()
            for obs in (x, aligned)]
    return dict(n=len(a), median_ms=round(float(np.median(intervals))*1000, 3),
                changed=int((a != b).sum()), stop_to_move=int(((a == 0) & (b != 0)).sum()),
                move_to_stop=int(((a != 0) & (b == 0)).sum())), b


def heldout(bc, model):
    data = p.load(p.REPORTS / "adr110-clean-bc.json")["data"]
    games, (obs, prev, target) = p.heldout(data["sessions"][2], data["files"])
    times = [1-(r["t"]-g[0]["t"])/60 for g in games for r in g[:-1]]
    clock = torch.tensor(times, dtype=torch.float32)[:, None, None].expand(-1, 9, 1)
    x = expand(torch.cat([obs, clock], -1), [len(g)-1 for g in games])
    events = [e for g in games for e in human_events(g, 0)]
    prev, target = prev.numpy(), target.numpy()
    np.testing.assert_array_equal(target, [e["action"] for e in events])
    risk = np.array([e["risk"] for e in events])
    eligible = np.zeros((len(events), 9), bool)
    for i, row in enumerate(r for g in games for r in g[:-1]):
        if risk[i]:
            eligible[i, feasible(reconstruct_raw(row))] = True
            assert eligible[i, target[i]] == (events[i]["label"] == "escape")
    masks = dict(starts=(prev == 0) & (target != 0), holds=(prev == 0) & (target == 0),
                 brakes=(prev != 0) & (target == 0), maintain=(prev != 0) & (target == prev))
    masks.update(risk_starts=risk & masks["starts"], risk_holds=risk & masks["holds"])
    result = {}
    intervals = [b["t"]-a["t"] for g in games for a, b in zip(g, g[1:])]
    result["history_mask"] = history_effect(model, x, intervals)[0]
    split = x.split([len(g)-1 for g in games])
    result["timed"], alt = compare_times(model, [(part, [r["t"] for r in game])
                                                 for part, game in zip(split, games, strict=True)])
    result["timed"].update(exact=int((alt == target).sum()),
                           maintain_stop=int((alt[masks["maintain"]] == 0).sum()))
    for key, prob in zip(("initial", "final"), choices(bc, model, x), strict=True):
        best = prob.argmax(1)
        result[key] = dict(exact=int((best == target).sum()), n=len(events))
        for label, mask in masks.items():
            counts = dict(n=int(mask.sum()), stop=int((best[mask] == 0).sum()),
                          exact=int((best[mask] == target[mask]).sum()))
            if label.startswith("risk"):
                counts["feasible"] = int(eligible[mask, best[mask]].sum())
            result[key][label] = counts
    return result


def inspect_stops(tapes, bc, model):
    result = []
    for name, path in tapes:
        rows = p.read_rows(path)
        for run in p.stop_runs(rows):
            for step in range(run["first"]+6, run["last"]+1):
                if not rows[step]["info"]["damage_taken"]:
                    continue
                history = []
                for i in range(max(run["first"], step-5), step+1):
                    before = rows[i-1]
                    x = torch.tensor([before["obs"]])
                    first, last = choices(bc, model, x)
                    raw = before["raw"]
                    history.append(dict(step=i, contact=p.stop_contact(raw), safe=feasible(raw),
                                        invuln=raw["player"]["invuln"],
                                        initial=int(first.argmax()), final=int(last.argmax()),
                                        p_stop=[round(float(v[0, 0]), 4) for v in (first, last)]))
                result.append(dict(game=name, hit_step=step, run=run, history=history))
    return result


def supplement(folder, out, live=False):
    """Complete the remaining diagnostic schedule without changing the formal result."""
    torch.set_num_threads(1)
    parent = p.load(folder / "summary.json")
    assert not parent["passed"] and parent["stopped_at"] == "formal_sampled03"
    assert parent["error"] == repr(RuntimeError("Behavior checks failed: ['stuck']"))
    assert list(parent["games"]) == [job[0] for job in plan()][:72]
    ckpt = folder / "train64.zip"
    digest = p.sha(ckpt)
    assert parent["frozen"] == digest == parent["games"]["train64"]["sha256"]
    model = p.PPO.load(ckpt, device="cpu")
    model.policy.requires_grad_(False)
    model.policy.set_training_mode(False)
    if live:
        out.mkdir(parents=True, exist_ok=False)
    expected = None if live else p.load(out / "diagnostic.json")
    result = dict(frozen=digest, formal_passed=False, complete=False, games={}, walls={})
    try:
        for i, entry in enumerate(list(plan())[66:]):
            name, seed, det, train = entry
            assert not train
            source = folder if i < 6 else out
            print("Sampling" if i >= 6 and live else "Verifying", name, flush=True)
            if not live and name not in expected["games"]:
                assert expected["stopped_at"] == name and not expected["complete"]
                error = verify_rejection(out, name, model, seed, det, train)
                result.update(stopped_at=name, error=error)
                break
            if i >= 6 and live:
                capture_episode(out, entry, model, 3)
            stats, _ = p.measure(source, model, *entry, replay_factory=temporal_replay)
            wall = wall_stats(p.read_rows(source / (name+".jsonl")))
            if i < 6:
                assert stats == parent["games"][name] and wall == parent["walls"][name]
            assert p.sha(ckpt) == digest
            result["games"][name] = stats
            result["walls"][name] = wall
            print(name, stats["reason"], stats["damage"], stats["long_hits"], wall, stats["behavior_flags"])
            check_wall_training(stats, wall)
            p.check_stats(dict(stats, behavior_flags=[k for k in stats["behavior_flags"] if k != "stuck"]), True)
        else:
            result["complete"] = True
    except Exception as exc:
        result.update(stopped_at=name, error=repr(exc))
        raise
    finally:
        if live:
            p.save_json(out / "diagnostic.json", result)
    if not live:
        assert result == expected


def audit(folder, extra=None):
    torch.set_num_threads(1)
    result = p.load(folder / "summary.json")
    games = result["games"]
    assert list(games) == [row[0] for row in plan()][:len(games)]
    batches, tapes = [], defaultdict(list)
    trained, failed = {}, None
    for name, g in games.items():
        source = folder.parent / result.get("sources", {}).get(name, folder.name)
        if not (source / (name+".json")).exists():
            assert not result["passed"] and result["stopped_at"] == name
            failed = name
            continue
        assert p.load(source / (name+".json")) == g
        if g["training"]:
            trained[name] = g
            checkpoint = source / (name+".zip")
            assert p.sha(checkpoint) == g["sha256"]
            if len(trained) % 8 == 0:
                batches.append(training_summary(trained))
            group = "training"
        else:
            group = name[:-2]
        if name == "train54" and "wall_from" in result:
            source = folder.parent / result["wall_from"]
        tapes[group].append((name, source / (name+".jsonl")))
    if len(trained) % 8:
        batches.append(training_summary(trained))
    if not trained:
        raise ValueError("At least one accepted training checkpoint is required")
    model = p.PPO.load(checkpoint, device="cpu")
    bc = p.FrozenBC()
    assert bc.digest == result["setup"]["bc"]
    assert model.num_timesteps == batches[-1]["steps"]
    if "frozen" in result:
        assert p.sha(checkpoint) == result["frozen"]
    if (folder / "failure.json").exists() and result["error"].startswith("RuntimeError('Stop damage:"):
        failed = result["stopped_at"]
    human = heldout(bc.bc, model)
    assert human["final"]["exact"] == batches[-1]["last"]["human"]["total_hits"]
    if extra:
        supplement(folder, extra)
        diagnostic = p.load(extra / "diagnostic.json")
        assert diagnostic["frozen"] == result["frozen"]
        for name, stats in diagnostic["games"].items():
            if name not in games:
                games[name] = stats
                tapes["additional_"+name[7:-2]].append((name, extra / (name+".jsonl")))
            src = folder if name in result["walls"] else extra
            tapes["combined_"+name[7:-2]].append((name, src / (name+".jsonl")))
    groups = {}
    for label, group in tapes.items():
        metrics = summarize(group)
        stats = [games[n] for n, _ in group]
        metrics["long_damage"] = inspect_stops(group, bc.bc, model)
        assert len(metrics["long_damage"]) == sum(g["long_hits"] for g in stats)
        assert metrics["counts"]["steps"] == sum(g["steps"] for g in stats)
        metrics.update(damage=sum(g["damage"] for g in stats),
                       survived=sum(g["reason"] == "timeout" for g in stats),
                       seconds=sum(g["seconds"] for g in stats))
        if label.startswith("combined_"):
            episodes = []
            for _, path in group:
                rows = p.read_rows(path)
                episodes.append((torch.tensor([r["obs"] for r in rows[:-1]]), [r["raw"]["time"] for r in rows]))
            metrics["timed"], _ = compare_times(model, episodes)
        groups[label] = metrics
    if failed:
        path = folder / (failed+".jsonl")
        rows = p.read_rows(path)
        metrics = summarize([(failed, path)])
        metrics.update(game=failed, error=result["error"], seconds=60-rows[-1]["info"]["remaining_s"],
                       reason=rows[-1]["info"]["episode_reason"],
                       damage=sum(r["info"]["damage_taken"] for r in rows[1:]),
                       long_damage=inspect_stops([(failed, path)], bc.bc, model))
        groups["failed"] = metrics
    if extra and not diagnostic["complete"]:
        name = diagnostic["stopped_at"]
        path = extra / (name+".jsonl")
        rows = p.read_rows(path)
        group = [(name, path)]
        metrics = summarize(group)
        metrics.update(game=name, seconds=60-rows[-1]["info"]["remaining_s"], wall=wall_stats(rows),
                       max_dt_ms=round(1000*max(r["info"]["dt"] for r in rows[1:]), 3),
                       long_damage=inspect_stops(group, bc.bc, model))
        x = torch.tensor([r["obs"] for r in rows[:-1]])
        metrics["history_mask"], full, blank = history_effect(model, x, [r["info"]["dt"] for r in rows[1:]])
        metrics["timed"], aligned = compare_times(model, [(x, [r["raw"]["time"] for r in rows])])
        if "_det" in name:
            np.testing.assert_array_equal(full.argmax(1), [r["action"] for r in rows[1:]])
        for hit in metrics["long_damage"]:
            for frame in hit["history"]:
                i = frame["step"]-1
                best = int(full[i, 1:].argmax()+1)
                frame.update(best_move=best, timed=int(aligned[i]), p_move_best=round(float(full[i, best]), 4),
                             p_feasible=round(float(full[i, frame["safe"]].sum()), 4),
                             masked=int(blank[i].argmax()), masked_stop=round(float(blank[i, 0]), 4))
        groups["interrupted"] = metrics
    return dict(passed=result["passed"], stopped_at=result.get("stopped_at"),
                diagnostic=diagnostic if extra else None,
                checkpoint=p.sha(checkpoint), optimizer_steps=next(reversed(trained.values()))["update"]["optimizer_steps"],
                batches=batches, human=human, groups=groups)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--save", type=Path)
    action.add_argument("--verify", type=Path)
    action.add_argument("--live", action="store_true")
    parser.add_argument("--supplement", type=Path)
    args = parser.parse_args()
    if args.live:
        if not args.supplement:
            parser.error("Use --live only with a fresh --supplement folder and no --save")
        supplement(args.folder, args.supplement, live=True)
        raise SystemExit(0)
    report = audit(args.folder, args.supplement)
    if args.verify:
        assert not args.save and p.load(args.verify) == report
        print("Verified", args.verify)
    elif args.save:
        p.save_json(args.save, report)
    else:
        print(json.dumps(report, indent=2, allow_nan=False))
