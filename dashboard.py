"""Single-window setup and live maps for isolated training arenas."""
import argparse
import functools
import json
import zipfile
from pathlib import Path
import math
import secrets
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

from clients import launch_dashboard
from weapon_math import dps, measured
from threats import DIRECTIONS, predict
from weapon_effects import ENHANCED, MAX_WAVES
from progress_chart import models, recent_records, series, METRICS, moving_average, FRESH
from visualizer import BG, PANEL, GRID, INK, MUTED, MINT, BLUE, RED, GOLD, LAYERS, projection, Monitor

LOADOUTS = {
    "Well-Rounded": ("SMG", "Pistol", "Knife", "Stick", "Fist", "Ghost Flint", "Wrench",
                     "Double Barrel Shotgun", "Slingshot", "Taser", "Wand", "Icicle", "Cacti Club"),
    "Ranger": ("SMG", "Pistol", "Revolver", "Shredder", "Crossbow", "Laser Gun", "Slingshot", "Double Barrel Shotgun"),
    "Brawler": ("Fist", "Hand"),
    "Mage": ("Wand", "Torch", "Taser", "Lightning Shiv", "Icicle", "SMG", "Double Barrel Shotgun", "Plank"),
    "Crazy": ("Knife", "Lightning Shiv", "Scissors", "Dagger", "Shuriken", "Sharp Tooth", "Icicle"),
}
STARTERS = ("AI", "Random")
SPEEDS = (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10)


def offer_name(offer):
    action = offer["action"]
    if offer.get("refill"):
        return offer_name(dict(id=offer["weapon"]["id"], action="buy")) + " + " + offer_name(offer["refill"])
    if action == "go":
        return "Next wave"
    if action == "reroll":
        return "Reroll shop"
    if action == "replace":
        return offer_name({"action":"sell", "id":offer["sold"]}) + " -> " + offer_name(dict(offer, action="buy", locked=False))
    name = offer["id"].removeprefix("weapon_").removeprefix("item_").removeprefix("upgrade_")
    return ("[L] " if offer.get("locked") else "") + name.replace("_", " ").title().replace("Smg", "SMG")


def build_lines(row, width):
    from collections import Counter
    weapons = row.get("weapons", [])
    items = [k for k in row.get("items", []) if not k.startswith("character_")]
    stats = row.get("stats") or {}
    parts = []
    for key, count in Counter(weapons).items():
        name, _, tier = key.rpartition("_")
        base = name if tier.isdigit() else key
        title = offer_name(dict(id=base, action="buy"))
        parts.append((f"{count}x " if count > 1 else "") + title + (f" T{tier}" if tier.isdigit() else ""))
    while len(parts) > 1 and len("  /  ".join(parts)) > width-6:
        parts.pop()
    more = len(set(weapons))-len(parts)
    gear = "  /  ".join(parts) or "Waiting for equipment"
    if more:
        gear += f"  +{more}"
    return gear, (f"Weapons {len(weapons)}   Items {len(items)}   Armor {stats.get('stat_armor', '-')}   "
                  f"Ranged {stats.get('stat_ranged_damage', '-')}")


def price_label(offer):
    if offer["action"] == "sell":
        return f"+{offer['refund']}"
    if offer["action"] == "replace":
        return f"{offer['cost']} - {offer['refund']} = {offer['price']}"
    if offer["action"] in ("lock", "unlock"):
        return "Free"
    return str(offer["price"])


def weapon_lines(w):
    base, now = w["base"], w["current"]
    kind = "Ranged" if w["ranged"] else "Melee"
    yield f"{w['id']}  /  {kind}  /  Tier {w['tier']+1}"
    yield "  " + ", ".join(tag.removeprefix("set_").title() for tag in w["sets"])
    for effect in w.get("specials", ()):
        name = (effect.get("key") or effect["kind"]).removeprefix("effect_").replace("_", " ").title()
        burn = effect.get("burn")
        if burn:
            yield (f"  {name}   {burn['chance']:.0%} chance   damage {burn['damage']:g}   "
                   f"duration {burn['duration']:g}   spread {burn['spread']:g}")
            for stat, scale in burn["scaling"].items():
                yield f"    {stat.removeprefix('stat_').replace('_', ' ').title()} scaling {scale:.0%}"
        else:
            params = "   ".join(f"{k} {v}" for k,v in effect.items() if k not in ("kind","key"))
            yield f"  {name}   {params}"
    if now.get("is_healing"):
        yield "  Healing attack"
    observed = measured(w)
    yield f"  Direct DPS estimate {dps(now):.1f}" + (f"   Wave DPS {observed:.1f}" if observed is not None else "")
    if now.get("reload_every", -1) > 0:
        yield f"  Reload every {now['reload_every']} attacks  x{now['reload_multiplier']:g}"
    yield f"  {'Stat':<24}{'Base':>9}{'Current':>10}"
    for label, key in [("Damage", "damage"), ("Attack interval (s)", "interval"), ("Range", "range"),
                       ("Minimum range", "min_range"), ("Crit chance", "crit"), ("Crit multiplier", "multiplier"),
                       ("Accuracy", "accuracy"), ("Knockback", "knockback"), ("Life steal", "lifesteal"),
                       ("Projectiles", "shots"), ("Piercing", "piercing"), ("Bounces", "bounce"),
                       ("Projectile speed", "projectile_speed"), ("Spread", "projectile_spread"),
                       ("Pierce reduction", "piercing_dmg_reduction"), ("Bounce reduction", "bounce_dmg_reduction")]:
        if key in now and (key != "shots" or w["ranged"]):
            fmt = ".1%" if key in ("crit", "accuracy", "lifesteal", "piercing_dmg_reduction", "bounce_dmg_reduction") else ".4g"
            yield f"  {label:<24}{format(base[key], fmt):>9}{format(now[key], fmt):>10}"
    yield "  Damage scaling"
    for k in sorted(set(base["scaling"]) | set(now["scaling"])):
        label = k.removeprefix("stat_").replace("_", " ").title()
        yield f"  {label:<24}{base['scaling'].get(k, 0):>9.0%}{now['scaling'].get(k, 0):>10.0%}"
    yield ""


def delta_label(change):
    pct = change["percent"]
    relative = f" ({pct:+.1f}%)" if pct is not None else ""
    return f"Est. DPS {change['dps']:+.1f}{relative}   Range {change['reach']:+g}"


def risk_lines(row):
    risk, shots = predict(row)
    for indices in ((6, 7, 8), (5, 0, 1), (4, 3, 2)):
        names = ("Stay", "E", "SE", "S", "SW", "W", "NW", "N", "NE")
        yield "    ".join(f"{names[i]:>4} {risk[i]:.2f}" for i in indices)
    yield "Projectile    Impact (s)    Closest (s)    Gap"
    for i, (hit, gap, t, _) in enumerate(shots[:6], 1):
        impact = f"{hit:.2f}" if hit <= 1 else "-"
        yield f"{i:>7}       {impact:>7}        {t:>6.2f}     {gap:>5.0f}"


def details(shop):
    for state in reversed(shop):
        mode = "Exploration" if state["explore"] else "Policy"
        yield f"{mode}   {state['wallet']} -> {state['after']} materials"
        if state.get("failed"):
            yield state["failed"]
        for i, offer in enumerate(state["offers"]):
            mark = ">" if i == state["index"] else " "
            score = f"{state['scores'][i]:+.2f}" if offer.get("available", True) else "N/A"
            yield f"{mark} {offer['action'].title():8} {offer_name(offer):24} {price_label(offer):>4}  {score}"
            if "gain" in offer:
                if offer.get("refill"):
                    yield "    Reserved purchase   " + offer_name(offer["refill"])
                yield f"    Utility {offer['gain']:+.2f}   Defense {offer['defense']:+.2f}   Value {offer['value']:+.2f}"
                if offer.get("bundle"):
                    yield "    Plan   " + " + ".join(offer["bundle"])
                if offer.get("next_price") is not None:
                    yield f"    Estimated next reroll {offer['next_price']}"
            if offer.get("forecast"):
                yield "    " + delta_label(offer["forecast"])
                for key, value in offer["forecast"].get("bonuses", {}).items():
                    yield f"    Set bonus  {key.removeprefix('stat_').replace('_', ' ').title()} {value:+g}"
            if offer.get("weapon") and offer["action"] != "replace":
                yield from weapon_lines(offer["weapon"])
        yield ""


