"""Shared contextual bandit for upgrades, loot and shopping."""
import json
import math
import random
import threading

from weapon_math import build_inputs, forecast


def features(state, offer):
    """Interact each action with the stats and equipment known before taking it."""
    name = offer["action"] + "/" + offer["id"]
    vector = {name: 1.0, "action/" + offer["action"]: 0.5}
    for key, value in state["stats"].items():
        if value:
            vector[f"{name}/{key}"] = math.tanh(value / 10) * 0.35
    for item in state["weapons"] + state["items"]:
        vector[f"{name}/with/{item}"] = 0.35
    if offer["action"] not in ("discard", "go"):
        for key, value in offer["effects"].items():
            vector["effect/" + key] = math.tanh(value / 4)
    if offer["action"] == "buy" and offer["id"].startswith("weapon_"):
        for tag in offer.get("sets", []):
            count = state.get("sets", {}).get(tag, 0)
            vector[f"set/{tag}/{count}"] = 0.6
            vector["matching_set"] = max(vector.get("matching_set", 0), count / 6)
    if offer["action"] in ("combine", "reroll", "go", "buy"):
        vector[f"{name}/slots"] = len(state["weapons"]) / 6
        vector[f"{name}/remaining"] = state.get("remaining", 1) / 5
    if offer["action"] == "reroll":
        vector["reroll/count"] = state.get("rerolls", 0)
    vector["cost"] = offer["price"] / max(1, state["wallet"])
    vector.update(build_inputs(state, offer))
    return vector


def prior(state, offer):
    if offer["action"] in ("go", "discard"):
        return 0.0
    if offer["action"] == "combine":
        return 0.22 if len(state["weapons"]) >= 6 else -0.15
    if offer["action"] == "reroll":
        return 0.08 - 0.4 * offer["price"] / max(1, state["wallet"]) - 0.04 * state.get("rerolls", 0)
    change = offer.get("forecast")
    score = 0.07 + 0.04 * offer.get("tier", 0)
    if change:
        score += 0.12 * math.tanh((change["percent"] or 0) / 25)
    if offer["id"].startswith("weapon_"):
        score += 0.24 if len(state["weapons"]) < 6 else 0
        matches = max((state.get("sets", {}).get(tag, 0) for tag in offer.get("sets", [])), default=0)
        score += 0.025 * min(matches, 5)
        score += 0.1 if offer["id"] in state["weapons"] else 0
    for key in ("stat_armor", "stat_attack_speed", "stat_percent_damage", "stat_max_hp"):
        score += 0.1 * math.tanh(offer["effects"].get(key, 0) / 3)
    return score - 0.06 * offer["price"] / max(1, state["wallet"])


class BuildPolicy:
    def __init__(self, folder, resume=None, frozen=False):
        self.frozen = frozen
        self.lock = threading.Lock()
        self.log = folder / "choices.jsonl"
        self.weights = {}
        self.updates = 0
        self.baselines = {}
        self.history = {}
        if resume:
            path = resume.with_suffix(".build.json")
            if path.exists():
                data = json.loads(path.read_text())
                self.weights = data["weights"]
                self.updates = data["updates"]
                self.baselines = data.get("baselines", {})

    def save(self, checkpoint):
        with self.lock:
            tmp = checkpoint.with_suffix(".build.tmp")
            tmp.write_text(json.dumps(dict(weights=self.weights, updates=self.updates, baselines=self.baselines)))
            tmp.replace(checkpoint.with_suffix(".build.json"))

    def predict(self, vector):
        return sum(self.weights.get(key, 0) * v for key, v in vector.items())

    def choose(self, row):
        state = {k: row[k] for k in ("ms", "seq", "stats", "wallet", "weapons", "items", "offers")}
        state["loadout"] = row.get("loadout", [])
        state["offers"] = [dict(o, forecast=forecast(state, o)) for o in row["offers"]]
        state.update(sets=row.get("sets", {}), rerolls=row.get("rerolls", 0), remaining=row.get("remaining", 1))
        with self.lock:
            scores = [prior(state, o) + self.predict(features(state, o)) for o in state["offers"]]
            explore = not self.frozen and random.random() < 0.15
            legal = [i for i, o in enumerate(state["offers"]) if o.get("available", True)]
            best = max(scores[i] for i in legal)
            candidates = [i for i in legal if explore or scores[i] == best]
            state.update(index=candidates[0] if self.frozen else random.choice(candidates), explore=explore, scores=scores)
        return state

    def learn(self, worker, decisions, result, outcome):
        if self.frozen:
            return
        # Use the confirmed wallet before the next wave, excluding shopping costs.
        earned = result["gold"] - decisions[-1]["wallet"]
        key = "/".join(str(result[k]) for k in ("character", "weapon", "difficulty", "wave"))
        score = earned + 0.4 * result["kills"] + 10 * result["trees_destroyed"] - 5 * result["damage_taken"]
        with self.lock:
            # Compare clears with recent clears of the same wave and starting setup.
            target = -1.0
            if outcome == "cleared":
                baseline = self.baselines.get(key, score)
                target = math.tanh((score - baseline + 5) / 35)
                self.baselines[key] = baseline + 0.1 * (score - baseline)
            # Revisit choices for up to two later waves, keeping runs and arenas separate.
            wave = result["wave"]
            previous = self.history.get(worker, [])
            if wave == 2 or not previous or previous[0][0] != wave - 1:
                previous = []
            vectors = [features(s, s["offers"][s["index"]]) for s in decisions
                       if sum(o.get("available", True) for o in s["offers"]) >= 2]
            history = [(wave, vectors), *previous[:2]]
            for origin, bucket in history:
                rate = 0.25 * 0.55 ** (wave - origin)
                for vector in bucket:
                    error = target - self.predict(vector)
                    scale = rate * error / sum(v*v for v in vector.values())
                    for feature, value in vector.items():
                        self.weights[feature] = self.weights.get(feature, 0) + scale * value
                    self.updates += 1
            self.history[worker] = history if outcome == "cleared" else []
            with self.log.open("a", encoding="utf-8") as log:
                print(json.dumps(dict(worker=worker, decisions=decisions, outcome=outcome,
                                      result=result, target=target, updates=self.updates)), file=log)
