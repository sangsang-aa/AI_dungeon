"""Three fresh checks of the same frozen BC, plus the existing ADR-113 trace."""
import argparse
import json
from pathlib import Path

if __package__:
    from .adr113_watch import REPORTS, ROOT, audit, capture, prepare, save_json
else:
    from adr113_watch import REPORTS, ROOT, audit, capture, prepare, save_json


def brief(result):
    s = result["stats"]
    return dict(passed=result["passed"], seconds=s["seconds"], steps=s["steps"],
                damage=s["damage"], hits=s["hits"], stop_hits=s["stop_hits"],
                long_hits=s["long_hits"], longest_s=max((r["seconds"] for r in result["runs"]), default=0),
                starts=result["starts"], moved=result["starts_moved"], max_dt_ms=result["max_dt_ms"],
                near=result["groups"]["near"], failed=s["failed"])


def run(folder, live):
    model = prepare()
    first = audit(ROOT / "artifacts/adr113_watch", model)
    assert first == json.loads((REPORTS / "adr113-watch.json").read_text(encoding="utf8"))
    assert first["passed"]
    if live:
        folder.mkdir(parents=True, exist_ok=False)
    games = [brief(first)]
    for n in range(2, 5):
        game = folder / f"game{n}"
        if live:
            capture(game, model)
        result = audit(game, model)
        if live:
            save_json(game / "result.json", result)
        else:
            assert result == json.loads((game / "result.json").read_text(encoding="utf8"))
        games.append(brief(result))
        print(n, games[-1], flush=True)
        if not result["passed"]:
            break
    summary = dict(seed=first["seed"], sha256=model.digest, games=games,
                   passed=len(games) == 4 and all(g["passed"] for g in games))
    if live:
        save_json(folder / "summary.json", summary)
    else:
        assert summary == json.loads((folder / "summary.json").read_text(encoding="utf8"))
    print("Passed:", summary["passed"])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    run(args.folder, args.live)
