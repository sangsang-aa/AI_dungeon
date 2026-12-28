"""Archive the last tested A16 and evaluate. No game connection without --live."""
import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict
from functools import partial
from itertools import combinations
from pathlib import Path
import random
import stat

import numpy as np
import torch

from etg_gym import mixed_eval as mixed
from etg_gym import body_obs, attack_obs
from etg_gym.course_survival import project
from etg_gym.body_collision import _pairs
from etg_gym.ipc import EtgClient
from etg_gym.red_layout import encode
from etg_gym.red_trap import trap_code
from scripts import adr211_explore as e
from scripts.adr210_init import check, confirm, read, sha, t
from scripts.adr209_finish import evaluation_clock

SOURCE = Path("artifacts/adr215_distance/run01")
FROZEN = Path("artifacts/frozen/adr215-A-update16")
MODEL = FROZEN / "update16.pt"
OUTPUT = Path("artifacts/adr220_endurance/run01")
DIGEST = "4629781e3df81eab52ce036408716a110d30ef5c6e9667d513c21df418e50112"
LIMIT = 3600.
SEED = 22028
PLUGIN = "364b328415913f1e3b6ccad95c80fe3e59c037dd6e57e409c30bf20705d75029"


def plan():
    old = read(SOURCE/"setup.json")["items"] + read(e.s.SOURCE/"setup.json")["train"]
    used = {tuple(sorted(r["sites"])) for r in old}
    pool = [s for s in combinations(range(1,13),3) if s not in used]
    rng = random.Random(SEED)
    layouts = rng.sample(pool, 9)
    waves = rng.sample(t.side_plan(), 9)
    extra = [0,1,2,0,1,2,rng.randrange(3),rng.randrange(3)]
    rng.shuffle(extra)
    extra.append(rng.randrange(3))
    return [dict(sites=rng.sample(s, 3)+rng.sample(sorted(set(range(1,13))-set(s)), extra[i]),
                 sides=waves[i], seed=None) for i,s in enumerate(layouts)]


def roster(sites):
    check(3 <= len(sites) <= 5 and len(set(sites)) == len(sites) and
          all(type(s) is int and 1<=s<=12 for s in sites), "bad mixed sites")
    rng = random.Random(SEED+encode(sites[:3]))
    return mixed.ROSTER + tuple(rng.choice(mixed.ROSTER) for _ in sites[3:])


def extra_code(sites):
    code = 0
    for guid, site in zip(roster(sites)[3:], sites[3:], strict=True):
        code = 1000*code + 100*(mixed.ROSTER.index(guid)+1) + site
    return code


@torch.no_grad()
def choose(net, raw, prev, button):
    n = len(raw["room"]["enemies"])
    check(n in (3,4,5), "unsupported roster")
    if n == 3:
        return t.decision(net, raw, prev, button, None)
    ctx, geom = project(raw, red_count=n)
    z, _ = net.base.course.candidates(ctx[None])
    guns = attack_obs.gun_features(raw, slots=n)[None]
    bodies = body_obs.features(raw, prev, slots=n)[None]
    latent = net.base.course.actor[:-1](z.contiguous())
    logits, value = net.base(torch.cat((geom[None], latent), dim=-1))
    logits, value = net.combine(logits, value, guns)
    h = torch.cat((bodies, net.body_encoder(bodies)), dim=-1).sum(2)
    logits = logits + net.body_actor(h).squeeze(-1)
    value = value + net.body_critic(h.mean(1)).squeeze(-1)
    check(torch.isfinite(logits).all() and torch.isfinite(value).all(), "invalid scores")
    if button:
        logits[:,9:] = -torch.inf
    dist = t.Categorical(logits=logits)
    a = int(logits.argmax())
    x = torch.cat((geom, z[0], guns[0].flatten(1), bodies[0].flatten(1)), dim=-1)
    return dict(x=x, a=a, logp=float(dist.logits[0,a]), v=float(value[0]),
                button=bool(button), reward=0.)


def verify_bodies(raw, n):
    p, enemies = raw["player"], raw["room"]["enemies"]
    check(raw.get("body_version")==1 and p["body_id"]==raw["damage_probe"]["player"]
          and len(enemies)==raw["room"]["all"]==n and len({e["body_id"] for e in enemies})==n
          and all(e["body_id"]==e["actor_id"] and e["body"] for e in enemies)
          and p["body"], "incomplete actor bodies")
    _pairs(raw)


def load_policy():
    check(sha(MODEL) == DIGEST, "archive mismatch")
    net = e.Explore(e.s.AttackPPO(e.s.Survival()))
    cp = torch.load(MODEL, weights_only=True, map_location="cpu")
    net.load_state_dict(cp["net"], strict=True)
    check(cp["report"] == read(FROZEN/"update16.json")["stats"], "checkpoint metadata")
    net.temperature = 1.
    return net.eval().requires_grad_(False)


