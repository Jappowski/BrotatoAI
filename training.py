"""Wave episodes over the live TCP connection. No dependencies for baseline runs."""
import argparse
import json
import math
import time
from datetime import datetime
from pathlib import Path

from bot import choose
from control import connect
from receiver import error_message


def outcome(frame):
    if frame.get("run_lost") or frame.get("deaths"):
        return "death"
    if frame.get("wave_ended"):
        return "cleared"
    return None


def reward(before, after):
    trees = max(0, after.get("trees_destroyed", 0) - before.get("trees_destroyed", 0))
    gain = after["gold"] - before["gold"]
    hits = after["damage_taken"] - before["damage_taken"]
    kills = after["kills"] - before["kills"]
    elapsed = max(0, (before.get("time_left") or 0) - (after.get("time_left") or 0))
    bonus = {"death": -10, "cleared": 10}.get(outcome(after), 0)
    return 0.1 * min(elapsed, 1) + 2.5 * trees + 0.25 * gain + 0.1 * kills - hits + bonus


class Episodes:
    def __init__(self, game, speed=1, job=None):
        self.job = job or {}
        self.decisions = []
        if not 1 <= speed <= 10:
            raise ValueError("Speed must be between 1 and 10.")
        self.game = game
        self.stream = game.states()
        self.speed = speed
        self.frame = None
        self.setup = None

    def reset(self):
        old = self.frame
        if old is None:
            if not getattr(self.game, "dashboard", False):
                print("Use a dedicated profile. Start a solo first wave with your chosen loadout.")
                print("Ctrl+Shift+T authorizes repeated restarts of this run. Normal game saves apply.")
            for old in self.stream:
                if "training" not in old:
                    raise RuntimeError("Update the mod and restart Brotato.")
                if old.get("training_error"):
                    raise RuntimeError(old["training_error"])
                if old["training"] and old["control_ready"]:
                    break
        limit = self.job.get("waves", 1)
        if not old["training"] or old["wave"] not in range(1, limit + 1):
            raise RuntimeError("First-wave training is not armed.")
        setup = tuple(old.get(k) for k in ("character", "weapon", "difficulty"))
        if self.setup is None:
            self.setup = setup
        if outcome(old) == "cleared" and old["wave"] < limit:
            return self.advance(old)
        self.game.client.sendall(f"RESET|{old['arena_id']}|{old['ms']}\n".encode("ascii"))
        deadline = time.monotonic() + 10
        for row in self.stream:
            if not row.get("training") or time.monotonic() > deadline:
                raise RuntimeError(row.get("training_error") or "Reset timed out or was cancelled.")
            if row["arena_id"] != old["arena_id"] and row["control_ready"] and not row["reset_pending"]:
                if row["wave"] != 1 or self.setup != tuple(row.get(k) for k in ("character", "weapon", "difficulty")):
                    raise RuntimeError("Loadout or difficulty changed. Training stopped.")
                self.frame = row
                return row
        raise ConnectionError("No new arena received.")

    def advance(self, old):
        deadline = time.monotonic() + 27
        pending = None
        self.job["shop"] = ()
        for row in self.stream:
            if not row.get("training") or time.monotonic() > deadline:
                raise RuntimeError(row.get("training_error") or "Upgrade or shop transition timed out.")
            if pending and row.get("picked_seq") == pending["seq"]:
                pending["arena"] = old["arena_id"]
                pending["after"] = row.get("wallet")
                self.decisions.append(pending)
                self.job["shop"] = tuple(self.decisions)
                pick = pending["offers"][pending["index"]]
                if pick["action"] != "go":
                    label = f"{pick['action'].title()}  {pick['id']}  ({pick['price']})"
                    self.job["recent"] = (*self.job.get("recent", ())[-9:], label)
                pending = None
            if row["arena_id"] != old["arena_id"] and row["control_ready"]:
                if row["wave"] != old["wave"] + 1 or self.setup != tuple(
                        row.get(k) for k in ("character", "weapon", "difficulty")):
                    raise RuntimeError("Unexpected wave or loadout after shopping.")
                self.frame = row
                return row
            if any(o.get("available", True) for o in row.get("offers", ())) and (not pending or row["ms"] - pending["ms"] > 500):
                if len(self.decisions) >= 24:
                    raise RuntimeError("Too many choices between waves.")
                row["remaining"] = self.job["waves"] - old["wave"]
                pending = self.job["policy"].choose(row)
                self.game.client.sendall(f"PICK|{row['seq']}|{pending['index']}\n".encode("ascii"))
        raise ConnectionError("Lost connection between waves.")

    def hold(self, enabled, allow_terminal=False):
        prior = self.frame
        arena = prior["arena_id"]
        command = f"HOLD|{arena}|{prior['ms']}" if enabled else f"CONTINUE|{arena}"
        self.game.client.sendall((command + "\n").encode("ascii"))
        deadline = time.monotonic() + 2
        for row in self.stream:
            if enabled and allow_terminal and row.get("training") and row["arena_id"] == arena and outcome(row):
                self.frame = row
                return row
            if not row.get("training") or row["arena_id"] != arena or outcome(row):
                raise RuntimeError("Training interrupted while synchronizing PPO.")
            if row.get("ppo_hold") == enabled and (enabled or row["control_ready"]):
                self.frame = row
                return row
            if time.monotonic() >= deadline:
                raise RuntimeError("Game did not acknowledge PPO synchronization.")

    def step(self, action):
        prior = self.frame
        if not prior or outcome(prior):
            raise RuntimeError("Call reset before stepping.")
        x, y = action
        if not all(math.isfinite(v) and abs(v) <= 1 for v in (x, y)):
            raise ValueError("Invalid movement vector.")
        line = f"{prior['seq']}|AI|{x:.7f}|{y:.7f}|{self.speed:.3f}\n"
        self.game.client.sendall(line.encode("ascii"))
        for row in self.stream:
            if not row.get("training") or row["arena_id"] != prior["arena_id"]:
                raise RuntimeError(row.get("training_error") or "Training interrupted.")
            if outcome(row) or row.get("last_action_seq") == prior["seq"]:
                break
            if row["ms"] - prior["ms"] >= 300 or row["paused"]:
                raise RuntimeError("Movement expired or the game paused. Training stopped.")
        if not outcome(row) and (not row["control_ready"] or row["mode"] != "AI"):
            raise RuntimeError("Game paused, player unavailable or movement unconfirmed.")
        self.frame = row
        return row, reward(prior, row), outcome(row)


