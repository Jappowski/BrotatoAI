"""Two independent mock Godot processes feeding a single PPO policy at 2x."""
import sys
import argparse
from pathlib import Path
import tempfile
from unittest.mock import patch

from stable_baselines3 import PPO
import parallel


def short_policy(*args, **kwargs):
    kwargs.update(n_steps=8, batch_size=8, n_epochs=2, verbose=0)
    return PPO(*args, **kwargs)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass the path to the standalone Godot 3 executable.")
    from check_ppo import mock_connection
    args = argparse.Namespace(watch=None, speed=2, steps=64, resume=None)
    with tempfile.TemporaryDirectory() as tmp, patch("brotato_env.connect", mock_connection):
        with patch.object(parallel, "PPO", short_policy):
            views = parallel.make_views(args)
            parallel.train(args, views, Path(tmp)/"first")
        assert [p.steps for p in views] == [32, 32]
        assert all(p.episodes for p in views)
        args.resume = Path(tmp)/"first/latest.zip"
        args.steps = 32
        views = parallel.make_views(args)
        parallel.train(args, views, Path(tmp)/"second")
        assert [p.steps for p in views] == [16, 16]
        assert PPO.load(Path(tmp)/"second/latest.zip").num_timesteps == 96
        print("PASS: shared PPO, two isolated arenas, first session 64 steps, resumed to 96")