def archive():
    previous = e.s.DIGEST
    check(sha(e.s.MODEL) == previous, "initial policy")
    chain = []
    for i in range(1,17):
        path = SOURCE/"A"/f"update{i:02}.pt"
        data = read(path.with_suffix(".json"))
        stats = data["stats"]
        check(stats["source"] == previous and stats["batch"] == i and stats["arm"] == "A"
              and sha(path) == data["hash"], f"broken checkpoint chain {i}")
        previous = data["hash"]
        chain.append(previous)
    evidence = Path("artifacts/adr219_retreat/run01")
    check(previous == DIGEST == read(evidence/"setup.json")["model"], "wrong final policy")
    FROZEN.mkdir(parents=True, exist_ok=True)
    files = [SOURCE/"A/update16.pt", SOURCE/"A/update16.json", SOURCE/"setup.json",
             SOURCE/"report.json", evidence/"report.json", evidence/"setup.json"]
    hashes = {}
    for src in files:
        name = ("adr219-" if src.parent == evidence else "") + src.name
        dest = FROZEN/name
        if not dest.exists():
            with dest.open("xb") as f:
                f.write(src.read_bytes())
        check(sha(dest) == sha(src), "archive drift " + name)
        hashes[name] = sha(dest)
        dest.chmod(stat.S_IREAD)
    load_policy()
    manifest = FROZEN/"manifest.json"
    confirm(manifest, dict(source=str(SOURCE), policy="Explore", arm="A", temperature=1.,
            intervention=False, initial=e.s.DIGEST, chain=chain, files=hashes), True)
    manifest.chmod(stat.S_IREAD)
    print("sealed", MODEL, sha(MODEL), flush=True)


class MixedDiagnostic(mixed.MixedClient):
    def __init__(self, sites, sides, *, body):
        EtgClient.__init__(self)
        check(body and isinstance(sides, str), "expected four-sided plan and body probe")
        self.extra = dict(red_layout=encode(sites[:3]), attack_probe=1, mixed_eval=1,
                          body_probe=1, damage_probe=1)
        self.extra["red_trap"] = trap_code(sides)
        if extra_code(sites):
            self.extra["mixed_extra"] = extra_code(sites)


def mixed_playback(original, path, sites, sides):
    for item in original(path, sites[:3], sides):
        if item["kind"] == "send":
            req = item["request"]
            if req["reset"]:
                check(type(req.get("mixed_eval")) is int and req.pop("mixed_eval")==1, "mixed reset")
                check(req.pop("mixed_extra", None)==(extra_code(sites) or None), "extra roster")
            else:
                check("mixed_eval" not in req and "mixed_extra" not in req, "mixed flag outside reset")
        yield item


def mixed_receipt(raw, audit, info, counts, incidents, exposure):
    exposure.observe(raw)
    losses = audit.step(raw)
    check(sum(x.amount for x in losses) == info["damage_taken"], "mixed ledger")
    events = raw["damage_probe"]["events"]
    for loss in losses:
        src = loss.source
        if src and src.actor is not None:
            check(src.actor in exposure.actors, "unrecognized source")
            counts["from_"+exposure.actors[src.actor]] += 1
        if src and src.kind == "trap_bullet":
            check(src.shot in raw["course"]["ids"], "unrecognized trap shot")
        counts["loss_"+(src.kind if src else "unknown")] += 1
    if events or losses:
        incidents.append(dict(seq=raw["seq"], time=raw["time"], events=events,
                              losses=[asdict(x) for x in losses]))


