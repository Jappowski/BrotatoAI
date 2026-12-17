"""Two independent mock Godot processes feeding a single PPO policy at 2x."""
import sys
import time

import torch
from stable_baselines3 import PPO
from stable_baselines3.common.callbacks import BaseCallback
from stable_baselines3.common.vec_env import SubprocVecEnv

import brotato_env
from brotato_env import BrotatoEnv, RICH


class TestArena(BrotatoEnv):
    def __init__(self):
        # Each subprocess owns its ephemeral listener, fixture and temporary directory.
        from check_ppo import mock_connection
        brotato_env.connect = mock_connection
        super().__init__(game_speed=2, size=RICH)
        self.samples = 0

    def step(self, action):
        result = super().step(action)
        self.samples += 1
        return result

    def sync(self, hold):
        return self.encode(self.session.hold(hold))

    def port(self):
        return self.session.game.client.getsockname()[1]


class Barrier(BaseCallback):
    waiting = False

    def _on_step(self):
        return True

    def _on_rollout_end(self):
        self.training_env.env_method("sync", True)
        self.waiting = True

    def _on_rollout_start(self):
        if self.waiting:
            self.model._last_obs[:] = self.training_env.env_method("sync", False)
            self.waiting = False


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass the path to the standalone Godot 3 executable.")
    torch.set_num_threads(1)
    group = SubprocVecEnv([TestArena, TestArena], start_method="spawn")
    try:
        model = PPO("MlpPolicy", group, device="cpu", n_steps=16, batch_size=8, n_epochs=2)
        start = time.monotonic()
        model.learn(total_timesteps=64, callback=Barrier())
        counts = group.get_attr("samples")
        ports = group.env_method("port")
        assert len(set(ports)) == 2 and counts == [32, 32] and model.num_timesteps == 64
        print(f"PASS: samples {counts}, ports {ports}, one PPO, elapsed {time.monotonic()-start:.2f}s")
    finally:
        group.close()
