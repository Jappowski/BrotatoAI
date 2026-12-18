import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clients import paths, prepare
from dashboard import cells, LOADOUTS, SPEEDS, loadout


class DashboardTests(unittest.TestCase):
    def test_build_summary(self):
        from dashboard import build_lines
        frame = dict(weapons=["weapon_smg_2"] * 3 + ["weapon_revolver_1"],
                     items=["character_well_rounded", "item_lens"], stats=dict(stat_armor=3))
        names, stats = build_lines(frame, 50)
        self.assertEqual(names, "3x SMG T2  /  Revolver T1")
        self.assertIn("Weapons 4   Items 1   Armor 3", stats)
        self.assertIn("+1", build_lines(frame, 15)[0])

    def test_grid(self):
        for count in range(1, 5):
            tiles = list(cells(count, 1000, 500))
            self.assertEqual(len(tiles), count)
            for i, (x, y, w, h) in enumerate(tiles):
                self.assertTrue(0 <= x < x+w <= 1000 and 0 <= y < y+h <= 500)
                for a, b, c, d in tiles[:i]:
                    self.assertTrue(x+w <= a or a+c <= x or y+h <= b or b+d <= y)

    def test_loadout(self):
        self.assertEqual(loadout("Well-Rounded", "SMG", 0), ("character_well_rounded", "weapon_smg_1", 0))
        for name, options in LOADOUTS.items():
            for weapon in options:
                self.assertEqual(loadout(name, weapon, 5)[2], 5)
        for weapon, danger in [("SMG", 1), ("Fist", 6)]:
            with self.assertRaises(ValueError):
                loadout("Brawler", weapon, danger)
        self.assertEqual(tuple(sorted(set(SPEEDS))), SPEEDS)

    def test_worker_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp).resolve()
            (game / "Brotato.exe").touch()
            (game / "Brotato.pck").touch()
            with patch("clients.os.link", side_effect=lambda src, dest: dest.touch()), \
                    patch.object(Path, "samefile", return_value=True):
                for i in range(1, 5):
                    folder = prepare(game, i, True).parent
                    self.assertNotEqual(folder, paths(game, i)[0])
                    self.assertIn(f"arena-{i:02d}", (folder / "override.cfg").read_text())
                    code = next(folder.glob("dashboard-*.gd")).read_text()
                    self.assertIn(f"const PORT = {27860+i}", code)
                    self.assertIn("dashboard_message(line)", code)
                    self.assertIn("    watch_trees(spawner)", code)
                    self.assertIn("    build_frame(data)", code)
                    self.assertIn("and not between_waves()", code)
                    self.assertIn("100.0 / speed", code)
                normal = prepare(game, 1).parent
                self.assertNotIn("dashboard_message", (normal / "mod_main.gd").read_text())
