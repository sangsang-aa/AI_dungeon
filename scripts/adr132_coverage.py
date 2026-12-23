"""Frozen, paired rollout coverage. No optimizer steps or checkpoint selection."""
import argparse
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import torch

if __package__:
    from . import adr131_temporal_ppo as t
else:
    import adr131_temporal_ppo as t

p = t.p
MODES = ("base", "mix")
PAIRS = 16


def plan():
    for i in range(PAIRS):
        for mode in (MODES[::-1] if i % 2 else MODES):
            yield f"pair{i+1:02d}_{mode}", p.SEED+5000+i, mode


def mixture(logits):
    return torch.logaddexp(logits.log_softmax(-1) + np.log(.25),
                           (6*logits).log_softmax(-1) + np.log(.75))


@contextmanager
def sampling(policy, mode):
    if mode not in MODES:
        raise ValueError(mode)
    if mode == "base":
        yield
        return
    handle = policy.action_net.register_forward_hook(lambda module, args, z: mixture(z))
    try:
        yield
    finally:
        handle.remove()


@torch.no_grad()
def verify_distribution(policy, x, mode, rows=None):
    orig = policy.get_distribution(x).distribution
    prob = orig.logits.double().softmax(-1)
    if mode == "mix":
        sharp = prob**6
        prob = .25*prob + .75*sharp/sharp.sum(1, keepdim=True)
    actions = orig.probs.argmax(1) if rows is None else torch.tensor([r["action"] for r in rows[1:]])
    expected = prob.log().gather(1, actions[:, None]).flatten()
    with sampling(policy, mode):
        actual = policy.get_distribution(x).distribution
        values, lp, entropy = policy.evaluate_actions(x, actions)
    assert torch.equal(orig.probs.argmax(1), actual.probs.argmax(1))
    torch.testing.assert_close(actual.probs.double(), prob, atol=2e-6, rtol=0)
    torch.testing.assert_close(entropy.double(), -(prob.log()*prob).sum(1), atol=2e-6, rtol=0)
    stored = expected if rows is None else torch.tensor([r["logp"] for r in rows[1:]]).double()
    if rows is not None:
        torch.testing.assert_close(values.flatten(), torch.tensor([r["value"] for r in rows[1:]]),
                                   atol=1e-5, rtol=0)
    error = max((expected-stored).abs().max().item(), ((lp-stored).exp()-1).abs().max().item())
    assert error < 1e-5
    return actual.probs, error


def human(policy, demo):
    x, prev, target = demo
    maintain = (prev != 0) & (target == prev)
    holds = (prev == 0) & (target == 0)
    result = {}
    for mode in MODES:
        prob, _ = verify_distribution(policy, x, mode)
        top = prob.argmax(1)
        result[mode] = dict(exact=int((top == target).sum()), maintain=int(maintain.sum()),
                            det_stop=int((top[maintain] == 0).sum()),
                            expected_stop=float(prob[maintain, 0].sum()), holds=int(holds.sum()),
                            expected_start=float((1-prob[holds, 0]).sum()))
    return result


def opportunities(d, interval):
    idx = np.flatnonzero((d["age"] >= 6) & d["near"])
    return [dict(step=int(i+1), start=int(i+1-d["age"][i]), action=int(d["action"][i]),
                 hit=bool(d["loss"][i] > 0), ms=int(interval[i])) for i in idx]


def inspect(folder, name, model, seed, mode, *, train=False, det=False):
    with sampling(model.policy, mode):
        stats, buf = p.measure(folder, model, name, seed, det, train, replay_factory=t.temporal_replay)
    rows = p.read_rows(folder / (name+".jsonl"))
    x, d = p.describe(rows)
    current = torch.cat((x[..., :16], x[..., -1:]), -1)
    expanded = t.expand(current, [len(x)])
    torch.testing.assert_close(expanded, x, rtol=0, atol=0)
    torch.testing.assert_close(expanded, torch.from_numpy(buf.observations[:, 0]), rtol=0, atol=0)
    _, err = verify_distribution(model.policy, expanded, mode, rows)
    ms = np.rint([1000*r["info"]["dt"] for r in rows[1:]]).astype(int)
    events = opportunities(d, ms)
    assert len(events) == stats["groups"]["near"]["steps"]
    stats.update(mode=mode, wall=t.wall_stats(rows), events=events, error=err,
                 stops=int((d["action"] == 0).sum()), median_ms=float(np.median(ms)),
                 bins=np.histogram(ms, [0, 91, 121, 151, 201])[0].tolist())
    return stats, buf


