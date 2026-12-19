from pathlib import Path
import json
import importlib.util
import zipfile
import tempfile
import unittest
from unittest.mock import patch

from ab_eval import assignment
from ab_train import CONFIGS
from build_policy import BuildPolicy


class ComparisonTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("stable_baselines3"), "Optional PPO dependencies")
    def test_transfer_plans_independent_checkpoints(self):
        from ab_train import settings, plan
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def save(path, steps):
                path.parent.mkdir(exist_ok=True)
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("data", json.dumps(dict(observation_space={"_shape": [511]}, num_timesteps=steps)))
                path.with_suffix(".build.json").write_text("{}")
            source = root/"source.zip"
            save(source, 225000)
            config = settings(source, 250000, 3, 42, transfer=True)
            self.assertEqual(config["waves"], 10)
            from threats import AWARE
            from weapon_effects import ENHANCED
            with zipfile.ZipFile(source, "w") as archive:
                archive.writestr("data", json.dumps(dict(observation_space={"_shape": [AWARE]}, num_timesteps=225000)))
            adaptive = settings(source, 10000, 3, 42, transfer=True, adaptive=True)
            self.assertEqual((adaptive["source_width"], adaptive["candidate_width"]), (AWARE, ENHANCED))
            self.assertEqual(adaptive["starts"], dict(A=225000, B=225000))
            save(source, 225000)
            self.assertEqual(config["settings"]["A"], CONFIGS["B"])
            self.assertEqual(config["settings"]["B"], CONFIGS["B"])
            self.assertEqual(plan(root, "A", config), (source, 250000))
            self.assertEqual(plan(root, "B", config), (None, 250000))
            save(root/"A/latest.zip", 475000)
            save(root/"B/latest.zip", 123456)
            self.assertEqual(plan(root, "A", config)[1], 0)
            self.assertEqual(plan(root, "B", config)[1], 126544)

    @unittest.skipUnless(importlib.util.find_spec("stable_baselines3"), "Optional PPO dependencies")
    def test_evaluation_switches_both_policies_after_wave_ten(self):
        import threading
        from types import SimpleNamespace
        from unittest.mock import Mock, MagicMock
        from ab_eval import evaluate, records
        from ab_train import SETUP
        models = {arm: Mock(num_timesteps=steps) for arm, steps in [("A", 475000), ("B", 250000)]}
        shops = dict(A=object(), B=object())
        env = MagicMock()
        env.__enter__.return_value = env
        env.session.setup = SETUP
        env.reset.side_effect = [(None, dict(frame=dict(wave=i, gold=0))) for i in list(range(1, 11))*2]
        env.step.return_value = (None, 1, True, False, dict(outcome="cleared",
                                 frame=dict(gold=10, damage_taken=1, trees_destroyed=1)))
        seen = []
        def predict(obs, deterministic):
            self.assertTrue(deterministic)
            self.assertEqual(env.job["run"], len(seen)//10 + 1)
            self.assertEqual(env.job["wave"], len(seen)%10 + 1)
            self.assertEqual(env.job["runs"], 2)
            seen.append(env.job["policy"])
            return [0, 0], None
        for model in models.values():
            model.predict.side_effect = predict
        with tempfile.TemporaryDirectory() as tmp, patch("ppo.LiveEnv", return_value=env), \
                patch("ab_eval.publish", return_value=MagicMock()):
            evaluate(1, Path(tmp), 2, 3, models, shops, threading.Event(), 10)
            self.assertEqual(seen, [shops["A"]]*10 + [shops["B"]]*10)
            self.assertEqual([r["waves"] for r in records(Path(tmp)/"runs-1.jsonl")], [10, 10])

    @unittest.skipUnless(importlib.util.find_spec("stable_baselines3"), "Optional PPO dependencies")
    def test_controlled_evaluation_holds_starter_and_shop_fixed(self):
        import threading
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from ab_eval import evaluate, records
        from ab_train import SETUP
        models = {k: SimpleNamespace(num_timesteps=i, observation_space=SimpleNamespace(shape=(i,)))
                  for k,i in zip("ABC", [511,556,702])}
        shared = SimpleNamespace(adaptive=True, frozen=True)
        env = MagicMock()
        env.__enter__.return_value = env
        env.session.setup = SETUP
        env.reset.return_value = (None, dict(frame=dict(wave=1, gold=0)))
        env.step.return_value = (None, 1, True, False, dict(outcome="death",
                                 frame=dict(gold=10, damage_taken=1, trees_destroyed=1)))
        seen = []
        def predict(obs, deterministic):
            self.assertTrue(deterministic)
            self.assertIs(env.job["policy"], shared)
            self.assertNotIn("starter_mode", env.job)
            self.assertFalse(env.job.get("practice_from"))
            seen.append(env.size)
            return [0, 0], None
        for model in models.values():
            model.predict = predict
        with tempfile.TemporaryDirectory() as tmp, patch("ppo.LiveEnv", return_value=env), \
                patch("ab_eval.publish", return_value=MagicMock()):
            evaluate(1, Path(tmp), 3, 3, models, dict.fromkeys(models, shared), threading.Event(), 20, True)
            self.assertEqual(seen, [511,556,702])
            self.assertEqual([r["weapon"] for r in records(Path(tmp)/"runs-1.jsonl")], [SETUP[1]]*3)

    def test_ten_wave_summary(self):
        from ab_eval import summary
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"experiment.json").write_text('{"waves": 10}')
            (root/"A").mkdir()
            (root/"A/updates.jsonl").write_text('{"approx_kl": 0.02, "clip_fraction": 0.2, "epochs": 4}')
            (root/"eval").mkdir()
            rows = [dict(arm="A", waves=n, earned=23, trees=1, damage=3) for n in (5, 9, 10, 10)]
            (root/"eval/runs-1.jsonl").write_text("\n".join(map(json.dumps, rows)))
            self.assertEqual(summary(root)["A"]["wins"], 2)

    def test_live_snapshot_excludes_keys_and_sets(self):
        from ab_live import snapshot
        from types import SimpleNamespace
        view = SimpleNamespace(job={"key": "private-key"}, latest=(1, {"wave": 10, "toggled": set()}),
                               status="Playing", score=3, motion={}, episodes=4, steps=10, offset=0, action=(0, 0))
        data = snapshot(view)
        self.assertNotIn(b"private-key", data)
        self.assertEqual(json.loads(data)["latest"][1], {"wave": 10})

    def test_three_models_rotate_evenly(self):
        for i in range(1, 5):
            labels = [assignment(i, n, "ABC") for n in range(15)]
            self.assertEqual([labels.count(a) for a in "ABC"], [5, 5, 5])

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
