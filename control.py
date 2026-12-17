"""Single-player movement commands for the BrotatoAI telemetry connection."""
import math
from contextlib import contextmanager
import socket
import time

from receiver import ADDRESS, frames


class Game:
    def __init__(self, client, mode="REMOTE"):
        if mode not in ("REMOTE", "BOT", "AI"):
            raise ValueError("Expected REMOTE, BOT or AI")
        self.client = client
        self.mode = mode
        self.observer = None
        self.sample = None

    def states(self):
        for state in frames(self.client):
            if self.observer:
                self.observer(state)
            if "control_ready" not in state:
                raise RuntimeError("Update the mod and restart Brotato to enable movement.")
            if state.get("control_locked"):
                raise RuntimeError("Ctrl+Shift+K pressed. Manual control restored.")
            self.sample = state["seq"] if state["control_ready"] else None
            yield state
            self.sample = None
        raise ConnectionError("The game disconnected.")

    def move(self, x, y):
        if self.sample is None:
            raise RuntimeError("Wait for a new controllable frame before moving.")
        if not all(math.isfinite(v) and abs(v) <= 1 for v in (x, y)):
            raise ValueError("Each component must be finite and between -1 and 1.")
        scale = max(1.0, math.hypot(x, y))
        line = f"{self.sample}|{self.mode}|{x/scale:.8f}|{y/scale:.8f}\n"
        self.client.sendall(line.encode("ascii"))
        self.sample = None

    def stop(self):
        self.move(0, 0)

    def manual(self):
        self.sample = None
        self.client.sendall(b"MANUAL\n")


@contextmanager
def connect(mode="REMOTE", stop=None, address=ADDRESS, launch=None):
    with socket.socket() as server:
        server.bind(address)
        server.listen(1)
        print(f"{mode} | Waiting for Brotato on {address[1]}. Press Ctrl+Shift+K in the game to cancel.")
        process = launch() if launch else None
        deadline = time.monotonic() + 60
        server.settimeout(0.25)
        while True:
            if process and (process.poll() is not None or time.monotonic() > deadline):
                raise RuntimeError(f"Worker on port {address[1]} failed to connect. Check the game log.")
            if stop is not None and stop.is_set():
                raise InterruptedError("Cancelled")
            try:
                client, _ = server.accept()
                break
            except socket.timeout:
                continue
        with client:
            client.settimeout(10)
            game = Game(client, mode)
            try:
                yield game
            finally:
                try:
                    game.manual()
                except OSError:
                    pass
