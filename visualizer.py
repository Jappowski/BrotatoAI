"""Live single-player arena monitor. All Tk operations stay on the main thread."""
import math
import socket
import threading
import time
import tkinter as tk

from bot import choose
from control import Game
from receiver import ADDRESS, frames, error_message, WORKER

BG, PANEL, GRID = "#0b111c", "#121d2b", "#213247"
INK, MUTED = "#f1f6fc", "#a0b4ca"
MINT, RED, BLUE, GOLD, PINK = "#54e1b5", "#ff7179", "#76c6ff", "#ffce66", "#ee99ff"
LAYERS = [("players", "Player", MINT), ("enemies", "Enemies", RED),
          ("projectiles", "Shots", GOLD), ("materials", "Materials", BLUE),
          ("healing", "Healing", PINK), ("trees", "Trees", "#b8e566")]


def phase(data):
    if not data:
        return "Offline"
    if data.get("state") == "menu":
        return "Menu"
    for key, name in (("run_lost", "Defeat"), ("run_won", "Victory"),
                      ("wave_ended", "Wave over"), ("paused", "Paused")):
        if data.get(key):
            return name
    if data.get("deaths") and not data.get("players"):
        return "Player down"
    return "In wave" if data.get("players") else "Waiting"


def projection(bounds, width, height):
    left, top, right, bottom = bounds
    scale = min(width / max(1, right-left), height / max(1, bottom-top))
    cx, cy = (left+right)/2, (top+bottom)/2

    def point(x, y):
        return width/2 + (x-cx)*scale, height/2 + (y-cy)*scale

    return point


def key(data):
    if (data.get("state") == "wave" and not data.get("control_locked")
            and (data.get("control_ready") or data.get("paused"))
            and len(data["players"]) == 1 and not data.get("wave_ended")):
        return data.get("arena_id"), data["wave"], data["players"][0]["id"]


class Feed:
    def __init__(self):
        self.latest = None
        self.request = None
        self.status = "Waiting for Brotato"
        self.server = socket.socket()
        self.server.bind(ADDRESS)
        self.server.listen(1)
        threading.Thread(target=self.worker, daemon=True).start()

    def worker(self):
        while True:
            client, _ = self.server.accept()
            self.status = "Connected"
            try:
                with client:
                    client.settimeout(4)
                    self.consume(client)
            except (OSError, ValueError, OverflowError, KeyError, TypeError) as exc:
                self.status = error_message(exc)
            else:
                self.status = "Waiting for reconnect"
            finally:
                self.request = None
                self.latest = None

    def consume(self, client):
        game = Game(client, "BOT")
        previous = (0, 0)
        active = False
        for data in frames(client):
            identity = key(data)
            if data.get("bot_toggle") and identity and not data.get("paused"):
                self.request = None if self.request else identity
            requested = self.request
            if requested is None or requested != identity or data.get("paused"):
                # Only a new request made while paused may wait for resume.
                if requested is not None and (active or requested != identity):
                    self.request = None
                if active:
                    game.manual()
                previous = (0, 0)
                active = False
            else:
                previous = choose(data, previous)
                game.sample = data["seq"]
                game.move(*previous)
                active = True
            self.latest = (time.monotonic(), data)


