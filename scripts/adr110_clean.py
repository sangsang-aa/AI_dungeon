"""Build and verify a training-only copy of the aligned human BC pairs."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from .adr085_mpc import ROOT, LEARNED_OUT, demos, tensors
    from .adr100_episodes import read_rows, save_json
    from .adr109_human import episode
else:
    from adr085_mpc import ROOT, LEARNED_OUT, demos, tensors
    from adr100_episodes import read_rows, save_json
    from adr109_human import episode

REPORTS = ROOT / "docs/30-reports"
SESSIONS = ROOT / "artifacts/adr065_human_teleop/sessions"
OPENINGS = {("20261218_095755_602130", 1): 84, ("20261218_101011_602747", 1): 124}
FIELDS = ("obs", "prev", "target")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def excluded_pairs(session, number, actions):
    """Index i labels obs[i] with action[i+1]. Keep the transition to first input."""
    count = OPENINGS.get((session, number))
    if count is None:
        return 0
    if len(actions) <= count or any(actions[:count]) or not actions[count]:
        raise ValueError("Known opening no longer matches this recording")
    return count - 1


def source_hashes():
    return {str(path.relative_to(SESSIONS).as_posix()): sha(path)
            for path in sorted(SESSIONS.glob("*/episode_*.jsonl"))}


def build():
    original = source_hashes()
    prior = json.loads((REPORTS / "adr109-human.json").read_text(encoding="utf8"))
    baseline = json.loads((LEARNED_OUT / "offline.json").read_text(encoding="utf8"))
    samples, names, _ = demos()
    assert names == baseline["sessions"] and len(names) == 3 and len(original) == 15
    keep, ids, alerts, removed = [], [], [], []
    for batch, (name, ref, data) in enumerate(zip(names, prior["batches"], samples, strict=True), 1):
        assert name == ref["session"]
        source = iter(data)
        for game in ref["games"]:
            number = game["episode"]
            rows = read_rows(SESSIONS / name / f"episode_{number:04d}.jsonl")
            assert episode(rows) == game
            actions = [r["info"]["human_move"] for r in rows]
            skip = excluded_pairs(name, number, actions)
            if skip:
                assert batch < 3
                removed.append(dict(batch=batch, episode=number, pairs=skip,
                                    first_seq=rows[0]["seq"], last_seq=rows[skip-1]["seq"],
                                    retained_seq=rows[skip]["seq"], target=actions[skip+1]))
            near = {e["seq"] for e in game["alerts"]}
            for i, (a, b) in enumerate(zip(actions, actions[1:])):
                x, prev, target = next(source)
                assert (a, b) == (prev, target)
                if batch == 3:
                    assert not skip
                    continue
                if i < skip:
                    assert a == b == 0
                elif skip and i == skip:
                    assert a == 0 and b != 0 and (x[:, 12] == 1).all()
                ids.append((batch, number, rows[i]["seq"]))
                keep.append(i >= skip)
                alerts.append(rows[i]["seq"] in near)
        assert next(source, None) is None
    train, held = tensors(samples[0] + samples[1]), tensors(samples[2])
    assert len(train[0]) == len(keep) == baseline["training_pairs"] == 8594
    assert len(held[0]) == 4367 and len(set(ids)) == len(ids)
    mask = np.asarray(keep)
    assert [r["pairs"] for r in removed] == [83, 123] and mask.sum() == 8388
    near = np.asarray(alerts)
    assert near.sum() == 39 and (near & mask).sum() == 13
    assert (train[2].numpy()[near & mask] != 0).sum() == 10
    arrays = {k: v.numpy()[mask] for k, v in zip(FIELDS, train)}
    arrays["source"] = np.asarray(ids, dtype=np.int64)[mask]
    assert source_hashes() == original
    manifest = dict(sessions=names, files=original, removed=removed,
                    train_before=len(mask), train_after=int(mask.sum()), heldout=len(held[0]),
                    near_before=int(near.sum()), near_after=int((near & mask).sum()),
                    target_counts=np.bincount(arrays["target"], minlength=9).tolist())
    return manifest, arrays, train, held


def read_clean(path, expected):
    with np.load(path, allow_pickle=False) as saved:
        assert set(saved.files) == set(expected)
        for name, array in expected.items():
            np.testing.assert_array_equal(saved[name], array, strict=True)
        return tuple(torch.from_numpy(saved[k]) for k in FIELDS)


def prepare(folder):
    if folder.exists():
        raise FileExistsError(folder)
    manifest, arrays, _, _ = build()
    folder.mkdir(parents=True)
    path = folder / "train.npz"
    np.savez_compressed(path, **arrays)
    read_clean(path, arrays)
    manifest["train_sha256"] = sha(path)
    save_json(folder / "manifest.json", manifest)
    return manifest


def verified_data(folder):
    saved = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    path = folder / "train.npz"
    assert saved["train_sha256"] == sha(path) and saved["files"] == source_hashes()
    manifest, arrays, train, held = build()
    assert saved == dict(manifest, train_sha256=sha(path))
    return train, read_clean(path, arrays), held, saved


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    torch.set_num_threads(1)
    print(json.dumps(prepare(parser.parse_args().folder), indent=2))