def baseline(count, speed):
    if count < 1:
        raise ValueError("Choose at least one episode.")
    path = Path("runs") / datetime.now().strftime("wave1-%Y%m%d-%H%M%S.jsonl")
    path.parent.mkdir(exist_ok=True)
    with connect("AI") as game, path.open("x", encoding="utf-8") as log:
        env = Episodes(game, speed)
        print(f"Results: {path.resolve()}")
        for index in range(1, count+1):
            row = env.reset()
            print(f"Episode {index}/{count} | {env.setup} | {speed:g}x")
            action = (0, 0)
            total = steps = 0
            started = row["ms"]
            result = None
            while not result:
                action = choose(row, action)
                row, score, result = env.step(action)
                total += score
                steps += 1
            summary = {k: row.get(k) for k in ("arena_id", "wave", "character", "weapon", "difficulty",
                                                "damage_taken", "kills", "gold", "deaths")}
            summary.update(episode=index, outcome=result, speed=speed, steps=steps,
                           elapsed_ms=row["ms"]-started, reward=round(total, 3))
            print(json.dumps(summary), file=log, flush=True)
            print(f"{result} | kills {row['kills']} | damage {row['damage_taken']} | reward {total:.2f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Repeat a solo first wave with the rule-based bot.")
    parser.add_argument("--episodes", type=int, default=3)
    parser.add_argument("--speed", type=float, default=1.0)
    args = parser.parse_args()
    try:
        baseline(args.episodes, args.speed)
    except KeyboardInterrupt:
        print("Training cancelled.")
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(error_message(exc))
