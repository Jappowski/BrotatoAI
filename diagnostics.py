"""Compact frozen evaluation evidence, without raw frames or unselected offers."""
import math


def selected(decisions):
    for state in decisions:
        pick = state["offers"][state["index"]]
        yield dict(action=pick["action"], id=pick.get("id"), sold=pick.get("sold"),
                   refill=pick.get("refill", {}).get("id"),
                   before=state["wallet"], after=state["after"], failed=state.get("failed"))


class WaveTrace:
    def __init__(self, frame, decisions):
        self.build = {k: frame.get(k) for k in ("stats", "weapons", "items", "wallet")}
        self.build["choices"] = list(selected(decisions))
        self.hits = []

    def observe(self, before, after):
        damage = after["damage_taken"] - before["damage_taken"]
        if damage <= 0 or not before["players"]:
            return
        player = before["players"][0]

        def distance(obj):
            return math.hypot(player["x"]-obj["x"], player["y"]-obj["y"])

        # Proximity in the preceding frame cannot identify the damage source.
        enemy = min(before["enemies"], key=distance, default=None)
        self.hits.append(dict(remaining=before.get("time_left"), hp=player.get("hp"), damage=damage,
                              nearest=enemy.get("kind") if enemy else None,
                              distance=round(distance(enemy)) if enemy else None,
                              enemies_150=sum(distance(e) <= 150 for e in before["enemies"]),
                              shots_150=sum(distance(s) <= 150 for s in before.get("projectiles", ()))))


def completed_waves(folder, trials):
    """Match only the final, complete sequence after a possible evaluation restart."""
    import json
    from collections import defaultdict
    records = defaultdict(list)
    for path in folder.glob("waves-*.jsonl"):
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                if "build" not in row:
                    continue
                key = row["worker"], row["run"], row["arm"]
                if row["wave"] == 1:
                    records[key].clear()
                records[key].append(row)
    for trial in trials:
        rows = records.get((trial["arena"], trial["run"], trial["arm"]), [])
        if not rows or [r["wave"] for r in rows] != list(range(1, len(rows)+1)):
            continue
        if sum(r["outcome"] == "cleared" for r in rows) == trial["waves"]:
            yield from rows


def wave_metrics(rows, arm, wave):
    from statistics import mean
    group = [r for r in rows if r["wave"] == wave and r["arm"] == arm]
    if not group:
        return {}
    seconds = sum(r["decisions"]/(r.get("decisions_per_game_second") or 10) for r in group)
    def actions(*names):
        return mean(sum(o["action"] in names and not o.get("failed") for o in r["build"]["choices"])
                    for r in group)
    refills = mean(sum(bool(o.get("refill")) and not o.get("failed") for o in r["build"]["choices"])
                   for r in group)
    return dict(entered=len(group), cleared=sum(r["outcome"] == "cleared" for r in group),
                wallet=mean(r["build"]["wallet"] for r in group),
                weapons=mean(len(r["build"]["weapons"]) for r in group),
                buys=actions("buy", "replace")+refills, rerolls=actions("reroll"),
                damage=sum(r["damage_taken"] for r in group)/seconds if seconds else None,
                kills=sum(r["kills"] for r in group)/seconds if seconds else None)