def aggregate(games):
    out = {}
    for mode in MODES:
        group = [v for v in games.values() if v["mode"] == mode]
        if not group:
            continue
        events = [e for g in group for e in g["events"]]
        def runs(action=None):
            return sum(len({e["start"] for e in g["events"]
                            if action is None or bool(e["action"]) == action}) for g in group)
        s = {k: sum(g[k] for g in group) for k in
             ("steps", "seconds", "changes", "damage", "hits", "stop_hits", "long_hits", "stops", "long_steps")}
        minutes = s["seconds"]/60
        s.update(games=len(group), deaths=sum(g["reason"] == "death" for g in group),
                 near=len(events), near_games=sum(bool(g["events"]) for g in group),
                 runs=runs(), held_runs=runs(False), moved_runs=runs(True),
                 held=sum(not e["action"] for e in events), moved=sum(bool(e["action"]) for e in events),
                 held_hits=sum(e["hit"] and not e["action"] for e in events),
                 moved_hits=sum(e["hit"] and bool(e["action"]) for e in events),
                 per_k=1000*len(events)/s["steps"], per_min=len(events)/minutes,
                 runs_min=runs()/minutes, damage_min=s["damage"]/minutes,
                 changes_s=s["changes"]/s["seconds"], max_dt_ms=max(g["max_dt_ms"] for g in group),
                 peak_stop=max(g["peak_stop"] for g in group), peak_wall=max(g["wall"]["peak"] for g in group),
                 error=max(g["error"] for g in group),
                 bins=np.sum([g["bins"] for g in group], axis=0).tolist(),
                 near_bins=np.histogram([e["ms"] for e in events], [0, 91, 121, 151, 201])[0].tolist())
        for k in ("idle", "blocked", "moves", "blocked_hits"):
            s[k] = sum(g["wall"][k] for g in group)
        out[mode] = s
    return out


def eligible(out):
    if any(out.get(k, {}).get("games") != PAIRS for k in MODES):
        return False
    a, b = out["base"], out["mix"]
    return (all(b[k] > a[k] and b[k] >= 2*a[k] for k in ("per_k", "per_min"))
            and b["runs_min"] > a["runs_min"] and b["runs"] >= 8 and b["near_games"] >= 5
            and min(b["held_runs"], b["moved_runs"]) >= 3 and b["deaths"] <= a["deaths"]
            and b["damage_min"] <= 1.25*a["damage_min"])


def old_ack_wire(path, rows, *, clipped=False):
    """Validate a rejected prefix and exactly one unconsumed old-action observation."""
    wire = p.verify_wire(path, rows[:-1])
    assert wire["pending_events"] == ["send", "old", "match"]
    previous, send, old, match = p.read_rows(path)[-4:]
    prior, final = rows[-2:]
    assert previous["raw"] == prior["raw"] and match["raw"] == final["raw"]
    assert send["request"]["move"] == final["action"] and not send["request"]["reset"]
    assert send["request"]["seq"] == prior["seq"]+1 == final["seq"]
    assert previous["at_ns"] <= send["at_ns"] <= old["at_ns"] <= match["at_ns"]
    last = prior["raw"]
    for event, ack in ((old, prior["seq"]), (match, final["seq"])):
        raw = event["raw"]
        p.frame_ok(raw)
        assert event["kind"] == "recv" and not event["gap"] and event["requested"] == final["seq"]
        assert raw["last_action_seq"] == ack and raw["seq"] == last["seq"]+1
        assert raw["time"] > last["time"] and raw["frame"] > last["frame"]
        assert raw["reset_ok"] and raw["reset_ack_seq"] == last["reset_ack_seq"]
        assert raw["room"]["fixed"] and not raw["room"]["escape_count"]
        assert raw["events"]["death_count"] == last["events"]["death_count"]
        assert raw["player"]["hp"] == last["player"]["hp"] and not raw["player"]["rolling"]
        last = raw
    elapsed = last["time"]-prior["raw"]["time"]
    assert np.isfinite(elapsed) and (elapsed > .2) == clipped
    wire["rejected_tail"] = wire.pop("pending_events")
    return dict(wire, pending_events=[])


