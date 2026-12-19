"""Adaptive shop scoring, short purchase plans and run-level starter credit."""
from collections import Counter
import itertools
import math
import random

from weapon_effects import FIELDS, shop_inputs, utility as effect_utility
from weapon_math import adjusted, dps, synergy_change

ACTIONS = ("buy", "replace", "sell", "combine", "upgrade", "take", "discard", "reroll", "go", "lock", "unlock")


def needs(result, motion, hp):
    seconds = motion.get("decisions", 0) / (motion.get("decisions_per_game_second") or 10)
    hits = result["damage_taken"] / max(1, hp)
    return dict(defense=min(1., hits), sustain=min(1., hits/2),
                offense=max(0., 1-result["kills"]/max(1, 4*seconds)),
                economy=max(0., 1-result.get("earned", 0)/max(1, 3*seconds)),
                mobility=min(1., hits*max(0., 1-motion.get("distance", 0)/max(1, 400*seconds))))


def durability(stats):
    # Smooth proxy, not the game's exact damage or dodge formula.
    hp = max(1, stats.get("stat_max_hp") or 1)
    armor = stats.get("stat_armor") or 0
    dodge = min(60, max(0, stats.get("stat_dodge") or 0))
    return hp * math.exp(max(-1., min(1., armor*.055))) / (1-dodge/100)


def simulate(state, plan):
    gear = list(state["loadout"])
    effects = Counter()
    for offer in plan:
        if offer["action"] in ("replace", "sell"):
            gear.pop(offer["slot"])
        if offer["action"] == "combine":
            for _ in range(2):
                gear.pop(next(i for i, w in enumerate(gear) if w["id"] == offer["id"]))
        if offer.get("weapon"):
            gear.append(offer["weapon"])
        else:
            effects.update(offer.get("effects", {}))
    _, bonus = synergy_change(state, state["loadout"], gear)
    effects.update(bonus)
    stats = state["stats"]
    after = {k: (stats.get(k) or 0)+effects[k] for k in set(stats) | effects.keys()}
    before = sum(dps(w["current"]) for w in state["loadout"])
    power = sum(dps(adjusted(w, stats, effects)) for w in gear)
    offense = math.log((power+5)/(before+5))
    defense = math.log(durability(after)/durability(stats))
    sustain = (effects["stat_hp_regeneration"] + effects["stat_lifesteal"])/25
    economy = (effects["stat_harvesting"]*min(9, state["remaining"]) + effects["stat_luck"])/100
    mobility = effects["stat_speed"]/100
    need = state["needs"]
    utility = sum(v*(1+need.get(k, 0)) for k, v in zip(
        ("offense", "defense", "sustain", "economy", "mobility"),
        (offense, defense, sustain, economy, mobility)))
    if state.get("effect_aware"):
        utility += (sum(effect_utility(w, after) for w in gear)
                    - sum(effect_utility(w, stats) for w in state["loadout"]))
    return math.tanh(utility), math.tanh(defense)


def evaluate(state):
    wallet = state["wallet"]
    buys = []
    for i, offer in enumerate(state["offers"]):
        if not offer.get("available", True):
            continue
        action = offer["action"]
        if action == "reroll":
            price = offer["price"]
            previous = state.get("previous_price")
            offer["next_price"] = price + (max(0, price-previous) if previous is not None else 2)
        gain, defense = (0., 0.)
        if action in ("buy", "upgrade", "take", "sell", "replace", "combine"):
            if action != "combine" or offer.get("weapon") and state["weapons"].count(offer["id"]) >= 2:
                gain, defense = simulate(state, [offer, offer["refill"]] if "refill" in offer else [offer])
        offer.update(gain=gain, defense=defense, plan=0.)
        if action == "buy" and gain > 0:
            buys.append(i)
    # Replan after every confirmed action. Never assume a reroll's unseen cards.
    for length in (2, 3, 4):
        for ids in itertools.combinations(buys, length):
            cards = [state["offers"][i] for i in ids]
            if sum(o["price"] for o in cards) > wallet:
                continue
            if len(state["weapons"])+sum(bool(o.get("weapon")) for o in cards) > (state["stats"].get("weapon_slot") or 6):
                continue
            gain, _ = simulate(state, cards)
            for o in cards:
                if gain-o["gain"] > o["plan"]:
                    o.update(plan=gain-o["gain"], bundle=[c["id"] for c in cards])
    # Estimate the value of preserving cash against the best affordable improvement.
    state["best_buy"] = max([0.] + [
        o["gain"] + .88*o["plan"] - .10*o["price"]/max(1, wallet)
        for o in state["offers"] if o.get("available", True) and o["action"] in ("buy", "combine", "replace")])


def vector(s, o):
    budget = max(1, s["wallet"])
    stats = s["stats"]
    return [float(o["action"] == a) for a in ACTIONS] + [
        o["gain"], o["defense"], o["plan"], s["best_buy"],
        math.tanh(o["price"]/budget), math.tanh(o.get("next_price", 0)/budget),
        math.tanh(s["rerolls"]/3), math.tanh(budget/100), min(s["remaining"], 9)/10,
        len(s["weapons"])/6, math.tanh(durability(stats)/40),
        math.tanh(sum(dps(w["current"]) for w in s["loadout"])/100),
        math.tanh((o.get("forecast") or {}).get("reach", 0)/200),
        math.tanh(sum(w["current"]["piercing"] for w in s["loadout"])/6),
        *[s["needs"].get(k, 0) for k in ("defense","offense","sustain","economy","mobility")]] + shop_inputs(s, o)


