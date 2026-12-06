"""P1 recorder: per-episode JSONL sessions for the RL console / replay.

Layout::

    artifacts/sessions/<YYYYmmdd_HHMMSS>/
        episode_0001.jsonl    # one compact step per line
        episode_0002.jsonl
        meta.json             # session metadata (config, git, start time)

Design (S2.5-P1):
- Off by default; ``SessionRecorder(enabled=True)`` starts a timestamped session.
- ``on_episode_start()`` opens a new episode file; ``write_step()`` appends one
  JSON line. Reuses telemetry.pack_step so recorded and sent data stay in sync.
- ``read_episode()`` / ``list_episodes()`` provide the replay-side reader (P4).
- Recording is offline-safe: no game/TCP dependency, works with any dict obs.
"""

from __future__ import annotations

import json
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from .telemetry import pack_step

DEFAULT_SESSIONS_ROOT = Path(__file__).resolve().parents[2] / "artifacts" / "sessions"


def _git_state() -> dict[str, Any]:
    """Best-effort git snapshot for meta.json; never fail the recording."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=2, check=False,
        )
        branch = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=2, check=False,
        )
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True, text=True, timeout=2, check=False,
        )
        return {
            "commit": out.stdout.strip() if out.returncode == 0 else None,
            "branch": branch.stdout.strip() if branch.returncode == 0 else None,
            "dirty": bool(status.stdout.strip()) if status.returncode == 0 else None,
        }
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "branch": None, "dirty": None}


class SessionRecorder:
    """Writes one JSONL file per episode into a timestamped session folder."""

    def __init__(
        self,
        enabled: bool = False,
        root: Path | str | None = None,
        meta: dict[str, Any] | None = None,
        flush_every: int = 100,
        run_kind: str | None = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.run_kind = run_kind  # ADR-049: additive field in recorded JSONL
        self.root = Path(root) if root is not None else DEFAULT_SESSIONS_ROOT
        self.session_dir: Path | None = None
        self.episode_file: Path | None = None
        self._handle = None
        self.episode_index = 0
        self.steps_written = 0
        self.flush_every = max(0, int(flush_every))
        self._since_flush = 0
        self._meta = dict(meta or {})

    def start_session(self) -> Path | None:
        """Create a new session dir + meta.json. No-op when disabled."""
        if not self.enabled:
            return None
        # Microseconds avoid same-second session collisions (ADR-030).
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self.session_dir = self.root / stamp
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.episode_index = 0
        self.steps_written = 0
        self._since_flush = 0
        meta = {
            "start_time": datetime.now().isoformat(timespec="seconds"),
            "start_unix": round(time.time(), 3),
            "format": "jsonl",
            "schema": "etggym.step.v1",
            "git": _git_state(),
            "config": self._meta,
        }
        (self.session_dir / "meta.json").write_text(
            json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return self.session_dir

    def on_episode_start(self) -> Path | None:
        """Close any prior episode and open the next episode_NNNN.jsonl."""
        if not self.enabled:
            return None
        if self.session_dir is None:
            self.start_session()
        assert self.session_dir is not None
        self._close_episode()
        self.episode_index += 1
        self.episode_file = self.session_dir / f"episode_{self.episode_index:04d}.jsonl"
        self._handle = self.episode_file.open("w", encoding="utf-8")
        return self.episode_file

    def write_step(
        self,
        raw: dict[str, Any],
        action: Any = None,
        reward: float = 0.0,
        info: dict[str, Any] | None = None,
        episode: int = 0,
        msg_type: str = "step",
        policy: dict[str, Any] | None = None,
    ) -> bool:
        """Append one JSONL line; auto-flush every ``flush_every`` steps.

        Returns True if written; no-op when disabled. Periodic flush means a
        hard kill loses at most ``flush_every - 1`` steps at the tail.
        """
        if not self.enabled or self._handle is None:
            return False
        try:
            payload = pack_step(raw, action, reward, info, episode, msg_type,
                                policy, run_kind=self.run_kind)
            self._handle.write(json.dumps(payload, separators=(",", ":")) + "\n")
            self.steps_written += 1
            self._since_flush += 1
            if self.flush_every > 0 and self._since_flush >= self.flush_every:
                self.flush()
            return True
        except (OSError, TypeError, ValueError):
            return False

    def flush(self) -> None:
        if self._handle is not None:
            try:
                self._handle.flush()
                self._since_flush = 0
            except OSError:
                pass

    def _close_episode(self) -> None:
        if self._handle is not None:
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None

    def close(self) -> None:
        self._close_episode()

    # ------------------------------------------------------------------
    # Replay-side readers (P4 uses these)
    # ------------------------------------------------------------------
    @staticmethod
    def list_sessions(root: Path | str | None = None) -> list[Path]:
        root_p = Path(root) if root is not None else DEFAULT_SESSIONS_ROOT
        if not root_p.exists():
            return []
        return sorted(p for p in root_p.iterdir() if p.is_dir())

    @staticmethod
    def list_episodes(session_dir: Path | str) -> list[Path]:
        d = Path(session_dir)
        if not d.exists():
            return []
        return sorted(d.glob("episode_*.jsonl"))

    @staticmethod
    def read_episode(path: Path | str) -> list[dict[str, Any]]:
        """Read a JSONL episode into a list of step dicts (replay input)."""
        p = Path(path)
        steps: list[dict[str, Any]] = []
        with p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    steps.append(json.loads(line))
        return steps

    @staticmethod
    def iter_episode(path: Path | str) -> Iterator[dict[str, Any]]:
        """Streaming variant for long episodes."""
        with Path(path).open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    yield json.loads(line)
