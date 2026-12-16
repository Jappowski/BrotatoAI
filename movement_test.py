"""Run one square and one circle, then return control to the player."""
import math
from control import connect
from receiver import error_message


def direction(t):
    if t < 4:
        return ((1, 0), (0, 1), (-1, 0), (0, -1))[int(t)]
    angle = (t - 4) * math.tau / 4
    return math.cos(angle), math.sin(angle)


def run(game):
    start = None
    for frame in game.states():
        if not frame["control_ready"]:
            if start is not None:
                raise RuntimeError("Test cancelled. The player is no longer available.")
            continue
        p = frame["players"][0]
        if start is None:
            start = frame["ms"]
            player = p["id"]
            wave = frame["wave"]
            print("Square (4 s), then circle (4 s). Press Ctrl+Shift+K to cancel.")
        t = (frame["ms"] - start) / 1000
        if p["id"] != player or frame["wave"] != wave:
            raise RuntimeError("The active player or wave changed.")
        if t > 0.5 and frame["mode"] != "REMOTE":
            raise RuntimeError("The game did not confirm remote control.")
        if t >= 8:
            game.stop()
            print("\nTest complete. Returning to manual control.")
            return
        game.move(*direction(t))
        print(f"\r{t:4.1f}s | {frame['mode']} | P1 ({p['x']:.0f}, {p['y']:.0f})   ", end="", flush=True)


if __name__ == "__main__":
    try:
        with connect() as game:
            run(game)
    except KeyboardInterrupt:
        print("\nCancelled.")
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(error_message(exc))
