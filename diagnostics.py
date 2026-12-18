"""Compact frozen evaluation evidence, without raw frames or unselected offers."""
import math


def selected(decisions):
    for state in decisions:
        pick = state["offers"][state["index"]]
        yield dict(action=pick["action"], id=pick.get("id"), sold=pick.get("sold"),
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
