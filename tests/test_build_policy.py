import tempfile
import unittest
from pathlib import Path

from build_policy import BuildPolicy, features


class BuildTests(unittest.TestCase):
    def test_legality_and_set_bonus(self):
        from build_policy import prior
        from unittest.mock import patch
        buy = dict(action="buy", price=20, id="weapon_a", effects={}, sets=["gun"], available=False)
        row = dict(ms=1, seq=1, stats={}, wallet=10, weapons=[], items=[],
                   offers=[buy, dict(action="go", price=0, id="go", effects={})])
        self.assertGreater(prior(dict(row, sets={"gun": 2}), buy), prior(row, buy))
        with tempfile.TemporaryDirectory() as tmp, patch("build_policy.random.random", return_value=0):
            self.assertEqual(BuildPolicy(Path(tmp)).choose(row)["index"], 1)

    def test_delayed_credit_stays_in_one_run(self):
        pick = dict(stats={}, wallet=10, weapons=[], items=[], index=0, offers=[
            dict(action="buy", price=10, id="item_a", effects={}),
            dict(action="go", price=0, id="go", effects={})])
        forced = dict(pick, offers=pick["offers"][1:])
        result = dict(character="test", difficulty=3, wave=2, weapon="smg", gold=40, kills=12,
                      trees_destroyed=1, damage_taken=2)
        with tempfile.TemporaryDirectory() as tmp:
            policy = BuildPolicy(Path(tmp))
            policy.learn(1, [pick], result, "cleared")
            policy.learn(2, [forced], dict(result, wave=3), "cleared")
            self.assertEqual(policy.updates, 1)
            policy.learn(1, [forced], dict(result, wave=3), "death")
            self.assertEqual(policy.updates, 2)
            policy.learn(1, [forced], result, "cleared")
            self.assertEqual(policy.updates, 2)

    def test_stats_learning_and_resume(self):
        shop = dict(ms=200, seq=2, stats={"stat_armor": 5}, wallet=20, weapons=["weapon_smg_1"],
                    items=[], offers=[dict(action="go", price=0, id="go", effects={}),
                                      dict(action="buy", price=16, id="item_a", effects={"stat_armor": 1})])
        result = dict(character="test", difficulty=3, wave=2, weapon="smg", gold=40, kills=12,
                      trees_destroyed=1, damage_taken=2)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            checkpoint = folder / "latest.zip"
            policy = BuildPolicy(folder, checkpoint)
            decision = dict(policy.choose(shop), index=1)
            vector = features(shop, shop["offers"][1])
            self.assertNotEqual(vector, features(dict(shop, stats={}), shop["offers"][1]))
            policy.learn(1, [decision], result, "cleared")
            self.assertGreater(policy.predict(vector), 0)
            policy.save(checkpoint)
            restored = BuildPolicy(folder, checkpoint)
            self.assertEqual(restored.weights, policy.weights)
            self.assertEqual(restored.baselines, policy.baselines)
            restored.learn(2, [decision], result, "death")
            self.assertLess(restored.predict(vector), 0)
            self.assertEqual(restored.updates, 2)
