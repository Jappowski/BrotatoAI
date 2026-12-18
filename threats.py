"""One-second swept-circle forecasts in simulated seconds."""
import math
from weapon_math import ARMED

DIRECTIONS = [(0., 0.)] + [(math.cos(i*math.pi/4), math.sin(i*math.pi/4)) for i in range(8)]
AWARE = ARMED + 9 + 12*3


def approach(x, y, vx, vy, radius):
    speed2 = vx*vx + vy*vy
    dot = x*vx + y*vy
    t = max(0., min(1., -dot/speed2)) if speed2 else 0.
    gap = math.hypot(x+t*vx, y+t*vy) - radius
    impact = 2.
    if gap <= 0:
        c = x*x+y*y-radius*radius
        impact = 0. if c <= 0 else (-dot-math.sqrt(max(0., dot*dot-speed2*c)))/speed2
    return t, gap, impact


def predict(frame):
    if not frame.get("players"):
        return [0.] * 9, []
    p = frame["players"][0]
    speed = max(100., 450*(1+(frame.get("stats", {}).get("stat_speed") or 0)/100))
    risk = [0.] * 9
    shots = []
    for group, radius in (("projectiles", 36), ("enemies", 56)):
        for obj in frame.get(group, ()):
            x, y = obj["x"]-p["x"], obj["y"]-p["y"]
            vx, vy = obj.get("vx", 0), obj.get("vy", 0)
            if group == "enemies" and math.hypot(vx, vy) < 280 and obj.get("kind") != "charger":
                continue
            r = p.get("radius", 22) + obj.get("radius", radius-22)
            if math.hypot(x, y) > speed+math.hypot(vx, vy)+r+150:
                continue
            if group == "projectiles":
                t, gap, hit = approach(x, y, vx-p.get("vx", 0), vy-p.get("vy", 0), r)
                shots.append((hit, gap, t, obj))
            for i, (dx, dy) in enumerate(DIRECTIONS):
                t, gap, hit = approach(x, y, vx-speed*dx, vy-speed*dy, r)
                danger = (1-0.45*hit) if hit <= 1 else .5*max(0., 1-gap/100)*(1-.5*t)
                risk[i] = max(risk[i], danger)
    shots.sort(key=lambda s: s[:3])
    return risk, shots


def inputs(frame):
    risk, shots = predict(frame)
    for hit, gap, t, _ in shots[:12]:
        risk.extend((1-hit/2, math.tanh(gap/100), t))
    return risk + [0.] * (AWARE-ARMED-len(risk))
