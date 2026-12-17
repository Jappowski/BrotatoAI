import importlib.util
import tempfile
import threading
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import Mock, patch


@unittest.skipUnless(importlib.util.find_spec("stable_baselines3"), "Optional PPO dependencies")
class EvaluationTest(unittest.TestCase):
    def test_equal_rotation_and_input_compatibility(self):
        import numpy as np
        import evaluate
        args = Namespace(watch=True, episodes=3, speed=3, steps=0)
        policies = []
        for label, inputs in (("old", 167), ("new", 391)):
            model = Mock(num_timesteps=1000, _n_updates=20, n_epochs=10)
            model.observation_space.shape = (inputs,)
            model.predict.return_value = ((0, 0), None)
            policies.append((label, model))
        policies.append(("bot", None))
        info = dict(frame=dict(health=3, kills=2, gold=12, damage_taken=1,
                               deaths=0, speed=1, difficulty=3), outcome="cleared")
        with tempfile.TemporaryDirectory() as temp, patch("evaluate.LiveEnv") as factory, \
                patch("evaluate.choose", return_value=(0, 0)):
            env = factory.return_value.__enter__.return_value
            env.reset.return_value = (np.zeros(391), info)
            env.step.return_value = (None, 1, True, False, info)
            env.session.setup = ("character_well_rounded", "weapon_smg_1", 3)
            groups = [evaluate.evaluate_worker(i, args, policies, threading.Event(), Path(temp))
                      for i in range(1, 4)]
            for group in groups:
                self.assertEqual({r["policy"] for r in group}, {"old", "new", "bot"})
                self.assertTrue(all(r["speed"] == 3 and r["terminal_speed"] == 1 for r in group))
            for n in range(3):
                self.assertEqual(len({group[n]["policy"] for group in groups}), 3)
            for _, model in policies[:2]:
                self.assertEqual(model.predict.call_count, 3)
                for call in model.predict.call_args_list:
                    self.assertTrue(call.kwargs["deterministic"])
                    self.assertEqual(call.args[0].shape, model.observation_space.shape)
