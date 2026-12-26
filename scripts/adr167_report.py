"""Read-only evaluation of a verified ADR-167 run on fixed ADR-166 decisions."""
import argparse
from pathlib import Path

import numpy as np
import torch

from etg_gym.roll_guide import threat_bullets
from etg_gym.roll_credit_audit import audit_windows
from scripts.adr167_pilot import ARMS, Pilot, check_file, require, rp, schedule

FROZEN = rp.ROOT/"artifacts/adr166_frozen/check_20261226_1422"
REFERENCES = {
    "extra/16604": "03acd089a1ab7ca05edad62e52b9df24770e4567daa13c3bb9dbc79e006cf95e",
    "extra/16605": "dc5d7d3094429159414336caf5ad9a7f1bb978723db178a8b845a8ebb9e0a04b",
    "extra/16606": "dfda908c07e1256a1aa037bac1bc956150b4ff9df2d971dffc78bec5470c1c6a",
    "retry1/det": "f4b49b8c1bf6a56b783951d223d1e791820b07d1582c0472ab858ba61b2d601b",
    "retry1/distance": "e1f7d82612fdc25908cf0e01bc84a423f0cd6f3aa18b2836a8d169fad8912f30",
    "retry1/original": "f54a72eacaccf30d3319665fd99b94437013bacb29aa256d047e5fe0b93b29b9",
    "retry1/sample": "55a69d879384a25e81e9c6e33d14af60bea951e3889a486a1b47dd6815c95866",
}
CASES = {"clean": ("extra/16604", 362, 7), "contact": ("extra/16606", 394, 4),
         "stop": ("retry1/det", 370, 0)}


def reference():
    obs, indices, threat, quiet = [], {}, [], []
    for label, digest in REFERENCES.items():
        folder = FROZEN/label
        check_file(folder/"accepted.json", digest)
        check_file(folder/"episode.jsonl", rp.load_json(folder/"accepted.json")["files"]["episode.jsonl"])
        rows = rp.read_rows(folder/"episode.jsonl")
        for i, (prev, row) in enumerate(zip(rows, rows[1:]), 1):
            if row["lock"]:
                continue
            raw = prev["raw"]
            p = raw["player"]
            require(not p["rolling"], "Unexpected roll")
            if not p["invuln"] and p["dodge_cd"] <= 0:
                (threat if threat_bullets(raw) else quiet).append(len(obs))
            indices[label, i] = len(obs)
            obs.append(prev["obs"])
    require(len(obs) == 1727 and quiet and threat, "Wrong frozen frames")
    return torch.tensor(np.asarray(obs), dtype=torch.float32), indices, threat, quiet


@torch.no_grad()
def inspect(loop, ref):
    x, indices, threat, quiet = ref
    base = loop.base(x, [0]*len(x), False)
    dist = loop.trial.distribution(loop.learner.head, x, base, training=False)
    actions = dist.mode()
    joint = dist.joint()
    stats = {}
    for key, subset in (("threat", threat), ("quiet", quiet)):
        stats[key] = dict(n=len(subset), det_roll=int(actions[subset, 1].sum()),
                          stop=int((actions[subset, 0] == 0).sum()),
                          mean_roll=float(dist.branch[subset, 1].exp().mean()),
                          mean_stop=float(joint[subset, 0, 0].mean()))
    for key, (episode, step, direction) in CASES.items():
        i = indices[episode, step]
        stats[key] = dict(action=actions[i].tolist(), joint=float(joint[i, direction, int(direction != 0)]),
                          total_roll=float(dist.branch[i, 1].exp()), stop=float(joint[i, 0, 0]),
                          best_roll=float(joint[i, :, 1].max()))
    stats["mode_changes"] = int((actions != base.mode()).any(1).sum())
    stats["joint_max_delta"] = float((joint-base.joint()).abs().max())
    return stats


def summarize(records):
    keys = ("steps", "free", "locks", "modified", "modified_rolls", "stops", "stop_hits",
            "starts", "threatened", "idle", "crossed", "matched", "effective", "contacts",
            "transition_hits", "damage", "paid", "seconds")
    totals = {k: sum(r["stats"][k] for r in records) for k in keys}
    totals["full"] = sum(r["stats"]["end"] == "timeout" for r in records)
    totals["rejections"] = sum(len(r["rejected"]) for r in records)
    return totals


def candidate(evals):
    total = summarize(evals)
    return (len(evals) == total["full"] == 2 and all(r["stats"]["effective"] >= 1 for r in evals)
            and total["damage"] <= 1. and total["contacts"] == total["stop_hits"] == 0
            and total["idle"]*24 < total["starts"]*21)