class ValueNet:
    """Small tanh network predicting discounted outcomes of state/action pairs."""
    def __init__(self, data=None):
        import numpy as np
        self.np = np
        old_width = len(ACTIONS)+19
        width = old_width + 2*len(FIELDS)
        if data:
            self.w, self.v = [np.asarray(x, dtype=float) for x in data]
            if self.w.shape == (16, old_width):
                self.w = np.pad(self.w, ((0, 0), (0, width-old_width)))
            if self.w.shape != (16, width) or self.v.shape != (16,):
                raise ValueError("Incompatible shop network.")
        else:
            self.w = np.random.default_rng(42).normal(0, .18, (16, width))
            self.v = np.zeros(16)

    def save(self):
        return [self.w.tolist(), self.v.tolist()]

    def predict(self, x):
        return float(self.v @ self.np.tanh(self.w @ x))

    def train(self, batches):
        if not batches:
            return
        np = self.np
        x, y = map(np.asarray, zip(*batches))
        h = np.tanh(x @ self.w.T)
        err = np.clip(y-h @ self.v, -1, 1) * (.04/len(y))
        self.w += ((err[:, None]*self.v)*(1-h*h)).T @ x
        self.v += err @ h


def rank(state, offer, legacy, net):
    x = vector(state, offer)
    offer["value"] = net.predict(x)
    cost = max(0, offer["price"])/max(1, state["wallet"])
    utility = offer["gain"] + .88*offer["plan"]
    if offer["action"] == "reroll":
        utility -= .6*state["best_buy"] + .12*offer["next_price"]/max(1, state["wallet"])
    if offer["action"] in ("lock", "unlock"):
        utility += .04 if offer["action"] == "lock" and state["remaining"] > 1 else 0
    if offer["action"] == "go":
        utility -= state["best_buy"] * (.5 if state["remaining"] > 1 else 1.)
    return .35*math.tanh(legacy) + .25*math.tanh(offer["value"]) + utility - .1*cost


def credit(decisions):
    examples = []
    for i, s in enumerate(decisions):
        o = s["offers"][s["index"]]
        if s.get("failed") or "gain" not in o:
            continue
        impact = o["gain"]
        if o["action"] == "reroll" and i+1 < len(decisions):
            impact = decisions[i+1]["best_buy"] - s["best_buy"]
        elif o["action"] == "go":
            impact = -s["best_buy"] * (.5 if s["remaining"] > 1 else 1.)
        cost = max(0, s["wallet"]-(s.get("after") if s.get("after") is not None else s["wallet"]))
        examples.append((vector(s, o), math.tanh(impact-cost/max(1, s["wallet"])*.15)))
    return examples


class RunLearner:
    def __init__(self, data):
        self.net = ValueNet(data.get("net"))
        self.starts = data.get("starts", {})
        self.pending = {}
        self.returns = {}

    def starter(self, character, danger, gear, stats, mode, frozen, effect_aware=True):
        if mode == "Random":
            return random.choice(gear)["id"]
        def score(w):
            key = f"{character}/{danger}/{w['id']}"
            n, mean = self.starts.get(key, (0, 0))
            current = w["current"]
            synergy = sum(scale*(stats.get(stat) or 0) for stat, scale in current["scaling"].items())
            prior = .15*math.tanh(dps(current)/20)+.1*math.tanh(synergy/5)+.05*math.tanh(current["range"]/500)
            prior += .03*math.tanh((current["piercing"]+current["bounce"]+len(w.get("effects", {})))/3)
            if effect_aware:
                prior += effect_utility(w, stats)
            return mean + prior/(1+n) + (0 if frozen else .45/math.sqrt(1+n))
        if not frozen and random.random() < .18:
            return random.choice(gear)["id"]
        return max(gear, key=score)["id"]

    def finish(self, worker, decisions, result, outcome, limit):
        wave = result["wave"]
        if wave == 1:
            self.pending[worker] = []
            self.returns[worker] = []
        cleared = outcome == "cleared"
        score = math.tanh((result["earned"] + .4*result["kills"] + 10*result["trees_destroyed"]
                           - 5*result["damage_taken"])/100)
        value = (.55 if cleared else -.65) + .25*score
        self.returns.setdefault(worker, []).append(value)
        history = self.pending.setdefault(worker, [])
        history.append((wave, credit(decisions)))
        batch = []
        for origin, examples in history:
            for x, impact in examples:
                batch.append((x, .22*impact + .78*value*.7**(wave-origin)))
        self.net.train(batch)
        if cleared and wave < limit:
            return
        final = (wave-1+int(cleared))/limit + .15*sum(self.returns.pop(worker))/limit + .25*cleared
        self.net.train([(x, .2*impact+.8*(final-.5)) for _, examples in history for x, impact in examples])
        self.pending.pop(worker)
        key = f"{result['character']}/{result['difficulty']}/{result['weapon']}"
        n, mean = self.starts.get(key, (0, 0))
        self.starts[key] = [n+1, mean+(final-mean)/(n+1)]
