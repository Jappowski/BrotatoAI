"""Weapon inputs and direct-hit estimates. No game state is modified."""
import math
from collections import Counter

SLOTS = 6
SCALES = ("stat_melee_damage", "stat_ranged_damage", "stat_elemental_damage", "stat_engineering")
SLOT_WIDTH = 16 + len(SCALES)
ARMED = 391 + SLOT_WIDTH * SLOTS


def dps(s):
    """Expected direct damage per second if all projectiles connect once."""
    crit = min(1, max(0, s["crit"]))
    return s["damage"] * s["shots"] * (1 + crit * (s["multiplier"] - 1)) / max(0.001, s["interval"])


def measured(w):
    return w["dealt"] / w["elapsed"] if w.get("elapsed", 0) > 0 else None


def inputs(loadout):
    result = []
    for w in loadout[:SLOTS]:
        s = w["current"]
        result.extend([1, 1 if w["ranged"] else -1, (w["tier"] + 1) / 4,
                       s["range"] / 1200, s["min_range"] / 1200, math.tanh(s["damage"] / 50),
                       math.tanh(s["interval"]), s["crit"], s["multiplier"] / 5,
                       s["shots"] / 10, s["piercing"] / 5, s["bounce"] / 5, s["accuracy"],
                       s.get("projectile_speed", 0) / 5000, math.tanh(dps(s) / 100),
                       math.tanh((measured(w) or 0) / 50)])
        result.extend(math.tanh(s["scaling"].get(k, 0)) for k in SCALES)
    return result + [0.0] * (SLOTS * SLOT_WIDTH - len(result))


def adjusted(w, stats, effects):
    """First-order estimate around the game's current values, before integer rounding."""
    s = w["current"]
    def ratio(key):
        before = stats.get(key) or 0
        return max(0.01, 100 + before + effects.get(key, 0)) / max(1, 100 + before)

    flat = sum(effects.get(key, 0) * weight for key, weight in s["scaling"].items())
    hit = s["damage"] + flat * (1 + (stats.get("stat_percent_damage") or 0) / 100)
    return dict(s, damage=max(0, hit * ratio("stat_percent_damage")),
                interval=s["interval"] / ratio("stat_attack_speed"),
                range=max(0, s["range"] + effects.get("stat_range", 0) * (1 if w["ranged"] else 0.5)),
                crit=s["crit"] + effects.get("stat_crit_chance", 0) / 100)


def synergy_change(state, before, after):
    """Compare cumulative numeric set bonuses at the two equipped counts."""
    old, new = (Counter(tag for w in gear for tag in w.get("sets", ())) for gear in (before, after))
    effects, counts = Counter(), {}
    for tag in sorted(old.keys() | new.keys()):
        if old[tag] == new[tag]:
            continue
        counts[tag] = new[tag] - old[tag]
        table = state.get("bonuses", {}).get(tag)
        if table:
            effects.subtract(table[min(old[tag], len(table)-1)])
            effects.update(table[min(new[tag], len(table)-1)])
    return counts, {k: v for k, v in effects.items() if v}


def forecast(state, offer):
    """Estimate the change to total direct DPS and longest attack range."""
    weapons = list(state.get("loadout", ()))
    if not weapons or offer["action"] in ("discard", "go", "reroll", "lock", "unlock"):
        return None
    base = [w["current"] for w in weapons]
    candidate = offer.get("weapon")
    removing = offer["action"] in ("sell", "replace")
    if removing:
        slot = offer["slot"]
        if len(weapons) <= 1 or not 0 <= slot < len(weapons):
            return None
        weapons.pop(slot)
    if offer["action"] == "combine":
        if not candidate:
            return None
        for _ in range(2):
            pos = next((i for i, w in enumerate(weapons) if w["id"] == offer["id"]), None)
            if pos is None:
                return None
            weapons.pop(pos)
    effects = Counter() if candidate else Counter(offer["effects"])
    if not candidate and not effects and not removing:
        return None
    if candidate:
        weapons.append(candidate)
    if offer.get("refill"):
        weapons.append(offer["refill"]["weapon"])
    counts, bonuses = synergy_change(state, state["loadout"], weapons)
    effects.update(bonuses)
    after = [adjusted(w, state["stats"], effects) for w in weapons]
    before_dps = sum(map(dps, base))
    delta = sum(map(dps, after)) - before_dps
    return dict(dps=delta, sets=counts, bonuses=bonuses, percent=100 * delta / before_dps if before_dps else None,
                reach=max(s["range"] for s in after) - max(s["range"] for s in base))


def build_inputs(state, offer):
    out = {}
    change = offer.get("forecast")
    if change:
        out["delta/dps"] = math.tanh(change["dps"] / 30)
        out["delta/reach"] = math.tanh(change["reach"] / 200)
        out["delta/relative"] = math.tanh((change["percent"] or 0) / 50)
        for key, value in change.get("bonuses", {}).items():
            out["set_change/" + key] = math.tanh(value / 10)
        for tag, count in change.get("sets", {}).items():
            out["set_count/" + tag] = count
    for group, weapons in (("gear", state.get("loadout", ())),
                           ("candidate", [offer["weapon"]] if "weapon" in offer else [])):
        for w in weapons:
            s = w["current"]
            prefix = group + "/" + offer["action"] + "/"
            for key, value in (("range", s["range"]/800), ("direct", dps(s)/100),
                               ("observed", (measured(w) or 0)/50), ("interval", s["interval"]),
                               ("ranged", int(w["ranged"])), ("crit", s["crit"]),
                               ("pierce", s["piercing"]/3), ("bounce", s["bounce"]/3)):
                out[prefix+key] = out.get(prefix+key, 0) + math.tanh(value) / len(weapons)
            for key, factor in s["scaling"].items():
                name = prefix + key
                out[name] = out.get(name, 0) + math.tanh(factor) / len(weapons)
    return out
