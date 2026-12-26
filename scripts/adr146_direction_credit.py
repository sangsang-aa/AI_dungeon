"""Offline ADR-146 prefix diagnostic. Never connects, resumes or saves a model."""
import argparse
from pathlib import Path

import numpy as np
import torch

from etg_gym import roll_ppo as rp
from etg_gym.roll_credit_audit import CP, REAL, audit_windows, candidate_mask, compare, payments

RUN = rp.ROOT / 'artifacts/adr146_cross_potential/train_20261225_163116'
BASE = RUN / 'redonly'
CFG = rp.preset_config('adr146')


def audit_run(base, numbers):
    result = []
    for i in numbers:
        name = f'train{i:02}'
        meta = rp.load_json(base/(name+'.json'))
        assert meta['p_guide'] == 0 and not meta['rejected']
        rows = rp.read_rows(base/name/'0'/(name+'.jsonl'))
        cases = audit_windows(rows)
        assert len(cases) == meta['matched']
        assert sum(c['recorded'] for c in cases) == meta['native_effective']
        result.extend(dict(name=name, **case) for case in cases)
    return result


def evaluate(model, obs):
    x = torch.as_tensor(np.asarray(obs, dtype=np.float32))
    move, roll = rp.probabilities(model.policy, x, False)
    mixed, buttons = rp.probabilities(model.policy, x, True)
    torch.testing.assert_close(roll, buttons)
    return move, roll[:, :, 1], mixed


def values(model, rows, paid):
    if not paid:
        return {}
    m, q, mix = evaluate(model, [rows[i-1]['obs'] for i in paid])
    out = {}
    for k, i in enumerate(paid):
        d = rows[i]['action'][0]
        out[i] = dict(direction=float(m[k, d]), button=float(q[k, d]),
                      joint=float(m[k, d]*q[k, d]), train_joint=float(mix[k, d]*q[k, d]))
    return out


def update(model, rows, locks, seed, omit=None):
    # Fresh copy of rewards only. Do not edit telemetry or carry variants forward.
    if omit:
        rows = [rows[0]] + [dict(r, reward=r['reward']-r['info'][omit]) for r in rows[1:]]
    buf, _ = rp.build_buffer(model, rows, locks)
    adv = buf.advantages.copy().ravel()
    np.random.seed(seed + 1000)
    stats = rp.optimize(model, buf, CFG)
    return adv, stats


def run():
    before = rp._snapshot_shas(RUN)
    init, bc = rp.build_roll_model(CFG)
    assert rp.plan_setup_dict(CFG, bc.digest) == rp.load_json(RUN/'setup.json')
    episodes, events, observations, masks, historical = {}, [], [], [], []
    windows = {'ADR146': []}
    previous = None
    counts = dict(steps=0, starts=0, chosen=0, rolled=0, candidate_rolls=0)
    for arm, name, seed, train, det in list(CFG.plan())[:13]:
        assert train and not det and arm == 'redonly'
        meta = rp.load_json(BASE/(name+'.json'))
        ck = BASE/(name+'.zip')
        assert rp.sha256(ck) == meta['sha256'] and seed == meta['seed']
        assert meta['p_guide'] == 0 and not meta['rejected']
        rows = rp.read_rows(BASE/name/'0'/(name+'.jsonl'))
        assert len(rows) == meta['steps'] + 1
        paid = payments(rows)
        cases = audit_windows(rows)
        assert len(cases) == meta['matched']
        assert sum(c['recorded'] for c in cases) == meta['native_effective']
        windows['ADR146'].extend(dict(name=name, **case) for case in cases)
        assert sum(e['effective'] > 0 for e in paid.values()) == meta['native_effective']
        assert abs(sum(e['cp'] for e in paid.values())-meta['cross_potential_paid']) < 1e-6
        locks, obs, good = [], [], []
        for i, r in enumerate(rows[1:], 1):
            b = rows[i-1]
            locked = b['raw']['player']['rolling']
            assert locked == r['info']['roll_direction_locked']
            locks.append(b['info']['effective_move'] if locked else 0)
            counts['starts'] += int(r['info']['roll_started'])
            mask = candidate_mask(b['raw'])
            d, button = r['action']
            if i in paid:
                paid[i].update(name=name, step=i, direction=d, candidate=mask[d],
                               opportunity=any(mask))
            if any(mask):
                obs.append(b['obs'])
                good.append(mask)
                counts['chosen'] += int(mask[d])
                counts['rolled'] += button
                counts['candidate_rolls'] += int(mask[d] and button)
        counts['steps'] += len(rows)-1
        observations.extend(obs)
        masks.extend(good)

        def start():
            if previous is None:
                return rp.build_initial_model(CFG, bc=bc)[0]
            return rp.load_roll_weights(previous, init)

        model = start()
        pred = evaluate(model, obs)
        historical.append(pred)
        episodes[name] = compare(*pred, torch.tensor(good))
        pre = values(model, rows, paid)
        adv, stats = update(model, rows, locks, seed)
        rp.verify_checkpoint(model, ck)
        assert stats == meta['update']
        post = values(model, rows, paid)
        for i, e in paid.items():
            e.update(before=pre[i], after=post[i], advantage=float(adv[i-1]))
        model.env.close()
        for key, field in [(REAL, 'effective'), (CP, 'cp')]:
            if not any(e[field] for e in paid.values()):
                continue
            replica = start()
            alt, _ = update(replica, rows, locks, seed, key)
            vals = values(replica, rows, paid)
            for i, e in paid.items():
                impact = float(adv[i-1]-alt[i-1])
                expected = sum((.95**k)*r['info'][key] for k, r in enumerate(rows[i:]))
                assert abs(impact-expected) < 1e-5
                e['without_'+field] = dict(**vals[i], advantage_delta=impact)
            replica.env.close()
        events.extend(paid.values())
        previous = ck
        print(name, 'checkpoint OK', len(good), 'opportunities', len(paid), 'paid starts', flush=True)
    mask = torch.tensor(masks)
    assert (len(mask), int(mask.sum())) == (409, 558)
    assert counts == dict(steps=32123, starts=1609, chosen=12, rolled=75, candidate_rolls=8)
    combined = [torch.cat(v) for v in zip(*historical, strict=True)]
    fixed = {'BC_init': compare(*evaluate(init, observations), mask)}
    for label, path, digest in [('ADR144', rp.ROOT/rp.preset_config('adr145').init_from,
                                 rp.preset_config('adr145').init_sha256),
                                ('ADR145', rp.ROOT/CFG.init_from, CFG.init_sha256),
                                ('ADR146', previous, meta['sha256'])]:
        assert rp.sha256(path) == digest
        frozen = rp.load_roll_weights(path, init, freeze=True)
        fixed[label] = compare(*evaluate(frozen, observations), mask)
        frozen.env.close()
    init.env.close()
    bc.check()
    windows['ADR144'] = audit_run((rp.ROOT/rp.preset_config('adr145').init_from).parent,
                                  range(17, 25))
    windows['ADR145'] = audit_run((rp.ROOT/CFG.init_from).parent, range(1, 17))
    assert before == rp._snapshot_shas(RUN)
    return dict(run=str(RUN), counts=counts, fixed=fixed, historical=compare(*combined, mask),
                by_episode=episodes, events=events, windows=windows,
                checkpoints_verified=13, source_unchanged=True)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Run with assertions enabled')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='New JSON file outside the source run')
    out = parser.parse_args().output.resolve()
    if out.exists() or out.is_relative_to(RUN.resolve()):
        parser.error('Choose a new file outside the source run')
    rp.save_new_json(out, run())
