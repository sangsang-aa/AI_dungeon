"""On-policy PPO with a one-time BC initialization and short observation history."""
import argparse
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from time import monotonic, sleep

import numpy as np
import torch

if __package__:
    from . import adr115_ppo as p
    from .adr091_env import is_pinned
else:
    import adr115_ppo as p
    from adr091_env import is_pinned

from etg_gym.temporal import LAGS, TemporalArena


PERF_LOG = Path(r"D:\steam\steamapps\common\Enter the Gungeon\BepInEx\LogOutput.log")
RESET_TIMEOUT = repr(RuntimeError("TCP observation failed: timed out"))


def wait_ready(log, seconds=30):
    """Require two recent foreground heartbeats after the plugin took back control."""
    deadline = monotonic() + seconds
    start = datetime.now(timezone.utc)
    while monotonic() < deadline:
        with log.open("rb") as stream:
            size = stream.seek(0, 2)
            stream.seek(max(0, size - 65536))
            lines = stream.read().decode("utf8", errors="replace").splitlines()
        perf = [dict(s.split("=", 1) for s in line.split() if "=" in s)
                for line in lines if "[arena-perf] utc=" in line and " tracked=" in line][-2:]
        now = datetime.now(timezone.utc)
        if len(perf) == 2 and all(
                start <= datetime.fromisoformat(r["utc"]) <= now
                and (now-datetime.fromisoformat(r["utc"])).total_seconds() <= 12
                and r["focus"] == r["paused"] == r["owned"] == "True"
                and r["train"] == "False" and float(r["max_ms"]) < 65
                for r in perf) and int(perf[1]["frame"]) > int(perf[0]["frame"]):
            return perf
        sleep(1)
    return None


def plan():
    for i in range(64):
        yield f"train{i+1:02d}", p.SEED+4000+i, False, True
    for prefix, offset, pairs in (("short", 4100, 1), ("formal", 4200, 10)):
        for i in range(pairs):
            for j, mode in enumerate(("det", "sampled")):
                yield f"{prefix}_{mode}{i+1:02d}", p.SEED+offset+2*i+j, j == 0, False


def temporal_replay(rows):
    return TemporalArena(p.replay_env(rows))


def expand(x, lengths):
    """Independent batch reconstruction, never span an episode boundary."""
    assert sum(lengths) == len(x) and x.shape[1:] == (9, 17)
    parts = []
    for episode in x.split(lengths):
        current = episode[..., :16]
        indices = torch.arange(len(current))
        diffs = [current-current[(indices-i).clamp_min(0)] for i in LAGS]
        parts.append(torch.cat([current, *diffs, episode[..., -1:]], -1))
    return torch.cat(parts)


def verify_trace(path):
    rows = p.read_rows(path)
    env = temporal_replay(rows)
    expected = expand(torch.tensor([r["obs"] for r in rows]), [len(rows)]).numpy()
    try:
        x, info = env.reset()
        np.testing.assert_array_equal(x, expected[0])
        assert info == dict(rows[0]["info"], reset_wait_s=0.)
        for i, row in enumerate(rows[1:], 1):
            x, reward, done, trunc, info = env.step(row["action"])
            np.testing.assert_array_equal(x, expected[i])
            assert reward == row["reward"] and info == row["info"]
            assert done == row["terminated"] and not trunc
        assert done
    finally:
        env.close()
    return len(rows)-1