def long_play(net, client, sites, sides, seed, *, horizon=None, use_mixed=False):
    horizon = LIMIT if horizon is None else horizon
    check(seed is None and (not use_mixed or sides), "invalid evaluation schedule")
    env = t.d.arena(sites[:3], trap=sides, attack=True)
    if use_mixed:
        env.expected_enemy_guids = env.base.expected_enemy_guids = roster(sites)
    env.horizon = env.base.max_episode_seconds = horizon
    env.base.client = client
    choices, trace, incidents, minutes = [], [], [], []
    counts = Counter()
    damage = stop = near = max_dt = 0.
    rolls = 0
    prev = None
    replay = isinstance(client, t.d.Wire)
    try:
        _, start = env.reset()
        first = env.last_raw
        if use_mixed:
            mixed.validate(first, sites, roster(sites))
            exposure = mixed.Exposure(first, roster(sites))
        else:
            t.d.validate(first, sites)
            t.d.inspect_frame(first, timed=bool(sides))
        waves = t.d.TimedRows(first, sides, repeat=horizon>60) if sides else None
        check(bool(sides) == ("course" in first), "unexpected course")
        verify_bodies(first, len(sites))
        check(first["player"]["hp"] == 3 and not first["projectiles"]["count"], "dirty start")
        audit = t.d.DamageAudit(first)
        while True:
            raw = env.last_raw
            p = raw["player"]
            close = min((z["x"]-p["x"])**2+(z["y"]-p["y"])**2
                        for z in raw["room"]["enemies"]) <= 4
            choice = None
            a = env.lock
            if not a:
                choice = choose(net, raw, prev, env.button)
                choice["base"] = .1*max(0., horizon-(raw["time"]-start["game_time"]))
                choice["v"] += choice["base"]
                choices.append(choice)
                a = choice["a"]
            prev = raw
            _, reward, done, trunc, info = env.step(np.array(t.d.decode(a)))
            raw = env.last_raw
            dead = bool(info["death_delta"])
            check(not trunc and not info["applied_bonus"] and info["survival_reward"] == reward
                  and 0 < info["dt"] <= .200001 and not info["nonfinite_obs_fields"], "step")
            if not dead:
                verify_bodies(raw, len(sites))
                if use_mixed:
                    mixed_receipt(raw, audit, info, counts, incidents, exposure)
                else:
                    t.d.receipt(raw, audit, info, counts, incidents)
                if waves:
                    waves.observe(raw)
            else:
                check(done, "death must terminate")
                counts["terminal_unknown"] += 1
            choices[-1]["reward"] += reward
            damage += info["damage_taken"]
            stop += info["dt"] * (a == 0)
            near += info["dt"] * close
            rolls += int(info["roll_started"])
            max_dt = max(max_dt, info["dt"])
            trace.append([info["seq"], a, reward, None if choice is None else [choice["v"],choice["logp"]]])
            elapsed = info["game_time"]-start["game_time"]
            if not dead and elapsed >= (len(minutes)+1)*60-1e-8:
                minutes.append(dict(seq=raw["seq"], seconds=round(elapsed,4), hp=raw["player"]["hp"],
                                    rolls=rolls, damage=damage))
                if not replay:
                    print("continuous", minutes[-1], flush=True)
            if done:
                break
        check((dead or elapsed >= horizon-1e-8) and (not dead or damage == 3)
              and abs(sum(c["reward"] for c in choices)-(.1*min(elapsed,horizon)-damage-3*dead))<1e-6,
              "long return")
        if waves and not dead:
            waves.finish()
            check(waves.slot == int(horizon/10), "incomplete waves")
        if replay:
            client.finish()
        row = dict(first=first["seq"], last=raw["seq"], steps=len(trace), decisions=len(choices),
                   seconds=round(elapsed,4), damage=damage, death=dead, rolls=rolls, stop=round(stop,4),
                   near=round(near,4), max_dt=round(max_dt,4), counts=dict(counts),
                   waves=waves.waves if waves else [], minutes=minutes)
        if use_mixed:
            row["exposure"] = exposure.counts
            row["enemies"] = [mixed.NAMES[g] for g in roster(sites)]
            row["fired"] = sum(bool(w["fire"]) for w in waves.waves)
        return dict(row=row, trace=trace, incidents=incidents), choices
    finally:
        env.close()


@contextmanager
def endurance(horizon):
    original, client, playback = t.play, t.d.DamageClient, t.playback
    t.play = partial(long_play, horizon=horizon, use_mixed=True)
    t.d.DamageClient = MixedDiagnostic
    t.playback = partial(mixed_playback, playback)
    try:
        yield
    finally:
        t.play, t.d.DamageClient, t.playback = original, client, playback


def run(live):
    torch.set_num_threads(1)
    net = load_policy()
    manifest = read(FROZEN/"manifest.json")
    check(all(sha(FROZEN/name)==digest for name,digest in manifest["files"].items()), "frozen files")
    items = plan()
    cfg = read(FROZEN/"setup.json")["cfg"]
    if live:
        check(sha(t.d.DLL) == PLUGIN and sha(t.d.CONFIG) == cfg, "plugin drift")
    paths = [*t.SOURCE, Path(e.__file__), Path(e.s.__file__), Path("scripts/adr209_finish.py"),
             Path(__file__), Path("python/etg_gym/outcome.py"), Path(mixed.__file__)]
    confirm(OUTPUT/"setup.json", dict(model=DIGEST, files={str(p):sha(p) for p in paths},
            dll=PLUGIN, cfg=cfg, seed=SEED, rosters=[list(roster(i["sites"])) for i in items],
            items=items, limit=LIMIT), live)
    with evaluation_clock():
        rows = []
        with endurance(60.):
            for i, item in enumerate(items[:-1]):
                row, _ = e.s.accepted(net, MODEL, OUTPUT/"random"/f"{i:02}", item, live, False)
                rows.append(row)
                print("mixed", i, row["exposure"], flush=True)
        with endurance(LIMIT):
            long, _ = e.s.accepted(net, MODEL, OUTPUT/"long", items[-1], live, False)
        seq = t.restore(net, OUTPUT/"restore", live)
    report = dict(by_count={str(n):t.summarize([r for r in rows if len(r["enemies"])==n])
                           for n in (3,4,5)}, random=rows, overall=t.summarize(rows), long=long, restored=seq)
    confirm(OUTPUT/"report.json", report, live)
    check(sha(MODEL)==DIGEST, "frozen model changed")
    print("verified", report["overall"], "long", long["seconds"], "restored", seq, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--seal", action="store_true")
    mode.add_argument("--live", action="store_true")
    args = parser.parse_args()
    if args.seal:
        archive()
    else:
        run(args.live)
