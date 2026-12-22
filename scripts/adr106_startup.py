"""Time the first reset-to-command interval without opening a game socket."""
import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter_ns

import numpy as np
import torch

if __package__:
    from .adr099_sync import TraceClient, bounded_capture
    from .adr100_episodes import frame_ok
    from .adr103_temperature import (DIGEST, SOURCE, PPO, decision, read_rows, replay_env,
                                     warm_sampling)
else:
    from adr099_sync import TraceClient, bounded_capture
    from adr100_episodes import frame_ok
    from adr103_temperature import (DIGEST, SOURCE, PPO, decision, read_rows, replay_env,
                                    warm_sampling)


class CommandReady(Exception):
    pass


class Probe(TraceClient):
    def send_action(self, **kwargs):
        end = perf_counter_ns()
        if kwargs.get("reset"):
            self.resetting = True
            return self.client.send_action(**kwargs)
        self.end = end
        self.command = kwargs
        raise CommandReady


def profile(env, model, row):
    client = env.env.base.client
    torch.manual_seed(20261222)
    with bounded_capture():
        x, info = env.reset()
        reset = perf_counter_ns()
        raw = env.env.base.last_raw_obs
        frame_ok(raw)
        record = dict(action=None, value=None, logp=None, raw=raw, obs=x.tolist(),
                      reward=0., info=info, seq=client.seq, terminated=False, truncated=False)
        ready = perf_counter_ns()
        action, value, logp = decision(model, x, False)
        inferred = perf_counter_ns()
        try:
            env.step(action)
        except CommandReady:
            pass
        else:
            raise AssertionError("Expected an offline command")
    assert record == row and client.command["move"] == action == 0
    assert not any(v for k, v in client.command.items() if k != "move")
    return dict(reset_ms=(reset-client.last_read)/1e6, record_ms=(ready-reset)/1e6,
                decision_ms=(inferred-ready)/1e6, command_ms=(client.end-inferred)/1e6,
                total_ms=(client.end-client.last_read)/1e6, output=[action, value, logp])


def measure(warm=False):
    torch.set_num_threads(1)
    assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == DIGEST
    model = PPO.load(SOURCE, device="cpu")
    model.policy.requires_grad_(False)
    model.policy.set_training_mode(False)
    original = {k: v.clone() for k, v in model.policy.state_dict().items()}
    folder = SOURCE.parents[1] / "adr103_after105_35216"
    row, = read_rows(folder / "pair1_t100.jsonl")
    assert row["raw"] == read_rows(folder / "pair1_t100.wire.jsonl")[1]["raw"]
    env = replay_env([row])
    env.env.base.client = Probe(env.env.base.client)
    if warm:
        state = torch.get_rng_state()
        warm_sampling(model)
        assert torch.equal(torch.get_rng_state(), state)
    try:
        samples = [profile(env, model, row) for _ in range(21)]
    finally:
        env.close()
    assert all(r["output"] == samples[0]["output"] for r in samples)
    assert all(torch.equal(v, original[k]) for k, v in model.policy.state_dict().items())
    return dict(warm=warm, first=samples[0],
                steady={k: float(np.median([s[k] for s in samples[1:]]))
                        for k in samples[0] if k.endswith("_ms")})


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--warm", action="store_true")
    args = parser.parse_args()
    result = measure(args.warm)
    with args.out.open("x", encoding="utf8") as output:
        json.dump(result, output, indent=2)
    print(result, flush=True)
