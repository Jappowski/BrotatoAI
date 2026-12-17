from pathlib import Path
import json
import zipfile
import tempfile
import unittest
from unittest.mock import patch

from ab_eval import assignment
from ab_train import CONFIGS
from build_policy import BuildPolicy


class ComparisonTests(unittest.TestCase):
    def test_equal_arenas(self):
        for run in range(10):
            labels = [assignment(i, run) for i in range(1, 5)]
            self.assertEqual(labels.count("A"), 2)
        for i in range(1, 5):
            self.assertEqual(sum(assignment(i, n) == "B" for n in range(10)), 5)

    def test_completed_variants_visible(self):
        from progress_chart import models, FRESH
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            experiment = root/"ab"/"20261218-003823-173548"
            for label in "AB":
                folder = experiment / label
                folder.mkdir(parents=True)
                with zipfile.ZipFile(folder/"latest.zip", "w") as archive:
                    archive.writestr("data", json.dumps(dict(observation_space={"_shape": [511]}, num_timesteps=225000)))
            self.assertEqual(list(models(root)), [FRESH])
            (experiment/"summary.json").write_text("{}")
            choices = models(root)
            self.assertEqual(len(choices), 3)
            for label in "AB":
                self.assertIn(experiment/label/"latest.zip", choices.values())

    def test_budget(self):
        for label, budget in (("A", 500), ("B", 1000)):
            self.assertEqual(2 * CONFIGS[label]["n_steps"], budget)
            self.assertEqual(budget % CONFIGS[label]["batch_size"], 0)

    def test_frozen_shop_is_read_only_and_resolves_ties(self):
        offer = dict(id="item_a", action="buy", price=10, effects={})
        row = dict(seq=1, ms=50, items=[], weapons=[], stats={}, wallet=10,
                   offers=[dict(offer, available=False), offer, offer])
        with tempfile.TemporaryDirectory() as tmp, patch("build_policy.random.random", side_effect=AssertionError):
            policy = BuildPolicy(Path(tmp), frozen=True)
            selected = policy.choose(row)
            self.assertEqual(selected["index"], 1)
            self.assertFalse(selected["explore"])
            policy.learn(1, [selected], {}, "death")
            self.assertEqual(policy.updates, 0)
            self.assertFalse(policy.log.exists())
