"""Exercise the actual mod over TCP in an isolated Godot 3 test project."""
import shutil
import movement_test
import contextlib
import io
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from control import Game
from receiver import frames

ROOT = Path(__file__).resolve().parent


def check(client):
    game = Game(client)
    states = game.states()
    first = next(states)
    assert first["wave"] == 3 and first["mode"] == "MANUAL"
    assert len(first["enemies"]) == 2 and first["enemies"][1]["x"] == 10
    assert len(first["projectiles"]) == 1 and first["projectiles"][0]["vx"] == -60
    assert len(first["healing"]) == 1 and first["healing"][0]["y"] == 51
    assert first["enemies"][0]["vy"] == -40
    assert first["enemies"][0]["kind"] == "test_foe"
    assert len(first["trees"]) == 1 and first["trees"][0]["hp"] == 18
    player = first["players"][0]
    assert first["materials"] == [{"x": 30, "y": 40}]
    assert (player["hp"], player["max_hp"]) == (18, 25)
    toggles = int(first["bot_toggle"])
    for _ in range(5):
        game.move(1, 0)
        row = next(states)
        toggles += int(row["bot_toggle"])
    assert toggles == 1, toggles
    assert row["mode"] == "REMOTE" and row["players"][0]["x"] > 40, row
    game.stop()
    next(states)
    stopped = next(states)
    assert stopped["mode"] == "REMOTE"
    assert next(states)["players"][0]["x"] == stopped["players"][0]["x"]
    game.manual()
    assert next(states)["mode"] == "MANUAL"
    game.move(0, 1)
    assert next(states)["mode"] == "REMOTE"
    for _ in range(9):
        row = next(states)
    assert row["mode"] == "MANUAL", row
    assert row["players"][0]["y"] > 40
    assert row["kills"] == 1 and row["damage_taken"] == 7, row
    game.move(-1, 0)
    assert next(states)["mode"] == "REMOTE"


with tempfile.TemporaryDirectory() as tmp, socket.socket() as server:
    project = Path(tmp)
    shutil.copy(ROOT / "project.godot", project)
    shutil.copytree(ROOT / "tests", project / "tests")
    base = project / "entities/units/movement_behaviors"
    base.mkdir(parents=True)
    shutil.copy(ROOT / "tests/mock_behavior.gd", base / "movement_behavior.gd")
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(8)
    port = server.getsockname()[1]
    mod = ROOT / "mods-unpacked/Konrad-BrotatoAI"
    entry = project / "external/mod_main.gd"
    entry.parent.mkdir()
    shutil.copy(mod / "remote_movement.gd", entry.parent)
    entry.write_text((mod / entry.name).read_text().replace("PORT = 27841", f"PORT = {port}"))
    fixture = project / "tests/fixture.gd"
    fixture.write_text(fixture.read_text().replace("res://mods-unpacked/Konrad-BrotatoAI/mod_main.gd",
                                                   entry.as_posix()))
    proc = subprocess.Popen([sys.argv[1], "--no-window", "--path", tmp,
                             "-s", "res://tests/fixture.gd"])
    try:
        conn, _ = server.accept()
        with conn:
            conn.settimeout(4)
            check(conn)
        conn, _ = server.accept()
        with conn:
            conn.settimeout(4)
            start = next(frames(conn))
            assert start["mode"] == "MANUAL"
            positions = []

            class Trace(Game):
                def states(self):
                    for row in super().states():
                        p = row["players"][0]
                        positions.append((p["x"], p["y"]))
                        yield row

            with contextlib.redirect_stdout(io.StringIO()):
                movement_test.run(Trace(conn))
            x, y = positions[0]
            assert max(a for a, _ in positions) > x + 75
            assert max(b for _, b in positions) > y + 75
            assert min(a for a, _ in positions) < x - 30
            assert abs(positions[-1][0] - x) < 25 and abs(positions[-1][1] - y) < 25
            stream = frames(conn)
            current = next(stream)
            conn.sendall(f"{current['seq']}|AI|1|0\n".encode())
            for _ in range(5):
                row = next(stream)
                if row["control_locked"]:
                    break
            assert row["deaths"] == 1 and row["run_lost"] and row["wave_ended"], row
            assert {"damage", "kill", "death", "wave_end", "defeat"} <= {e["type"] for e in row["events"]}
            assert row["control_locked"] and row["mode"] == "MANUAL", row
        print("PASS: Ctrl+Shift+K, telemetry, movement, stop, manual release, timeout, reconnect, square and circle")
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=5)

    # Run a second process with mock singletons. No game files or saves are used.
    from training import Episodes
    arena = project / "arena.tscn"
    arena.write_text('[gd_scene load_steps=2 format=2]\n'
                     '[ext_resource path="res://tests/training_arena.gd" type="Script" id=1]\n'
                     '[node name="Arena" type="Node"]\nscript = ExtResource( 1 )\n')
    fixture = project / "tests/training_fixture.gd"
    fixture.write_text(fixture.read_text().replace("res://mods-unpacked/Konrad-BrotatoAI/mod_main.gd",
                                                   entry.as_posix()))
    proc = subprocess.Popen([sys.argv[1], "--no-window", "--path", tmp,
                             "-s", "res://tests/training_fixture.gd"])
    try:
        conn, _ = server.accept()
        with conn:
            conn.settimeout(4)
            game = Game(conn, "AI")
            episodes = Episodes(game, 2)
            initial = next(episodes.stream)
            assert not initial["training"]
            conn.sendall(f"RESET|{initial['arena_id']}|{initial['ms']}\n".encode())
            assert next(episodes.stream)["arena_id"] == initial["arena_id"]
            for rate, expected in [(2, "cleared"), (2, "death"), (10, "cleared")]:
                episodes.speed = rate
                row = episodes.reset()
                assert row["character"] == "test_character" and row["gold"] == 4
                assert episodes.hold(True)["paused"]
                import time
                time.sleep(0.35)
                assert not episodes.hold(False)["paused"]
                result = None
                speeds = []
                while not result:
                    row, score, result = episodes.step((1, 0))
                    speeds.append(row["speed"])
                    if row["speed"] == 10:
                        assert row["physics_hz"] == initial["physics_hz"] * 5
                assert result == expected and rate in speeds and speeds[-1] == 1, (result, speeds)
            assert row["physics_hz"] == initial["physics_hz"]
            game.manual()
            assert not next(episodes.stream)["training"]
        print("PASS: arming, three resets, loadout, death, clear and speed restoration")
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=5)
