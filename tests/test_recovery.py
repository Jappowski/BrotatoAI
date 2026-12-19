import argparse
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from awake import Awake, CONTINUOUS, DISPLAY_REQUIRED, SYSTEM_REQUIRED


class DashboardRecoveryTests(unittest.TestCase):
    def test_resume_only_incomplete_sessions(self):
        from dashboard import unfinished
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "parallel" / "session"
            directory.mkdir(parents=True)
            path = directory / "latest.zip"
            config = dict(speed=2, goal=215000, workers=4, waves=5,
                          loadout=["character_well_rounded", "weapon_smg_1", 3])
            (directory / "session.json").write_text(json.dumps(config))
            (directory / "speed.jsonl").write_text('{"speed": 3}\n{')
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("data", json.dumps({"num_timesteps": 209305}))
            result = unfinished(path)
            self.assertEqual((result.speed, result.character, result.weapon), (3, "Well-Rounded", "SMG"))
            self.assertEqual(result.target - result.saved, 5695)
            config["starter"] = "AI"
            config["waves"] = 20
            config["practice_from"] = 7
            (directory / "session.json").write_text(json.dumps(config))
            self.assertEqual(unfinished(path).weapon, "AI")
            self.assertEqual(unfinished(path).waves, 20)
            self.assertEqual(unfinished(path).practice_from, 7)
            config["goal"] = 209305
            (directory / "session.json").write_text(json.dumps(config))
            self.assertIsNone(unfinished(path))
            path.write_bytes(b"partial")
            self.assertIsNone(unfinished(path))


class PowerTests(unittest.TestCase):
    def test_scoped_windows_request(self):
        with patch("awake.ctypes.WinDLL", create=True) as dll, patch("awake.os.name", "nt"):
            api = dll.return_value.SetThreadExecutionState
            api.return_value = CONTINUOUS
            awake = Awake()
            awake.begin()
            awake.begin()
            self.assertTrue(awake.active)
            awake.end()
            awake.end()
            self.assertEqual([call.args[0] for call in api.call_args_list],
                             [CONTINUOUS | SYSTEM_REQUIRED | DISPLAY_REQUIRED, CONTINUOUS])
            self.assertFalse(awake.active)


@unittest.skipUnless(importlib.util.find_spec("stable_baselines3"), "Optional PPO dependencies")
class RecoveryTests(unittest.TestCase):
    def test_interruption_report(self):
        import parallel
        def fail(args, views, folder):
            folder.mkdir()
            views[0].path = folder
            raise RuntimeError("Arena 2: lost connection")
        args = argparse.Namespace(speed=3, steps=5695, watch=None)
        with tempfile.TemporaryDirectory() as root, patch.object(parallel, "ROOT", Path(root)), \
                patch.object(parallel, "train", side_effect=fail), patch("traceback.print_exc"):
            views = parallel.make_views(args)
            parallel.worker(args, views)
            report = json.loads((views[0].path / "result.json").read_text())
            self.assertEqual(report["status"], "Interrupted")
            self.assertIn("lost connection", report["traceback"])
            self.assertIsNone(report["saved"])
            self.assertTrue(all(v.done.is_set() for v in views))

    def test_recover_remaining_steps(self):
        import ppo
        args = argparse.Namespace(speed=2, steps=100000)
        with tempfile.TemporaryDirectory() as root, patch.object(ppo, "ROOT", Path(root)):
            directory = Path(root) / "ppo" / "session"
            directory.mkdir(parents=True)
            with zipfile.ZipFile(directory / "latest.zip", "w") as archive:
                archive.writestr("data", json.dumps({"num_timesteps": 31948}))
            self.assertEqual(ppo.recover(args).steps, 68052)
            (directory / "session.json").write_text('{"goal":40000,"speed":1.5}')
            recovered = ppo.recover(args)
            self.assertEqual((recovered.steps, recovered.speed), (8052, 1.5))
            with self.assertRaises(ValueError):
                ppo.recover(args, directory / "latest.zip", 31948)

    def test_worker_releases_on_disconnect(self):
        import ppo
        args = argparse.Namespace(speed=2, steps=100000, watch=None)
        progress = ppo.Progress(args)
        with patch.object(ppo, "execute", side_effect=ConnectionError("Lost connection")), \
                patch.object(progress.awake, "end") as end, patch("traceback.print_exc"):
            ppo.worker(args, progress)
            end.assert_called_once()
            self.assertTrue(progress.done.is_set())
            self.assertEqual(progress.error, "Lost connection")
