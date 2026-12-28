"""One-off live view of the ADR-220 endurance long layout with window recording.

Writes only to a fresh --out directory; never touches ADR-220 run01 evidence.
Uses the original frozen policy, mixed diagnostic protocol, audits, retries and restore.
"""
import argparse
import ctypes
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import ImageGrab
import torch

from scripts import adr220_endurance as ad
from scripts.adr209_finish import evaluation_clock


class WindowRecorder:
    """Stream game client area to MP4 on a background thread; temporarily topmost."""

    def __init__(self, path, fps=15, title="Enter the Gungeon", move_to=(500, 30)):
        self.path = Path(path)
        self.fps = fps
        self.title = title
        self.move_to = move_to
        self.stop_flag = False
        self.thread = None
        self.frames = 0
        self.error = None
        self.bbox = None

    @staticmethod
    def _user32():
        u = ctypes.windll.user32
        u.FindWindowW.restype = ctypes.c_void_p
        return u

    def _client_bbox(self, hwnd):
        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
        r = RECT()
        u = self._user32()
        u.GetClientRect(ctypes.c_void_p(hwnd), ctypes.byref(r))
        pt = (ctypes.c_long * 2)(0, 0)
        u.ClientToScreen(ctypes.c_void_p(hwnd), pt)
        return (int(pt[0]), int(pt[1]), int(pt[0] + r.right), int(pt[1] + r.bottom))

    def prepare(self):
        u = self._user32()
        hwnd = u.FindWindowW(None, self.title)
        if not hwnd:
            raise RuntimeError("game window not found: " + self.title)
        if u.IsIconic(ctypes.c_void_p(hwnd)):
            u.ShowWindow(ctypes.c_void_p(hwnd), 9)
        # HWND_TOPMOST = -1, SWP_NOMOVE = 0x0002, SWP_NOSIZE = 0x0001, SWP_SHOWWINDOW = 0x0040
        u.SetWindowPos(ctypes.c_void_p(hwnd), -1, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0040)
        u.SetForegroundWindow(ctypes.c_void_p(hwnd))
        time.sleep(0.2)
        self.bbox = self._client_bbox(hwnd)
        self.hwnd = hwnd
        return self.bbox

    def _run(self):
        try:
            w = self.bbox[2] - self.bbox[0]
            h = self.bbox[3] - self.bbox[1]
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
            writer = cv2.VideoWriter(str(self.path), fourcc, float(self.fps), (w, h))
            if not writer.isOpened():
                raise RuntimeError("VideoWriter failed to open: " + str(self.path))
            t0 = time.monotonic()
            next_tick = t0
            try:
                while not self.stop_flag:
                    now = time.monotonic()
                    if now < next_tick:
                        time.sleep(min(next_tick - now, 0.01))
                        continue
                    im = ImageGrab.grab(bbox=self.bbox).convert("RGB")
                    frame = cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)
                    label = f"ADR-220 A16 endurance view  |  REC {now - t0:06.1f}s"
                    cv2.putText(frame, label, (18, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                                (0, 0, 0), 3, cv2.LINE_AA)
                    cv2.putText(frame, label, (18, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                                (255, 255, 255), 1, cv2.LINE_AA)
                    writer.write(frame)
                    self.frames += 1
                    next_tick += 1.0 / self.fps
                    if next_tick < time.monotonic() - 0.25:
                        next_tick = time.monotonic()
            finally:
                writer.release()
        except Exception as exc:  # surface recorder failure to main thread
            self.error = repr(exc)

    def start(self):
        self.prepare()
        self.thread = __import__("threading").Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_flag = True
        if self.thread is not None:
            self.thread.join(timeout=15)
        # HWND_NOTOPMOST = -2, SWP_NOMOVE = 0x0002, SWP_NOSIZE = 0x0001
        u = self._user32()
        u.SetWindowPos(ctypes.c_void_p(self.hwnd), -2, 0, 0, 0, 0, 0x0002 | 0x0001)
        if self.error:
            raise RuntimeError("recorder error: " + self.error)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--horizon", type=float, default=360.0,
                        help="game-time cap in seconds (multiple of 10); action logits do not depend on it")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    ad.check(args.live, "pass --live explicitly to connect to the game")
    ad.check(args.horizon >= 60 and args.horizon % 10 == 0, "horizon must be a multiple of 10 >= 60")
    if args.out.exists():
        ad.check(args.out.is_dir() and all(p.name == "run.log" for p in args.out.iterdir()),
                 "refusing to overwrite non-empty directory: " + str(args.out))
    args.out.mkdir(parents=True, exist_ok=True)

    torch.set_num_threads(1)
    cfg = ad.read(ad.FROZEN / "setup.json")["cfg"]
    ad.check(ad.sha(ad.t.d.DLL) == ad.PLUGIN and ad.sha(ad.t.d.CONFIG) == cfg, "plugin drift")
    net = ad.load_policy()
    items = ad.plan()
    item = items[-1]
    rosters = [ad.mixed.NAMES[g] for g in ad.roster(item["sites"])]
    print("long item:", item, "roster:", rosters, flush=True)

    def confirm_idle_disconnect(home):
        attempts = [p for p in home.iterdir() if p.is_dir() and p.name.isdigit()] if home.exists() else []
        if not attempts:
            raise RuntimeError("no attempt dir after failure")
        latest = max(attempts, key=lambda p: int(p.name))
        log = latest / "plugin.log"
        ad.check((latest / "failure.txt").exists() and not (home / "accepted.json").exists()
                 and log.exists() and "[idle] tcp-disconnect paused=True" in log.read_text(encoding="utf-8", errors="replace"),
                 f"unconfirmed safe disconnect after failure: {latest}")

    # Official ADR-220 startup remedy ("离线预热"): replay the archived official long run offline
    # under its original horizon (3600) to verify consistency and warm all 5-enemy Python paths
    # before opening any live TCP connection. Read-only, touches no game socket.
    ref_long_dir = Path("artifacts/adr220_endurance/run01/long/0")
    t0_warm = time.monotonic()
    with evaluation_clock():
        with ad.endurance(3600.0):
            warm_row, _ = ad.t.verify(net, ref_long_dir, item)
    print("offline warmup verified", warm_row["seconds"], warm_row["damage"],
          "wall_s=", round(time.monotonic() - t0_warm, 2), flush=True)

    recorder = WindowRecorder(args.out / "gameplay.mp4")
    wall_t0 = time.monotonic()
    row, restored_seq, error = None, None, None
    try:
        recorder.start()
        time.sleep(0.5)
        with evaluation_clock():
            with ad.endurance(args.horizon):
                long_home = args.out / "long"
                # Isolate ONLY startup stale-receipt insertion within first 3 action packets
                # (same mechanism as official run01/random/00 attempt 0 -> accepted attempt 1).
                # Never re-run for gameplay outcomes (damage, early death, low survival).
                for l_attempt in range(4):
                    try:
                        row, _ = ad.e.s.accepted(net, ad.MODEL, long_home, item, True, False)
                        break
                    except RuntimeError as exc:
                        if l_attempt == 3 or "Inconsistent transition" not in str(exc):
                            raise
                        ad.check(not (long_home / "accepted.json").exists(),
                                 "refusing retry once an accepted long run exists")
                        attempts = [p for p in long_home.iterdir() if p.is_dir() and p.name.isdigit()]
                        latest = max(attempts, key=lambda p: int(p.name))
                        sends_after_reset = 0
                        for line in (latest / "wire.jsonl").open(encoding="utf-8"):
                            import json as _j
                            ev = _j.loads(line)
                            if ev["kind"] == "send" and not ev["request"].get("reset"):
                                sends_after_reset += 1
                        log_txt = (latest / "plugin.log").read_text(encoding="utf-8", errors="replace")
                        ad.check(sends_after_reset <= 3 and "[idle] tcp-disconnect paused=True" in log_txt
                                 and (latest / "failure.txt").exists(),
                                 f"not an isolated startup-only quirk (packets={sends_after_reset})")
                        print(f"isolated startup transition quirk in {latest.name}, "
                              f"action packets={sends_after_reset}, retrying same layout", flush=True)
        # Official ADR-220 restore retry for residual-velocity player-origin offset (max 4 attempts).
        for r_attempt in range(4):
            try:
                restored_seq = ad.t.restore(net, args.out / "restore", True)
                break
            except ValueError as exc:
                if r_attempt == 3 or "unexpected player origin" not in str(exc):
                    raise
                print("restore origin offset isolated, retrying", flush=True)
    except Exception as exc:
        import traceback
        error = traceback.format_exc()
        print(error, flush=True)
    finally:
        try:
            recorder.stop()
        except Exception as exc:
            print("recorder stop error:", repr(exc), flush=True)

    wall_seconds = round(time.monotonic() - wall_t0, 3)
    cap = cv2.VideoCapture(str(args.out / "gameplay.mp4"))
    video_ok = cap.isOpened()
    cap.release()
    summary = dict(model=str(ad.MODEL), model_sha=ad.DIGEST, horizon=args.horizon,
                   item=item, roster=rosters, wall_seconds=wall_seconds,
                   long=row, restored_seq=restored_seq,
                   video="gameplay.mp4", video_frames=recorder.frames, video_readable=video_ok,
                   error=error)
    with (args.out / "demo_summary.json").open("x", encoding="utf-8") as f:
        import json
        json.dump(summary, f, ensure_ascii=False, indent=2)
    if error is not None or not video_ok:
        raise SystemExit(1)
    print("DEMO OK seconds=", row["seconds"], "death=", row["death"],
          "damage=", row["damage"], "restored=", restored_seq,
          "video_frames=", recorder.frames, "wall_s=", wall_seconds, flush=True)


if __name__ == "__main__":
    main()
