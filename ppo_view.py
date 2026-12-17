"""PPO dashboard layered on the standard arena monitor."""
from statistics import mean

from visualizer import Monitor, projection, BG, PANEL, GRID, INK, MUTED, MINT, GOLD, BLUE, RED


class TrainingMonitor(Monitor):
    map_offset = 86

    def __init__(self, root, progress, restart=None):
        self.restart = restart
        super().__init__(root, progress)
        root.title("BrotatoAI  /  PPO")
        root.geometry("1160x800")
        root.minsize(940, 700)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def close(self):
        if self.feed.done.is_set():
            self.root.destroy()
        else:
            self.control()

    def can_resume(self):
        p = self.feed
        return bool(self.restart and p.done.is_set() and
                    (p.watch or p.goal is None or p.offset + getattr(p, "total_steps", p.steps) < p.goal))

    def control(self):
        if self.can_resume():
            self.restart()
        elif self.feed.done.is_set():
            self.root.destroy()
        else:
            self.feed.stop.set()
            self.button.configure(text="Stopping...", state="disabled")

    def tick(self):
        p = self.feed
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        latest = p.latest
        stamp = (w, h, p.status, latest and latest[0], self.vectors.get(),
                 p.done.is_set(), p.stop.is_set(), p.steps, p.offset, p.awake.active)
        if w >= 900 and self.last != stamp:
            self.draw(w, h, latest[1] if latest else {}, p.status)
            self.last = stamp
        self.root.after(50, self.tick)

    def draw(self, w, h, data, status):
        p = self.feed
        super().draw(w, h, data, status)
        c = self.canvas
        c.create_rectangle(150, 8, 320, 55, fill=BG, outline="")
        self.label(165, 33, "PPO  /  REPLAY" if p.watch else "PPO  /  TRAINING", BLUE, 10, True)
        side = w-260
        left, right = side+16, w-34
        c.create_rectangle(side+1, 313, w-19, h-19, fill=PANEL, outline="")
        done = p.done.is_set()
        count = p.episodes if p.watch else p.offset + getattr(p, "total_steps", p.steps)
        title = "Episodes" if p.watch else "Steps"
        self.label(left, 336, title, MUTED)
        self.label(right, 336, f"{count:,} / {p.target:,}", INK, 10, True, "e")
        c.create_rectangle(left, 355, right, 361, fill=GRID, outline="")
        c.create_rectangle(left, 355, left+210*min(1, count/p.target), 361, fill=MINT, outline="")
        history = p.history
        rows = [("Completed", f"{p.episodes}  /  {p.speed:g}x"),
                ("Kills  /  gold", f"{data.get('kills', 0)}  /  {data.get('gold', 0)}"),
                ("Damage taken", data.get("damage_taken", 0)),
                ("Episode reward", f"{p.score:+.2f}"),
                ("Mean (last 10)", f"{mean(history[-10:]):+.2f}" if history else "-"),
                ("Bot at same speed", f"{p.reference:+.2f}" if p.reference is not None else "No data")]
        for i, (name, value) in enumerate(rows):
            self.label(left, 384+25*i, name, MUTED)
            self.label(right, 384+25*i, str(value), INK, 10, True, "e")
        top, bottom = 553, h-112
        self.label(left, 537, "REWARD  /  LAST 50", MUTED, 9, True)
        c.create_rectangle(left, top, right, bottom, fill=BG, outline=GRID)
        if history:
            low, high = min(history)-1, max(history)+1
            if p.reference is not None:
                low, high = min(low, p.reference-1), max(high, p.reference+1)
            def level(value):
                return bottom-(value-low)*(bottom-top)/(high-low)
            if p.reference is not None:
                y = level(p.reference)
                c.create_line(left, y, right, y, fill=GOLD, dash=(4, 3))
            points = [(left+5+200*i/max(1, len(history)-1), level(v)) for i, v in enumerate(history)]
            if len(points) > 1:
                c.create_line(*points, fill=MINT, width=2)
            x, y = points[-1]
            c.create_oval(x-3, y-3, x+3, y+3, fill=MINT, outline="")
        else:
            self.label(left+105, (top+bottom)/2, "Awaiting first episode", MUTED, 9, anchor="center")
        finished_label = "Close"
        if self.can_resume():
            finished_label = "Replay again" if p.watch else "Resume session" if p.steps or p.offset else "Retry session"
        self.button.configure(text=finished_label if done else "Stopping..." if p.stop.is_set() else
                              "Stop playback" if p.watch else "Stop and save",
                              state="normal" if done or not p.stop.is_set() else "disabled",
                              bg=MINT if done else RED)
        self.label(left+105, h-36, "Close window to exit" if done else "Awake  /  Ctrl+Shift+K" if p.awake.active else "Ctrl+Shift+K in game",
                   MUTED, 9, anchor="center")
        c.create_rectangle(22, 65, side-18, 147, fill=PANEL, outline=GRID)
        metrics = p.motion
        rate = metrics.get("decisions_per_game_second")
        wall = metrics.get("wall_pct")
        columns = [("PPO UPDATE", f"{p.updates:,}"),
                   ("INPUTS", f"{p.features}"),
                   ("ACTIONS / GAME S", f"{rate:.1f}" if rate is not None else "-"),
                   ("NEAR WALL", f"{wall:.1f}%" if wall is not None else "-"),
                   ("REVERSALS", str(metrics.get("reversals", 0)))]
        for i, (name, value) in enumerate(columns):
            x = 35 + (side-50) * i/5
            self.label(x, 81, name, MUTED, 8, True)
            self.label(x, 103, value, GOLD if i == 2 and rate and rate < 6 else INK, 12, True)
        kinds = metrics.get("enemy_types", {})
        mix = ", ".join(f"{kind} x{n}" for kind, n in sorted(kinds.items(), key=lambda pair: -pair[1])[:3])
        self.label(35, 131, f"{p.source}   /   {p.checkpoint:,} initial steps   /   {mix or 'Waiting for enemies'}"[:86], BLUE, 9)

        if done and p.error:
            c.create_rectangle(26, 66, side-25, 115, fill=PANEL, outline=GRID)
            self.label(40, 90, p.error[:74], GOLD, 10, True)
        if not data.get("training") and not done:
            c.create_rectangle(26, 66, side-25, 111, fill=PANEL, outline=GRID)
            self.label(40, 88, "Test profile   /   Solo wave 1   /   Ctrl+Shift+T to authorize restarts", GOLD, 11, True)

    def map(self, width, height, data, player):
        super().map(width, height, data, player)
        if data.get("mode") != "AI" or not player:
            return
        x, y = player["x"], player["y"]
        bounds = data.get("bounds") or [x-1000, y-1000, x+1000, y+1000]
        u, v = projection(bounds, width-24, height-24-self.map_offset)(x, y)
        v += self.map_offset
        dx, dy = self.feed.action
        if abs(dx) + abs(dy) < 0.001:
            return
        self.canvas.create_line(u+32, v+77, u+32+36*dx, v+77+36*dy,
                                fill=INK, width=3, arrow="last", arrowshape=(8, 10, 4))
