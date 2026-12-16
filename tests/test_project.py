import socket
import tempfile
import unittest
import zipfile
from pathlib import Path
from receiver import frames, describe, error_message
from start import install, PACKAGE


class Checks(unittest.TestCase):
    def test_install(self):
        with tempfile.TemporaryDirectory() as folder:
            game = Path(folder)
            (game / "Brotato.exe").touch()
            cfg = game / "override.cfg"
            cfg.write_text("custom")
            with self.assertRaises(ValueError):
                install(game)
            self.assertEqual(cfg.read_text(), "custom")
            cfg.rename(game / "custom.cfg")
            target = install(game)
            self.assertIn((target / "mod_main.gd").resolve().as_posix(), cfg.read_text(encoding="utf-8"))
            self.assertEqual(install(game), target)
            with zipfile.ZipFile(PACKAGE) as archive:
                for name in ("manifest.json", "remote_movement.gd", "mod_main.gd"):
                    path = "mods-unpacked/Konrad-BrotatoAI/" + name
                    self.assertEqual(archive.read(path), (PACKAGE.parent / path).read_bytes())
                    self.assertEqual(archive.read(path), (target / name).read_bytes())
            target = target / 'manifest.json'
            target.write_bytes(b"other")
            with self.assertRaises(ValueError):
                install(game)
            self.assertEqual(target.read_bytes(), b"other")

    def test_english_console(self):
        data = {"state": "menu", "players": [], "enemies": []}
        self.assertEqual(describe(data), "Connected. Start a wave.")
        data.update(state="wave", wave=3, paused=True,
                    players=[dict(x=30, y=40, hp=18, max_hp=25)],
                    enemies=[dict(x=10, y=20)])
        self.assertEqual(describe(data),
                         "PAUSED Wave 3 | HP 18/25 | P1 (30, 40) | Enemies 1 | Nearest enemy (10, 20)")
        self.assertIn("Port 27841 is in use", error_message(OSError(10048, "localized")))

    def test_stream(self):
        a, b = socket.socketpair()
        with a, b:
            line = b'{"v":1,"players":[],"enemies":[]}\n'
            a.sendall(line[:12])
            a.sendall(line[12:] + line + b'{"v":')
            a.shutdown(socket.SHUT_WR)
            stream = frames(b)
            self.assertEqual(next(stream), next(stream))
            with self.assertRaises(ValueError):
                next(stream)
