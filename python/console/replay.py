"""ADR-049 P4: JSONL episode replay without game, TCP or UDP dependency.

Sources are the two existing recorder roots::

    artifacts/sessions/
    artifacts/ppo/sessions/

``SessionRecorder.read_episode`` already guarantees one packed payload per
line. The controller only chooses a file and hands payloads to the console
state machine at a fixed 15Hz; the state machine owns the actual rendering.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from etg_gym.recorder import DEFAULT_SESSIONS_ROOT, SessionRecorder

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REPLAY_ROOTS = (
    DEFAULT_SESSIONS_ROOT,
    ROOT / "artifacts" / "ppo" / "sessions",
)
REPLAY_HZ = 15.0


class ReplayController:
    """Select / load / advance one episode JSONL at 15Hz."""

    def __init__(self, roots: Any = None, hz: float = REPLAY_HZ) -> None:
        self.roots = ([Path(r) for r in roots] if roots is not None
                      else list(DEFAULT_REPLAY_ROOTS))
        self.hz = float(hz)
        self.session_dir: Path | None = None
        self.episode_path: Path | None = None
        self.steps: list[dict[str, Any]] = []
        self.index = 0
        self.playing = False
        self.virtual_t = 0.0

    # -- discovery ------------------------------------------------------
    def list_sessions(self) -> list[Path]:
        seen: set[str] = set()
        out: list[Path] = []
        for root in self.roots:
            for session in SessionRecorder.list_sessions(root):
                key = str(session.resolve())
                if key not in seen:
                    seen.add(key)
                    out.append(session)
        return sorted(out, key=lambda p: p.name, reverse=True)

    def list_episodes(self, session_dir: Path | str | None = None) -> list[Path]:
        target = session_dir if session_dir is not None else self.session_dir
        if target is None:
            return []
        return SessionRecorder.list_episodes(target)

    def latest_episode(self) -> Path | None:
        """Pick the newest episode of the newest session across both roots."""
        for session in self.list_sessions():
            episodes = self.list_episodes(session)
            if episodes:
                return episodes[-1]
        return None

    # -- playback -------------------------------------------------------
    def load(self, path: Path | str | None = None) -> bool:
        target = Path(path) if path is not None else self.latest_episode()
        if target is None or not target.is_file():
            return False
        try:
            steps = SessionRecorder.read_episode(target)
        except (OSError, ValueError):
            return False
        self.episode_path = target
        self.session_dir = target.parent
        self.steps = steps
        self.index = 0
        self.virtual_t = 0.0
        self.playing = bool(steps)
        return bool(steps)

    def next_payload(self) -> dict[str, Any] | None:
        """Advance exactly one replay frame; returns None at end / paused."""
        if not self.playing or self.index >= len(self.steps):
            return None
        payload = self.steps[self.index]
        self.index += 1
        self.virtual_t = self.index / self.hz
        return payload

    def seek(self, seconds: float) -> int:
        """Jump by seconds (negative rewinds); returns the new frame index."""
        delta = int(round(float(seconds) * self.hz))
        self.index = max(0, min(len(self.steps), self.index + delta))
        self.virtual_t = self.index / self.hz
        return self.index

    def toggle_pause(self) -> bool:
        self.playing = not self.playing
        return self.playing

    def unload(self) -> None:
        self.playing = False
        self.steps = []
        self.index = 0
        self.virtual_t = 0.0
        self.episode_path = None
        self.session_dir = None

    # -- view model -----------------------------------------------------
    @property
    def finished(self) -> bool:
        return bool(self.steps) and self.index >= len(self.steps)

    @property
    def progress(self) -> float:
        return (self.index / len(self.steps)) if self.steps else 0.0

    def label(self) -> str:
        if self.episode_path is None:
            return "--"
        state = "暂停" if not self.playing else ("结束" if self.finished else "播放")
        return f"{self.episode_path.parent.name}/{self.episode_path.name} {state}"

    def progress_text(self) -> str:
        if not self.steps:
            return ""
        return f"{self.index}/{len(self.steps)} {self.virtual_t:.1f}s"
