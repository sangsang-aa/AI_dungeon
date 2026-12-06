"""ADR-049 P4: run-scoped training subprocess management.

The console never connects to TCP 8765 and never touches a process it did not
start. Each Start creates ``artifacts/console/runs/<run_id>/`` containing its
own ``stop.flag`` and ``train.log``; Stop only writes that file. The training
side must be given ``--stop-file`` explicitly (the default is None, so an
external CLI run ignores every flag).

No Pygame dependency: the headless acceptance script drives this class directly.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNS_ROOT = ROOT / "artifacts" / "console" / "runs"
DEFAULT_CKPT_ROOT = ROOT / "artifacts" / "ppo"


def list_checkpoints(root: Path | str | None = None) -> list[dict[str, Any]]:
    """Scan ``ckpt_*.zip``; numeric steps sort first, odd names go last."""
    base = Path(root) if root is not None else DEFAULT_CKPT_ROOT
    if not base.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in base.glob("ckpt_*.zip"):
        stem = path.stem[len("ckpt_"):]
        step = int(stem) if stem.isdigit() else None
        out.append({
            "name": path.name,
            "path": path,
            "step": step,
            "non_step": step is None,
        })
    out.sort(key=lambda entry: (entry["non_step"], entry["step"] or 0, entry["name"]))
    return out


class TrainingProcess:
    """Own at most one child process; always stop via that run's flag file."""

    def __init__(
        self,
        runs_root: Path | str | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        self.runs_root = Path(runs_root) if runs_root is not None else DEFAULT_RUNS_ROOT
        self.timeout_s = float(timeout_s)
        self.proc: subprocess.Popen[bytes] | None = None
        self.run_id: str | None = None
        self.run_dir: Path | None = None
        self.stop_file: Path | None = None
        self.log_path: Path | None = None
        self.command: list[str] = []
        self._log_handle = None
        self._stop_at: float | None = None
        self._forced = False

    # -- status ---------------------------------------------------------
    def status(self) -> str:
        if self.proc is None:
            return "idle"
        code = self.proc.poll()
        if code is None:
            return "stopping" if self._stop_at is not None else "running"
        return f"exited({int(code)})"

    @property
    def active(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def info(self) -> dict[str, Any]:
        return {
            "status": self.status(),
            "run_id": self.run_id,
            "pid": self.proc.pid if self.proc is not None else None,
            "command": list(self.command),
            "log": str(self.log_path) if self.log_path else None,
            "stop_file": str(self.stop_file) if self.stop_file else None,
            "stopping": self._stop_at is not None,
            "forced": self._forced,
        }

    # -- lifecycle ------------------------------------------------------
    @staticmethod
    def build_command(
        ckpt: Path | str | None = None,
        timesteps: int = 100_000,
        stop_file: Path | str | None = None,
        run_id: str | None = None,
        extra_args: Iterable[str] = (),
    ) -> list[str]:
        """Pure command builder, so acceptance can inspect it without training."""
        cmd = [
            sys.executable, str(ROOT / "scripts" / "train_ppo.py"),
            "--timesteps", str(int(timesteps)),
            "--stop-file", str(stop_file),
            "--run-id", str(run_id),
            *[str(v) for v in extra_args],
        ]
        if ckpt is not None:
            cmd += ["--resume", str(Path(ckpt))]
        return cmd

    def start(
        self,
        ckpt: Path | str | None = None,
        timesteps: int = 100_000,
        extra_args: Iterable[str] = (),
        command: list[str] | None = None,
    ) -> dict[str, Any]:
        """Start one child. ``command`` overrides the real CLI (for smoke tests)."""
        if self.active:
            raise RuntimeError(f"training already running: pid={self.proc.pid}")
        self._cleanup_handles()

        # Microseconds + pid keep two Starts in the same second distinct.
        # A fresh directory is inherently free of leftover flags; never
        # delete an existing one (its train.log may still be open on Windows).
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f") + f"_{os.getpid()}"
        run_dir = self.runs_root / run_id
        suffix = 2
        while run_dir.exists():
            run_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_{os.getpid()}_{suffix}"
            run_dir = self.runs_root / run_id
            suffix += 1
        run_dir.mkdir(parents=True, exist_ok=False)
        self.run_id = run_id
        self.run_dir = run_dir
        self.stop_file = run_dir / "stop.flag"
        self.log_path = run_dir / "train.log"
        self._stop_at = None
        self._forced = False

        cmd = ([str(v) for v in command] if command is not None
               else self.build_command(ckpt, timesteps, self.stop_file,
                                       run_id, extra_args))
        self.command = cmd

        self._log_handle = self.log_path.open("a", encoding="utf-8")
        self.proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            stdout=self._log_handle,
            stderr=subprocess.STDOUT,
        )
        return self.info()

    def stop(self) -> bool:
        """Write this run's flag only. Never kills a process we did not start."""
        if not self.active or self.stop_file is None or self._stop_at is not None:
            return False
        self.stop_file.write_text(
            datetime.now().isoformat(timespec="seconds"), encoding="utf-8"
        )
        self._stop_at = time.monotonic()
        return True

    def poll(self) -> str:
        """Reap our child; force-kill only after the run-scoped timeout."""
        if self.proc is None:
            return "idle"
        code = self.proc.poll()
        if code is None and self._stop_at is not None:
            if time.monotonic() - self._stop_at >= self.timeout_s:
                self.proc.kill()  # our own PID only
                self._forced = True
                self.proc.wait()
                code = self.proc.returncode
        if code is not None:
            self._cleanup_handles()
            if self.stop_file is not None and self.stop_file.exists():
                try:
                    self.stop_file.unlink()
                except OSError:
                    pass
            self._stop_at = None
        return self.status()

    def train_stop(self) -> dict[str, Any] | None:
        """Read the training side's graceful-stop record, if it wrote one."""
        if self.run_dir is None:
            return None
        path = self.run_dir / "train_stop.json"
        if not path.is_file():
            return None
        try:
            import json
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def tail_log(self, lines: int = 20) -> list[str]:
        if self.log_path is None or not self.log_path.is_file():
            return []
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        return text.splitlines()[-max(1, int(lines)):]

    # -- internals ------------------------------------------------------
    def _cleanup_handles(self) -> None:
        if self._log_handle is not None:
            try:
                self._log_handle.close()
            except OSError:
                pass
            self._log_handle = None

    def close(self) -> None:
        """Console exit: leave a running child alone (no accidental kill)."""
        self._cleanup_handles()
