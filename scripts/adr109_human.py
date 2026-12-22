"""Offline follow-up of every ADR-108 human long-stop alert, within each episode."""
from collections import Counter
from contextlib import redirect_stdout
from itertools import groupby
import json
from math import hypot
import sys

if __package__:
    from .adr085_mpc import LEARNED_OUT, ROOT, demos, reconstruct_raw
    from .adr102_coverage import hazard, read_rows
    from .adr107_restart import contact
else:
    from adr085_mpc import LEARNED_OUT, ROOT, demos, reconstruct_raw
    from adr102_coverage import hazard, read_rows
    from adr107_restart import contact


def move(row):
    return row["info"]["human_move"]


def validate(rows):
    first = rows[0]
    assert first["player"]["hp"] == 3 and rows[-1]["info"]["episode_reason"] == "timeout"
    for i, r in enumerate(rows):
        assert r["episode"] == first["episode"] and r["action"] == [move(r), 0]
        assert r["info"]["death_count"] == first["info"]["death_count"]
        assert not r["player"]["rolling"] and r["info"]["human_active"]
        assert 0 < r["player"]["hp"] <= rows[max(0, i-1)]["player"]["hp"]
        assert i == len(rows)-1 or r["info"]["episode_reason"] == "running"
        if i:
            assert rows[i-1]["seq"] + 1 == r["seq"] and 0 < r["t"] - rows[i-1]["t"] <= .2


def follow(rows, i):
    """Offsets are one-based from the alert. Observe to exit or six steps, whichever is later."""
    trace = []
    command = displacement = hit = None
    for j in range(i+1, len(rows)):
        a, b = rows[j-1], rows[j]
        before, after = a["player"], b["player"]
        distance = hypot(after["x"]-before["x"], after["y"]-before["y"])
        loss = before["hp"] - after["hp"]
        offset = j-i
        if command is None and move(b):
            command = offset
        if displacement is None and distance > 0:
            displacement = offset
        if hit is None and loss > 0:
            hit = offset
        trace.append(dict(ms=round(1000*(b["t"]-rows[i]["t"])), move=move(b),
                          distance=round(distance, 5), loss=loss))
        if offset >= 6 and command is not None and displacement is not None:
            break
    return dict(command=command, displacement=displacement, hit=hit,
                command_ms=trace[command-1]["ms"] if command else None,
                displacement_ms=trace[displacement-1]["ms"] if displacement else None,
                hit_ms=trace[hit-1]["ms"] if hit else None, trace=trace[:6])


def episode(rows, near_fn=None):
    validate(rows)
    alerts = []
    first = next((i for i, r in enumerate(rows) if move(r)), len(rows))
    age = eligible = 0
    for i, row in enumerate(rows[:-1]):
        age = age+1 if move(row) == 0 else 0
        if age < 6:
            continue
        eligible += 1
        if near_fn is None:
            raw = reconstruct_raw(row)
            if not hazard(raw)[1]:
                continue
            sources, safe = contact(raw)
            safe = safe.tolist()
        else:
            if not near_fn(row):
                continue
            sources, safe = [], []
        alerts.append(dict(seq=row["seq"], prior=age, start=row["seq"]-age+1, opening=i < first,
                           sources=sources, safe_moves=safe, **follow(rows, i)))
    for _, group in groupby(alerts, key=lambda e: e["start"]):
        previous = None
        for e in group:
            e["first_in_run"] = previous is None
            e["first_in_window"] = previous is None or e["seq"] != previous+1
            previous = e["seq"]
    return dict(episode=rows[0]["episode"], pairs=len(rows)-1, prior_six=eligible,
                initial_stops=first, first_input_ms=round((rows[first]["t"]-rows[0]["t"])*1000)
                if first < len(rows) else None,
                initial_loss=rows[0]["player"]["hp"]-rows[max(0, first-1)]["player"]["hp"],
                hits=sum(a["player"]["hp"] > b["player"]["hp"] for a, b in zip(rows, rows[1:])),
                alerts=alerts)


def within(e, key, horizon):
    return e[key] is not None and e[key] <= horizon


def outcome(e, horizon):
    if len(e["trace"]) < horizon:
        return "incomplete"
    started = within(e, "command", horizon)
    if not within(e, "hit", horizon):
        return "started_unhurt" if started else "held_unhurt"
    if not started or e["hit"] < e["command"]:
        return "hit_before_start"
    return "hit_at_start" if e["hit"] == e["command"] else "hit_after_start"


def summarize(events):
    groups = {}
    for key, test in (("frames", lambda e: True), ("initial_holds", lambda e: e["command"] != 1),
                      ("opening", lambda e: e["opening"]), ("active", lambda e: not e["opening"]),
                      ("runs", lambda e: e["first_in_run"]), ("windows", lambda e: e["first_in_window"])):
        subset = [e for e in events if test(e)]
        full = [e for e in subset if len(e["trace"]) >= 6]
        groups[key] = dict(n=len(subset), immediate=sum(e["command"] == 1 for e in subset),
                           unique_hits_six=len({(e["session"], e["episode"], e["seq"]+e["hit"])
                                                for e in full if within(e, "hit", 6)}),
                           delayed=sum(within(e, "command", 6) and e["command"] > 1 for e in full),
                           held_six=sum(not within(e, "command", 6) for e in full),
                           stationary_six=sum(not within(e, "displacement", 6) for e in full),
                           first_steps_differ=sum(e["command"] != e["displacement"] for e in subset),
                           three=dict(Counter(outcome(e, 3) for e in subset)),
                           six=dict(Counter(outcome(e, 6) for e in subset)))
    return groups


def audit():
    folder = ROOT / "artifacts/adr065_human_teleop/sessions"
    reference = json.loads((ROOT / "docs/30-reports/adr108-scores.json").read_text(encoding="utf8"))
    offline = json.loads((LEARNED_OUT / "offline.json").read_text(encoding="utf8"))
    with redirect_stdout(sys.stderr):
        samples, names, _ = demos()
    assert names == offline["sessions"] and len(samples[0])+len(samples[1]) == offline["training_pairs"]
    batches = []
    for session, data, ref in zip(names, samples, reference["human_coverage"], strict=True):
        games = []
        pairs = iter(data)
        for path in sorted((folder / session).glob("episode_*.jsonl")):
            rows = read_rows(path)
            for a, b in zip(rows, rows[1:]):
                _, prev, label = next(pairs)
                assert (prev, label) == (move(a), move(b))
            games.append(episode(rows))
        assert next(pairs, None) is None
        assert [g["episode"] for g in games] == [1, 2, 3, 4, 5]
        for key in ("pairs", "prior_six"):
            assert sum(g[key] for g in games) == ref[key]
        alerts = [e for g in games for e in g["alerts"]]
        assert len(alerts) == ref["near"]
        assert sum(e["command"] == 1 for e in alerts) == ref["bc"]["starts"]
        batches.append(dict(session=session, games=games))
    assert len(batches) == 3
    def pooled(part):
        return summarize([dict(e, session=batch["session"], episode=g["episode"])
                          for batch in part for g in batch["games"] for e in g["alerts"]])
    return dict(training=pooled(batches[:2]), heldout=pooled(batches[2:]), batches=batches)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    print(json.dumps(audit(), indent=2, allow_nan=False))
