import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from progress_chart import series, models, moving_average, recent_rewards, FRESH


class Charts(unittest.TestCase):
    def test_wave_filter(self):
        records = [dict(wave=5, outcome="death", wall_pct=None),
                   dict(wave=1, outcome="cleared", wall_pct=17),
                   dict(wave=5, outcome="cleared", wall_pct=60)]
        self.assertEqual(series(records, "Survival %", "5"), ((0, 100), 2))
        self.assertEqual(series(records, "Near wall %"), ((17, 60), 2))
        self.assertEqual(series(records, "Trees cut"), ((), 0))

    def test_practice_filter(self):
        records = [dict(wave=6, reward=-2), dict(wave=6, reward=6, practice=True)]
        self.assertEqual(series(records, "Reward", "6", "Standard"), ((-2,), 1))
        self.assertEqual(series(records, "Reward", "6", "Practice"), ((6,), 1))
        self.assertEqual(series(records, "Reward", "All", "All"), ((-2,6), 2))

    def test_roll(self):
        self.assertEqual(moving_average([]), [])
        self.assertEqual(moving_average([0,2,4]), [0,1,2])
        self.assertEqual(moving_average(range(11))[-1], 5.5)

    def test_workers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"session").mkdir()
            (root/"session/worker-01.jsonl").write_text('{"step":3,"reward":4}\n{"step":6,"reward":8}\n')
            (root/"session/worker-02.jsonl").write_text('{"step":4,"reward":6}\n{"step":')
            self.assertEqual(recent_rewards(root), ((4,6,8),3))

    def test_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root/"ppo/20261217-003252-123456"
            folder.mkdir(parents=True)
            (folder/"best.zip").write_bytes(b"partial")
            path = folder/"latest.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("data",json.dumps({"num_timesteps":100271,"observation_space":{"_shape":[167]}}))
            choices=models(root)
            self.assertEqual(list(choices.values()),[None,path])
            self.assertIn("100,271 steps",list(choices)[1])
            self.assertIsNone(choices[FRESH])
