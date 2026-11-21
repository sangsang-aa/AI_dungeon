r"""Capture one S2 observation and render the 64x64 grid for visual alignment checks."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.ipc import EtgClient  # noqa: E402
from etg_gym.obs import pack_obs  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "artifacts" / "obs_v2_preview.png"))
    parser.add_argument("--json-out", default=str(ROOT / "artifacts" / "obs_v2_sample.json"))
    parser.add_argument("--raw", default="", help="render an existing raw JSON instead of connecting")
    args = parser.parse_args()

    if args.raw:
        raw = json.loads(Path(args.raw).read_text(encoding="utf-8"))
    else:
        client = EtgClient()
        client.connect()
        raw = client.recv_obs()
        client.close()
    packed = pack_obs(raw)
    grid = packed["grid"]

    # Grid channel 0=walls, 1=enemies, 2=enemy bullets, 6=player.
    rgb = np.zeros((64, 64, 3), dtype=np.float32)
    rgb[..., 0] = np.maximum(grid[0] * 0.65, grid[1])
    rgb[..., 1] = np.maximum(grid[0] * 0.65, grid[6])
    rgb[..., 2] = np.maximum(grid[0] * 0.65, grid[2])
    fig, ax = plt.subplots(figsize=(6, 6))
    ax.imshow(rgb, origin="lower", interpolation="nearest")
    ax.set_title("S2 grid: gray=walls red=enemies blue=bullets green=player")
    ax.set_xlabel("x cell (player center=32)")
    ax.set_ylabel("y cell (player center=32)")
    fig.tight_layout()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=150)
    plt.close(fig)

    json_out = Path(args.json_out)
    json_out.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    print("walls:", len((raw.get("room") or {}).get("walls") or []))
    print("grid sums:", {i: float(grid[i].sum()) for i in range(grid.shape[0])})
    print("player:", raw.get("player"))
    print("saved:", out, json_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
