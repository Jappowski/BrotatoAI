import json
from pathlib import Path
import tempfile
import unittest

from ab_progress import History, summarize, training_eta


def wave(n, reward, completed):
    return dict(wave=n, reward=reward, completed=completed, outcome="cleared")


class ProgressTests(unittest.TestCase):
    def test_existing_logs_and_incomplete_append(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"A").mkdir()
            first = root/"A/worker-01.jsonl"
            second = root/"A/worker-02.jsonl"
            first.write_text(json.dumps(wave(1, 1, 10)) + "\n" + json.dumps(wave(2, 5, 30)))
            second.write_text(json.dumps(wave(1, 3, 20)) + "\n")
            history = History(root, 2)
            result = history.refresh("Reward", "All")
            self.assertEqual(result["A"]["points"], [1, 2])
            self.assertEqual(result["B"]["points"], [])
            self.assertFalse((root/"B").exists())
            with first.open("a") as out:
                out.write("\n")
            for _ in range(2):
                result = history.refresh("Reward", "All")
                self.assertEqual(result["A"]["points"], [1, 2, 3])
            self.assertEqual(result["A"]["latest"], 5)
            self.assertEqual(result["A"]["wins"], 1)
            self.assertEqual(history.refresh("Reward", "1")["A"]["count"], 2)

    def test_rolling_window_includes_earlier_samples(self):
        result = summarize([wave(1, n, n) for n in range(60)], [], "Reward", "All", 10)
        self.assertEqual(len(result["points"]), 50)
        self.assertEqual(result["points"][0], 5.5)
        self.assertEqual(result["reward"], 54.5)

    def test_global_results_and_filtered_stats(self):
        rows = [wave(10, 4, 1), dict(wave(5, 2, 2), outcome="death")]
        updates = [dict(clip_fraction=0.25, approx_kl=0.02)]
        result = summarize(rows, updates, "Clip fraction %", "5", 10)
        self.assertEqual(result["points"], [25])
        self.assertEqual((result["wins"], result["runs"], result["highest"]), (1, 2, 10))
        self.assertEqual(result["survival"], 0)
        self.assertEqual(summarize(rows, updates, "Approx. KL", "1", 10)["points"], [0.02])

    def test_eta_uses_remaining_steps_and_current_session_rate(self):
        self.assertIsNone(training_eta(20, 1000, [(5, 5), (10, 10)]))
        self.assertIsNone(training_eta(100, 1000, [(5, 5)]))
        self.assertEqual(training_eta(120, 1000, [(900, 100), (600, 200)]), 4)
