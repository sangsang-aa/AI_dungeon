"""ADR-135 game adapter and strict command replay for joint movement and rolls."""
import numpy as np

if __package__:
    from .adr099_sync import Arena, DemoAActionWrapper, EtgGymEnv, HorizonArena, TraceClient
else:
    from adr099_sync import Arena, DemoAActionWrapper, EtgGymEnv, HorizonArena, TraceClient

from etg_gym.env import BULLET_KIN_ROSTER, MIXED_ROSTER, RED_SHOTGUN_ROSTER, TWO_RED_ROSTER
from etg_gym.ipc import EtgClient
from etg_gym.outcome import HORIZON
from etg_gym.temporal import TemporalArena

ROSTERS = (BULLET_KIN_ROSTER, RED_SHOTGUN_ROSTER, MIXED_ROSTER, TWO_RED_ROSTER)


class RollArena(Arena):
    def __init__(self, client, directed=False, red_shotgun=False, send_roster=False,
                 roster=None, horizon=None):
        super().__init__()
        if roster is not None:
            if isinstance(roster, bool) or roster not in (0, 1, 2, 3):
                raise ValueError("roster must be 0, 1, 2, 3 or None")
            expected = ROSTERS[roster]
            reset_flag = int(roster)
        elif red_shotgun:
            expected = RED_SHOTGUN_ROSTER
            reset_flag = True if send_roster else None
        elif send_roster:
            expected = BULLET_KIN_ROSTER
            reset_flag = False
        else:
            expected, reset_flag = None, None
        self.base = EtgGymEnv(strict_arena_reset=True, expected_enemy_guids=expected,
                              reset_red_shotgun=reset_flag,
                              max_episode_seconds=HORIZON if horizon is None else horizon)
        self.base.client = client
        self.game = DemoAActionWrapper(self.base, move_only=False, roll_enabled=True,
                                       directed_only=directed)
        self.action_space = self.game.action_space

    def step(self, action):
        _, reward, dead, truncated, info = self.game.step(action)
        move = info["effective_move"]
        self.age = (self.age if move == self.previous else 0.) + info["dt"]
        self.previous = move
        return self.observe(), reward, dead, truncated, info


def arena(client=None, *, bonus=False, directed=False, landing=False, red_shotgun=False,
          send_roster=False, roster=None, horizon=None, attempt_bonus=0.,
          effective_bonus=0.02, effective_max_paid=5):
    if landing and not directed:
        raise ValueError("Landing features require explicit roll directions")
    if client is None:
        client = TraceClient(EtgClient())
    return TemporalArena(HorizonArena(RollArena(client, directed, red_shotgun=red_shotgun,
                                                send_roster=send_roster, roster=roster,
                                                horizon=horizon),
                                      rolls=True, bonus=bonus,
                                      horizon=HORIZON if horizon is None else horizon,
                                      attempt_bonus=attempt_bonus,
                                      effective_bonus=effective_bonus,
                                      effective_max_paid=effective_max_paid),
                         landing=landing)


class Wire:
    """Replay the entire TCP exchange including any out-of-episode reset wait."""
    def __init__(self, events):
        self.events = iter(events)
        self.sock = self
        self.seq = 0
        self.last = None
        self.resetting = False

    def send_action(self, **action):
        event = next(self.events)
        self.seq += 1
        self.resetting = bool(action.get("reset"))
        expected = dict(seq=self.seq, reset=int(self.resetting), move=int(action["move"]),
                        roll=int(action["roll"]), aim=0, shoot=0, reload=0, interact=0)
        if action.get("red_shotgun") is not None:
            expected["red_shotgun"] = int(action["red_shotgun"])
        if any(action.get(k) for k in ("aim", "shoot", "reload_", "interact", "human", "takeover")):
            raise ValueError("Unexpected non-Demo-A command")
        recorded = event["request"].copy()
        recorded.pop("client_time")
        if event["kind"] != "send" or recorded != expected:
            raise ValueError(f"Command mismatch at {self.seq}")
        return expected

    def recv_obs(self):
        e = next(self.events)
        if e["kind"] == "read_error" and e["error"] == "TimeoutError('timed out')":
            raise TimeoutError("timed out")
        if e["kind"] != "recv":
            raise ValueError("Expected a TCP observation")
        raw = e["raw"]
        if (e["requested"] != self.seq or
                e["status"] != ("reset" if self.resetting else "match") or
                (not self.resetting and (e["gap"] or raw["seq"] != self.last + 1
                                        or raw["last_action_seq"] != self.seq))):
            raise ValueError(f"Invalid receipt at {self.seq}")
        self.last = raw["seq"]
        return raw

    def finish(self):
        if next(self.events, None) is not None:
            raise ValueError("Unconsumed TCP events")

    def close(self):
        pass


def stimulus_wire(rows):
    """Wrap pre-existing ADR-135 short probes as a tape, never as training data."""
    for i, row in enumerate(rows):
        move, roll = row.get("sent", [0, 0])
        yield dict(kind="send", request=dict(seq=row["seq"], move=move, roll=roll, aim=0,
                   shoot=0, reload=0, interact=0, reset=int(i == 0), client_time=0))
        yield dict(kind="recv", raw=row["raw"], requested=row["seq"], gap=False,
                   status="match" if i else "reset")


def replay_probe(rows, bonus):
    wire = Wire(stimulus_wire(rows))
    wire.seq = rows[0]["seq"] - 1
    env = arena(wire, bonus=bonus)
    try:
        obs = [env.reset()[0]]
        rewards = []
        total = credit = 0.
        hp = 3.
        for row in rows[1:]:
            x, reward, done, trunc, info = env.step(row["action"])
            assert not done and not trunc
            assert info["effective_move"] == row["sent"][0]
            obs.append(x)
            rewards.append(reward)
            total += reward
            credit += info["candidate_bonus"]
            hp = row["raw"]["player"]["hp"]
        wire.finish()
        elapsed = rows[-1]["raw"]["time"] - rows[0]["raw"]["time"]
        assert abs(total - (.1*elapsed - (3.-hp) + (credit if bonus else 0.))) < 1e-8
        return np.stack(obs), np.asarray(rewards), credit
    finally:
        env.close()