@torch.no_grad()
def initialize():
    torch.set_num_threads(1)
    audit = p.load(p.REPORTS / "adr100-episodes.json")
    assert audit["env_pass"] and audit == p.load(p.ROOT / "artifacts/adr100_episodes/audit.json")
    bc = p.FrozenBC()
    ref = p.load(p.REPORTS / "adr115-ppo.json")["setup"]
    assert ref["bc"] == bc.digest and ref["params"] == p.PARAMS and p.SEED == ref["seed"]
    model = p.new_ppo(bc.bc, TemporalArena(p.traced_arena()))
    assert model.observation_space.shape == (9, 65)
    assert all(t.requires_grad for t in model.policy.parameters())
    demo, raw, actions, near = p.references()
    games = p.load(p.REPORTS / "adr119-human-behavior.json")["heldout"]["games"]
    demo = (expand(demo[0], [g["counts"]["steps"] for g in games]), *demo[1:])
    paths = [p.ROOT / "artifacts/adr113_watch/det.jsonl"] + [
        p.ROOT / f"artifacts/adr114_stability/game{i}/det.jsonl" for i in range(2, 5)]
    lengths = [verify_trace(path) for path in paths]
    x = expand(raw, lengths)
    all_x = torch.cat((x, demo[0]))
    original = bc.bc.policy.get_distribution(all_x[..., :16]).distribution
    initial = model.policy.get_distribution(all_x).distribution
    torch.testing.assert_close(initial.probs, original.probs, atol=2e-6, rtol=0)
    assert torch.equal(initial.logits.argmax(1), original.logits.argmax(1))
    reference = demo, x, actions, near, original.logits[:len(x)].double().log_softmax(-1)
    start = p.drift(model, reference)
    assert start["changes"] == 0 and start["human"] == ref["initial"]["human"]
    bc.check()
    return model, reference, dict(bc=bc.digest, seed=p.SEED, params=p.PARAMS, lags=list(LAGS),
                                  sb3=p.sb3_version, episode_kl_limit=p.EPISODE_KL,
                                  initial_states=len(all_x), replayed=lengths, initial=start,
                                  max_prob_error=float((initial.probs-original.probs).abs().max()))


def play(folder, name, model, seed, deterministic, train, *, monitor_damage=True):
    model.policy.set_training_mode(False)
    p.warm_sampling(model)
    p.decision(model, np.zeros((9, 65), dtype=np.float32), True)
    env = TemporalArena(p.traced_arena())
    try:
        monitor = p.StopMonitor(not train) if monitor_damage else None
        p.collect(folder, name, env, model, seed, det=deterministic, monitor=monitor)
    finally:
        env.close()


def check_update(update):
    # BC drift is strictly diagnostic. Only consecutive policy steps have a KL budget.
    kl = update["kl"]
    if not np.isfinite([kl, update["reference"]["bc_kl"], update["value_loss"]]).all():
        raise RuntimeError("Nonfinite update")
    if kl > p.EPISODE_KL:
        raise RuntimeError(f"Episode KL exceeded: {kl}")


def training_summary(games):
    train = [g for g in games.values() if "update" in g]
    if not train:
        return dict(episodes=0)
    result = dict(episodes=len(train), deaths=sum(g["reason"] == "death" for g in train),
                  max_dt_ms=max(g["max_dt_ms"] for g in train),
                  max_kl=max(g["update"]["kl"] for g in train),
                  last=train[-1]["update"]["reference"])
    for key in ("steps", "hits", "long_steps", "long_hits", "stop_hits", "damage"):
        result[key] = sum(g[key] for g in train)
    for k in ("risk", "near"):
        result[k] = {field: sum(g["groups"][k][field] for g in train) for field in train[0]["groups"][k]}
    return result


def verify_checkpoint(model, path):
    state = np.random.get_state()
    try:
        saved = p.PPO.load(path, device="cpu")
        assert saved.num_timesteps == model.num_timesteps
        assert all(torch.equal(t, saved.policy.state_dict()[k]) for k, t in model.policy.state_dict().items())
        a, b = model.policy.optimizer.state_dict(), saved.policy.optimizer.state_dict()
        assert a["param_groups"] == b["param_groups"] and a["state"].keys() == b["state"].keys()
        for idx, params in a["state"].items():
            assert all(torch.equal(t, b["state"][idx][k]) for k, t in params.items())
    finally:
        np.random.set_state(state)


def verify_step_timeout(path, rows, failure):
    """The last command was sent but never yielded a new observation."""
    assert failure["step"] == len(rows) > 0 and failure["raw"] == rows[-1]["raw"]
    assert all(not r["terminated"] and not r["truncated"] for r in rows)
    events = p.read_rows(path)
    previous, sent, error = events[-3:]
    if len(rows) > 1:
        assert p.verify_wire(path, rows)["pending_events"] == ["send", "read_error"]
    else:
        assert previous["kind"] == "recv" and previous["status"] == "reset"
        assert previous["requested"] == rows[0]["seq"] == previous["raw"]["reset_ack_seq"]
    assert previous["raw"] == rows[-1]["raw"] and sent["kind"] == "send"
    request = sent["request"]
    assert request["seq"] == failure["requested"] == rows[-1]["seq"] + 1
    assert request["move"] == failure["action"] and not any(
        request[k] for k in ("reset", "shoot", "roll", "reload", "interact", "aim"))
    assert error["kind"] == "read_error" and error["error"] == "TimeoutError('timed out')"
    assert previous["at_ns"] <= sent["at_ns"] < error["at_ns"]


