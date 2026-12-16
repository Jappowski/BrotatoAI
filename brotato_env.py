"""Optional Gymnasium adapter for one real-time Brotato connection."""
import gymnasium as gym
import numpy as np
from control import connect
from training import Episodes

GROUPS = (("enemies", 12), ("projectiles", 12), ("materials", 6), ("healing", 2))


def observe(frame):
    players = frame["players"]
    if not players:
        return np.zeros(7 + 5 * sum(n for _, n in GROUPS), dtype=np.float32)
    p = players[0]
    x, y = p["x"], p["y"]
    left, top, right, bottom = frame.get("bounds") or [x-1000, y-1000, x+1000, y+1000]
    values = [(p["hp"] or 0) / max(p["max_hp"] or 0, 1), (frame.get("time_left") or 0)/60,
              frame["gold"]/100, (x-left)/1000, (right-x)/1000, (y-top)/1000, (bottom-y)/1000]
    for name, count in GROUPS:
        nearest = sorted(frame[name], key=lambda u: (x-u["x"])**2+(y-u["y"])**2)[:count]
        for u in nearest:
            values.extend([1, (u["x"]-x)/1000, (u["y"]-y)/1000, u.get("vx", 0)/1000, u.get("vy", 0)/1000])
        values.extend([0] * (5*(count-len(nearest))))
    return np.clip(np.asarray(values, dtype=np.float32), -1, 1)


class BrotatoEnv(gym.Env):
    metadata = {"render_modes": []}

    def __init__(self, game_speed=1, observer=None, stop=None):
        self.observer = observer
        self.stop = stop
        self.action_space = gym.spaces.Box(-1, 1, shape=(2,), dtype=np.float32)
        self.observation_space = gym.spaces.Box(-1, 1, shape=(167,), dtype=np.float32)
        if not 1 <= game_speed <= 3:
            raise ValueError("Speed must be between 1 and 3.")
        self.speed = game_speed
        self.connection = None

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        if self.connection is None:
            context = connect("AI", self.stop)
            game = context.__enter__()
            game.observer = self.observer
            self.connection = context
            self.session = Episodes(game, self.speed)
        frame = self.session.reset()
        return observe(frame), {"frame": frame}

    def step(self, action):
        row, score, outcome = self.session.step(action)
        return observe(row), float(score), bool(outcome), False, {"frame": row, "outcome": outcome}

    def close(self):
        if self.connection is not None:
            self.connection.__exit__(None, None, None)
            self.connection = None
