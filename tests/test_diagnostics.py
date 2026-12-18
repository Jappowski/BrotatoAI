import importlib.util
import unittest

from motion import Motion


def scene():
    return dict(players=[dict(x=50, y=250, hp=4, max_hp=6)],
                enemies=[dict(x=90, y=200, id=1, kind="chaser", hp=2, max_hp=3)],
                trees=[dict(x=120, y=180, hp=1, max_hp=1)], projectiles=[],
                materials=[], healing=[], gold=3, bounds=[0, 0, 500, 500], sim_seconds=0)


class DiagnosticTests(unittest.TestCase):
    def test_wave_trace_uses_previous_frame_and_selected_offer_only(self):
        from diagnostics import WaveTrace
        before = dict(scene(), damage_taken=1, wallet=30)
        choices = [dict(index=1, wallet=50, after=30, offers=[dict(action="go"),
                   dict(action="buy", id="item_lens")])]
        trace = WaveTrace(before, choices)
        trace.observe(before, before)
        trace.observe(before, dict(before, damage_taken=5, players=[], enemies=[]))
        self.assertEqual(trace.build["choices"][0]["id"], "item_lens")
        self.assertEqual(len(trace.hits), 1)
        self.assertEqual(trace.hits[0]["nearest"], "chaser")
        self.assertEqual(trace.hits[0]["damage"], 4)
        self.assertEqual(trace.hits[0]["enemies_150"], 1)

    def test_wave_details_exclude_abandoned_attempts(self):
        import json
        import tempfile
        from pathlib import Path
        from diagnostics import completed_waves, wave_metrics
        row = dict(worker=1, arm="A", run=1, wave=1, outcome="cleared",
                   build=dict(wallet=20, weapons=["weapon_smg_1"], choices=[]),
                   kills=10, damage_taken=5, decisions=100, decisions_per_game_second=10)
        last = dict(row, wave=2, outcome="death",
                    build=dict(wallet=40, weapons=["weapon_smg_1"], choices=[
                        dict(action="replace", failed="Sale only"), dict(action="reroll")]))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/"waves-1.jsonl").write_text("\n".join(map(json.dumps, [
                dict(row, damage_taken=100), row, last, dict(row, run=2)])))
            rows = list(completed_waves(folder, [dict(arena=1, arm="A", run=1, waves=1)]))
        self.assertEqual(len(rows), 2)
        self.assertEqual(wave_metrics(rows, "A", 1)["damage"], .5)
        metrics = wave_metrics(rows, "A", 2)
        self.assertEqual((metrics["rerolls"], metrics["buys"], metrics["cleared"]), (1, 0, 0))
        self.assertEqual(wave_metrics(rows, "B", 2), {})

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
