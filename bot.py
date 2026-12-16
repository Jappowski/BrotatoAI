"""Single-wave baseline. Score possible moves by clearance and material proximity."""
import math
from control import connect
from receiver import error_message

DIRECTIONS = [(math.cos(i * math.pi / 8), math.sin(i * math.pi / 8)) for i in range(16)]


def choose(frame, previous=(0, 0)):
    p = frame["players"][0]
    bounds = frame.get("bounds")
    enemies = frame["enemies"]
    materials = frame.get("materials", [])
    if not enemies and not materials:
        return 0, 0

    def score(direction):
        dx, dy = direction
        value = 5 * (dx * previous[0] + dy * previous[1])
        for distance in (45, 120):
            x, y = p["x"] + dx * distance, p["y"] + dy * distance
            if bounds:
                left, top, right, bottom = bounds
                margin = min(x - left, right - x, y - top, bottom - y)
                value -= 3 * max(0, 80 - margin)
            for enemy in enemies:
                gap = math.hypot(x - enemy["x"], y - enemy["y"])
                value -= max(0, 200 - gap) ** 2 / 100
            if materials:
                nearest = min(math.hypot(x - item["x"], y - item["y"]) for item in materials)
                value -= 0.3 * nearest
        return value

    return max(DIRECTIONS, key=score)


def run(game):
    previous = (0, 0)
    active = None
    for frame in game.states():
        if not frame["control_ready"]:
            if active is not None:
                return
            continue
        key = (frame["wave"], frame["players"][0]["id"])
        if active is None:
            active = key
            print("BOT active for one wave. Press Ctrl+Shift+K to take over.")
        elif active != key or frame["mode"] != "BOT":
            return
        previous = choose(frame, previous)
        game.move(*previous)


if __name__ == "__main__":
    try:
        with connect("BOT") as game:
            run(game)
    except KeyboardInterrupt:
        print("Cancelled.")
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(error_message(exc))