def clipped_wire(path, rows):
    """A time jump can mask one stale reply before the matching observation."""
    if len(rows) >= 3 and rows[-1]["raw"]["seq"] == rows[-2]["raw"]["seq"] + 2:
        return old_ack_wire(path, rows, clipped=True)
    return p.verify_wire(path, rows)


def episode(root, name, model, seed, mode, live, rejected, *, train=False, det=False,
            monitor_damage=True, ready=None):
    for attempt in range(4):
        folder = root / name / str(attempt)
        if not folder.exists():
            if not live:
                raise FileNotFoundError(folder)
            if ready is not None:
                ready(attempt)
            elif attempt:
                if not t.wait_ready(t.PERF_LOG, 90):
                    raise TimeoutError("Waiting for foreground plugin pause")
            folder.mkdir(parents=True, exist_ok=False)
            try:
                with sampling(model.policy, mode):
                    t.play(folder, name, model, seed, det, False, monitor_damage=monitor_damage)
            except RuntimeError:
                if not (folder / "failure.json").exists():
                    raise
        if not (folder / "failure.json").exists():
            return inspect(folder, name, model, seed, mode, train=train, det=det)
        error = p.load(folder / "failure.json")["error"]
        stale = error.startswith('RuntimeError("Inconsistent transition after seq=')
        check = old_ack_wire if stale else p.verify_wire
        if t.recoverable(error) and error != t.RESET_TIMEOUT:
            check = clipped_wire
        with sampling(model.policy, mode):
            reason = t.verify_rejection(folder, name, model, seed, det, False,
                                        wire_check=check,
                                        monitor_damage=monitor_damage)
        rejected.append(dict(name=name, attempt=attempt, reason=reason))
        if not (stale or t.recoverable(reason)) or attempt == 3:
            raise RuntimeError(reason)


def run(root, live=False):
    model, ref, setup = t.initialize()
    model.policy.set_training_mode(False)
    original = {k: v.clone() for k, v in model.policy.state_dict().items()}
    result = dict(setup=setup, human=human(model.policy, ref[0]), games={}, rejected=[], complete=False)
    print("Preflight", result["human"], flush=True)
    try:
        if root is None:
            return
        if live:
            root.mkdir(parents=True, exist_ok=True)
            if (root / "summary.json").exists():
                raise FileExistsError("Closed run")
            if not t.wait_ready(t.PERF_LOG, 90):
                raise TimeoutError("Waiting for foreground plugin pause")
        for name, seed, mode in plan():
            try:
                stats, _ = episode(root, name, model, seed, mode, live, result["rejected"])
                result["games"][name] = stats
                print(name, stats["seconds"], stats["damage"], stats["groups"]["near"], stats["wall"], flush=True)
                t.check_wall_training(stats, stats["wall"])
                if stats["wall"]["peak"] > 20 or stats["long_hits"] >= 2:
                    raise RuntimeError("Wall or long stop limit exceeded")
            except RuntimeError as exc:
                result.update(stopped_at=name, error=repr(exc))
                break
        else:
            result["complete"] = True
        assert all(torch.equal(v, original[k]) for k, v in model.policy.state_dict().items())
        assert not model.policy.optimizer.state and model.num_timesteps == 0
        paired = {k: v for k, v in result["games"].items()
                  if all(k.split("_")[0]+"_"+m in result["games"] for m in MODES)}
        result["paired"] = aggregate(paired)
        result["eligible"] = result["complete"] and eligible(result["paired"])
        if live:
            p.save_json(root / "summary.json", result)
        else:
            assert result == p.load(root / "summary.json")
        print(result["paired"], result.get("error"), "eligible", result["eligible"])
    finally:
        model.env.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    run(args.folder, args.live)
