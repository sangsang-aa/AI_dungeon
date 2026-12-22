"""Live fixed-room disconnect / reconnect check. Run with no other TCP client."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import socket
import time

LOG = Path(r"D:\steam\steamapps\common\Enter the Gungeon\BepInEx\LogOutput.log")


def exercise(folder, name):
    frames = []
    with (folder / f"{name}.jsonl").open("x") as output, \
            socket.create_connection(("127.0.0.1", 8765), timeout=5) as sock, \
            sock.makefile("rb") as stream:
        sock.sendall(b'{"seq":1,"reset":1,"move":0}\n')
        for _ in range(45):
            obs = json.loads(stream.readline())
            print(json.dumps(obs), file=output)
            room = obs["room"]
            assert room["fixed"] and not room["escape_count"]
            assert (room["base_x"], room["base_y"], room["dims_x"], room["dims_y"]) == (263, 6, 20, 20)
            if not frames and obs["reset_ack_seq"] != 1:
                continue
            assert obs["reset_ok"] and obs["reset_ack_seq"] == 1
            assert room["all"] == len(room["enemies"]) == 3
            if not frames:
                assert obs["player"]["hp"] == 3 and obs["player"]["armor"] == 0
            else:
                assert obs["seq"] == frames[-1]["seq"] + 1
                assert 0 < round(obs["time"] - frames[-1]["time"], 5) <= .20
            frames.append(obs)
        assert len(frames) >= 40
    return dict(frames=len(frames), seconds=frames[-1]["time"]-frames[0]["time"],
                deaths=frames[-1]["events"]["death_count"], utc=datetime.now(timezone.utc).isoformat())


def verify_idle(log, minimum):
    assert log.count("[idle] tcp-disconnect paused=True") == 1
    assert "client gone; cleared TCP action overrides" in log
    assert "timescale=2.00" in log and "fallback=none" in log
    idle = log.split("[idle] tcp-disconnect paused=True")[1]
    for marker in ("executing queued soft reset", "after-spawn", "soft reset done", "TCP client connected"):
        assert marker not in idle, marker
    rows = [dict(field.split("=", 1) for field in line.split("[arena-perf] ")[1].split())
            for line in idle.splitlines() if "[arena-perf] " in line]
    assert len(rows) >= 2
    for row in rows:
        assert row["paused"] == row["owned"] == "True" and row["train"] == "False"
        assert float(row["scale"]) == 0
        for key in ("game", "resets", "deaths"):
            assert row[key] == rows[0][key], (key, row)
    start, end = (datetime.fromisoformat(r["utc"]) for r in (rows[0], rows[-1]))
    assert (end-start).total_seconds() >= minimum
    assert int(rows[-1]["frame"]) > int(rows[0]["frame"])
    return dict(samples=len(rows), span=(end-start).total_seconds(), first=rows[0], last=rows[-1])


def run(folder):
    folder.mkdir(parents=True, exist_ok=False)
    result = {}
    for name, duration in (("initial", 101), ("reconnect", 5)):
        offset = LOG.stat().st_size
        result[name] = exercise(folder, name)
        print(name, result[name], flush=True)
        time.sleep(duration + 11)
        with LOG.open("rb") as log:
            log.seek(offset)
            trace = log.read().decode("utf8", errors="replace")
        (folder / f"{name}.log").write_text(trace, encoding="utf8")
        if name == "reconnect":
            assert "[idle] resumed on tcp-connect" in trace
            assert result[name]["deaths"] == result["initial"]["deaths"]
        result[name]["idle"] = verify_idle(trace, duration)
        print(name, result[name]["idle"], flush=True)
    (folder / "result.json").write_text(json.dumps(result, indent=2), encoding="utf8")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    run(parser.parse_args().folder)