def verify_rejection(folder, name, model, seed, det, train, *, wire_check=p.verify_wire, monitor_damage=True):
    """Replay a rejected transition or monitor stop without constructing a rollout."""
    failure = p.load(folder / "failure.json")
    assert failure["name"] == name and not (folder / (name+".zip")).exists()
    assert not (folder / (name+".json")).exists()
    rows = p.read_rows(folder / (name+".jsonl"))
    step = failure["step"]
    timed_out = failure["error"] == RESET_TIMEOUT
    if timed_out and step == 0:
        assert step == 0 and not rows and failure["raw"] is None and failure["action"] is None
        sent, error = p.read_rows(folder / (name+".wire.jsonl"))
        assert sent["kind"] == "send" and sent["request"]["reset"] == 1
        assert sent["request"]["seq"] == failure["requested"] == 1
        assert error["kind"] == "read_error" and error["error"] == "TimeoutError('timed out')"
        assert error["at_ns"] > sent["at_ns"]
        return RESET_TIMEOUT
    if timed_out:
        verify_step_timeout(folder / (name+".wire.jsonl"), rows, failure)
    else:
        if step == len(rows):
            rows.append(dict(action=failure["action"], seq=failure["requested"], raw=failure["raw"]))
        assert 0 < step == len(rows)-1 and rows[-1]["raw"] == failure["raw"]
        wire = wire_check(folder / (name+".wire.jsonl"), rows)
        assert not wire["pending_events"]
    monitor = p.StopMonitor(not train)
    env = temporal_replay(rows)
    torch.manual_seed(seed)
    try:
        x, info = env.reset()
        np.testing.assert_array_equal(x, rows[0]["obs"])
        assert info == dict(rows[0]["info"], reset_wait_s=0.)
        for i, row in enumerate(rows[1:], 1):
            a, v, lp = p.decision(model, x, det)
            assert row["action"] == a
            if "obs" in row:
                assert (row["value"], row["logp"]) == (v, lp)
            try:
                x, reward, done, trunc, info = env.step(a)
                np.testing.assert_array_equal(x, row["obs"])
                assert info == row["info"] and reward == row["reward"] and not trunc
                assert not timed_out or not done
                if monitor_damage:
                    monitor(a, info)
            except RuntimeError as exc:
                assert not timed_out and i == step and repr(exc) == failure["error"]
                last, bad = rows[-2]["raw"], rows[-1]["raw"]
                if "'dt_clipped': True" in failure["error"]:
                    p.frame_ok(bad)
                    assert bad["time"]-last["time"] > .2 and bad["frame"] > last["frame"]
                    assert bad["room"]["fixed"] and bad["room"]["escape_count"] == 0
                    assert bad["reset_ack_seq"] == last["reset_ack_seq"] and bad["reset_ok"]
                    assert bad["events"]["death_count"] == last["events"]["death_count"]
                    assert not bad["player"]["rolling"] and bad["player"]["armor"] == 0
                    assert bad["player"]["max_hp"] == 3 and not env.unwrapped.base.nonfinite_obs_fields
                print("Reproduced rejection", name, step, wire,
                      "frames", bad["frame"]-last["frame"],
                      "game_ms", round(1000*(bad["time"]-last["time"]), 3))
                return repr(exc)
        if timed_out:
            assert p.decision(model, x, det)[0] == failure["action"]
            print("Verified observation timeout", name, step, "discarding attempt", flush=True)
            return failure["error"]
        raise AssertionError("Expected a rejected transition")
    finally:
        env.close()


def recoverable(error):
    return error == RESET_TIMEOUT or (error.startswith('RuntimeError("Invalid arena frame:') and
                                      "'dt_clipped': True" in error)


