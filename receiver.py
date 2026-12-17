"""Read-only local telemetry. Python 3.10+, standard library only."""
import argparse
import json
import math
import os
import socket
import time
from pathlib import Path

WORKER = int(os.environ.get("BROTATOAI_WORKER", "0"))
if not 0 <= WORKER <= 8:
    raise ValueError("Choose a worker from 0 to 8.")
ADDRESS = ("127.0.0.1", 27841 + WORKER)
LIMIT = 2 ** 20


def error_message(error):
    # Windows may return localized system messages.
    if not isinstance(error, OSError):
        return str(error)
    code = getattr(error, "winerror", None) or error.errno
    if code in (10048, 98, 48):
        return f"Port {ADDRESS[1]} is in use. Close the other receiver and try again."
    if isinstance(error, FileExistsError):
        return f"File already exists. Choose a new filename. {error.filename}"
    if isinstance(error, TimeoutError):
        return "The connection timed out."
    detail = f" ({error.filename})" if error.filename else ""
    return f"{type(error).__name__} (system error {code}){detail}"


def frames(client):
    with client.makefile("rb") as stream:
        while line := stream.readline(LIMIT + 1):
            if len(line) > LIMIT or not line.endswith(b"\n"):
                raise ValueError("Frame exceeds the size limit or is incomplete")
            data = json.loads(line)
            if not isinstance(data, dict) or data.get("v") != 1:
                raise ValueError("Unsupported protocol version")
            for key in ("players", "enemies"):
                if not isinstance(data.get(key), list):
                    raise ValueError("Missing list of " + key)
                for unit in data[key]:
                    if not isinstance(unit, dict) or not all(
                        isinstance(unit.get(k), (int, float)) and math.isfinite(unit[k])
                        for k in ("x", "y")
                    ):
                        raise ValueError("Invalid unit position")
            yield data


def describe(data):
    players, enemies = data["players"], data["enemies"]
    if not players:
        return {"menu": "Connected. Start a wave.",
                "missing_units": "Unit lists unavailable. Check your game version."
                }.get(data.get("state"), "Waiting for a player...")
    p = players[0]
    near = min(enemies, key=lambda e: math.dist((p["x"], p["y"]), (e["x"], e["y"])), default=None)
    pos = lambda a: f"({a['x']:.0f}, {a['y']:.0f})"
    prefix = f"[{data['mode']}] " if "mode" in data else ""
    return (prefix + f"{'PAUSED ' if data.get('paused') else ''}Wave {data.get('wave')} | "
            f"HP {p.get('hp')}/{p.get('max_hp')} | P1 {pos(p)} | "
            f"Enemies {len(enemies)} | Nearest enemy {pos(near) if near else '-'}")


def serve(output=None):
    with socket.socket() as server:
        server.bind(ADDRESS)
        server.listen(1)
        print(f"BrotatoAI | 127.0.0.1:{ADDRESS[1]} | Waiting for the mod... Press Ctrl+C to stop.")
        while True:
            client, _ = server.accept()
            with client:
                client.settimeout(15)
                next_display = 0
                try:
                    for data in frames(client):
                        if output:
                            print(json.dumps(data, ensure_ascii=False), file=output, flush=True)
                        if time.monotonic() >= next_display:
                            print("\r" + describe(data).ljust(105), end="", flush=True)
                            next_display = time.monotonic() + 0.2
                except (ConnectionError, TimeoutError, ValueError, OverflowError) as exc:
                    print("\nStream interrupted.", error_message(exc))
            print("\nWaiting for the mod to reconnect...")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", type=Path, help="Save telemetry to a new JSONL file")
    args = parser.parse_args()
    try:
        if args.record:
            with args.record.open("x", encoding="utf-8") as out:
                serve(out)
        else:
            serve()
    except KeyboardInterrupt:
        print()
    except OSError as error:
        raise SystemExit(error_message(error))