def epoch_advantages(adv, size, seed):
    """Reproduce the actor's normalization per shuffled batch, including the short tail."""
    result = []
    rng = torch.Generator().manual_seed(seed+1000)
    for _ in range(rp.PARAMS["n_epochs"]):
        normalized = torch.empty_like(adv)
        for index in torch.randperm(len(adv), generator=rng).split(size):
            z = adv[index]
            normalized[index] = (z-z.mean())/(z.std()+1e-8)
        result.append(normalized)
    return torch.stack(result)


@torch.no_grad()
def probability(loop, obs, direction):
    x = torch.tensor([obs], dtype=torch.float32)
    base = loop.base(x, [0], False)
    dist = loop.trial.distribution(loop.learner.head, x, base, training=False)
    return dict(joint=float(dist.joint()[0, direction, 1]), gate=float(dist.branch[0, 1].exp()),
                direction=float(dist.roll[0, direction-1].exp()), mode=dist.mode()[0].tolist())


def matched_decisions(loop, folder, seed, record):
    rows = rp.read_rows(folder/"episode.jsonl")
    windows = audit_windows(rows)
    require(len(windows) == record["stats"]["matched"], "Match mismatch")
    if not windows:
        return []
    rewards, transfers = rp.training_rewards(rows, loop.cfg, train=True, bonus=True,
                                            trace=["native"]*(len(rows)-1))
    buf, _ = rp.build_buffer(loop.model, rows, [r["lock"] for r in rows[1:]], rewards=rewards)
    adv = torch.from_numpy(buf.advantages[:, 0])
    z = epoch_advantages(adv, record["update"]["batch_size"], seed)
    paid = {t["launch"]: t["amount"] for t in transfers}
    cases = []
    for w in windows:
        i = w["step"]
        d, button = rows[i]["action"]
        require(button and d and not rows[i]["lock"], "Invalid matched action")
        obs = rows[i-1]["obs"]
        cases.append(dict(seed=seed, window=w, action=d, obs=obs, payment=paid.get(i, 0.),
                          advantage=float(adv[i-1]), normalized=z[:, i-1].tolist(),
                          before=probability(loop, obs, d)))
    return cases


def run(root):
    src = root/"final.json"
    data = rp.load_json(src)
    require(list(data) == [arm+"/"+name for arm, name, _, _ in schedule()], "Incomplete schedule")
    ref = reference()
    result = dict(inputs=REFERENCES, source=rp.sha256(src), script=rp.sha256(Path(__file__)), arms={})
    for arm in ARMS:
        loop = Pilot(arm, root.resolve().as_posix())
        baseline = inspect(loop, ref)
        require(not baseline["mode_changes"] and baseline["joint_max_delta"] < 1e-12,
                "Initial behavior changed")
        train, evals, trajectory, matches = [], [], [], []
        for label, name, mode, seed in schedule():
            if arm != label:
                continue
            record = data[arm+"/"+name]
            folder = root/arm/name/str(record["attempt"])
            check_file(folder/"accepted.json", record["digest"])
            accepted = rp.load_json(folder/"accepted.json")
            require(accepted["seed"] == seed and accepted["parent"] == loop.parent
                    and accepted["mode"] == mode, "Unexpected schedule")
            if mode == "train":
                train.append(record)
                batch = matched_decisions(loop, folder, seed, record)
                loop.restore(folder, expected=record["checkpoint"])
                for item in batch:
                    item["after"] = probability(loop, item["obs"], item["action"])
                matches.extend(batch)
                trajectory.append(inspect(loop, ref))
            else:
                require(record["update"] is None and record["checkpoint"] is None, "Evaluation drift")
                evals.append(record)
        updates = [r["update"] for r in train]
        require(len(updates) == loop.learner.episodes == 6 and len(evals) == 2
                and any(u["head_change"] > 0 for u in updates)
                and any(u["value_change"] > 0 for u in updates)
                and (arm != "gate" or any(u["gate_change"] > 0 for u in updates)), "Missing update")
        for item in matches:
            item["final"] = probability(loop, item.pop("obs"), item["action"])
        result["arms"][arm] = dict(train=summarize(train), det=summarize(evals[:1]), matches=matches,
                                    sample=summarize(evals[1:]), candidate=candidate(evals),
                                    baseline=baseline, trajectory=trajectory,
                                    max_kl=max(max(u["raw_kl"], u["train_kl"]) for u in updates))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Require assertions")
    rp.save_new_json(args.output, run(args.root))