def loadout(character, weapon, danger):
    if weapon not in LOADOUTS[character] or danger not in range(6):
        raise ValueError("Invalid starting setup")
    return ("character_" + character.lower().replace("-", "_"),
            "weapon_" + weapon.lower().replace(" ", "_") + "_1", danger)


def unfinished(path):
    """Read metadata only. Never load a model until the user starts training."""
    if not path or path.name != "latest.zip" or path.parent.parent.name != "parallel":
        return None
    try:
        folder = path.parent
        config = json.loads((folder / "session.json").read_text())
        with zipfile.ZipFile(path) as archive:
            saved = int(json.loads(archive.read("data"))["num_timesteps"])
            if saved >= config["goal"] or archive.testzip() is not None:
                return None
        setup = tuple(config["loadout"])
        workers, waves = int(config["workers"]), int(config["waves"])
        if workers not in range(1, 5) or waves not in range(1, MAX_WAVES+1) or setup[2] not in range(6):
            return None
        character, weapon = next((c, w) for c in LOADOUTS for w in LOADOUTS[c]
                                 if loadout(c, w, setup[2]) == setup)
        speed = config["speed"]
        log = folder / "speed.jsonl"
        if log.exists():
            for line in log.read_text().splitlines():
                try:
                    speed = json.loads(line)["speed"]
                except (ValueError, KeyError, TypeError):
                    continue
        if speed not in SPEEDS:
            return None
        return argparse.Namespace(setup=setup, workers=workers, waves=waves, speed=speed,
                                  saved=saved, target=config["goal"], character=character,
                                  practice_from=config.get("practice_from", 6),
                                  weapon=config.get("starter") if config.get("starter") in STARTERS else weapon)
    except (OSError, KeyError, ValueError, TypeError, IndexError, StopIteration, zipfile.BadZipFile):
        return None


