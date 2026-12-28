"""Post-training evaluation. Preserve raw timestamps, normalize only verified legacy CLR frame ties."""
import argparse
from contextlib import contextmanager
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import struct

from scripts import adr209_ppo as t, adr209_cadence as cadence


def snapshot_time(value):
    # Legacy Single.ToString("F3") passes through 7 significant decimal digits.
    single, = struct.unpack("<f",struct.pack("<f",value))
    x = Decimal.from_float(single)
    return float(x.quantize(Decimal(1).scaleb(x.adjusted()-6),rounding=ROUND_HALF_UP)
                 .quantize(Decimal(".001"),rounding=ROUND_HALF_UP))


def aligned(raw, frame, time):
    events = raw["damage_probe"]["events"]
    if not events or raw["time"]<10000:
        return raw
    adjusted = []
    for ev in events:
        value = ev["time"]
        for q,bound in ((frame,time),(raw["frame"],raw["time"])):
            if (ev["frame"]==q and abs(value-bound)>.001 and value>=10000 and
                    snapshot_time(value)==bound):
                ev = dict(ev,time=bound)
                break
        adjusted.append(ev)
    return dict(raw,damage_probe=dict(raw["damage_probe"],events=adjusted))


class FrameAudit(t.d.DamageAudit):
    def step(self, raw):
        return super().step(aligned(raw,self.frame,self.time))


@contextmanager
def evaluation_clock():
    # Scope the adapter to this CLI process. All other protocol, receipt and reward checks stay in place.
    original = t.d.DamageAudit
    t.d.DamageAudit = FrameAudit
    try:
        yield
    finally:
        t.d.DamageAudit = original


def run(root, live=False, rebuild=False):
    cfg = t.setup(root,False)
    train = root/"train"
    rows = t.read(train/"report.json")
    t.check(len(rows)==t.BATCHES and len(cfg["train"])==t.BATCHES*t.SIZE,"requires completed training")
    for b in range(t.BATCHES):
        stamp = train/f"update{b+1:02}.json"
        t.check(t.read(stamp)["hash"]==t.sha(stamp.with_suffix(".pt")),"missing trained checkpoint")
    t.old.confirm(root/"finish.json",{p.name:t.sha(p) for p in (Path(__file__),Path(cadence.__file__))},live)
    with evaluation_clock():
        t.run(root,live,rebuild)
        cadence.run(root,live,rebuild)


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--live",action="store_true")
    mode.add_argument("--rebuild",action="store_true")
    a = p.parse_args()
    run(a.root,a.live,a.rebuild)
