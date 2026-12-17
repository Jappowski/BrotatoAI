"""Run short PPO sessions on mock Godot arenas, never on a real save."""
import argparse
import contextlib
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
from unittest.mock import patch

import ppo
from control import Game

ROOT = Path(__file__).resolve().parent
ENGINE = Path(sys.argv[1]).resolve()


@contextlib.contextmanager
def mock_connection(mode, stop, address=None):
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as server:
        project = Path(tmp)
        shutil.copy(ROOT / "project.godot", project)
        shutil.copytree(ROOT / "tests", project / "tests")
        if address and address[1] == 27843:
            arena = project / "tests/training_arena.gd"
            arena.write_text(arena.read_text().replace("+ 600", "+ 6500").replace("ticks >= 20", "ticks >= 31"))
        base = project / "entities/units/movement_behaviors"
        base.mkdir(parents=True)
        shutil.copy(ROOT / "tests/mock_behavior.gd", base / "movement_behavior.gd")
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        server.settimeout(10)
        mod = ROOT / "mods-unpacked/Konrad-BrotatoAI"
        entry = project / "mods-unpacked/Konrad-BrotatoAI/mod_main.gd"
        entry.parent.mkdir(parents=True)
        shutil.copy(mod / "remote_movement.gd", entry.parent)
        entry.write_text((mod / entry.name).read_text().replace("PORT = 27841", f"PORT = {server.getsockname()[1]}"))
        (project / "arena.tscn").write_text('[gd_scene load_steps=2 format=2]\n'
            '[ext_resource path="res://tests/training_arena.gd" type="Script" id=1]\n'
            '[node name="Arena" type="Node"]\nscript = ExtResource( 1 )\n')
        proc = subprocess.Popen([str(ENGINE), "--no-window", "--path", tmp,
                                 "-s", "res://tests/training_fixture.gd"])
        try:
            conn, _ = server.accept()
            with conn:
                conn.settimeout(5)
                game = Game(conn, mode)
                try:
                    yield game
                finally:
                    game.manual()
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=5)


def session(resume=None, watch=None):
    args = argparse.Namespace(speed=2, steps=32, episodes=2, resume=resume, watch=watch)
    progress = ppo.Progress(args)
    ppo.execute(args, progress)
    assert progress.episodes > 0
    return progress


def short_model(*args, **kwargs):
    kwargs.update(n_steps=16, batch_size=8, n_epochs=2, verbose=0)
    return real_model(*args, **kwargs)


real_model = ppo.PPO
if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, patch.object(ppo, "ROOT", Path(tmp)), \
            patch("brotato_env.connect", mock_connection):
        with patch.object(ppo, "PPO", short_model):
            first = session()
        assert first.steps == 32
        assert (first.path / "best.zip").is_file()
        assert list(first.path.rglob("events.out.tfevents.*"))
        second = session(resume=first.path / "latest.zip")
        assert real_model.load(second.path / "latest.zip").num_timesteps == 64
        last = session(watch=second.path / "best.zip")
        assert last.episodes == 2
        print("PASS: live mock PPO, updates, TensorBoard, checkpoints, resume and playback")
