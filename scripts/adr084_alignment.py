"""Reproduce ADR-081's final fit with aligned demonstrations, without retuning."""
import json
from pathlib import Path
import sys

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from bc_train import make_obs_space, train_model
from etg_gym.bc_data import (flatten_episodes, load_bot_dataset, load_bot_relabel_dataset,
                             reconstruct_obs, reconstruct_raw)
from etg_gym.history import apply_history
from etg_gym.rule_bot import RuleBot
from etg_gym.threat import apply_threat

ART = ROOT / "artifacts"
SOURCE = ART / "adr081_threat_obs_v4"
OUT = ART / "adr084_aligned_v4"


def save(name, obj):
    with (OUT / name).open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def verify(episodes, root):
    matches = 0
    for ep in episodes:
        path = root / ep["session"] / ep["file"]
        with path.open(encoding="utf-8") as f:
            rows = [json.loads(line) for line in f]
        bot = RuleBot()
        assert len(rows) == ep["steps"] + 1
        for i, (row, nxt) in enumerate(zip(rows, rows[1:])):
            assert row["episode"] == nxt["episode"] and row["seq"] < nxt["seq"]
            assert ep["actions"][i] == bot.select(reconstruct_raw(row)) == nxt["action"][0]
            for key, expected in reconstruct_obs(row, obs_version="v4").items():
                assert np.array_equal(ep["obs"][key][i], expected)
            matches += 1
    assert len(episodes) == 20 and matches == 14332
    return matches


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    if (OUT / "bc_policy.pt").exists():
        raise FileExistsError("Preserving existing checkpoint")
    evidence = json.loads((SOURCE / "bc_train_evidence.json").read_text(encoding="utf-8"))
    cfg, h = evidence["data_cleaning"], evidence["hyper"]
    ref = torch.load(SOURCE / "bc_policy.pt", map_location="cpu", weights_only=True)
    assert ref["obs_version"] == "v4" and ref["history_k"] == 8 and ref["final_epochs"] == 13
    root = ROOT / cfg["bot_root"]
    episodes = load_bot_dataset(root, obs_version="v4")
    count = verify(episodes, root)
    print("Verified aligned inputs and teacher actions:", count, flush=True)
    for folder in cfg["bot_relabel_roots"]:
        episodes.extend(load_bot_relabel_dataset(ROOT / folder, obs_version="v4"))
    assert len(episodes) == len(evidence["dataset"]["episodes"]) == 80
    for i, (ep, old) in enumerate(zip(episodes, evidence["dataset"]["episodes"])):
        assert (ep["session"], ep["file"]) == (old["session"], old["file"])
        assert ep["steps"] == old["steps"] - int(i < 20)
    episodes = apply_history(apply_threat(episodes), ref["history_k"])
    ds = flatten_episodes(episodes)
    assert len(ds["actions"]) == 27906
    device = torch.device(evidence["device"])
    print("Training on", device, "with", len(ds["actions"]), "samples", flush=True)
    space = make_obs_space(ref["scalar_dim"], grid_channels=ref["grid_channels"],
                           rays_dim=ref["rays_dim"])
    model, _ = train_model(space, ds, None, device=device, features_dim=ref["features_dim"],
                           lr=h["lr"], batch_size=h["batch_size"], epochs=ref["final_epochs"],
                           patience=1, seed=h["seed"])
    model.eval()
    ref.update(state_dict=model.state_dict(), bot_steps=count, train_steps=len(ds["actions"]),
               bot_action_alignment="next_step")
    torch.save(ref, OUT / "bc_policy.pt")
    changes = repeats = hits = pairs = 0
    with torch.inference_mode():
        for ep in episodes[:20]:
            pred = []
            for i in range(0, ep["steps"], 128):
                x = {k: torch.as_tensor(v[i:i+128], device=device) for k,v in ep["obs"].items()}
                pred.extend(model(x).argmax(1).cpu().tolist())
            current = ep["actions"][6:-1]
            target = ep["actions"][7:]
            chosen = np.array(pred[7:])
            mask = current != target
            changes += int(mask.sum())
            repeats += int(((chosen == current) & mask).sum())
            hits += int(((chosen == target) & mask).sum())
            pairs += len(chosen)
    assert changes == 10404
    result = dict(baseline=SOURCE.name, bot_matches=count, total_steps=len(ds["actions"]),
                  epochs=ref["final_epochs"], seed=h["seed"], batch_size=h["batch_size"],
                  lr=h["lr"], device=str(device), pairs=pairs, changes=changes,
                  repeat_on_change=repeats, next_on_change=hits, selection="fixed, no LOO")
    save("alignment.json", result)
    print(result)


if __name__ == "__main__":
    main()
