"""Opt-in course commands. Historical checkpoints pin ipc.py byte for byte."""
import json
import time

from .ipc import EtgClient


class CourseClient(EtgClient):
    def send_action(self, *, single_shot=False, course_fire=False, wall_row=False,
                    wall_fire=False, **kwargs):
        flags = single_shot, course_fire, wall_row, wall_fire
        if any(type(flag) is not bool for flag in flags):
            raise ValueError("course flags must be bool")
        if not any(flags):
            return super().send_action(**kwargs)
        if sum(flags) != 1:
            raise ValueError("use one course command per action")

        # Both diagnostic commands are stationary. Ordinary movement and roster
        # resets use the unchanged client above.
        reset = single_shot or wall_row
        if reset:
            probe = kwargs.pop("shot_probe", False)
            if (type(probe) is not bool or (wall_row and not probe)
                    or kwargs != dict(reset=1, shot_velocity=1)):
                raise ValueError("expected an isolated course reset with shot_velocity=1")
        elif kwargs.get("move", 0) != 0 or kwargs.get("roll", 0) != 0 or kwargs.keys() - {"move", "roll"}:
            raise ValueError("course_fire must be a stationary action without reset")
        if self.sock is None:
            raise ConnectionError("not connected")
        self.seq += 1
        action = dict(seq=self.seq, move=0, aim=0, shoot=0, roll=0, reload=0, interact=0,
                      reset=int(reset), client_time=int(time.time() * 1000))
        if reset:
            if probe:
                action["shot_probe"] = 1
            action["shot_velocity"] = 1
            action["wall_row" if wall_row else "single_shot"] = 1
        else:
            action["wall_fire" if wall_fire else "course_fire"] = 1
        self.sock.sendall((json.dumps(action, separators=(",", ":")) + "\n").encode("utf-8"))
        return action
