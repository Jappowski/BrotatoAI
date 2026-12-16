import argparse
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from awake import Awake, CONTINUOUS, DISPLAY_REQUIRED, SYSTEM_REQUIRED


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
