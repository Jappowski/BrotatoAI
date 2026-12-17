import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clients import paths, prepare


class IsolatedClientTests(unittest.TestCase):
    def test_isolated_names(self):
        for index in (0, 9):
            with self.assertRaises(ValueError):
                paths(Path("game"), index)
        first = paths(Path("game"), 1)
        second = paths(Path("game"), 2)
        self.assertTrue(all(a != b for a, b in zip(first, second)))
        self.assertEqual((first[2], second[2]), (27842, 27843))

    def test_separate_configs(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp).resolve()
            (game / "Brotato.exe").touch()
            (game / "Brotato.pck").touch()
            (game / "override.cfg").write_text("unchanged")
            with patch("clients.os.link", side_effect=lambda src, dest: dest.touch()), \
                    patch.object(Path, "samefile", return_value=True):
                for i in [1, 2, 1]:
                    folder = prepare(game, i).parent
                    self.assertIn(f"BrotatoAI/worker-{i:02d}", (folder/"override.cfg").read_text())
                    self.assertIn(f"const PORT = {27841+i}", (folder/"mod_main.gd").read_text())
                (folder/"override.cfg").write_text("custom")
                with self.assertRaises(ValueError):
                    prepare(game, 1)
            self.assertEqual((game/"override.cfg").read_text(), "unchanged")
            self.assertFalse((game/"steam_appid.txt").exists())