def resume_sources(parent, setup):
    prior = p.load(parent / "summary.json")
    failure = p.load(parent / "failure.json")
    names = [entry[0] for entry in plan()]
    n = len(prior["games"])
    assert not prior["passed"] and prior["setup"] == setup
    assert list(prior["games"]) == names[:n] and prior["stopped_at"] == names[n] == failure["name"]
    if not recoverable(failure["error"]) or failure["error"] != prior["error"]:
        raise ValueError("Resume requires a rejected interval or zero-step reset timeout")
    assert not (parent / (names[n]+".zip")).exists()
    assert not (parent / (names[n]+".json")).exists()
    return {name: prior.get("sources", {}).get(name, parent.name) for name in names[:n]}, prior


def capture_episode(folder, entry, model, retries):
    name, seed, det, train = entry
    for attempt in range(retries + 1):
        try:
            play(folder, name, model, seed, det, train)
            return
        except RuntimeError as exc:
            if attempt == retries or not recoverable(repr(exc)) or repr(exc) == RESET_TIMEOUT:
                raise
            assert verify_rejection(folder, name, model, seed, det, train) == repr(exc)
            perf = wait_ready(PERF_LOG)
            if not perf:
                raise
            rejected = folder / "rejected" / name / str(attempt+1)
            rejected.mkdir(parents=True, exist_ok=False)
            for file in ("failure.json", name+".jsonl", name+".wire.jsonl"):
                (folder / file).rename(rejected / file)
            p.save_json(rejected / "ready.json", perf)
            print("Retrying", name, "after verified time gap", attempt+1, flush=True)


def wall_stats(rows):
    moves = blocked = hits = idle = peak = run = 0
    for row in rows[1:]:
        info = row["info"]
        moving = bool(row["action"])
        moves += moving
        pinned = (info["episode_reason"] != "death" and info["displacement"] >= 0
                  and is_pinned(row["raw"], info["displacement"]))
        run = run+1 if pinned else 0
        peak = max(peak, run)
        if pinned:
            idle += not moving
            blocked += moving
            hits += moving and info["damage_taken"] > 0
    return dict(moves=moves, blocked=blocked, blocked_hits=hits, idle=idle, peak=peak)


def check_wall_training(stats, wall):
    if not wall["moves"] or wall["blocked"] * 10 > wall["moves"]:
        raise RuntimeError(f"Blocked movement exceeded 10%: {wall}")
    assert (wall["blocked"] + wall["idle"]) / stats["steps"] == stats["pinned"]
    flags = [k for k in stats["behavior_flags"] if k != "stuck"]
    p.check_stats(dict(stats, behavior_flags=flags), False)


def wall_sources(parent, setup):
    """Fork only the audited, complete and still unused train54 trajectory."""
    prior = p.load(parent / "summary.json")
    assert prior["setup"] == setup and not prior["passed"]
    assert list(prior["games"]) == [entry[0] for entry in plan()][:54]
    assert prior["stopped_at"] == "train54" and prior["training"]["episodes"] == 53
    assert prior["error"] == repr(RuntimeError("Behavior checks failed: ['stuck']"))
    last = prior["games"]["train54"]
    assert last["behavior_flags"] == ["stuck"] and "update" not in last
    assert last["reason"] == "timeout" and last["seconds"] == 60.
    assert not any((parent / f).exists() for f in ("train54.zip", "train54.json", "failure.json"))
    return {name: prior.get("sources", {}).get(name, parent.name) for name in prior["games"]}, prior


