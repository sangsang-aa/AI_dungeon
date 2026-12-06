r"""ADR-049 P4 offline acceptance -- no game, no TCP 8765, no real training.

The only child processes are short ``python -c "time.sleep(...)"`` stubs used
to verify Popen / stop.flag / timeout isolation. The training side is checked
with a fake callback and a source-order assertion; ``train_ppo.py`` is never
executed. P2/P3 smoke scripts are re-run into temporary outputs so existing
evidence files are never overwritten.
"""

from __future__ import annotations

import argparse
import inspect
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
# scripts/ also holds console.py; append so "console" resolves to the package.
sys.path.append(str(ROOT / "scripts"))

from console.app import ConsoleApp, ConsoleState  # noqa: E402
from console.process import TrainingProcess, list_checkpoints  # noqa: E402
from console.replay import ReplayController  # noqa: E402
from etg_gym.telemetry import SCHEMA, pack_step  # noqa: E402
from train_ppo import StopFlagCallback  # noqa: E402

ARTIFACTS = ROOT / "artifacts"
DEFAULT_OUT = ARTIFACTS / "p4_smoke.json"
STUB = [sys.executable, "-c", "import time; time.sleep(3)"]


def _raw(i: int) -> dict[str, Any]:
    return {
        "player": {"x": 1.0, "y": 2.0, "hp": 3, "max_hp": 3},
        "room": {"base_x": 0, "base_y": 0, "dims_x": 20, "dims_y": 20,
                 "walls": []},
        "seq": i, "time": i / 15.0,
    }


def _policy() -> dict[str, Any]:
    return {"valid": True, "entropy": 0.4, "value": 1.2,
            "move_probs": [0.0] * 9, "roll_probs": [0.5, 0.5]}


