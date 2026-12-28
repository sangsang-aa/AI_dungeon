"""Check the ADR-196 accepted, non-blue evaluation set against ADR-198. Offline only."""
import argparse
from collections import Counter
from pathlib import Path

from etg_gym.damage_receipt import Ledger, VERSION
from scripts.adr201_enemy import GROUPS, INJ, MODEL, ROOT, SHA, check, dump, load_episode, read, sha

MANIFEST = Path("artifacts/adr201_enemy/check03/hashes.json")


def audit_episode(group, ep, hashes, injuries):
    acc, frames, trace = load_episode(group, ep, hashes)
    row = acc["row"]
    path = ROOT / group / f"{ep-1:02}" / str(acc["attempt"]) / "live.json"
    original = read(path)["row"]
    check(all(row[k] == original[k] for k in ("first", "last", "steps", "damage", "death"))
          and not row["death"] and len(trace) == row["steps"], "episode summary mismatch")
    first = frames[0]
    ledger = Ledger(f"{group}/{ep}", first["seq"], first["player"]["hp"])
    evidence = []
    seen_traps, contacts = set(), {}
    counts = Counter()
    previous_shots, last_owner = set(), {}
    check(not (first.get("course") or {}).get("hits") and not first["events"]["roll"]["contact"]
          and first["player"]["armor"] == 0, "unclean start")
    for prev, cur, (seq, action, _, _) in zip(frames[:-1], frames[1:], trace, strict=True):
        check(seq == cur["seq"] and 0 < cur["time"] - prev["time"] <= .200001
              and cur["events"]["death_count"] == first["events"]["death_count"]
              and cur["player"]["armor"] == 0, "invalid interval")
        hp = cur["player"]["hp"]
        losses = ledger.step(seq, hp, None)
        ref = injuries.get((group, ep, seq))
        check(len(losses) == int(ref is not None), "unexpected loss window")
        if ref:
            check((ref["hp_before"], ref["hp_after"], ref["amount"], ref["hit_action"]) ==
                  (prev["player"]["hp"], hp, losses[0].amount, action), "injury mismatch")
        # Old course hits are cumulative for a single wave. Roll contact latches per roll.
        course = cur.get("course") or {}
        hits = {(course["fire"], i) for i in course.get("hits", [])}
        new_hits = sorted(i for _, i in hits - seen_traps)
        seen_traps.update(hits)
        roll = cur["events"]["roll"]
        contact = roll["contact"] and roll["id"] not in contacts
        if contact:
            contacts[roll["id"]] = cur["time"]
        shots = {b["shot_id"]: b["source_id"] for b in cur["projectiles"]["items"] if "shot_id" in b}
        returning = (shots.keys() - previous_shots) & last_owner.keys()
        counts["enemy_id_reappearances"] += len(returning)
        counts["return_owner_changed"] += sum(last_owner[i] != shots[i] for i in returning)
        counts["adjacent_owner_changed"] += sum(last_owner[i] != shots[i] for i in previous_shots & shots.keys())
        last_owner.update(shots)
        previous_shots = set(shots)
        if not (losses or new_hits or contact):
            continue
        condition = "with_loss" if losses else "without_loss"
        counts["trap_hits_" + condition] += len(new_hits)
        counts["roll_contacts_" + condition] += int(contact)
        nearest = None
        if ref:
            counts["loss_windows"] += 1
            trap = ref["source_candidates"]["trap_bullet"]
            nearest = trap[0]["id"] if trap else None
            check(ref["new_trap_hits"] == new_hits, "trap evidence mismatch")
        source = losses[0].source if losses else None
        contact_time = contacts.get(roll["id"]) if cur["player"]["rolling"] else None
        evidence.append(dict(group=group, episode=ep, seq=seq, action_seq=cur["last_action_seq"],
                             frame=cur["frame"], time=cur["time"], id=ref["global_id"] if ref else None,
                             amount=losses[0].amount if losses else 0,
                             direct=(source.kind if source else "unknown") if ref else None,
                             reason=losses[0].reason if ref else None, adr198=ref["source"] if ref else None,
                             trap_hits=new_hits, nearest_trap_candidate=nearest,
                             since_roll_contact_s=None if contact_time is None else round(cur["time"]-contact_time, 3),
                             roll_contact=roll["id"] if contact else None))
    total = sum(e["amount"] for e in evidence)
    check(ledger.seq == row["last"] and total == row["damage"] == first["player"]["hp"] - ledger.hp,
          "episode hp mismatch")
    return dict(group=group, episode=ep, attempt=acc["attempt"], steps=len(trace),
                start_hp=first["player"]["hp"], end_hp=ledger.hp, damage=total,
                counts=dict(counts)), evidence


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    hashes = {Path(p): s for p, s in read(MANIFEST).items()}
    check(hashes[MODEL] == SHA and INJ in hashes, "wrong manifest")
    for p in (MANIFEST, Path("python/etg_gym/damage_receipt.py"), Path("scripts/adr202_damage.py"),
              Path("tests/test_adr202_damage.py")):
        hashes[p] = sha(p)

    def verify():
        for p, digest in hashes.items():
            check(sha(p) == digest, f"input changed: {p}")

    dump(out / "hashes.json", {str(p): s for p, s in hashes.items()})
    verify()
    refs = read(INJ)
    injuries = {(r["group"], r["episode"], r["hit_seq"]): r for r in refs}
    check(len(injuries) == len(refs) == 27, "duplicate or missing injury")
    episodes, windows = [], []
    counts = Counter()
    for group, n in GROUPS:
        for ep in range(1, n+1):
            record, evidence = audit_episode(group, ep, hashes, injuries)
            episodes.append(record)
            windows.extend(evidence)
            counts.update(record["counts"])
    losses = [r for r in windows if r["amount"]]
    steps = sum(e["steps"] for e in episodes)
    damage = sum(e["damage"] for e in episodes)
    check((len(episodes), steps, damage) == (23, 20156, 13.5)
          and sorted(r["id"] for r in losses) == list(range(1, 28)), "population mismatch")
    check(all(r["direct"] == "unknown" for r in losses), "legacy source promoted")
    verify()
    dump(out / "windows.json", windows)
    summary = dict(version=VERSION, hashes=len(hashes), episodes=len(episodes), steps=steps,
                   damage=damage, counts=dict(counts), direct=Counter(r["direct"] for r in losses),
                   adr198=Counter(r["adr198"] for r in losses),
                   trap_hit_ids=[r["id"] for r in losses if r["trap_hits"]],
                   nearest_trap_differs=[r["id"] for r in losses if r["trap_hits"]
                                         and r["nearest_trap_candidate"] is not None
                                         and r["nearest_trap_candidate"] not in r["trap_hits"]])
    dump(out / "summary.json", dict(summary, records=episodes))
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    run(parser.parse_args().out)
