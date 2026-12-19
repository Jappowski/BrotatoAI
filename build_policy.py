"""Shared contextual bandit for upgrades, loot and shopping."""
import json
import math
import random
import threading

from weapon_math import build_inputs, forecast, measured


def slot_limit(state):
    return int(state["stats"].get("weapon_slot") or 6)


def plan_merges(state):
    """Only allow a merge paired with a specific funded, beneficial refill."""
    from adaptive import simulate
    for offer in state["offers"]:
        if offer["action"] != "combine":
            continue
        enabled = offer.get("available", True)
        offer["available"] = False
        if (not enabled or len(state["loadout"]) != slot_limit(state)
                or not offer.get("weapon") or state["weapons"].count(offer["id"]) < 2):
            continue
        best = 0.
        merged_gain = simulate(state, [offer])[0]
        for index, buy in enumerate(state["offers"]):
            if (buy["action"] != "buy" or not buy.get("weapon") or not buy.get("refill_ok")
                    or "shop_slot" not in buy or not 0 <= buy["price"] <= state["wallet"]):
                continue
            ranged = buy["weapon"]["ranged"]
            cap = state["stats"].get("max_ranged_weapons" if ranged else "max_melee_weapons")
            equipped = sum(w["ranged"] == ranged for w in state["loadout"])
            released = int(offer["weapon"]["ranged"] == ranged)
            if cap is not None and equipped - released + 1 > cap:
                continue
            gain, _ = simulate(state, [offer, buy])
            # Both the refill and the complete transaction must justify their cost.
            marginal = gain - merged_gain
            threshold = .03 + .05*buy["price"]/max(1, state["wallet"])
            if marginal < threshold or gain-threshold <= best:
                continue
            best = gain-threshold
            offer.update(available=True, refill=buy, refill_index=index, price=buy["price"])


def trade_options(state):
    """Keep the original button indices, then append affordable two-step trades."""
    offers = state["offers"]
    purchases = [o for o in offers if o["action"] == "buy" and o.get("weapon")]
    trades = []
    for i, sale in enumerate(offers):
        if sale["action"] != "sell" or not sale.get("available", True):
            continue
        slot = sale["slot"]
        if len(state["loadout"]) <= 1 or not 0 <= slot < len(state["loadout"]) or state["loadout"][slot]["id"] != sale["id"]:
            sale["available"] = False
            continue
        for buy in purchases:
            cost = buy["price"] - sale["refund"]
            if cost > state["wallet"] or buy["id"] == sale["id"]:
                continue
            # If we already have both space and money, buying preserves the existing weapon.
            if buy["price"] <= state["wallet"] and len(state["loadout"]) < slot_limit(state):
                continue
            trades.append(dict(buy, action="replace", available=True, slot=slot, sold=sale["id"],
                               refund=sale["refund"], cost=buy["price"], price=cost, sale_index=i))
    return offers + trades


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
        vector[f"{name}/remaining"] = state.get("horizon", 1.)
    if offer["action"] == "reroll":
        vector["reroll/count"] = state.get("rerolls", 0)
    if offer["action"] in ("replace", "sell"):
        old = state["loadout"][offer["slot"]]
        vector[f"{name}/remove/{old['id']}"] = 1.0
        vector["trade/refund"] = math.tanh(offer["refund"] / 25)
        vector["trade/lost_dps"] = math.tanh((measured(old) or 0) / 30)
    if offer["action"] in ("lock", "unlock"):
        card = next((o for o in state["offers"] if o["action"] == "buy" and o.get("shop_slot") == offer["shop_slot"]), None)
        if card:
            for tag in card.get("sets", ()):
                vector[f"{name}/set/{tag}"] = state.get("sets", {}).get(tag, 0) / 6
            for key, value in card["effects"].items():
                vector[f"{name}/effect/{key}"] = math.tanh(value / 5)
        vector[name + "/shortfall"] = math.tanh((offer["cost"] - state["wallet"]) / 25)
        vector[name + "/remaining"] = state.get("horizon", 1.)
    vector["cost"] = offer["price"] / max(1, state["wallet"])
    vector.update(build_inputs(state, offer))
    return vector