class Monitor:
    def __init__(self, root, feed):
        self.root, self.feed = root, feed
        root.title("BrotatoAI  /  Arena monitor" + (f"  /  Worker {WORKER}" if WORKER else ""))
        root.geometry("1060x720")
        root.minsize(820, 560)
        root.configure(bg=BG)
        self.canvas = tk.Canvas(root, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.pointer = None
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Leave>", lambda _: self.hover(None))
        self.vectors = tk.BooleanVar(value=True)
        self.toggle = tk.Checkbutton(root, text="Motion vectors", variable=self.vectors,
                                     bg=BG, fg=INK, selectcolor=PANEL, activebackground=BG,
                                     activeforeground=MINT, font=("Segoe UI", 10))
        self.toggle.place(relx=1, x=-24, y=20, anchor="ne")
        self.button = tk.Button(root, text="Start bot", command=self.control, relief="flat",
                                font=("Segoe UI", 11, "bold"), bd=0, cursor="hand2")
        self.button.place(relx=1, rely=1, x=-34, y=-55, anchor="se", width=210, height=38)
        self.last = None
        self.displayed = None
        self.tick()

    def hover(self, event):
        self.pointer = (event.x, event.y) if event else None
        self.last = None

    def control(self):
        self.feed.request = None if self.feed.request else self.displayed

    def tick(self):
        latest = self.feed.latest
        stale = latest is not None and time.monotonic() - latest[0] > 1
        data = latest[1] if latest and not stale else {}
        status = "Stream stalled" if stale else self.feed.status
        if stale:
            self.feed.request = None
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        stamp = (w, h, status, latest and latest[0], self.vectors.get(), self.feed.request)
        if w > 500 and stamp != self.last:
            self.draw(w, h, data, status)
            self.last = stamp
        self.root.after(40, self.tick)

    def label(self, x, y, text, color=INK, size=10, bold=False, anchor="w"):
        self.canvas.create_text(x, y, text=text, fill=color, anchor=anchor,
                                font=("Segoe UI", size, "bold" if bold else "normal"))

    def draw(self, w, h, data, status):
        c = self.canvas
        c.delete("all")
        side = w-260
        self.label(22, 32, "BrotatoAI", INK, 17, True)
        self.label(165, 33, "ARENA MONITOR", MUTED, 10, True)
        self.label(side-20, 33, status[:38], MINT if data else GOLD, 10, True, "e")
        c.create_rectangle(side, 65, w-18, h-18, fill=PANEL, outline=GRID)
        left = side+16
        players = data.get("players", [])
        p = players[0] if players else {}
        self.label(left, 91, phase(data), MINT, 15, True)
        mode = data.get("mode", "OFFLINE")
        self.label(w-34, 91, mode, MINT if mode == "BOT" else MUTED, 9, True, "e")
        seconds = data.get("time_left")
        clock = f"{seconds:.1f} s" if seconds is not None else "-"
        hp, maximum = p.get("hp"), p.get("max_hp")
        self.label(left, 128, f"Wave  {data.get('wave') or '-'}", INK, 12, True)
        self.label(w-34, 128, clock, INK, 12, True, "e")
        health = f"{hp} / {maximum}" if hp is not None else "-"
        self.label(left, 162, "Health", MUTED)
        self.label(w-34, 162, health, INK, 11, True, "e")
        c.create_rectangle(left, 180, w-34, 187, fill=GRID, outline="")
        if maximum and hp:
            c.create_rectangle(left, 180, left+210*max(0, min(1, hp/maximum)), 187, fill=MINT, outline="")
        for i, (name, title, color) in enumerate(LAYERS[1:]):
            y = 207+i*22
            self.marker(name, left+5, y, color)
            self.label(left+21, y, title, MUTED)
            self.label(w-34, y, str(len(data.get(name, []))), INK, 11, True, "e")
        c.create_line(left, 312, w-34, 312, fill=GRID)
        for i, (title, field) in enumerate([("Kills", "kills"), ("Damage taken", "damage_taken"),
                                             ("Deaths", "deaths")]):
            self.label(left, 334+i*26, title, MUTED)
            self.label(w-34, 334+i*26, str(data.get(field, "-")), INK, 11, True, "e")
        if h >= 630:
            self.label(left, 425, "RECENT EVENTS", MUTED, 9, True)
            for i, event in enumerate(reversed(data.get("events", []))):
                y = 452+i*23
                if y > h-115:
                    break
                kind = event["type"]
                text = kind.replace("_", " ").capitalize()
                if kind == "damage":
                    text += f"  -{event['value']}"
                self.label(left, y, text, RED if kind in ("damage", "death", "defeat") else INK)
                age = max(0, (data["ms"]-event["ms"])/1000)
                self.label(w-34, y, f"{age:.1f}s ago", MUTED, 9, anchor="e")
        self.displayed = key(data) if "arena_id" in data else None
        requested = bool(self.feed.request)
        if data.get("control_locked"):
            title, hint = "Manual lock", "Restart monitor to unlock"
        elif requested and data.get("paused"):
            title, hint = "Cancel start", "Waiting for resume"
        elif requested and mode == "BOT":
            title, hint = "Stop bot", "Ctrl+Shift+K locks manual"
        elif requested:
            title, hint = "Cancel start", "Starting - awaiting game"
        elif self.displayed:
            title = "Start on resume" if data.get("paused") else "Start bot for this wave"
            hint = "Ctrl+Shift+B in game"
        else:
            title = "Bot unavailable"
            hint = "Waiting for solo wave" if not data.get("wave_ended") else "Wave ended"
        self.button.configure(text=title,
                              state="normal" if requested or self.displayed else "disabled",
                              bg=RED if requested else MINT if self.displayed else GRID,
                              fg=BG, disabledforeground=MUTED)
        self.label(side+121, h-36, hint, MUTED, 9, anchor="center")
        self.map(side-40, h-138, data, p)
        for i, (name, title, color) in enumerate(LAYERS):
            x = 26+i*(side-40)/len(LAYERS)
            self.marker(name, x, h-39, color)
            self.label(x+13, h-39, title, MUTED, 9)

    def marker(self, name, x, y, color):
        c = self.canvas
        if name == "trees":
            c.create_line(x, y, x, y+7, fill=color, width=2)
            c.create_polygon(x, y-7, x-6, y+7, x+6, y+7, fill=color)
        elif name == "healing":
            c.create_line(x-5, y, x+5, y, width=3, fill=color)
            c.create_line(x, y-5, x, y+5, width=3, fill=color)
        elif name == "materials":
            c.create_polygon(x-4, y, x, y-4, x+4, y, x, y+4, fill=color)
        else:
            r = {"players": 6, "enemies": 4, "projectiles": 3}[name]
            c.create_oval(x-r, y-r, x+r, y+r, outline="", fill=color)
            if name == "players":
                c.create_oval(x-10, y-10, x+10, y+10, outline=color, width=2)

    def map(self, width, height, data, player):
        c = self.canvas
        bounds = data.get("bounds")
        if not bounds:
            x, y = player.get("x", 0), player.get("y", 0)
            bounds = [x-1000, y-1000, x+1000, y+1000]
        offset = getattr(self, "map_offset", 0)
        project = projection(bounds, width-24, height-24-offset)

        def at(x, y):
            a, b = project(x, y)
            return a+32, b+77+offset

        x0, y0 = at(*bounds[:2])
        x1, y1 = at(*bounds[2:])
        c.create_rectangle(x0, y0, x1, y1, fill="#101a28", outline="#435875")
        for i in range(1, 10):
            x = x0+(x1-x0)*i/10
            y = y0+(y1-y0)*i/10
            c.create_line(x, y0, x, y1, fill=GRID)
            c.create_line(x0, y, x1, y, fill=GRID)
        if data.get("state") != "wave":
            text = "Start a wave in Brotato" if data else "Waiting for telemetry"
            if data.get("state") == "missing_units":
                text = "Unit lists unavailable"
            elif data.get("state") == "waiting":
                text = phase(data)
            self.label((x0+x1)/2, (y0+y1)/2, text, MUTED, 14, True, "center")
            return
        if not data.get("bounds"):
            self.label(x0+10, y0+15, "LOCAL VIEW", MUTED, 9)
        hover = None
        for name, _, color in reversed(LAYERS):
            for item in data.get(name, []):
                x, y = at(item["x"], item["y"])
                if not (x0 <= x <= x1 and y0 <= y <= y1):
                    continue
                vx, vy = item.get("vx", 0), item.get("vy", 0)
                if self.vectors.get() and math.hypot(vx, vy) > 1:
                    a, b = at(item["x"]+vx*0.25, item["y"]+vy*0.25)
                    c.create_line(x, y, min(x1, max(x0, a)), min(y1, max(y0, b)),
                                  fill=color, arrow="last", arrowshape=(5, 6, 2))
                self.marker(name, x, y, color)
                if self.pointer and name == "enemies" and math.dist(self.pointer, (x, y)) <= 10:
                    hover = (x, y, item)
        if hover:
            x, y, item = hover
            text = f"{item.get('kind') or 'Unknown'}   HP {item.get('hp', '?')}"
            x = max(135, min(x, width-95))
            y = max(y0+17, y-23)
            c.create_rectangle(x-108, y-14, x+108, y+14, outline=RED, fill=PANEL)
            self.label(x, y, text[:29], INK, 10, True, "center")


def main():
    feed = Feed()
    root = tk.Tk()
    Monitor(root, feed)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except OSError as exc:
        raise SystemExit(error_message(exc))
