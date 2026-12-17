import importlib.util
import unittest

from motion import Motion


def scene():
    return dict(players=[dict(x=50, y=250, hp=4, max_hp=6)],
                enemies=[dict(x=90, y=200, id=1, kind="chaser", hp=2, max_hp=3)],
                trees=[dict(x=120, y=180, hp=1, max_hp=1)], projectiles=[],
                materials=[], healing=[], gold=3, bounds=[0, 0, 500, 500], sim_seconds=0)


class DiagnosticTests(unittest.TestCase):
    def test_motion(self):
        item = scene()
        metrics = Motion(item)
        row = dict(item, sim_seconds=0.1, players=[dict(x=150, y=250)])
        metrics.update(row, (1, 0))
        metrics.update(dict(row, sim_seconds=0.2), (-1, 0))
        result = metrics.summary()
        self.assertEqual(result["wall_pct"], 50)
        self.assertEqual(result["decisions_per_game_second"], 10)
        self.assertEqual(result["enemy_types"], {"chaser": 1})
        self.assertEqual(result["reversals"], 1)
        self.assertEqual(result["distance"], 100)

    @unittest.skipUnless(importlib.util.find_spec("gymnasium"), "Gymnasium required")
    def test_rich_encoding(self):
        from brotato_env import observe, RICH, LEGACY
        data = scene()
        old = observe(data)
        new = observe(data, RICH)
        self.assertEqual(len(old), 167)
        self.assertEqual(len(new), 391)
        self.assertTrue((old == new[:LEGACY]).all())
        self.assertFalse((new == observe(dict(data, trees=[]), RICH)).all())
        data["enemies"][0]["kind"] = "charger"
        self.assertFalse((new == observe(data, RICH)).all())
        self.assertTrue((old == observe(data)).all())
        self.assertEqual(observe(dict(data, players=[]), RICH).shape, (391,))