def prior(state, offer):
    if offer["action"] in ("go", "discard"):
        return 0.0
    action = offer["action"]
    if action in ("lock", "unlock"):
        desired = offer["id"] in state["weapons"] or offer["tier"] > 0
        if action == "unlock":
            return -0.15 if desired else 0.02
        return 0.13 if desired and offer["cost"] > state["wallet"] else -0.12
    if action in ("replace", "sell"):
        change = offer["forecast"]
        score = 0.35 * math.tanh((change["percent"] or 0) / 25)
        score += 0.04 * sum(change["sets"].values())
        score += 0.05 * math.tanh(change["reach"] / 200)
        return score - (0.25 if action == "sell" else 0.05 * offer["price"] / max(1, state["wallet"]))
    if offer["action"] == "combine":
        return 0.10 if offer.get("refill") else -0.15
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
    def __init__(self, folder, resume=None, frozen=False, adaptive=False, effect_aware=True):
        self.frozen = frozen
        self.lock = threading.Lock()
        self.effect_aware = effect_aware
        self.adaptive = None
        data = {}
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

        if adaptive:
            from adaptive import RunLearner
            self.adaptive = RunLearner(data.get("adaptive", {}))

    def starter(self, character, danger, gear, stats, mode):
        with self.lock:
            return self.adaptive.starter(character, danger, gear, stats, mode, self.frozen, self.effect_aware)

    def wave_result(self, worker, decisions, record, outcome, limit):
        if self.frozen:
            return
        if not self.adaptive:
            if decisions:
                self.learn(worker, decisions, record, outcome)
            return
        with self.lock:
            self.adaptive.finish(worker, decisions, record, outcome, limit)
            self.updates += len(decisions)
            if decisions:
                with self.log.open("a", encoding="utf-8") as log:
                    print(json.dumps(dict(worker=worker, decisions=decisions, outcome=outcome,
                                          result=record, updates=self.updates)), file=log)

    def save(self, checkpoint):
        with self.lock:
            tmp = checkpoint.with_suffix(".build.tmp")
            data = dict(weights=self.weights, updates=self.updates, baselines=self.baselines)
            if self.adaptive:
                data["adaptive"] = dict(net=self.adaptive.net.save(), starts=self.adaptive.starts)
            tmp.write_text(json.dumps(data))
            tmp.replace(checkpoint.with_suffix(".build.json"))

    def predict(self, vector):
        return sum(self.weights.get(key, 0) * v for key, v in vector.items())

    def choose(self, row):
        state = {k: row[k] for k in ("ms", "seq", "stats", "wallet", "weapons", "items", "offers")}
        state["loadout"] = row.get("loadout", [])
        state["bonuses"] = row.get("bonuses", {})
        state["offers"] = [o.copy() for o in row["offers"]]
        # Keep Godot button indices stable, including in the legacy reference.
        if not self.adaptive and row.get("rerolls", 0) >= 2:
            for offer in state["offers"]:
                if offer["action"] == "reroll":
                    offer["available"] = False
        for o in state["offers"]:
            if row.get("exit_loop") and o["action"] != "go":
                o["available"] = False
            if o["action"] in ("lock", "unlock"):
                if (o["shop_slot"], o["id"]) in row.get("toggled", ()) or (o["action"] == "lock" and row.get("remaining") == 1):
                    o["available"] = False
        remaining = max(1, row.get("remaining", 1))
        state.update(sets=row.get("sets", {}), rerolls=row.get("rerolls", 0), remaining=remaining,
                     horizon=min(remaining/9, 1.), needs=row.get("needs", {}), effect_aware=self.effect_aware)
        plan_merges(state)
        state["offers"] = [dict(o, forecast=forecast(state, o) if o.get("available", True) or o["action"] != "combine" else None)
                           for o in trade_options(state)]
        if self.adaptive:
            from adaptive import evaluate, rank
            state["previous_price"] = row.get("previous_price")
            evaluate(state)
        with self.lock:
            scores = []
            for offer in state["offers"]:
                if not offer.get("available", True):
                    scores.append(None)
                    continue
                learned = self.predict(features(state, offer))
                offer["legacy"] = learned
                scores.append(prior(state, offer) + .18*math.tanh(learned))
            if self.adaptive:
                scores = [rank(state, o, score, self.adaptive.net) if score is not None else None
                          for o, score in zip(state["offers"], scores)]
            explore = not self.frozen and random.random() < 0.15
            legal = [i for i, o in enumerate(state["offers"]) if o.get("available", True)]
            best = max(scores[i] for i in legal)
            candidates = [i for i in legal if explore or scores[i] == best]
            if explore:
                # A full inventory creates many swap pairs. Sample the action family first.
                family = random.choice(sorted({state["offers"][i]["action"] for i in candidates}))
                candidates = [i for i in candidates if state["offers"][i]["action"] == family]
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
                       if not s.get("failed") and sum(o.get("available", True) for o in s["offers"]) >= 2]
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
