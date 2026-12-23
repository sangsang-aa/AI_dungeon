"""Offline component checks only. No game, network, policy update or checkpoint files."""
from io import BytesIO
from itertools import product

import gymnasium as gym
import numpy as np
import torch
from stable_baselines3 import PPO, __version__

if __package__:
    from .adr100_episodes import build_buffer
    from .adr132_coverage import mixture
else:
    from adr100_episodes import build_buffer
    from adr132_coverage import mixture
from etg_gym.mpc import DirectionScores, features
from etg_gym.wrappers import DemoAActionWrapper


class Offline(gym.Env):
    observation_space = gym.spaces.Box(-4., 4., (9, 65), dtype=np.float32)
    action_space = gym.spaces.MultiDiscrete([9, 2])


def check_inputs(actions):
    env = Offline()
    env.last_raw_obs = dict(player=dict(x=10., y=10., hp=3., invuln=False),
                            room=dict(base_x=0, base_y=0, dims_x=20, dims_y=20, fixed=True,
                                      enemies=[dict(x=x, y=14.) for x in (7., 10., 13.)]),
                            projectiles=dict(items=[]))
    wrapper = DemoAActionWrapper(env, move_only=False, roll_enabled=True)
    assert wrapper.action_space == env.action_space
    for move, roll in actions:
        sent = wrapper.action([move, roll]).tolist()
        assert sent[1:] == [0, 0, roll, 0, 0]
        if move == 0 and roll:
            assert sent[0] in range(1, 9)
        else:
            assert sent[0] == move
    raw = env.last_raw_obs
    before = features(raw, 0, 0.)
    raw["room"]["enemies"].append(dict(x=10., y=10.5))
    after = features(raw, 0, 0.)
    assert before.shape == after.shape == (9, 16) and after[0, 2] > before[0, 2]
    print("wrapper combinations", len(actions), "synthetic stop risk", before[0, 2], after[0, 2])


@torch.no_grad()
def check_policy(actions):
    model = PPO("MlpPolicy", Offline(), device="cpu", seed=135, gamma=1., gae_lambda=.95,
                n_steps=32, batch_size=16, policy_kwargs=dict(
                    features_extractor_class=DirectionScores, share_features_extractor=False,
                    features_extractor_kwargs=dict(fixed_penalty=False), ortho_init=False, net_arch=[]))
    policy = model.policy
    assert policy.action_net.out_features == 11
    x = torch.rand(len(actions), 9, 65)
    a = torch.tensor(actions)
    data = BytesIO()
    model.save(data)
    data.seek(0)
    restored = PPO.load(data, device="cpu").policy
    for mode in ("base", "move_mix"):
        move, roll = [d.probs.double() for d in policy.get_distribution(x).distribution]
        handles = []
        if mode == "move_mix":
            sharp = move**6
            move = .25 * move + .75 * sharp / sharp.sum(1, keepdim=True)

            def hook(module, args, z):
                return torch.cat((mixture(z[:, :9]), z[:, 9:]), dim=1)

            handles = [p.action_net.register_forward_hook(hook) for p in (policy, restored)]
        try:
            joint = move[:, :, None] * roll[:, None, :]
            expected = joint[torch.arange(len(a)), a[:, 0], a[:, 1]].log()
            values, lp, entropy = policy.evaluate_actions(x, a)
            torch.testing.assert_close(lp.double(), expected, atol=1e-5, rtol=0)
            torch.testing.assert_close(entropy.double(), -(joint * joint.log()).sum((1, 2)),
                                       atol=1e-5, rtol=0)
            rows = [dict(obs=obs.numpy(), truncated=False, terminated=i == len(a))
                    for i, obs in enumerate(torch.cat((x, x[:1])))]
            for i, row in enumerate(rows[1:]):
                row.update(action=actions[i], value=values[i].item(), logp=lp[i].item(), reward=0.)
            buf, _ = build_buffer(model, rows)
            np.testing.assert_array_equal(buf.actions[:, 0], a.numpy())
            _, replay, _ = restored.evaluate_actions(torch.from_numpy(buf.observations[:, 0]),
                                                      torch.from_numpy(buf.actions[:, 0]))
            ratio_error = ((replay - torch.from_numpy(buf.log_probs[:, 0])).exp() - 1).abs().max()
            assert ratio_error < 1e-5
            for det in (False, True):
                torch.manual_seed(135)
                first = policy(x, deterministic=det)
                torch.manual_seed(135)
                second = restored(x, deterministic=det)
                torch.testing.assert_close(first, second, atol=0, rtol=0)
            print(mode, "buffer", buf.actions.shape, "max logp error", float((lp-expected).abs().max()),
                  "max ratio error", float(ratio_error))
        finally:
            for handle in handles:
                handle.remove()
    assert not model.num_timesteps and not policy.optimizer.state


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O so all probe assertions are active")
    torch.set_num_threads(1)
    print("SB3", __version__)
    pairs = list(product(range(9), range(2)))
    check_inputs(pairs)
    check_policy(pairs)
