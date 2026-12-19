"""Weapon-specific signals shared by movement, shopping and starter selection."""
from math import tanh
from threats import AWARE
from weapon_math import SLOTS

FIELDS = ("life_steal", "healing", "food_heal", "slow_zone", "slow_hit",
          "burn_chance", "burn_damage", "burn_duration", "burn_spread", "fire_puddle",
          "explosion", "blast_scale", "lightning", "extra_shots", "knockback",
          "structure", "stat_growth", "stack", "crit_bounce", "crit_pierce",
          "crit_gold", "charm", "speed_modifier", "other")
MAX_WAVES = 20
ENHANCED = AWARE + SLOTS * len(FIELDS) + 2


def profile(weapon, stats):
    current = weapon["current"]
    values = dict.fromkeys(FIELDS, 0.)
    values.update(life_steal=current.get("lifesteal", 0), healing=float(current.get("is_healing") or 0),
                  knockback=tanh(current.get("knockback", 0)/10),
                  speed_modifier=tanh(current.get("speed_modifier", 0)))
    for effect in weapon.get("specials", ()):
        key = (effect.get("key") or "").lower()
        kind = effect.get("kind", "")
        amount = effect.get("value") or 0
        burn = effect.get("burn")
        if burn:
            scaled = burn["damage"] + sum((stats.get(k) or 0)*v for k,v in burn["scaling"].items())
            values["burn_chance"] = max(values["burn_chance"], burn["chance"])
            values["burn_damage"] = max(values["burn_damage"], tanh(scaled/10))
            values["burn_duration"] = max(values["burn_duration"], tanh(burn["duration"]/6))
            values["burn_spread"] = max(values["burn_spread"], tanh(burn["spread"]/3))
            if "puddle" in kind:
                values["fire_puddle"] = 1.
        elif "slow_in_zone" in key:
            values["slow_zone"] = 1.
        elif "slow" in key or "slow" in kind:
            values["slow_hit"] = amount/100 if amount else 1.
        elif "heal" in key:
            values["food_heal" if key == "consumable_heal" else "healing"] = tanh(amount/3) if amount else 1.
        elif "explod" in kind:
            values["explosion"] = effect.get("chance", 1.)
            values["blast_scale"] = tanh(effect.get("scale", 1.))
        elif "lightning" in key:
            values["lightning"] = tanh(amount/3)
        elif "projectiles_on_hit" in key:
            values["extra_shots"] = tanh(amount/3)
        elif kind in ("structure_effect", "turret_effect"):
            values["structure"] = 1.
        elif "gain_stat_every" in key:
            values["stat_growth"] = tanh(10*effect.get("stat_nb", 1)/max(1, amount))
        elif key == "effect_weapon_stack":
            values["stack"] = tanh(amount/5)
        elif key in ("bounce_on_crit", "pierce_on_crit", "gold_on_crit_kill"):
            name = {"bounce_on_crit":"crit_bounce", "pierce_on_crit":"crit_pierce",
                    "gold_on_crit_kill":"crit_gold"}[key]
            values[name] = amount/100 if name == "crit_gold" else tanh(amount/3)
        elif "charm" in kind:
            values["charm"] = amount/100
        else:
            values["other"] = 1.
    return values


def inputs(frame):
    stats = frame.get("stats") or {}
    result = []
    for weapon in frame.get("loadout", ())[:SLOTS]:
        result.extend(profile(weapon, stats).values())
    result.extend([0.] * (SLOTS*len(FIELDS)-len(result)))
    seconds = max(0, frame.get("time_left") or 0)
    return result + [(frame.get("wave") or 0)/MAX_WAVES, seconds/(60+seconds)]


def shop_inputs(state, offer):
    gear = state["loadout"]
    stats = state["stats"]
    before = [profile(w, stats) for w in gear]
    delta = dict.fromkeys(FIELDS, 0.)
    if offer.get("weapon"):
        delta.update(profile(offer["weapon"], stats))
    if offer["action"] in ("replace", "sell"):
        removed = [before[offer["slot"]]]
    elif offer["action"] == "combine":
        removed = [v for w, v in zip(gear, before) if w["id"] == offer["id"]][:2]
    else:
        removed = []
    if offer.get("refill"):
        for key, value in profile(offer["refill"]["weapon"], stats).items():
            delta[key] += value
    for v in removed:
        for key in FIELDS:
            delta[key] -= v[key]
    return [sum(v[key] for v in before)/SLOTS for key in FIELDS] + list(delta.values())


def utility(weapon, stats):
    """Small initial preferences while the value network learns effect weights."""
    p = profile(weapon, stats)
    sustain = p["life_steal"] + p["healing"] + p["food_heal"]
    control = p["slow_zone"] + p["slow_hit"] + p["charm"]
    area = p["explosion"] + p["lightning"] + p["extra_shots"] + p["structure"]
    fire = p["burn_chance"]*p["burn_damage"]*p["burn_duration"]
    return .08*tanh(sustain+control+area+fire+p["stat_growth"])