def run(folder, live=False, resume=None, retries=0, wall_from=None):
    model, reference, setup = initialize()
    print("Preflight", setup, flush=True)
    if folder is None:
        model.env.close()
        return
    if live:
        folder.mkdir(parents=True, exist_ok=False)
    expected = None if live else p.load(folder / "summary.json")
    result = dict(setup=setup, games={}, passed=False)
    sources = {} if live else expected.get("sources", {})
    if resume is not None:
        assert live and resume.resolve().parent == folder.resolve().parent
        sources, expected = resume_sources(resume, setup)
    if wall_from is not None:
        assert live and wall_from.resolve().parent == folder.resolve().parent
        sources, expected = wall_sources(wall_from, setup)
        result["wall_from"] = wall_from.name
    elif expected and "wall_from" in expected:
        result["wall_from"] = expected["wall_from"]
    if "wall_from" in result:
        result["walls"] = {}
    if sources:
        result["sources"] = sources
    final_path = folder.parent / sources.get("train64", folder.name) / "train64.zip"
    try:
        for entry in plan():
            name, seed, det, train = entry
            source = folder.parent / sources.get(name, folder.name)
            fork_step = name == "train54" and "wall_from" in result
            if fork_step:
                source = folder.parent / result["wall_from"]
            capture = live and name not in sources
            if not train and "frozen" not in result:
                model.env.close()
                result["frozen"] = p.sha(final_path)
                model = p.PPO.load(final_path, device="cpu")
                model.policy.requires_grad_(False)
                model.policy.set_training_mode(False)
                assert p.drift(model, reference) == result["games"]["train64"]["update"]["reference"]
            print("Starting" if capture else "Verifying", name, seed, flush=True)
            if not capture:
                for rejected in sorted((source / "rejected" / name).glob("*")):
                    error = verify_rejection(rejected, name, model, seed, det, train)
                    assert recoverable(error) and error != RESET_TIMEOUT
            if capture:
                if resume is not None:
                    assert verify_rejection(resume, name, model, seed, det, train) == expected["error"]
                    resume = None
                capture_episode(folder, entry, model, retries)
            elif name not in expected["games"]:
                assert not expected["passed"] and expected["stopped_at"] == name
                error = verify_rejection(folder, name, model, seed, det, train)
                result.update(stopped_at=name, error=error)
                break
            stats, buf = p.measure(source, model, name, seed, det, train, replay_factory=temporal_replay)
            result["games"][name] = stats
            if fork_step:
                assert stats == p.load(source / "summary.json")["games"][name]
                if wall_from is not None:
                    capture = True
                    del sources[name]
            if "walls" in result:
                wall = wall_stats(p.read_rows(source / (name+".jsonl")))
                result["walls"][name] = wall
            try:
                if train and "walls" in result:
                    check_wall_training(stats, wall)
                else:
                    p.check_stats(stats, not train)
            except RuntimeError as exc:
                if live:
                    raise
                assert not expected["passed"] and expected["stopped_at"] == name
                assert stats == expected["games"][name] and repr(exc) == expected["error"]
                assert not (folder / (name+".zip")).exists()
                result.update(stopped_at=name, error=repr(exc))
                break
            if train:
                path = folder.parent / sources.get(name, folder.name) / (name+".zip")
                u = p.optimize(model, buf, path if capture else BytesIO(), reference)
                stats["update"] = u
                check_update(u)
                if not capture:
                    verify_checkpoint(model, path)
                stats["sha256"] = p.sha(path)
                if len(result["games"]) % 8 == 0:
                    print("Cumulative", training_summary(result["games"]), flush=True)
            else:
                assert p.sha(final_path) == result["frozen"]
            if capture:
                p.save_json(folder / (name+".json"), stats)
            else:
                assert stats == expected["games"][name]
            print(name, stats["reason"], stats["damage"], stats["long_hits"], stats["max_dt_ms"],
                  stats["groups"]["near"], flush=True)
        else:
            result["passed"] = True
    except Exception as exc:
        result.update(stopped_at=name, error=repr(exc))
        raise
    finally:
        if model.env is not None:
            model.env.close()
        result["training"] = training_summary(result["games"])
        if live:
            p.save_json(folder / "summary.json", result)
    if not live:
        assert result == expected
        print("Verified complete episodes", len(result["games"]), "passed", result["passed"])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path, nargs="?")
    parser.add_argument("--live", action="store_true")
    parents = parser.add_mutually_exclusive_group()
    parents.add_argument("--resume-from", type=Path)
    parents.add_argument("--wall-from", type=Path)
    parser.add_argument("--time-retries", type=int, choices=range(4), default=0)
    args = parser.parse_args()
    if args.live and not args.folder:
        parser.error("Live training needs a fresh output directory")
    if (args.resume_from or args.wall_from) and not args.live:
        parser.error("Continuation needs --live and a new sibling folder")
    if args.time_retries and not args.live:
        parser.error("--time-retries needs --live")
    run(args.folder, args.live, args.resume_from, args.time_retries, args.wall_from)
