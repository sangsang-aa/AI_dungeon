"""Offline attribution and landing-window checks for recorded rolls."""
import torch

from .dodge import LANDING_CHECK
from .roll_guide import score_rolls, threat_bullets

CP = 'cross_potential_bonus'
REAL = 'applied_bonus'


def candidate_mask(raw):
    p = raw['player']
    mask = [False] * 9
    if not (p['rolling'] or p['invuln'] or p['dodge_cd'] > 0) and threat_bullets(raw):
        for m, score in score_rolls(raw).items():
            mask[m] = score['good_match']
    return mask


def payments(rows):
    """Map delayed credits to launch row by event ID, within one episode."""
    starts, paid = {}, {}
    for i, row in enumerate(rows[1:], 1):
        info = row['info']
        rid = row['raw']['events']['roll']['id']
        if info['roll_started']:
            assert rid > 0 and rid not in starts and row['action'][1] == 1
            starts[rid] = i
        def payment(key):
            return paid.setdefault(starts[key], dict(roll_id=key, delay=None, cp=0., effective=0.))

        if info.get(CP):
            assert starts[rid] == i
            payment(rid)['cp'] = info[CP]
        if info[REAL]:
            settlements = info.get('roll_settlements', [dict(roll_id=rid, credit=info[REAL])])
            assert sum(s['credit'] for s in settlements) == info[REAL]
            for s in settlements:
                if not s['credit']:
                    continue
                t = starts[s['roll_id']]
                event = payment(s['roll_id'])
                assert t < i and event['delay'] is None and info['effective_dodge']
                event.update(effective=s['credit'], delay=i-t)
    return paid


def audit_windows(rows):
    """Check every matched roll through its deadline, including a later roll if present."""
    starts = [i for i, r in enumerate(rows) if r['info'].get('roll_started')]
    settled = {}
    independent = len(rows) > 1 and 'roll_settlements' in rows[1]['info']
    if independent:
        for j, row in enumerate(rows[1:], 1):
            events = row['info']['roll_settlements']
            assert bool(events) == row['info']['effective_dodge']
            for s in events:
                assert s['roll_id'] not in settled
                settled[s['roll_id']] = j
    matched = []
    for i, stop in zip(starts, starts[1:] + [len(rows)]):
        ev = rows[stop-1]['raw']['events']['roll']
        if not ev['matched']:
            continue
        assert rows[i]['raw']['events']['roll']['id'] == ev['id']
        land = next((j for j in range(i, stop) if not rows[j]['raw']['player']['rolling']), None)
        end = None
        if land is not None:
            deadline = rows[land]['raw']['time'] + LANDING_CHECK
            end = next((j for j in range(land, len(rows))
                        if rows[j]['raw']['time'] >= deadline - 1e-9), None)
        window = rows[i:end+1] if end is not None else rows[i:]
        damage = sum(r['info']['damage_taken'] for r in window)
        contact = any(r['raw']['events']['roll']['contact'] for r in window)
        clean = bool(end is not None and ev['vulnerable'] and not damage and not contact
                     and not window[-1]['terminated'])
        later = end is not None and stop <= end
        if independent:
            recorded = ev['id'] in settled
            assert recorded == clean
            if recorded:
                assert settled.pop(ev['id']) == end
        else:
            recorded = any(r['info']['effective_dodge'] for r in rows[i:stop])
            assert recorded == (clean and not later)
        matched.append(dict(step=i, roll_id=ev['id'], land=land, end=end,
                            next_start=stop if later else None, damage=damage, contact=contact,
                            vulnerable=ev['vulnerable'], clean=clean, recorded=recorded,
                            candidate=candidate_mask(rows[i-1]['raw'])[rows[i]['action'][0]]))
    assert not settled
    return matched


def metrics(move, q, good):
    """P(any candidate), pooled conditional button rate, and joint rate."""
    mass = (move * good).sum(1)
    joint = (move * q * good).sum(1)
    assert len(mass) and mass.sum() > 0 and not good[:, 0].any()
    uniform = ((1 - move[:, 0]) * good.sum(1) / 8).mean()
    return dict(n=len(mass), uniform=float(uniform), direction=float(mass.mean()),
                button=float(joint.sum()/mass.sum()), joint=float(joint.mean()),
                expected=float(joint.sum()), median=float(joint.quantile(.5)),
                below_one_pct=int((joint < .01).sum()))


def compare(move, q, mixed, good):
    assert torch.allclose(move.sum(1), torch.ones_like(move[:, 0]))
    base = metrics(move, q, good)
    sharp = metrics(mixed, q, good)
    diff = ((mixed - move) * q * good).sum(1)
    return dict(base=base, mix=sharp, lowered=int((diff < 0).sum()),
                raised=int((diff > 0).sum()))
