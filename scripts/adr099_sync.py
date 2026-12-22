"""Observe the raw IPC stream, including frames hidden by the action ACK wait."""
import argparse
from contextlib import contextmanager
import gc
import json
from pathlib import Path
from time import perf_counter_ns, sleep

import numpy as np

if __package__:
    from .adr096_horizon import Arena, DemoAActionWrapper, EtgGymEnv, HorizonArena
else:
    from adr096_horizon import Arena, DemoAActionWrapper, EtgGymEnv, HorizonArena


class TraceClient:
    """Transparent tap. It never consumes an extra frame or changes an ACK."""
    def __init__(self, client):
        self.client = client
        self.events = []
        self.last_read = None
        self.last_seq = None
        self.resetting = True

    def __getattr__(self, key):
        return getattr(self.client, key)

    def send_action(self, **kwargs):
        start = perf_counter_ns()
        request = self.client.send_action(**kwargs)
        end = perf_counter_ns()
        self.resetting = bool(request["reset"])
        self.events.append(dict(kind="send", at_ns=start, request=request, send_ms=(end-start)/1e6,
                                since_read_ms=None if self.last_read is None else (start-self.last_read)/1e6))
        return request

    def recv_obs(self):
        try:
            raw = self.client.recv_obs()
        except Exception as exc:
            self.events.append(dict(kind="read_error", at_ns=perf_counter_ns(), error=repr(exc)))
            raise
        self.last_read = perf_counter_ns()
        seq, ack = raw["seq"], raw["last_action_seq"]
        status = ("reset" if self.resetting else "old" if ack < self.seq else
                  "future" if ack > self.seq else "match")
        gap = self.last_seq is not None and seq != self.last_seq + 1
        self.events.append(dict(kind="recv", at_ns=self.last_read, requested=self.seq,
                                status=status, gap=gap, raw=raw))
        self.last_seq = seq
        return raw

    def save(self, path):
        with path.open("x", encoding="utf8") as f:
            for event in self.events:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")
        self.events.clear()


def traced_arena():
    arena = Arena()
    arena.base = EtgGymEnv(strict_arena_reset=True)
    arena.base.client = TraceClient(arena.base.client)
    arena.game = DemoAActionWrapper(arena.base, roll_enabled=False, move_only=True)
    return HorizonArena(arena)


@contextmanager
def bounded_capture():
    """Keep cyclic collections outside a single bounded real-time episode."""
    enabled = gc.isenabled()
    if enabled:
        gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


def verify_wire(path, rows):
    """Check a complete valid prefix. Reset can consume multiple out-of-episode frames."""
    with path.open(encoding="utf8") as f:
        events = [json.loads(line) for line in f]
    start = next(i for i, e in enumerate(events) if e["kind"] == "recv"
                 and e["raw"]["seq"] == rows[0]["raw"]["seq"])
    reset = events[start]
    assert reset["status"] == "reset" and reset["raw"] == rows[0]["raw"]
    assert reset["requested"] == rows[0]["seq"] == reset["raw"]["reset_ack_seq"]
    timing, sending = [], []
    prev = reset
    for i, row in enumerate(rows[1:], 1):
        send, response = events[start+2*i-1:start+2*i+1]
        assert send["kind"] == "send" and response["kind"] == "recv"
        request = send["request"]
        assert not request["reset"] and request["move"] == row["action"]
        assert request["seq"] == response["requested"] == row["seq"] == row["raw"]["last_action_seq"]
        assert response["status"] == "match" and not response["gap"]
        assert response["raw"] == row["raw"] and row["raw"]["seq"] == prev["raw"]["seq"] + 1
        assert prev["at_ns"] <= send["at_ns"] <= response["at_ns"]
        ms = (send["at_ns"] - prev["at_ns"]) / 1e6
        assert ms == send["since_read_ms"]
        timing.append(ms)
        sending.append(send["send_ms"])
        prev = response
    extra = events[start+1+2*len(timing):]
    return dict(steps=len(timing), read_to_send_ms_p95=round(float(np.percentile(timing, 95)), 4),
                read_to_send_ms_max=max(timing), send_ms_max=max(sending),
                pending_events=[e.get("status", e["kind"]) for e in extra])


def inject(folder):
    folder.mkdir(parents=True, exist_ok=False)
    env = traced_arena()
    client = env.env.base.client
    try:
        env.reset()
        for _ in range(3):
            _, _, done, trunc, _ = env.step(0)
            assert not (done or trunc)
        before = env.seq
        previous = client.seq
        # Deliberately miss one 15 Hz publication at the configured 2x speed.
        sleep(.048)
        try:
            env.step(0)
        except RuntimeError as exc:
            if not str(exc).startswith("Inconsistent transition after seq="):
                raise
            error = str(exc)
        else:
            raise AssertionError("Delayed step was accepted")
        events = client.events
        frames = [e for e in events if e["kind"] == "recv" and e["requested"] == client.seq]
        assert [e["status"] for e in frames] == ["old", "match"]
        assert [e["raw"]["seq"] for e in frames] == [before+1, before+2]
        assert [e["raw"]["last_action_seq"] for e in frames] == [previous, previous+1]
        assert not any(e["gap"] for e in frames) and not env.active
        assert all(e["raw"]["reset_ack_seq"] == env.ack for e in frames)
        report = dict(before=before, request=client.seq, delay_ms=events[-3]["since_read_ms"],
                      received=[{k: e["raw"][k] for k in ("seq", "time", "last_action_seq",
                                "last_action_latency_ms", "reset_ack_seq")} for e in frames],
                      rejected=error)
        (folder / "result.json").write_text(json.dumps(report, indent=2), encoding="utf8")
        print(report)
    finally:
        env.close()
        client.save(folder / "wire.jsonl")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("--inject", required=True, type=Path)
    inject(parser.parse_args().inject)
