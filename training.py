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


def replacement_button(row, choice):
    """Match the original shop card after recycling. Never substitute a different offer."""
    for i, item in enumerate(row.get("offers", ())):
        if (item["action"] == "buy" and item.get("available", True)
                and item.get("shop_slot") == choice["shop_slot"]
                and item["id"] == choice["id"] and item["price"] == choice["cost"]
                and item["price"] <= row["wallet"]):
            return i
    return None


class RefreshMovement(RuntimeError):
    """The dashboard must infer a new action from the refreshed frame."""


class Episodes:
    def __init__(self, game, speed=1, job=None):
        self.job = job or {}
        self.decisions = []
        self.refreshes = 0
        self.repeats = 0
        self.practice = False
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
            row = self.advance(old)
            self.wave_start = self.equipment(row)
            return row
        focus = self.job.get("practice_from", 0)
        repeat = (focus and not self.job.get("variant") and outcome(old) == "death"
                  and old["wave"] >= focus and self.repeats < 2)
        kit = ""
        self.practice = bool(repeat)
        self.repeats = self.repeats + 1 if repeat else 0
        if self.job:
            self.job["repeats"] = self.repeats
            self.job.update(needs={}, recent=(), shop=())
        if repeat:
            kit = f"REPEAT|{old['arena_id']}\n"
        elif self.job.get("starter_mode"):
            if old.get("starters") and not hasattr(self, "starters"):
                self.starters = old["starters"]
                self.initial_stats = old["stats"]
            character, default, danger = self.job["setup"]
            choice = default
            if self.job["starter_mode"] != "Fixed":
                choice = self.job["policy"].starter(character, danger, self.starters,
                                                    self.initial_stats, self.job["starter_mode"])
            self.setup = character, choice, danger
            self.job["starter"] = choice
            kit = f"KIT|{old['arena_id']}|{choice}\n"
        self.game.client.sendall(f"{kit}RESET|{old['arena_id']}|{old['ms']}\n".encode("ascii"))
        deadline = time.monotonic() + 10
        for row in self.stream:
            if not row.get("training") or time.monotonic() > deadline:
                raise RuntimeError(row.get("training_error") or "Reset timed out or was cancelled.")
            if row["arena_id"] != old["arena_id"] and row["control_ready"] and not row["reset_pending"]:
                if row["wave"] != (old["wave"] if repeat else 1) or self.setup != tuple(row.get(k) for k in ("character", "weapon", "difficulty")):
                    raise RuntimeError("Loadout or difficulty changed. Training stopped.")
                current = self.equipment(row)
                if repeat and current != self.wave_start:
                    raise RuntimeError("Practice restore changed the wave's starting inventory.")
                self.wave_start = current
                self.frame = row
                return row
        raise ConnectionError("No new arena received.")

    @staticmethod
    def equipment(row):
        return (sorted(row.get("weapons", ())), sorted(row.get("items", ())))

    def advance(self, old):
        deadline = time.monotonic() + 27
        pending = None
        self.job["shop"] = ()
        toggled = set()
        visited = {}
        last_price = None
        for row in self.stream:
            if not row.get("training") or time.monotonic() > deadline:
                raise RuntimeError(row.get("training_error") or "Upgrade or shop transition timed out.")
            if pending and row.get("picked_seq") == pending["seq"]:
                pick = pending["offers"][pending["index"]]
                if pick["action"] == "combine":
                    refill = pick["refill"]
                    expected = list(pending["weapons"])
                    expected.remove(pick["id"])
                    expected.remove(pick["id"])
                    expected.append(pick["weapon"]["id"])
                    if pending.get("merged"):
                        expected.append(refill["id"])
                        if sorted(row["weapons"]) != sorted(expected):
                            pending["failed"] = "Merged only. Refill not confirmed."
                    elif sorted(row["weapons"]) != sorted(expected):
                        pending["failed"] = "Merge not confirmed."
                    elif not row.get("offers"):
                        continue
                    else:
                        target = replacement_button(row, dict(refill, cost=refill["price"]))
                        if target is not None:
                            pending.update(merged=True, seq=row["seq"], ms=row["ms"])
                            self.game.client.sendall(f"PICK|{row['seq']}|{target}\n".encode("ascii"))
                            continue
                        pending["failed"] = "Merged only. Refill changed or unavailable."
                elif pick["action"] in ("replace", "sell") and not pending.get("sold"):
                    expected = list(pending["weapons"])
                    expected.pop(pick["slot"])
                    if sorted(row["weapons"]) != sorted(expected):
                        raise RuntimeError("Weapon sale was not confirmed by the game.")
                    if pick["action"] == "replace":
                        if not row.get("offers"):
                            continue
                        target = replacement_button(row, pick)
                        if target is not None:
                            pending.update(sold=True, seq=row["seq"], ms=row["ms"])
                            self.game.client.sendall(f"PICK|{row['seq']}|{target}\n".encode("ascii"))
                            continue
                        pending["failed"] = "Sold only. Offer changed or no longer affordable."
                elif pick["action"] == "replace":
                    expected = list(pending["weapons"])
                    expected.pop(pick["slot"])
                    expected.append(pick["id"])
                    if sorted(row["weapons"]) != sorted(expected):
                        pending["failed"] = "Sold only. Purchase not confirmed."
                elif pick["action"] in ("lock", "unlock"):
                    toggled.add((pick["shop_slot"], pick["id"]))
                pending["arena"] = old["arena_id"]
                pending["after"] = row.get("wallet")
                self.decisions.append(pending)
                deadline = time.monotonic() + 27
                if pick["action"] == "reroll":
                    last_price = pick["price"]
                self.job["shop"] = tuple(self.decisions)
                if pick["action"] != "go":
                    name = f"{pick['sold']} -> {pick['id']}" if "sold" in pick else pick["id"]
                    if pick.get("refill"):
                        name += " + " + pick["refill"]["id"]
                    balance = pending["after"] - pending["wallet"]
                    label = pending.get("failed") or f"{pick['action'].title()}  {name}  ({balance:+g})"
                    self.job["recent"] = (*self.job.get("recent", ())[-9:], label)
                pending = None
            if row["arena_id"] != old["arena_id"] and row["control_ready"]:
                if row["wave"] != old["wave"] + 1 or self.setup != tuple(
                        row.get(k) for k in ("character", "weapon", "difficulty")):
                    raise RuntimeError("Unexpected wave or loadout after shopping.")
                self.frame = row
                return row
            if any(o.get("available", True) for o in row.get("offers", ())) and (not pending or row["ms"] - pending["ms"] > 500):
                row["needs"] = self.job.get("needs", {})
                row["previous_price"] = last_price
                if any(o["action"] == "go" for o in row["offers"]):
                    signature = (row.get("wallet"), tuple(row.get("weapons", ())), tuple(row.get("items", ())),
                                 tuple((o["id"], o.get("locked")) for o in row["offers"] if o["action"] == "buy"))
                    visited[signature] = visited.get(signature, 0) + 1
                    row["exit_loop"] = visited[signature] >= 3
                row["remaining"] = self.job["waves"] - old["wave"]
                if pending and (pending.get("sold") or pending.get("merged")):
                    # An expired second command must never repeat an irreversible first action.
                    reason = "Merged only. Refill expired." if pending.get("merged") else "Sold only. Purchase expired."
                    pending.update(failed=reason, after=row["wallet"], arena=old["arena_id"])
                    self.decisions.append(pending)
                    self.job["shop"] = tuple(self.decisions)
                row["toggled"] = toggled
                pending = self.job["policy"].choose(row)
                pick = pending["offers"][pending["index"]]
                button = pick.get("sale_index", pending["index"])
                extra = f"|{pick['refill_index']}" if pick["action"] == "combine" else ""
                self.game.client.sendall(f"PICK|{row['seq']}|{button}{extra}\n".encode("ascii"))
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
        syncing = None
        skipped = 0
        for row in self.stream:
            if not row.get("training") or row["arena_id"] != prior["arena_id"]:
                raise RuntimeError(row.get("training_error") or "Training interrupted.")
            if row.get("training_error") or row.get("control_locked") or row.get("ppo_hold"):
                raise RuntimeError(row.get("training_error") or "Movement locked or held.")
            if outcome(row):
                break
            age = row["ms"] - prior["ms"]
            ready = row["control_ready"] and not row["paused"]
            confirmed = row.get("last_action_seq") == prior["seq"]
            if syncing is not None:
                if time.monotonic() - syncing >= 3:
                    raise RuntimeError(f"Movement sync timed out after {skipped} buffered frames.")
                if row.get("sync_seq") != prior["seq"]:
                    skipped += 1
                    continue
            elif confirmed and ready and row["mode"] == "AI":
                break
            if syncing is None and not confirmed and age < 300 and not row["paused"]:
                continue
            # A death or wave transition may reach telemetry after control disappears.
            # Never unpause a game or reuse the rejected command.
            if self.job.get("movement_log") and not ready and age < 900:
                continue
            detail = dict(time=time.time(), worker=self.job.get("index"), sent=prior["seq"],
                          age_ms=age, **{k: row.get(k) for k in (
                              "arena_id", "wave", "seq", "last_action_seq", "mode", "paused", "control_ready")})
            retry = (ready and row["mode"] in ("AI", "MANUAL") and self.refreshes < 3
                     and self.job.get("movement_log") is not None)
            if retry and syncing is None and "sync_seq" in row:
                # The first readable frame can still be seconds behind the game.
                # Drain the TCP backlog without sending more movement commands.
                syncing = time.monotonic()
                self.game.client.sendall(f"SYNC|{prior['arena_id']}|{prior['seq']}\n".encode("ascii"))
                skipped = 1
                continue
            if syncing is not None:
                detail.update(skipped=skipped, sync_ms=round(1000*(time.monotonic()-syncing)))
            if self.job.get("movement_log"):
                with self.job["movement_log"].open("a", encoding="utf-8") as log:
                    print(json.dumps(dict(detail, retry=retry)), file=log)
            if not retry:
                raise RuntimeError(f"Movement expired or unavailable: {detail}")
            self.refreshes += 1
            self.frame = row
            raise RefreshMovement(f"Movement expired: {detail}")
        else:
            raise ConnectionError("Lost connection during movement.")
        self.refreshes = 0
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