def _run_smoke(name: str, tmp: Path) -> tuple[bool, dict[str, Any]]:
    """Run an existing smoke script into a temporary output; never overwrite."""
    out = tmp / f"{name}_regression.json"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / f"{name}.py"), "--out", str(out)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=180, check=False,
    )
    if proc.returncode != 0 or not out.is_file():
        return False, {"returncode": proc.returncode, "stderr": proc.stderr[-500:]}
    try:
        data = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, {"reason": "bad-json"}
    return bool(data.get("pass")), {
        "pass": data.get("pass"), "checks": len(data.get("checks", {})),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT,
                    help="unique evidence path; default artifacts/p4_smoke.json")
    args = ap.parse_args()

    checks: dict[str, bool] = {}
    evidence: dict[str, Any] = {
        "adr": "ADR-049", "scope": "P4 start/stop + model list + replay",
        "no_game": True, "no_train": True, "no_eval": True, "no_tcp": True,
        "checks": checks,
    }

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp = Path(td)

        # -- A. stop.flag scope -----------------------------------------
        stale = tmp / "stale.flag"
        stale.write_text("2026-01-01T00:00:00", encoding="utf-8")
        inert = StopFlagCallback(None, "external-cli")
        checks["A_external_cli_ignores_flag"] = (
            all(inert._on_step() for _ in range(400))
            and not inert.stop_requested
        )

        runs = tmp / "runs"
        proc_a = TrainingProcess(runs_root=runs, timeout_s=0.4)
        info_a = proc_a.start(command=STUB)
        real_cmd = TrainingProcess.build_command(
            stop_file=info_a["stop_file"], run_id=info_a["run_id"]
        )
        checks["A_run_scoped_flag_arg"] = (
            "--stop-file" in real_cmd
            and str(info_a["stop_file"]) in real_cmd
            and Path(info_a["stop_file"]).parent == runs / info_a["run_id"]
            and not Path(info_a["stop_file"]).exists()
        )
        proc_b = TrainingProcess(runs_root=runs, timeout_s=0.4)
        info_b = proc_b.start(command=STUB)
        outsider = subprocess.Popen(STUB, cwd=str(ROOT),
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        try:
            checks["A_two_runs_isolated"] = (
                proc_a.run_dir != proc_b.run_dir
                and proc_a.stop()
                and Path(info_a["stop_file"]).is_file()
                and not Path(info_b["stop_file"]).exists()
                and proc_b.active
            )
            checks["A_stop_only_writes_own_flag"] = proc_b.stop()
            time.sleep(0.7)
            status_a, status_b = proc_a.poll(), proc_b.poll()
            checks["A_timeout_kills_own_pid"] = (
                not proc_a.active and not proc_b.active
                and proc_a._forced and proc_b._forced
                and not Path(info_a["stop_file"]).exists()
                and not Path(info_b["stop_file"]).exists()
            )
            checks["A_external_process_unharmed"] = outsider.poll() is None
            evidence["process"] = {
                "run_a": info_a["run_id"], "run_b": info_b["run_id"],
                "status_a": status_a, "status_b": status_b,
                "forced": [proc_a._forced, proc_b._forced],
            }
        finally:
            if outsider.poll() is None:
                outsider.kill()
                outsider.wait()
            proc_a.close()
            proc_b.close()

        # -- B. additive run_kind / activity -----------------------------
        s_eval = ConsoleState()
        s_eval.handle(pack_step(_raw(0), action=[1, 0], episode=1,
                                run_kind="eval"))
        s_old = ConsoleState()
        s_old.handle(pack_step(_raw(0), action=[1, 0], episode=1))
        s_train = ConsoleState()
        s_train.handle(pack_step(_raw(0), action=[1, 0], episode=1,
                                 run_kind="train"))
        checks["B_eval_not_labeled_train"] = s_eval.activity == "eval: external"
        checks["B_untagged_external_live"] = s_old.activity == "external live"
        checks["B_run_kind_additive"] = (
            SCHEMA == "etggym.step.v1"
            and "run_kind" not in pack_step(_raw(0))
            and pack_step(_raw(0), run_kind="eval")["run_kind"] == "eval"
        )
        checks["B_train_external"] = s_train.activity == "train: external"

        # -- C. callback semantics (fake model, no training) ------------
        flag = tmp / "cb" / "stop.flag"
        flag.parent.mkdir(parents=True)
        flag.write_text("2026-12-06T16:40:00", encoding="utf-8")
        cb = StopFlagCallback(flag, "cb-run", 777)
        cb.num_timesteps = 1234
        outputs = [cb._on_step() for _ in range(64)]
        payload = cb.record(tmp, Path("ckpt_1234.zip"))
        record = json.loads((flag.parent / "train_stop.json").read_text(encoding="utf-8"))
        checks["D_callback_stops_at_every_64"] = (
            cb.stop_requested and outputs[-1] is False and all(outputs[:-1])
        )
        checks["D_train_stop_fields"] = all(
            record.get(k) is not None
            for k in ("run_id", "pid", "requested_at", "ckpt", "num_timesteps", "reason")
        ) and record["num_timesteps"] == 1234 and record["pid"] == 777
        source = (ROOT / "scripts" / "train_ppo.py").read_text(encoding="utf-8")
        checks["D_stop_skips_eval_source"] = (
            source.index("if stop_cb.stop_requested:")
            < source.index("quick = evaluate_same_env")
        )

        # -- E. model list + keyboard (label only, no PPO.load) ----------
        ckpts = tmp / "ckpts"
        ckpts.mkdir()
        for name in ("ckpt_100.zip", "ckpt_50.zip", "ckpt_interrupt.zip",
                     "ckpt_9.zip"):
            (ckpts / name).touch()
        found = list_checkpoints(ckpts)
        checks["E_model_order"] = [m["name"] for m in found] == [
            "ckpt_9.zip", "ckpt_50.zip", "ckpt_100.zip", "ckpt_interrupt.zip"
        ]
        app = ConsoleApp(headless=True, ckpt_root=ckpts)
        app.on_key("down")
        checks["E_model_keyboard_label_only"] = (
            app.selected_model["name"] == "ckpt_50.zip"
            and not hasattr(app, "model")
        )

        # -- F. replay roots and state isolation -------------------------
        replay_roots = [tmp / "sessions", tmp / "ppo_sessions"]
        for root, folder in zip(replay_roots, ("20261206_150000", "20261206_160000")):
            session = root / folder
            session.mkdir(parents=True)
            lines = [json.dumps(pack_step(_raw(i), action=[1, 0], episode=1,
                                          policy=_policy(), run_kind="train"),
                                separators=(",", ":"))
                     for i in range(10)]
            (session / "episode_0001.jsonl").write_text(
                "\n".join(lines) + "\n", encoding="utf-8"
            )
        replay_app = ConsoleApp(headless=True,
                                replay=ReplayController(roots=replay_roots),
                                fps=15)
        checks["F_replay_two_roots"] = (
            len(replay_app.replay.list_sessions()) == 2
        )
        live = pack_step(_raw(0), action=[1, 0], episode=1,
                         policy=_policy(), run_kind="train")
        replay_app.pump([live])
        live_policy = replay_app.state.last_policy
        checks["F_replay_enter_clears"] = (
            live_policy is not None
            and replay_app.start_replay()
            and replay_app.state.last_policy is None
            and len(replay_app.state.trail) == 0
            and replay_app.state.run_kind == "replay"
        )
        replay_app.sync_controls()
        replay_app.sync_controls()
        checks["F_replay_virtual_clock"] = (
            replay_app.replay.index >= 2
            and replay_app.state.age == 0.0
            and replay_app.state.status == "live"
            and replay_app.state.activity == "replay"
        )
        replay_app.replay_key("right")
        checks["F_replay_seek_clears"] = (
            replay_app.state.last_policy is None
            and len(replay_app.state.history["danger"]) == 0
        )
        replay_app.exit_replay()
        checks["F_replay_exit_clears"] = (
            not replay_app.state.replay_mode
            and replay_app.state.last_policy is None
            and replay_app.state.run_kind is None
        )

        # -- G. window source-of-truth -----------------------------------
        run_src = inspect.getsource(ConsoleApp.run)
        checks["G_window_1600x900"] = "set_mode((WIDTH, HEIGHT))" in run_src
        checks["G_no_hardcoded_720"] = "set_mode((1280, 720))" not in run_src

        # -- H. regressions into temporary outputs -----------------------
        p2_ok, p2_info = _run_smoke("p2_smoke", tmp)
        p3_ok, p3_info = _run_smoke("p3_smoke", tmp)
        checks["H_p2_smoke_10of10"] = p2_ok and p2_info.get("checks") == 10
        checks["H_p3_smoke_31of31"] = p3_ok and p3_info.get("checks") == 31
        evidence["regression"] = {"p2": p2_info, "p3": p3_info}

    evidence["pass"] = all(checks.values())
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(evidence, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    print(json.dumps({"pass": evidence["pass"], "checks": len(checks),
                      "failed": [k for k, v in checks.items() if not v]},
                     indent=2, ensure_ascii=False))
    print(f"[out] wrote {out}")
    return 0 if evidence["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
