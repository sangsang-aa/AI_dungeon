"""Build or verify the local ADR-172 inventory without loading SB3 pickles or starting a game."""
import argparse
from collections import Counter
import csv
from functools import cache
import hashlib
import io
import json
import os
from pathlib import Path
import re
import zipfile

import torch


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "artifacts/adr172_models"
SKIP = {".git", ".tools", ".venv", "backup", "decompiled"}
EXT = {".zip", ".pt", ".pth", ".ckpt", ".safetensors", ".onnx", ".pkl", ".npz"}
BC = "artifacts/adr111_paired_bc/zero_bc.zip"
WALK = "artifacts/adr134_live/train512.zip"
ROLL = "artifacts/adr149_paired/pair_20261225_2025/run/launch/train06.zip"
AUX = "artifacts/adr144_bullet_native_aux/train_20261225_122029/redonly/train24.zip"
INIT = "artifacts/adr145_native_consolidation/train_20261225_134335/redonly/train16.zip"


def require(ok, key):
    if not ok:
        raise ValueError(f"Inventory mismatch: {key}")


@cache
def read(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8-sig"))


def files():
    for folder, dirs, names in os.walk(ROOT):
        if Path(folder) == ROOT:
            dirs[:] = [d for d in dirs if d not in SKIP]
        for name in names:
            if Path(name).suffix.lower() in EXT:
                yield (Path(folder) / name).relative_to(ROOT)


def group(p, adr):
    if p.parts[0] != "artifacts" or len(p.parts) < 2:
        return "待核实"
    if p.as_posix() in (BC, WALK, ROLL):
        return {BC: "BC初始化", WALK: "步行基线", ROLL: "翻滚底模"}[p.as_posix()]
    if p.as_posix() in (AUX, INIT):
        return "翻滚上游"
    if p.name == "init_model.zip" and adr == 141:
        return "冻结初始化"
    if adr in {67, 68, 69, 72, 73, 75, 76, 77, 78, 79, 81, 82, 84}:
        return "历史模仿与蒸馏"
    if adr in {87, 110, 124, 125, 127, 128, 130} or (adr == 85 and p.name in {"mpc.zip", "control.zip"}):
        return "移动BC对照"
    if adr in {85, 101, 115} or p.parts[1].startswith("ppo"):
        return "历史PPO对照"
    if adr in {131, 133, 134}:
        return "时序移动PPO"
    if adr in {135, 136, 137, 139, 140, 141, 142, 144, 145, 146, 149}:
        return "翻滚实验"
    if adr in {167, 171, 173}:
        return "实机分支"
    if adr in {164, 165}:
        return "合成分支"
    return "待核实"


def roster(adr, arm):
    if adr in {131, 133, 134, 135} or (adr in {136, 137} and arm == "base"):
        return "3普通"
    if adr == 136 and arm == "red":
        return "3普通+1红"
    if adr == 137 and arm == "red2":
        return "2普通+2红"
    if adr in {139, 140, 141, 142, 144, 145, 146, 149, 167, 171, 173}:
        return "双红"
    return ""


def check_tensors(z, key):
    width, action = {BC: (16, (9, 9)), WALK: (65, (9, 9))}.get(key, (68, (17, 57)))
    policy = torch.load(io.BytesIO(z.read("policy.pth")), map_location="cpu", weights_only=True)
    optimizer = torch.load(io.BytesIO(z.read("policy.optimizer.pth")), map_location="cpu", weights_only=True)
    require(policy["pi_features_extractor.score.0.weight"].shape == (48, width), key)
    require(policy["action_net.weight"].shape == action, key)
    require(all(torch.isfinite(x).all() for x in policy.values()), key)
    require(bool(optimizer["state"]) == (key != BC), key)


def inspect(p):
    path = ROOT / p
    key = p.as_posix()
    match = re.match(r"artifacts/adr(\d+)_", key)
    adr = int(match[1]) if match else 0
    with path.open("rb") as fp:
        digest = hashlib.file_digest(fp, "sha256").hexdigest()
    row = dict(group="待核实", path=key, format="", obs="", action="", steps="",
               roster=roster(adr, p.parent.name), source="", parent="", parent_sha256="",
               sha256=digest, size=path.stat().st_size,
               duplicate_of="", recorded_hash=False)
    if key == "artifacts/ppo_probe/dummy.zip" and not row["size"]:
        row.update(group="排除", format="空占位")
    elif key == "artifacts/adr110_clean_bc/train.npz" or (
            key.startswith("artifacts/delta_risk_calib/cache/geom_cache_") and p.suffix == ".pkl"):
        row.update(group="排除", format="数据或缓存")
    elif key == "artifacts/adr085_baseline_20261221.zip":
        with zipfile.ZipFile(path) as z:
            for name in ("control.zip", "mpc.zip", "ppo.zip"):
                require(z.read(name) == (ROOT / "artifacts/adr085_mpc_human" / name).read_bytes(), key)
        row.update(group="排除", format="已收录的三份模型归档")
    elif p.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            require({"data", "policy.pth", "policy.optimizer.pth"} <= set(z.namelist()), key)
            require(z.testzip() is None, key)
            d = json.loads(z.read("data"))
            if key in {BC, WALK, AUX, INIT, ROLL}:
                check_tensors(z, key)
        shape = d["observation_space"].get("_shape")
        act = d["action_space"]
        row.update(group=group(p, adr), format="SB3", steps=d["num_timesteps"],
                   obs="×".join(map(str, shape)) if shape else "Dict",
                   action=act.get("nvec", act.get("n")))
        record = path.with_suffix(".json")
        if record.is_file() and "sha256" in read(record):
            require(read(record)["sha256"] == digest, key)
            row["recorded_hash"] = True
        if adr == 101:
            row["source"] = "artifacts/adr087_learned_risk/learned.zip"
            require(read_hash(row["source"]) == read("artifacts/adr111_paired_bc/summary.json")["original_sha256"], key)
        elif adr in {115, 131, 133, 134}:
            setup = read(p.parent / ("setup.json" if adr == 134 else "summary.json"))
            require(setup.get("setup", setup)["bc"] == read("docs/30-reports/adr111-paired-bc.json")["zero_sha256"], key)
            row["source"] = BC
        elif adr == 141 and p.name == "init_model.zip":
            setup = read(p.parent / "setup.json")
            require(setup["init_model_sha256"] == digest and setup["init_setup"]["bc"] == read_hash(BC), key)
            row.update(source=BC, recorded_hash=True)
        elif adr == 135 and p.name == "probe.zip":
            require(read(p.parent / "setup.json")["bc"] == read_hash(BC), key)
            row["source"] = BC
        elif 135 <= adr <= 149 and p.name.startswith("train"):
            setup = read(p.parents[1] / "setup.json")
            if adr == 149:
                arm = p.parent.name
                setup = setup["arms"][arm]
                require(read(p.parents[1] / "progress.json")[arm][p.stem]["sha256"] == digest, key)
                row["recorded_hash"] = True
            if setup.get("init_from"):
                row["source"] = setup["init_from"]
            else:
                model = setup["models"][p.parent.name]
                bc_hash = model["bc"] if isinstance(model, dict) else model
                require(bc_hash == read("docs/30-reports/adr111-paired-bc.json")["zero_sha256"], key)
                row["source"] = BC
    elif p.suffix == ".pt":
        d = torch.load(path, map_location="cpu", weights_only=True)
        row.update(group=group(p, adr), format="PyTorch")
        if p.name == "checkpoint.pt":
            setup, learner = d["setup"], d["learner"]
            cfg = setup["train"]["preset"]
            require(cfg["init_from"] == ROLL and cfg["init_sha256"] == read_hash(ROLL), key)
            require(setup["synthetic"] == (adr in {164, 165}), key)
            require({"head", "value", "optimizer", "episodes"} <= learner.keys(), key)
            row.update(format="分支+价值+Adam", obs="9×71", action="[9 2]", source=ROLL,
                       parent_sha256=d["parent"])
            if not setup["synthetic"]:
                require(p.parts[-4] == setup["arm"] and p.parts[-3] == f"train{learner['episodes']:02d}", key)
        elif "state_dict" in d:
            row.update(obs=d.get("obs_version", "历史结构"), action=d["n_actions"])
        elif "encoder.0.weight" in d:
            row.update(obs=f"编码器输入{d['encoder.0.weight'].shape[1]}", action=9)
        else:
            row["group"] = "待核实"
    return row


@cache
def read_hash(key):
    with (ROOT / key).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate(rows):
    by_path = {r["path"]: r for r in rows}
    require(len(by_path) == len(rows), "duplicate path")
    for key, ref, field in [(BC, "adr111-paired-bc", "zero_sha256"), (WALK, "adr134-512", "sha256")]:
        require(by_path[key]["sha256"] == read(f"docs/30-reports/{ref}.json")[field], key)
        by_path[key]["recorded_hash"] = True
    for key, expected in [(AUX, BC), (INIT, AUX), (ROLL, INIT), (WALK, BC)]:
        require(by_path[key]["source"] == expected, key)
    first = {}
    by_episode = {}
    for row in rows:
        if row["group"] == "实机分支":
            episode_folder = Path(row["path"]).parents[1]
            require(episode_folder not in by_episode, episode_folder)
            by_episode[episode_folder] = row["path"]
    for row in rows:
        key, digest = row["path"], row["sha256"]
        if row["source"]:
            require(row["source"] in by_path, key)
        if row["group"] == "实机分支":
            p = Path(key)
            episode = int(p.parts[-3][5:])
            folder = p.parents[2] / f"train{episode-1:02d}"
            previous = ROLL if episode == 1 else by_episode[folder]
            require(row["parent_sha256"] == by_path[previous]["sha256"], key)
            row["parent"] = previous
        if row["source"] in {AUX, INIT}:
            p = Path(key)
            setup = read(p.parents[1] / "setup.json")
            if "arms" in setup:
                setup = setup["arms"][p.parent.name]
            require(setup["init_sha256"] == by_path[row["source"]]["sha256"], key)
        if digest in first:
            row["duplicate_of"] = first[digest]
        else:
            first[digest] = key
    return dict(files=len(rows), groups=dict(sorted(Counter(r["group"] for r in rows).items())),
                formats=dict(sorted(Counter(r["format"] for r in rows).items())),
                duplicates=len(rows)-len(first), recorded_hashes=sum(r["recorded_hash"] for r in rows),
                anchors={p: by_path[p]["sha256"] for p in (BC, WALK, AUX, INIT, ROLL)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Compare only, never write")
    parser.add_argument("--output", type=Path, default=OUT, help="Use a separate inventory directory")
    parser.add_argument("--snapshot", action="store_true", help="Check listed files only, ignoring later additions")
    args = parser.parse_args()
    out = args.output.resolve()
    if not out.is_relative_to(ROOT / "artifacts") or (args.snapshot and not args.check):
        parser.error("Use an artifacts directory and combine --snapshot with --check")
    paths = sorted(files(), key=Path.as_posix)
    if args.snapshot:
        with (out / "models.csv").open(encoding="utf-8-sig", newline="") as stream:
            expected = {row["path"] for row in csv.DictReader(stream)}
        paths = [p for p in paths if p.as_posix() in expected]
        require(len(paths) == len(expected), "Missing snapshot file")
    rows = [inspect(p) for p in paths]
    summary = validate(rows)
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=rows[0])
    writer.writeheader()
    writer.writerows(rows)
    report = json.dumps(summary, ensure_ascii=False, indent=2) + "\n"
    outputs = {"models.csv": buf.getvalue().encode("utf-8-sig"), "summary.json": report.encode()}
    if args.check:
        for name, data in outputs.items():
            require((out / name).read_bytes() == data, name)
    else:
        out.mkdir(parents=True, exist_ok=True)
        for name, data in outputs.items():
            if (out / name).exists():
                require((out / name).read_bytes() == data, "Existing snapshot differs, choose a new --output")
        for name, data in outputs.items():
            if not (out / name).exists():
                with (out / name).open("xb") as stream:
                    stream.write(data)
    print(report)
    require("待核实" not in summary["groups"], "unclassified files")
    print("Verified" if args.check else "Written")


if __name__ == "__main__":
    main()
