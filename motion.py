"""Motion diagnostics in simulated time. These metrics do not change the reward."""
from collections import Counter
import math


class Motion:
    def __init__(self, row):
        self.previous = row
        self.last = (0, 0)
        self.flips = 0
        self.steps = 0
        self.elapsed = self.edge = self.measured = self.distance = 0.0
        self.types = Counter()
        self.seen = set()

    def update(self, row, action):
        prior = self.previous
        self.previous = row
        for enemy in row["enemies"]:
            identity = enemy.get("id")
            if identity is not None and identity not in self.seen:
                self.seen.add(identity)
                self.types[enemy.get("kind") or "unknown"] += 1
        self.steps += 1
        length = math.hypot(*action)
        if length >= 0.2:
            unit = (action[0]/length, action[1]/length)
            if sum(a*b for a, b in zip(unit, self.last)) < -0.5:
                self.flips += 1
            self.last = unit
        dt = max(0, row.get("sim_seconds", 0) - prior.get("sim_seconds", 0))
        self.elapsed += dt
        if not prior["players"]:
            return
        p = prior["players"][0]
        if row["players"]:
            new = row["players"][0]
            self.distance += math.hypot(new["x"]-p["x"], new["y"]-p["y"])
        if prior.get("bounds"):
            left, top, right, bottom = prior["bounds"]
            gap = min(p["x"]-left, right-p["x"], p["y"]-top, bottom-p["y"])
            self.measured += dt
            if gap < 100:
                self.edge += dt

    def summary(self):
        return dict(decisions_per_game_second=round(self.steps/self.elapsed, 2) if self.elapsed else None,
                    wall_pct=round(100*self.edge/self.measured, 1) if self.measured else None,
                    reversals=self.flips, distance=round(self.distance), decisions=self.steps,
                    enemy_types=dict(self.types))