def cells(count, width, height):
    cols = 1 if count == 1 else 2
    rows = math.ceil(count / cols)
    gap = 12
    w, h = (width-gap*(cols-1))/cols, (height-gap*(rows-1))/rows
    for i in range(count):
        x = (w+gap)*(i%cols)
        if count == 3 and i == 2:
            x = (width-w)/2
        yield x, (h+gap)*(i//cols), w, h


def run_group(args, views, tempo):
    from parallel import worker
    for index, p in enumerate(views, 1):
        p.status = "Launching"
        job = dict(index=index, key=secrets.token_hex(24), setup=args.setup,
                   waves=args.waves, tempo=tempo, deadline=time.monotonic()+90,
                   practice_from=getattr(args, "practice_from", 0))
        job["launch"] = functools.partial(launch_dashboard, index, job)
        p.job = job
    worker(args, views)


class Dashboard:
    marker = Monitor.marker
    label = Monitor.label

    def __init__(self, root):
        self.root = root
        root.configure(bg=BG)
        root.title("BrotatoAI  /  Training dashboard")
        root.geometry("1220x840")
        root.minsize(1190, 740)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.views = []
        self.thread = None
        self.closing = False
        self.tempo = [2]
        self.count = tk.IntVar(value=2)
        self.ranges = tk.BooleanVar(value=False)
        self.vectors = tk.BooleanVar(value=True)
        self.note = tk.StringVar(value="Dedicated arena profiles only. Start training replaces their current runs.")
        self.checkpoint = None
        self.canvas = tk.Canvas(root, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.pointer = None
        self.tiles = {}
        self.canvas.bind("<Button-1>", self.inspect)
        self.canvas.bind("<Motion>", lambda event: setattr(self, "pointer", (event.x, event.y)))
        self.canvas.bind("<Leave>", lambda _: setattr(self, "pointer", None))
        self.buttons = []
        self.settings = []
        for n in range(1, 5):
            btn = self.button(str(n), lambda n=n: self.select(n), GRID, INK)
            btn.place(x=24+(n-1)*38, y=105, width=34, height=34)
            self.buttons.append(btn)
        self.character = self.combo(196, 158, list(LOADOUTS))
        self.weapon = self.combo(370, 196, (*LOADOUTS["Well-Rounded"], *STARTERS))
        self.character.bind("<<ComboboxSelected>>", self.on_character)
        self.danger = self.combo(582, 93, [str(i) for i in range(6)])
        self.steps = self.combo(691, 116, ["1,000", "5,000", "10,000", "50,000", "100,000", "250,000", "500,000"])
        self.waves = self.combo(818, 54, [str(n) for n in range(1, MAX_WAVES+1)])
        self.waves.current(2)
        self.practice = self.combo(881, 78, ["Off", *map(str, range(2, MAX_WAVES+1))])
        self.practice.set("6")
        self.start_btn = self.button("Start fresh", self.start, MINT, BG)
        self.start_btn.place(relx=1, x=-208, y=101, width=184, height=40, anchor="nw")
        self.resume_btn = self.button("Resume", self.resume, GRID, INK)
        self.results_btn = self.button("A/B results", self.comparison, GRID, INK)
        self.results_btn.place(relx=1, rely=1, x=-24, y=-69, width=114, height=30, anchor="ne")
        self.button("A/B/C results", self.three_results, GRID, INK).place(
            relx=1, rely=1, x=-149, y=-69, width=120, height=30, anchor="ne")
        self.monitor_btn = self.button("Live monitor", self.manual, GRID, INK)
        self.monitor_btn.place(relx=1, x=-24, y=18, width=120, height=32, anchor="ne")
        self.slider = tk.Scale(root, from_=0, to=len(SPEEDS)-1, resolution=1, showvalue=False,
                               orient="horizontal", command=self.set_speed, sliderlength=19, width=10,
                               bg=BG, activebackground=MINT, troughcolor=GRID, highlightthickness=0, bd=0)
        self.slider.set(2)
        self.slider.place(x=155, y=166, width=300)
        tk.Checkbutton(root, variable=self.vectors, bg=BG, fg=INK, selectcolor=PANEL,
                       activebackground=BG, activeforeground=INK, text="Vectors",
                       font=("Segoe UI", 10)).place(relx=1, x=-25, y=155, anchor="ne")
        tk.Checkbutton(root, variable=self.ranges, bg=BG, fg=INK, selectcolor=PANEL,
                       activebackground=BG, activeforeground=INK, text="Ranges",
                       font=("Segoe UI", 10)).place(x=589, y=155)
        self.threats = tk.BooleanVar(value=True)
        tk.Checkbutton(root, variable=self.threats, bg=BG, fg=INK, selectcolor=PANEL,
                       activebackground=BG, activeforeground=INK, text="Risk",
                       font=("Segoe UI", 10)).place(x=661, y=155)
        self.choices = models()
        self.preview = recent_records()
        self.metric = ttk.Combobox(root, values=list(METRICS), state="readonly")
        self.metric.current(0)
        self.wave_filter = ttk.Combobox(root, values=["All", *map(str, range(1, MAX_WAVES+1))], state="readonly")
        self.wave_filter.current(0)
        self.chart_scope = ttk.Combobox(root, values=["Standard", "Practice", "All"], state="readonly")
        self.chart_scope.current(0)
        self.chart_key = None
        self.model = self.combo(432, 367, list(self.choices))
        self.model.place_configure(y=17, height=34)
        self.model.bind("<<ComboboxSelected>>", self.model_changed)
        self.select(4)
        latest = next(((name, path) for name, path in self.choices.items()
                       if path and path.name == "latest.zip" and path.parent.parent.name == "parallel"), None)
        if latest and unfinished(latest[1]):
            self.model.set(latest[0])
            self.model_changed()
            self.restore_settings(self.recovery)
        else:
            preferred = next((name for name in self.choices if name.startswith(("B Adaptive  /", "B Fresh  /"))), None)
            if preferred:
                self.model.set(preferred)
                self.model_changed()
                self.weapon.set("AI")
                self.danger.set("3")
                self.waves.set(str(MAX_WAVES))
        self.tick()

    def button(self, text, action, color, fg):
        return tk.Button(self.root, text=text, command=action, bg=color, fg=fg,
                         activebackground=BLUE, activeforeground=BG, relief="flat", bd=0,
                         cursor="hand2", font=("Segoe UI", 10, "bold"))

    def combo(self, x, width, choices):
        box = ttk.Combobox(self.root, values=choices, state="readonly", font=("Segoe UI", 11))
        box.current(0)
        box.place(x=x, y=105, width=width, height=34)
        self.settings.append(box)
        return box

    def restore_settings(self, config):
        self.select(config.workers)
        self.waves.set(str(config.waves))
        self.practice.set(str(getattr(config, "practice_from", 0) or "Off"))
        self.character.set(config.character)
        self.on_character(None)
        self.weapon.set(config.weapon)
        self.danger.set(str(config.setup[2]))
        self.slider.set(SPEEDS.index(config.speed))
        self.tempo[0] = config.speed

    def model_changed(self, _event=None):
        self.start_btn.configure(text="Start fresh" if self.model.get() == FRESH else "Continue training")
        path = self.choices.get(self.model.get())
        self.recovery = unfinished(path)
        self.checkpoint = path if self.recovery else None
        self.resume_btn.place_forget()
        if self.recovery:
            r = self.recovery
            self.resume_btn.place(relx=1, x=-248, y=18, height=32, width=94, anchor="ne")
            self.practice.set(str(r.practice_from or "Off"))
            self.note.set(f"Incomplete session  /  {r.saved:,} of {r.target:,} saved. Resume restores settings and runs {r.target-r.saved:,} remaining steps.")
            return
        if path and str(ENHANCED)+" inputs" not in self.model.get():
            self.note.set(f"Continue with {ENHANCED} inputs. New connections start at zero. The source checkpoint stays intact.")
        else:
            self.note.set("New policy, random weights." if self.model.get() == FRESH else "Continue with saved weights and optimizer.")

    def comparison(self):
        from ab_eval import records
        window = tk.Toplevel(self.root)
        window.title("BrotatoAI  /  PPO experiment")
        canvas = tk.Canvas(window, width=635, height=520, bg=BG, highlightthickness=0)
        canvas.pack()
        def label(x, y, value, color=INK, size=11, anchor="w"):
            canvas.create_text(x, y, text=value, anchor=anchor, fill=color,
                               font=("Segoe UI", size, "bold" if color != MUTED else "normal"))
        latest = next(iter(sorted(Path("runs/ab").glob("*/summary.json"), reverse=True)), None)
        if latest is None:
            label(24, 42, "No completed comparison yet.")
            label(24, 78, "See the README for the training and evaluation commands.", MUTED)
            return
        results = json.loads(latest.read_text())
        config = json.loads((latest.parent / "experiment.json").read_text())
        label(24, 30, "Frozen evaluation", INK, 16)
        limit = config["waves"]
        transfer = config.get("transfer", False)
        adaptive = config.get("adaptive")
        suffix = "for candidate" if adaptive else "per variant"
        label(610, 30, f"+{config['steps']:,} steps {suffix}", MUTED, 10, "e")
        shop = "Separate shops" if transfer else "Fixed shop"
        starter = "SMG vs AI" if adaptive else "SMG"
        label(24, 65, f"Well-Rounded   /   {starter}   /   Danger 3   /   {limit} waves   /   {shop}", MUTED, 10)
        label(24, 107, "All attempts", MUTED)
        rows = [("Full clears", "wins"), ("Mean waves cleared", "waves"), ("Damage per run", "damage"),
                ("Materials earned per run", "earned"), ("Trees per run", "trees"),
                ("Median training KL", "median_approx_kl"), ("Mean clip fraction", "clip_fraction")]
        for j, (name, _) in enumerate(rows):
            label(24, 142+29*j, name, MUTED)
        colors = {"A": BLUE, "B": MINT}
        for arm, x in [("A", 432), ("B", 610)]:
            data = results[arm]
            names = ("A   Continued", "B   Fresh") if transfer else ("A   Original", "B   Lower rate")
            if adaptive:
                names = ("A   Reference", "B   Adaptive")
            label(x, 107, names[arm == "B"], colors[arm], anchor="e")
            for j, (_, key) in enumerate(rows):
                value = "-" if data[key] is None else format(data[key], ".3f" if j >= 5 else ".2f")
                if key == "wins":
                    value = f"{data[key]} / {data['runs']}"
                label(x, 142+29*j, value, colors[arm], anchor="e")
        label(24, 361, "Waves cleared by attempt", INK, 11)
        label(610, 361, f"0 to {limit} waves", MUTED, 9, "e")
        trials = [r for i in range(1, 5) for r in records(latest.parent / "eval" / f"runs-{i}.jsonl")]
        trials.sort(key=lambda r: (r["run"], r["arena"]))
        for arm in "AB":
            points = [r["waves"] for r in trials if r["arm"] == arm]
            width = 585 / max(1, len(points))
            for j, waves in enumerate(points):
                x = 24 + width * (j + (0.5 if arm == "B" else 0))
                canvas.create_rectangle(x, 467-80*waves/limit, x+width*0.42, 468, fill=colors[arm], outline="")
        label(24, 495, "Independent games with uncontrolled spawn and shop randomness.", MUTED, 9)
        from diagnostics import completed_waves
        waves = list(completed_waves(latest.parent/"eval", trials))
        if waves:
            tk.Button(window, text="Wave details", command=lambda: self.wave_details(window, waves, limit),
                      bg=GRID, fg=INK, relief="flat").place(x=506, y=480, width=104, height=29)

    def three_results(self):
        from ab_eval import records
        from diagnostics import completed_waves
        latest = next(iter(sorted(Path("runs/comparisons").glob("*/summary.json"), reverse=True)), None)
        win = tk.Toplevel(self.root)
        win.title("BrotatoAI  /  Three-model results")
        canvas = tk.Canvas(win, width=700, height=425, bg=BG, highlightthickness=0)
        canvas.pack()
        def label(x, y, text, color=INK, anchor="w", size=11):
            canvas.create_text(x, y, text=text, fill=color, anchor=anchor, font=("Segoe UI", size))
        if not latest:
            label(24, 34, "No completed three-model comparison yet.")
            return
        stats = json.loads(latest.read_text())
        config = json.loads((latest.parent/"experiment.json").read_text())
        desc = "Shared shop C   /   Fixed SMG" if config.get("shared_shop") else "Individual shops and starters"
        label(24, 34, desc, size=16)
        label(24, 68, f"Well-Rounded   /   Danger 3   /   {config['waves']} waves   /   {config['runs']} attempts per model", MUTED)
        folder = latest.parent/"eval"
        trials = [r for f in folder.glob("runs-*.jsonl") for r in records(f)]
        waves = list(completed_waves(folder, trials))
        labels = ["Mean waves cleared", "Best waves cleared", "Cleared wave six", "Full clears",
                  "Mean materials gained", "Mean damage taken", "Mean trees destroyed"]
        for j, name in enumerate(labels):
            label(24, 147+j*32, name, MUTED)
        for i, arm in enumerate("ABC"):
            x, color = 355+i*155, (BLUE,MINT,GOLD)[i]
            label(x, 109, f"{arm}   {config['labels'][i]}", color, "e")
            g = stats[arm]
            scores = [r["waves"] for r in trials if r["arm"] == arm]
            sixth = f"{sum(v >= 6 for v in scores)}/{len(scores)}" if config["waves"] >= 6 else "-"
            values = [f"{g['waves']:.2f}", max(scores), sixth, g["wins"],
                      *[f"{g[k]:.2f}" for k in ("earned","damage","trees")]]
            for j, value in enumerate(values):
                label(x, 147+j*32, value, color, "e")
        label(24, 391, "Spawns and shop offers vary between runs.", MUTED, size=10)
        tk.Button(win, text="Wave details", command=lambda: self.wave_details(win, waves, config["waves"], "ABC"),
                  bg=GRID, fg=INK, relief="flat").place(x=550, y=376, width=115, height=30)

    def wave_details(self, parent, rows, limit, arms="AB"):
        from diagnostics import wave_metrics
        window = tk.Toplevel(parent)
        window.title("BrotatoAI  /  Shop and survival")
        canvas = tk.Canvas(window, width=535+120*(len(arms)-2), height=430, bg=BG, highlightthickness=0)
        canvas.pack()
        selector = ttk.Combobox(window, values=list(range(1, limit+1)), state="readonly")
        selector.current(min(6, limit)-1)
        selector.place(x=398, y=20, width=100, height=28)
        def draw(event=None):
            canvas.delete("all")
            def text(x, y, value, color=INK, anchor="w"):
                canvas.create_text(x, y, text=value, anchor=anchor, fill=color, font=("Segoe UI", 11))
            wave = int(selector.get())
            text(24, 34, "Shop and survival")
            text(340, 34, "Wave", MUTED)
            fields = [("Runs reaching wave", "entered"), ("Clears", "cleared"),
                      ("Materials at start", "wallet"), ("Weapons equipped", "weapons"),
                      ("Buys including replacements", "buys"), ("Rerolls", "rerolls"),
                      ("Damage taken per game second", "damage"), ("Kills per game second", "kills")]
            for index, (name, _) in enumerate(fields):
                text(24, 105+34*index, name, MUTED)
            for i, arm in enumerate(arms):
                x, color = 375+120*i, (BLUE, MINT, GOLD)[i]
                text(x, 71, arm, color, "e")
                data = wave_metrics(rows, arm, wave)
                for index, (_, key) in enumerate(fields):
                    value = data.get(key)
                    label = "-" if value is None else str(value) if index < 2 else f"{value:.2f}"
                    text(x, 105+34*index, label, color, "e")
            text(24, 385, "Shop averages include only runs that reached this wave.", MUTED)
            text(24, 409, "Rates use total active game time across those runs.", MUTED)
        selector.bind("<<ComboboxSelected>>", draw)
        draw()

    def manual(self):
        subprocess.Popen([sys.executable, "-B", "visualizer.py"], cwd=Path(__file__).parent)

    def set_speed(self, value):
        self.tempo[0] = SPEEDS[int(float(value))]

    def select(self, n):
        if n != self.count.get() and not self.thread:
            self.views = []
        self.count.set(n)
        for i, button in enumerate(self.buttons, 1):
            button.configure(bg=MINT if n == i else GRID, fg=BG if n == i else INK)

    def on_character(self, _event):
        weapons = (*LOADOUTS[self.character.get()], *STARTERS)
        self.weapon.configure(values=weapons)
        if self.weapon.get() not in weapons:
            self.weapon.current(0)

    def resume(self):
        if self.checkpoint:
            self.start(self.checkpoint)

    def start(self, checkpoint=None):
        if self.thread and self.thread.is_alive():
            self.views[0].stop.set()
            self.start_btn.configure(text="Stopping...", state="disabled")
            return
        self.note.set("Loading PPO...")
        self.start_btn.configure(text="Loading...", state="disabled")
        self.root.update_idletasks()
        from parallel import make_views
        starter = self.weapon.get() if self.weapon.get() in STARTERS else "Fixed"
        weapon = LOADOUTS[self.character.get()][0] if starter != "Fixed" else self.weapon.get()
        setup = loadout(self.character.get(), weapon, int(self.danger.get()))
        steps = int(self.steps.get().replace(",", ""))
        if checkpoint:
            config = self.recovery
            practice = self.practice.get()
            self.restore_settings(config)
            self.practice.set(practice)
            starter = config.weapon if config.weapon in STARTERS else "Fixed"
            steps = config.target - config.saved
            setup = config.setup
        else:
            checkpoint = self.choices[self.model.get()]
        self.args = argparse.Namespace(workers=self.count.get(), setup=setup, resume=checkpoint,
                                       practice_from=0 if self.practice.get()=="Off" else int(self.practice.get()),
                                       speed=self.tempo[0], waves=int(self.waves.get()), steps=steps, watch=None, starter=starter)
        self.views = make_views(self.args)
        self.checkpoint = None
        self.resume_btn.place_forget()
        for widget in self.settings+self.buttons:
            widget.configure(state="disabled")
        self.start_btn.configure(text="Stop and save", bg=RED, state="normal")
        self.note.set("Launching isolated clients. Keep Steam running.")
        self.brought_forward = False
        self.thread = threading.Thread(target=run_group, args=(self.args, self.views, self.tempo))
        self.thread.start()

    def finish(self):
        for widget in self.settings:
            widget.configure(state="readonly")
        for button in self.buttons:
            button.configure(state="normal")
        p = self.views[0]
        self.choices = models()
        self.model.configure(values=list(self.choices))
        latest = p.path / "latest.zip" if p.path else None
        label = next((name for name, path in self.choices.items() if path == latest), self.model.get())
        self.model.set(label if label in self.choices else FRESH)
        self.start_btn.configure(state="normal", bg=MINT)
        self.model_changed()
        saved = f"{p.saved:,} of {p.target:,} saved" if p.saved is not None else "No new checkpoint"
        hint = "  /  Resume to finish" if self.checkpoint else ""
        self.note.set(f"{p.status}  /  {saved}{hint}  /  {p.error or p.path}")
        self.thread = None

    def close(self):
        if self.thread:
            self.closing = True
            self.views[0].stop.set()
        else:
            self.root.destroy()

    def inspect(self, event):
        for i, (x, y, w, h) in self.tiles.items():
            if i < len(self.views) and x <= event.x < x+w and y <= event.y < y+h:
                break
        else:
            return
        window = tk.Toplevel(self.root)
        window.title(f"Arena {i+1}  /  Build and stats")
        window.geometry("585x690")
        scroll = ttk.Scrollbar(window)
        scroll.pack(side="right", fill="y")
        body = tk.Text(window, bg=PANEL, fg=INK, font=("Consolas", 10), wrap="word",
                       padx=14, pady=12, yscrollcommand=scroll.set)
        body.pack(fill="both", expand=True)
        scroll.configure(command=body.yview)
        body.tag_configure("heading", foreground=MINT, spacing1=10, spacing3=4)

        def refresh():
            if i < len(self.views) and self.views[i] and self.views[i].latest:
                view = self.views[i]
                row = view.latest[1]
                if row.get("stats"):
                    pos = body.yview()[0]
                    body.configure(state="normal")
                    body.delete("1.0", "end")
                    job = view.job
                    updates = getattr(job.get("policy"), "updates", 0)
                    body.insert("end", f"Materials {row['wallet']}     Shared build updates {updates}\n")
                    if row.get("weapon"):
                        body.insert("end", f"Starter   {row['weapon']}\n")
                    if job.get("needs"):
                        body.insert("end", "Previous wave   /   " + "   ".join(
                            f"{k} {v:.0%}" for k,v in job["needs"].items()) + "\n")
                    gear = row.get("loadout", ())
                    body.insert("end", f"Direct DPS estimate {sum(dps(w['current']) for w in gear):.1f}    "
                                f"Wave DPS {sum(measured(w) or 0 for w in gear):.1f}\n")
                    groups = [("Current build", (offer_name(dict(action="buy", id=k))
                                                  for k in row["weapons"] + row["items"]
                                                  if not k.startswith("character_"))),
                              ("Last visit   /   action, price, score", details(job.get("shop", ()))),
                              ("Recent choices, newest first", reversed(job.get("recent", ()))),
                              ("Stats and active modifiers", [
                                  f"{k.removeprefix('stat_').replace('_', ' ').title():<36} {v}"
                                  for k, v in row["stats"].items() if v is not None]),
                              ("Weapons   /   base and current scaling", (line for w in gear for line in weapon_lines(w)))]
                    if not row.get("wave_ended"):
                        groups.insert(1, groups.pop(3))
                        if self.threats.get():
                            groups.insert(1, ("Predicted risk   /   0 low to 1 high", risk_lines(row)))
                    if row.get("wave_ended") and job.get("shop"):
                        groups[0], groups[1] = groups[1], groups[0]
                    for label, lines in groups:
                        body.insert("end", label + "\n", "heading")
                        body.insert("end", ("\n".join(lines) or "-") + "\n")
                    body.configure(state="disabled")
                    body.yview_moveto(pos)
            window.after(350, refresh)
        refresh()

    def tick(self):
        if self.thread and not self.thread.is_alive():
            self.finish()
        if self.closing and not self.thread:
            self.root.destroy()
            return
        if self.thread and not self.brought_forward and all(v.latest for v in self.views):
            self.root.attributes("-topmost", True)
            self.root.after(500, lambda: self.root.attributes("-topmost", False))
            self.root.lift()
            self.brought_forward = True
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        if w >= 1000:
            c.delete("all")
            self.tiles.clear()
            self.label(24, 34, "BrotatoAI", INK, 18, True)
            self.label(164, 35, "TRAINING DASHBOARD", MUTED, 10, True)
            self.label(365, 35, "MODEL", BLUE, 10, True)
            c.create_line(24, 66, w-24, 66, fill=GRID)
            for x, name in [(881,"RETRY FROM"),(818,"WAVES"),(24,"WORKERS"),(196,"CHARACTER"),(370,"STARTING WEAPON"),(582,"DANGER"),(691,"ADD STEPS" if self.model.get() != FRESH else "TOTAL STEPS")]:
                self.label(x, 87, name, MUTED, 9, True)
            speed = self.tempo[0]
            self.label(24, 172, f"Speed    {speed:g}x", MINT, 12, True)
            self.label(475, 172, "Experimental" if speed > 3 else "All workers", GOLD if speed > 3 else MUTED)
            if self.views:
                p = self.views[0]
                if self.thread:
                    text = f"PPO {p.updates}    /    {p.offset+getattr(p,'total_steps',0):,} of {p.target:,}"
                    color = INK
                else:
                    progress = f"{p.saved:,} / {p.target:,}" if p.saved is not None else "No new save"
                    text = f"{p.status.upper()}   {progress}"
                    color = MINT if p.status == "Finished" else RED
                self.label(w-130, 172, text, color, 10, True, "e")
            chart_width = min(300, int(w*0.215))
            self.chart(w-chart_width-24, 203, chart_width, h-285)
            for i, (x, y, cw, ch) in enumerate(cells(self.count.get(), w-60-chart_width, h-285)):
                self.tiles[i] = (x+24, y+203, cw, ch)
                self.tile(i, x+24, y+203, cw, ch)
            for i, (name, label, color) in enumerate(LAYERS):
                x = 33+i*114
                self.marker(name, x, h-53, color)
                self.label(x+13, h-53, label, MUTED, 9)
            status = self.note.get()
            if self.thread and all(v.latest for v in self.views):
                status = "Click a map for stats and choices   /   Ctrl+Shift+K in a game stops all workers   /   White arrows show selected actions"
            self.label(24, h-22, status[:124], GOLD if self.views and self.views[0].error else MUTED, 10)
        self.root.after(55 if self.thread else 120, self.tick)

    def chart(self, x, y, w, h):
        c = self.canvas
        if self.views:
            records = getattr(self.views[0], "metrics", ())
        else:
            records = self.preview
        c.create_rectangle(x, y, x+w, y+h, fill=PANEL, outline=GRID)
        left, right = x+14, x+w-14
        metric = self.metric.get()
        scope = self.chart_scope.get()
        key = (len(records), metric, self.wave_filter.get(), scope, id(self.views))
        if self.chart_key != key:
            self.chart_data = series(records, metric, self.wave_filter.get(), scope)
            self.chart_key = key
        scores, count = self.chart_data
        self.metric.place(x=left, y=y+10, width=w-117, height=26)
        self.label(right-52, y+23, "Wave", MUTED, 9, anchor="e")
        self.wave_filter.place(x=right-46, y=y+10, width=46, height=26)
        self.label(left, y+55, "Completed episodes", MUTED, 10)
        self.label(right, y+55, str(count), INK, 11, True, "e")
        averages = moving_average(scores)
        self.label(left, y+84, "Mean of last 10", MUTED, 10)
        self.label(right, y+84, f"{averages[-1]:.2f}" if averages else "-", MINT, 12, True, "e")
        top, bottom = y+120, y+h-153
        c.create_rectangle(left, top, right, bottom, fill=BG, outline=GRID)
        if scores:
            low, high = min(scores)-0.5, max(scores)+0.5
            if metric.endswith("%"):
                low, high = 0, 100
            for j in range(3):
                v = high-(high-low)*j/2
                yy = top+12+(bottom-top-24)*j/2
                self.label(left+4, yy, f"{v:.1f}", MUTED, 8)
                c.create_line(left+40, yy, right-5, yy, fill=GRID)
            def point(i, v):
                return (left+43+(right-left-50)*i/max(1,len(scores)-1),
                        top+12+(bottom-top-24)*(high-v)/(high-low))
            for values, color, width in [(scores, "#6786a9", 1), (averages, MINT, 2)]:
                points = [point(i,v) for i,v in enumerate(values)]
                if len(points)>1:
                    c.create_line(*points, fill=color, width=width)
                a,b = points[-1]
                c.create_oval(a-3,b-3,a+3,b+3,fill=color,outline="")
            self.label(left,bottom+16,f"Ep. {count-len(scores)+1}",MUTED,9)
            self.label(right,bottom+16,f"Ep. {count}",MUTED,9,anchor="e")
        else:
            self.label(x+w/2,(top+bottom)/2,"Waiting for a full wave",MUTED,9,anchor="center")
        self.label(left,bottom+43,"Episode",BLUE,9,True)
        self.label(right,bottom+43,"Rolling mean",MINT,9,True,"e")
        c.create_line(left,bottom+62,right,bottom+62,fill=GRID)
        for j,(label, val) in enumerate([("Last episode", scores[-1] if scores else None),
                                         ("Mean shown", sum(scores)/len(scores) if scores else None)]):
            self.label(left,bottom+83+26*j,label,MUTED,10)
            self.label(right,bottom+83+26*j,f"{val:.2f}" if val is not None else "-",INK,10,True,"e")
        self.label(left,y+h-18,"Wave source",MUTED,9)
        self.chart_scope.place(x=right-110,y=y+h-31,width=110,height=25)

    def shop_tile(self, i, x, y, w, h, state):
        c = self.canvas
        selected = state["index"]
        offers = state["offers"]
        pick = offers[selected]
        mode = "Explore" if state["explore"] else "Policy"
        title = {"upgrade": "LEVEL UP", "take": "CRATE", "discard": "CRATE"}.get(pick["action"], "SHOP")
        if getattr(self, "show_runs", False):
            job = self.views[i].job
            mode = f"{job.get('variant') or '-'}  {job.get('run') or '-'}/{self.local_runs}"
        self.label(x+14, y+19, f"#{i+1}   {title}   /   {mode}", BLUE, 10, True)
        self.label(x+w-14, y+19, f"{state['wallet']}  >  {state['after']} materials", GOLD, 10, True, "e")
        visible = [j for j, offer in enumerate(offers)
                   if j == selected or offer["action"] not in ("lock", "unlock", "replace", "sell", "combine")]
        gap = min(36, (h-68)/len(visible))
        for pos, j in enumerate(visible):
            offer = offers[j]
            line = y+36+(pos+0.5)*gap
            available = offer.get("available", True)
            color = MINT if j == selected else INK if available else MUTED
            if j == selected:
                c.create_rectangle(x+8, line-gap/2, x+w-8, line+gap/2, fill="#173c39", outline="")
            self.label(x+15, line, offer["action"].upper(), color, 8, j == selected)
            self.label(x+91, line, offer_name(offer)[:max(15,int((w-178)/8))], color, 9, j == selected)
            self.label(x+w-16, line, price_label(offer) if available else f"{offer['price']}  /  N/A",
                       color, 9, True, "e")
        hint = delta_label(pick["forecast"]) if pick.get("forecast") else "Selected in green   /   Click for details"
        if "next_price" in pick:
            hint = f"Reroll {state['rerolls']+1}   /   Estimated next cost {pick['next_price']}"
        elif pick.get("bundle"):
            hint = f"Plan for {len(pick['bundle'])} purchases   /   Click for details"
        self.label(x+14, y+h-16, state.get("failed", hint), RED if state.get("failed") else MUTED, 9)

    def tile(self, i, x, y, w, h):
        c = self.canvas
        p = self.views[i] if i < len(self.views) else None
        d = p.latest[1] if p and p.latest else {}
        c.create_rectangle(x, y, x+w, y+h, fill=PANEL, outline=GRID)
        shop = p.job.get("shop", ()) if p and hasattr(p, "job") else ()
        if d.get("wave_ended") and shop and shop[-1]["arena"] == d.get("arena_id"):
            self.shop_tile(i, x, y, w, h, shop[-1])
            return
        evaluating = getattr(self, "show_runs", False)
        if evaluating:
            limit = self.local_runs
            completed = self.evaluation.finished[i]
            wave = d.get("wave") or (p.job.get("wave") if p else None) or "-"
            current = (p.job.get("run") if p else None) or min(limit, completed+1)
            title = f"Run {current}/{limit}   Wave {wave}/{self.config['waves']}"
            if completed >= limit:
                title = f"{limit}/{limit} runs complete"
            elif not self.thread:
                title = f"{completed}/{limit} runs saved"
        else:
            retries = getattr(p, "job", {}).get("repeats", 0)
            suffix = f"Retry {retries}/2" if retries else f"Trees {d.get('trees_destroyed', 0)}"
            title = f"Wave {d.get('wave') or '-'}   {suffix}"
        self.label(x+14, y+20, f"#{i+1}   {title}", BLUE, 10, True)
        if d.get("weapons"):
            gear, stats = build_lines(d, int((w-26)/7.6))
            c.create_line(x+12,y+h-48,x+w-12,y+h-48,fill=GRID)
            self.label(x+13,y+h-33,gear,INK,9,True)
            self.label(x+13,y+h-14,stats,MUTED,9)
            h -= 46
        status = p.status if p else "Ready"
        self.label(x+w-14, y+20, status, MINT if d.get("training") and self.thread else MUTED, 10, True, "e")
        player = (d.get("players") or [{}])[0]
        cx, cy = player.get("x", 0), player.get("y", 0)
        bounds = d.get("bounds") or [cx-1000, cy-1000, cx+1000, cy+1000]
        size = min(w-224, h-56)
        point = projection(bounds, size, size)
        def at(a, b):
            u,v = point(a,b)
            return x+(w-191-size)/2+u, y+36+(h-48-size)/2+v
        x0,y0 = at(*bounds[:2])
        x1,y1 = at(*bounds[2:])
        c.create_rectangle(x0,y0,x1,y1,fill=BG,outline="#41556d")
        for j in range(1,6):
            a,b = x0+(x1-x0)*j/6, y0+(y1-y0)*j/6
            c.create_line(a,y0,a,y1,fill=GRID)
            c.create_line(x0,b,x1,b,fill=GRID)
        if player and self.ranges.get():
            rings = {(w["current"]["range"], w["ranged"]) for w in d.get("loadout", ())}
            for radius, ranged in sorted(rings):
                segment = []
                for j in range(97):
                    angle = j * math.tau / 96
                    a, b = at(cx + radius*math.cos(angle), cy + radius*math.sin(angle))
                    inside = x0 <= a <= x1 and y0 <= b <= y1
                    if inside:
                        segment.extend((a, b))
                    if not inside or j == 96:
                        if len(segment) >= 4:
                            c.create_line(*segment, fill=BLUE if ranged else GOLD, dash=(4, 3))
                        segment = []
        risk = None
        if player and self.threats.get():
            risk, shots = predict(d)
            for hit, _, _, obj in shots[:12]:
                color = RED if hit <= 1 else GOLD
                a, b = at(obj["x"], obj["y"])
                if not (x0 <= a <= x1 and y0 <= b <= y1):
                    continue
                for t in (.25, .5, 1.):
                    u, v = at(obj["x"]+obj.get("vx", 0)*t, obj["y"]+obj.get("vy", 0)*t)
                    if not (x0 <= u <= x1 and y0 <= v <= y1):
                        break
                    c.create_line(a,b,u,v,fill=color,dash=(3,2))
                    c.create_oval(u-1,v-1,u+1,v+1,fill=color,outline="")
                    a,b = u,v
            a,b = at(cx,cy)
            for (dx,dy), score in zip(DIRECTIONS[1:], risk[1:]):
                u,v = a+dx*16,b+dy*16
                if x0 <= u <= x1 and y0 <= v <= y1:
                    color = RED if score >= .55 else GOLD if score > .1 else MINT
                    c.create_oval(u-2,v-2,u+2,v+2,fill=color,outline="")
        if not player:
            self.label((x0+x1)/2,(y0+y1)/2,"Waiting" if self.thread else "Preview",MUTED,10,True,"center")
        hovered = None
        for name, _, color in reversed(LAYERS):
            for item in d.get(name, []):
                a,b = at(item["x"],item["y"])
                if not (x0 <= a <= x1 and y0 <= b <= y1):
                    continue
                vx,vy = item.get("vx",0),item.get("vy",0)
                if self.vectors.get() and (vx or vy):
                    u,v = at(item["x"]+vx*.25,item["y"]+vy*.25)
                    c.create_line(a,b,max(x0,min(x1,u)),max(y0,min(y1,v)),fill=color,arrow="last",arrowshape=(4,5,2))
                if size < 350 and name not in ("players","trees","healing"):
                    r = 2 if name=="enemies" else 1.5
                    c.create_oval(a-r,b-r,a+r,b+r,fill=color,outline="")
                else:
                    self.marker(name,a,b,color)
                if self.pointer and name=="enemies" and math.dist(self.pointer,(a,b))<8:
                    hovered = item.get("kind") or "Unknown"
        if player and p and d.get("mode")=="AI":
            a,b = at(cx,cy)
            dx,dy = p.action
            c.create_line(a,b,a+dx*24,b+dy*24,fill=INK,width=2,arrow="last")
        left = x+w-180
        c.create_line(left-11,y+39,left-11,y+h-14,fill=GRID)
        rate = p.motion.get("decisions_per_game_second") if p else None
        first = ("Waves completed", p.episodes if p else "-")
        if evaluating:
            first = ("Runs saved", f"{completed} / {limit}")
        seconds = d.get("time_left")
        metrics = [first, ("Time left", f"{seconds:.1f} s" if seconds is not None else "-"),
                   ("HP",f"{player.get('hp','-')} / {player.get('max_hp','-')}"),
                   ("Kills / gold",f"{d.get('kills',0)} / {d.get('wallet',d.get('gold',0))}"),
                   ("Reward",f"{p.score:+.2f}" if p else "-"),
                   ("Actions / game s",f"{rate:.1f}" if rate else "-"),
                   ("Speed",f"{d.get('speed',self.tempo[0]):g}x")]
        if h>258:
            metrics += [("Near wall",str(p.motion["wall_pct"])+"%" if p and p.motion.get("wall_pct") is not None else "-"),
                        ("Reversals",p.motion.get("reversals",0) if p else "-")]
        if h>340:
            metrics += [("Enemies",len(d.get("enemies",[]))),("Trees",len(d.get("trees",[]))),
                        ("Shots",len(d.get("projectiles",[]))),("Damage",d.get("damage_taken",0))]
        if risk and h > 235:
            impact = min((hit for hit, _, _, _ in shots), default=2)
            metrics.append(("Shot impact", f"{impact:.2f} s" if impact <= 1 else "-"))
        if hovered:
            metrics[-1]=("Enemy",hovered[:14])
        for j,(k,v) in enumerate(metrics):
            line = y+51+j*min(30,(h-61)/len(metrics))
            self.label(left,line,k,MUTED,9)
            self.label(x+w-15,line,str(v),INK,9,True,"e")


class ExperimentMonitor(Dashboard):
    """Attach to the running experiment without owning its game connections."""

    def __init__(self, root, folder):
        from ab_live import channel
        self.root, self.folder = root, folder
        self.config = json.loads((folder/"experiment.json").read_text())
        self.streams = [channel(folder, i) for i in range(1, 5)]
        self.views = [None] * 4
        self.thread = True
        self.pointer = None
        self.tiles = {}
        self.tempo = [self.config["speed"]]
        self.ranges = tk.BooleanVar(value=True)
        self.vectors = tk.BooleanVar(value=False)
        root.title("BrotatoAI  /  Reference vs adaptive" if self.config.get("adaptive") else "BrotatoAI  /  Continued vs fresh")
        root.geometry("1220x840")
        root.minsize(1000, 700)
        self.canvas = tk.Canvas(root, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Button-1>", self.inspect)
        self.control = self.button("Stop and save", self.control_run, RED, INK)
        self.control.place(relx=1, x=-24, y=16, width=138, height=32, anchor="ne")
        self.threats = tk.BooleanVar(value=True)
        for i, (name, variable) in enumerate([("Ranges", self.ranges), ("Vectors", self.vectors), ("Risk", self.threats)]):
            tk.Checkbutton(root, text=name, variable=variable, bg=BG, fg=INK, selectcolor=PANEL,
                           activebackground=BG, activeforeground=INK).place(relx=1, x=-180-90*i, y=20, anchor="ne")
        from ab_progress import EvaluationProgress, History, PPO_METRICS
        self.triple = "labels" in self.config
        if self.triple:
            root.title("BrotatoAI  /  Three-model evaluation")
        self.evaluation = EvaluationProgress(folder, "ABC" if self.triple else "AB")
        self.local_runs = self.config["runs"] * len(self.evaluation.arms) // 4
        self.history = History(folder, self.config["waves"])
        self.metric = ttk.Combobox(root, values=[*METRICS, *PPO_METRICS], state="readonly")
        self.metric.current(0)
        self.wave_filter = ttk.Combobox(root, values=["All", *map(str, range(1, self.config["waves"]+1))],
                                       state="readonly")
        self.wave_filter.current(0)
        self.last_poll = 0
        self.selection = None
        self.started = 0
        self.phase = ""
        self.saved = {}
        self.tick()

    def comparison_panel(self, x, y, w, h):
        from ab_progress import PPO_METRICS
        c = self.canvas
        metric = self.metric.get()
        update_metric = metric in PPO_METRICS
        self.wave_filter.configure(state="disabled" if update_metric else "readonly")
        wave = self.wave_filter.get()
        now = time.monotonic()
        if self.selection != (metric, wave) or now - self.last_poll >= 1:
            self.selection = (metric, wave)
            self.last_poll = now
            self.history.refresh(metric, wave)
        stats = self.history.stats
        c.create_rectangle(x, y, x+w, y+h, fill=PANEL, outline=GRID)
        left, right = x+14, x+w-14
        self.label(left, y+21, "TRAINING", INK, 11, True)
        self.label(right, y+21, "10-update mean" if update_metric else "10-wave mean", MUTED, 9, anchor="e")
        self.metric.place(x=left, y=y+42, width=w-135, height=28)
        self.label(right-61, y+56, "Wave", MUTED, 9, anchor="e")
        self.wave_filter.place(x=right-55, y=y+42, width=55, height=28)
        colors = {"A": BLUE, "B": MINT}
        def fmt(value, decimals=1, suffix=""):
            return "-" if value is None else f"{value:.{decimals}f}{suffix}"
        decimals = 4 if metric == "Approx. KL" else 1
        points = [v for arm in "AB" for v in stats[arm]["points"]]
        for j, arm in enumerate("AB"):
            line = stats[arm]["points"]
            value = fmt(line[-1] if line else None, decimals)
            self.label(left+j*(w-28)/2, y+95, f"{arm}   {value}", colors[arm], 13, True)
        top, bottom = y+120, y+h-286
        c.create_rectangle(left, top, right, bottom, fill=BG, outline=GRID)
        if points:
            span = max(points)-min(points)
            pad = max(span*0.1, 0.0001 if update_metric else 0.1)
            lo, hi = min(points)-pad, max(points)+pad
            if metric.endswith("%"):
                lo, hi = 0, 100
            elif metric != "Reward":
                lo = max(0, lo)
            start, end = left+54, right-8
            for i in range(3):
                yy = top+12+(bottom-top-24)*i/2
                self.label(left+5, yy, fmt(hi-(hi-lo)*i/2, decimals), MUTED, 8)
                c.create_line(start, yy, end, yy, fill=GRID)
            width = max(len(v["points"]) for v in stats.values())
            for arm in "AB":
                line = stats[arm]["points"]
                if not line:
                    continue
                coords = []
                for i, value in enumerate(line):
                    xx = end-(len(line)-1-i)*(end-start)/max(1,width-1)
                    yy = bottom-12-(value-lo)/(hi-lo)*(bottom-top-24)
                    coords.extend((xx, yy))
                if len(line) > 1:
                    c.create_line(*coords, fill=colors[arm], width=2, dash=(6, 3) if arm == "B" else ())
                xx, yy = coords[-2:]
                c.create_oval(xx-3, yy-3, xx+3, yy+3, fill=colors[arm], outline="")
            unit = "updates" if update_metric else "waves"
            self.label(left, bottom+15, f"Last {width} {unit}", MUTED, 9)
            self.label(right, bottom+15, "Latest", MUTED, 9, anchor="e")
        else:
            self.label(x+w/2, (top+bottom)/2, "Waiting for samples", MUTED, 10, anchor="center")
        self.label(left, bottom+43, f"Wave {wave}" if wave != "All" else "All waves", INK, 10, True)
        rows = [("Completed", "count", 0, ""), ("Last reward", "latest", 2, ""), ("Avg reward", "reward", 2, ""),
                ("Survival", "survival", 0, "%"), ("Avg damage", "damage", 1, ""),
                ("Avg trees", "trees", 1, ""), ("Avg near wall", "wall", 1, "%")]
        for j, arm in enumerate("AB"):
            col = right-(1-j)*((w-28)*0.27)
            self.label(col, bottom+43, arm, colors[arm], 11, True, "e")
            for i, (name, key, digits, suffix) in enumerate(rows):
                yy = bottom+64+19*i
                if not j:
                    self.label(left, yy, name, MUTED, 9)
                self.label(col, yy, fmt(stats[arm][key], digits, suffix), INK, 10, True, "e")
            data = stats[arm]
            totals = [("Full clears / runs", f"{data['wins']}/{data['runs']}"),
                      ("Highest wave", data["highest"] or "-"), ("PPO updates", data["updates"])]
            for i, (name, value) in enumerate(totals):
                yy = bottom+211+24*i
                if not j:
                    self.label(left, yy, name, MUTED, 9)
                self.label(col, yy, str(value), colors[arm], 10, True, "e")
        c.create_line(left, bottom+192, right, bottom+192, fill=GRID)

    def draw_three(self, w, h):
        self.show_runs = True
        counts = self.evaluation.refresh()
        goal = self.config["runs"]
        self.label(24, 31, "BrotatoAI   /   A B C", INK, 16, True)
        self.label(265, 31, self.phase.upper(), GOLD, 10, True)
        self.label(394, 31, f"{sum(counts.values())} / {goal*3} runs", INK, 11, True)
        for i, arm in enumerate("ABC"):
            x, width = 24+i*(w-36)/3, (w-72)/3
            color = (BLUE, MINT, GOLD)[i]
            samples = [row["waves"] for log in self.evaluation.logs for row in log.rows if row.get("arm")==arm]
            average = f"{sum(samples)/len(samples):.2f}" if samples else "-"
            self.label(x, 76, f"{arm}   {self.config['labels'][i]}", color, 12, True)
            self.label(x+width, 76, f"{counts[arm]}/{goal}   Avg waves {average}", INK, 10, True, "e")
            self.canvas.create_rectangle(x,96,x+width,101,fill=GRID,outline="")
            self.canvas.create_rectangle(x,96,x+width*counts[arm]/goal,101,fill=color,outline="")
        for i,(x,y,cw,ch) in enumerate(cells(4,w-48,h-166)):
            self.tiles[i] = x+24,y+116,cw,ch
            v = self.views[i]
            if v:
                v.status = "Complete" if self.evaluation.finished[i]>=self.local_runs else "Model " + (v.job.get("variant") or "-")
            self.tile(i,*self.tiles[i])
        prefix = "Movement test   /   Shared frozen shop C   /   SMG" if self.config.get("shared_shop") else "Frozen policies"
        self.label(24,h-23,prefix+"   /   Click an arena for details. Closing this window leaves evaluation running.",MUTED,10)

    def control_run(self):
        if self.triple and self.phase == "Finished":
            self.three_results()
        elif self.phase == "Finished":
            self.comparison()
        elif self.phase == "Interrupted":
            script = "compare_three.py" if self.triple else "ab_train.py"
            subprocess.Popen([sys.executable, "-B", script, "--resume", str(self.folder)],
                             creationflags=subprocess.CREATE_NO_WINDOW)
            self.control.configure(state="disabled")
        else:
            (self.folder/"stop.request").touch()
            self.control.configure(text="Stopping...", state="disabled")

    def tick(self):
        from ab_live import read, active
        from ab_progress import training_eta
        from types import SimpleNamespace
        try:
            status = json.loads((self.folder/"status.json").read_text())
            phase = status["phase"]
            self.started = status.get("time", 0)
        except (ValueError, OSError):
            phase = self.phase
        if phase in ("Training", "Evaluating") and not active(self.folder):
            phase = "Interrupted"
        if phase != self.phase:
            self.phase = phase
            if phase == "Interrupted" and not self.triple:
                for arm in "AB":
                    try:
                        with zipfile.ZipFile(self.folder/arm/"latest.zip") as archive:
                            self.saved[arm] = int(json.loads(archive.read("data"))["num_timesteps"])
                    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
                        self.saved[arm] = self.config["starts"][arm]
            text = {"Finished": "A/B results", "Interrupted": "Resume both"}.get(phase, "Stop and save")
            if self.triple:
                text = {"Finished":"A/B/C results", "Interrupted":"Resume"}.get(phase, "Stop and save")
            self.control.configure(text=text, state="normal", bg=BLUE if phase in ("Finished","Interrupted") else RED)
        self.thread = phase in ("Training", "Evaluating")
        for i, stream in enumerate(self.streams):
            state = read(stream)
            if state:
                state["job"]["policy"] = SimpleNamespace(updates=state["updates"])
                self.views[i] = SimpleNamespace(**state)
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        c.delete("all")
        if self.triple:
            if w >= 990:
                self.draw_three(w, h)
            self.root.after(200, self.tick)
            return
        self.label(24, 31, "BrotatoAI    /    A vs B", INK, 16, True)
        self.label(290, 31, phase.upper(), GOLD, 11, True)
        if w >= 990:
            panel = min(350, max(280, int(w*0.256)))
            area = w - panel - 12
            self.comparison_panel(area-12, 116, panel, h-166)
            groups = []
            runs = self.config.get("runs", 0)
            self.show_runs = bool(runs and (phase in ("Evaluating", "Finished") or
                                  (phase == "Interrupted" and (self.folder/"eval").exists())))
            if self.show_runs:
                counts = self.evaluation.refresh()
                total = sum(counts.values())
                fraction = total / (2*runs)
                left, right = 413, w-433
                self.label(left, 22, f"{total} / {2*runs} runs", INK, 10, True)
                self.label(right, 22, f"{fraction:.1%}", MINT, 10, True, "e")
                c.create_rectangle(left,37,right,43,fill=GRID,outline="")
                c.create_rectangle(left,37,left+(right-left)*fraction,43,fill=MINT,outline="")
            adaptive = self.config.get("adaptive")
            names = ("Reference", "Adaptive") if adaptive else ("Continued", "Fresh")
            for j, (arm, name) in enumerate(zip("AB", names)):
                x = 24 + j * (area-36)/2
                width = (area-60)/2
                v = self.views[2*j]
                target = self.config["steps"]
                done = max(0, v.offset + v.total - self.config["starts"][arm]) if v else 0
                if phase == "Interrupted":
                    done = self.saved[arm] - self.config["starts"][arm]
                if adaptive and arm == "A":
                    groups.append((target, 0))
                elif v:
                    groups.append((done, v.total))
                caption = f"{done:,} / {target:,}   {done/target:.1%}"
                if self.show_runs:
                    done, target = counts[arm], runs
                    caption = f"{done} / {target} runs"
                elif adaptive and arm == "A":
                    done = target
                    caption = f"Frozen  /  {self.config['start']:,}"
                elif phase == "Finished":
                    done = target
                    caption = f"{self.config['starts'][arm]+target:,} steps"
                self.label(x, 75, f"{arm}    {name}", BLUE if not j else MINT, 13, True)
                self.label(x+width, 75, caption, INK, 10, True, "e")
                c.create_rectangle(x,96,x+width,101,fill=GRID,outline="")
                c.create_rectangle(x,96,x+width*min(1,done/target),101,fill=BLUE if not j else MINT,outline="")
            if phase == "Training" and self.started:
                eta = training_eta(time.time()-self.started, target, groups)
                if eta:
                    self.label(430, 31, f"Training left  ~{eta//60}h {eta%60:02d}m", MUTED, 10)
            order = (2, 3) if adaptive and not self.show_runs else (0, 2, 1, 3)
            self.tiles.clear()
            for cell, (x, y, cw, ch) in enumerate(cells(len(order),area-48,h-166)):
                i = order[cell]
                self.tiles[i] = (x+24,y+116,cw,ch)
                v = self.views[i]
                if v and not self.thread:
                    v.status = phase
                elif v and self.show_runs:
                    v.status = ("Complete" if self.evaluation.finished[i] >= runs//2 else
                                "Model " + (v.job.get("variant") or "-"))
                self.tile(i,*self.tiles[i])
            note = "Averages use up to 10 completed waves. Click an arena for details. Closing this monitor leaves training running."
            if adaptive and phase == "Training":
                note = "Only B trains. Risk dots show predicted danger by direction. Click an arena for build plans."
            if phase == "Interrupted":
                note = ("Evaluation paused. Resume both continues from saved runs." if self.show_runs else
                        "Interrupted. Resume restores both checkpoints. See error.log in the experiment directory.")
            elif phase == "Evaluating":
                note = "Frozen models alternate each run. Click an arena for equipment, stats and shop decisions."
            elif phase == "Finished":
                note = "Both trials are complete. Open A/B results to compare them."
            self.label(24,h-23,note,MUTED,10)
        self.root.after(200, self.tick)


if __name__ == "__main__":
    root = tk.Tk()
    latest = max((path for group in ("ab", "comparisons") for path in Path("runs", group).glob("*/status.json")),
                 key=lambda path: path.stat().st_mtime_ns, default=None)
    if (latest and (latest.parent.parent.name == "comparisons" or json.loads((latest.parent/"experiment.json").read_text()).get("transfer"))
            and json.loads(latest.read_text())["phase"] in ("Training", "Evaluating", "Interrupted")):
        ExperimentMonitor(root, latest.parent)
    else:
        Dashboard(root)
    root.mainloop()
