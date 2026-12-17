import tempfile
import unittest
from pathlib import Path

from build_policy import BuildPolicy, features


class BuildTests(unittest.TestCase):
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
