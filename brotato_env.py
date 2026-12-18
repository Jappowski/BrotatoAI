"""Optional Gymnasium adapter for one real-time Brotato connection."""
import hashlib
from functools import lru_cache
import gymnasium as gym
import numpy as np
from control import connect
from weapon_effects import ENHANCED, inputs as effect_inputs
from threats import AWARE, inputs as threat_inputs
from training import Episodes
from weapon_math import ARMED, inputs as weapon_inputs

GROUPS = (("enemies", 12), ("projectiles", 12), ("materials", 6), ("healing", 2))


LEGACY = 167
RICH = LEGACY + 12 * 17 + 4 * 4 + 4


@lru_cache(maxsize=1024)
def type_code(name):
    if not name:
        return (0,) * 16
    digest = hashlib.blake2s(name.encode("utf-8"), digest_size=2).digest()
    return tuple(1 if byte & (1 << bit) else -1 for byte in digest for bit in range(8))


def health(unit):
    return (unit.get("hp") or 0) / max(1, unit.get("max_hp") or 0)


def observe(frame, size=LEGACY, previous=(0, 0)):
    players = frame["players"]
    if not players:
        return np.zeros(size, dtype=np.float32)
    p = players[0]
    x, y = p["x"], p["y"]
    left, top, right, bottom = frame.get("bounds") or [x-1000, y-1000, x+1000, y+1000]
    values = [(p["hp"] or 0) / max(p["max_hp"] or 0, 1), (frame.get("time_left") or 0)/60,
              frame["gold"]/100, (x-left)/1000, (right-x)/1000, (y-top)/1000, (bottom-y)/1000]
    for name, count in GROUPS:
        nearest = sorted(frame[name], key=lambda u: (x-u["x"])**2+(y-u["y"])**2)[:count]
        if name == "enemies":
            foes = nearest
        for u in nearest:
            values.extend([1, (u["x"]-x)/1000, (u["y"]-y)/1000, u.get("vx", 0)/1000, u.get("vy", 0)/1000])
        values.extend([0] * (5*(count-len(nearest))))
    if size in (RICH, ARMED, AWARE, ENHANCED):
        for foe in foes:
            values.extend(type_code(foe.get("kind")))
            values.append(health(foe))
        values.extend([0] * (17 * (12-len(foes))))
        trees = sorted(frame.get("trees", []), key=lambda t: (x-t["x"])**2+(y-t["y"])**2)[:4]
        for tree in trees:
            values.extend([1, (tree["x"]-x)/1000, (tree["y"]-y)/1000, health(tree)])
        values.extend([0] * (4 * (4-len(trees))))
        values.extend([p.get("vx", 0)/1000, p.get("vy", 0)/1000, *previous])
    if size in (ARMED, AWARE, ENHANCED):
        values.extend(weapon_inputs(frame.get("loadout", [])))
    if size in (AWARE, ENHANCED):
        values.extend(threat_inputs(frame))
    if size == ENHANCED:
        values.extend(effect_inputs(frame))
    return np.clip(np.asarray(values, dtype=np.float32), -1, 1)


class BrotatoEnv(gym.Env):
    metadata = {"render_modes": []}

    def __init__(self, game_speed=1, observer=None, stop=None, size=LEGACY):
        self.size = size
        self.previous = (0, 0)
        self.observer = observer
        self.stop = stop
        self.action_space = gym.spaces.Box(-1, 1, shape=(2,), dtype=np.float32)
        self.observation_space = gym.spaces.Box(-1, 1, shape=(size,), dtype=np.float32)
        if not 1 <= game_speed <= 10:
            raise ValueError("Speed must be between 1 and 10.")
        self.speed = game_speed
        self.connection = None
        self.address = None

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        if self.connection is None:
            if hasattr(self, "job"):
                context = connect("AI", self.stop, self.address, self.job["launch"])
            elif self.address:
                context = connect("AI", self.stop, self.address)
            else:
                context = connect("AI", self.stop)
            game = context.__enter__()
            game.observer = self.observer
            if hasattr(self, "job"):
                game.dashboard = True
                game.client.sendall(f"START|{self.job['key']}\n".encode("ascii"))
            self.connection = context
            self.session = Episodes(game, self.speed, getattr(self, "job", None))
        frame = self.session.reset()
        self.previous = (0, 0)
        return self.encode(frame), {"frame": frame}

    def step(self, action):
        row, score, outcome = self.session.step(action)
        self.previous = tuple(action)
        return self.encode(row), float(score), bool(outcome), False, {"frame": row, "outcome": outcome}

    def encode(self, row):
        return observe(row, self.size, self.previous)

    def close(self):
        if self.connection is not None:
            self.connection.__exit__(None, None, None)
            self.connection = None
