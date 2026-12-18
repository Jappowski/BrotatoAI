import importlib.util
import unittest


@unittest.skipUnless(importlib.util.find_spec("stable_baselines3"), "Optional PPO dependencies")
class ArenaRolloutTests(unittest.TestCase):
    def test_unequal_paths_and_terminal_boundaries(self):
        from gymnasium import spaces
        from stable_baselines3.common.buffers import RolloutBuffer
        import numpy as np
        from arena_ppo import pack

        space = spaces.Box(-1, 1, shape=(1,))
        buf = RolloutBuffer(2, space, space, gamma=0.5, gae_lambda=1, n_envs=2)
        paths = [[([0], [1], 1, True, False, 2, -1),
                  ([1], [1], 4, False, True, 1, -2),
                  ([2], [1], 3, True, False, 0, -3)],
                 [([3], [0], 10, True, False, 4, -4)]]
        pack(buf, paths, [8, 2])
        np.testing.assert_allclose(buf.returns.ravel(), [3, 4, 7, 11])
        np.testing.assert_allclose(buf.advantages.ravel(), [1, 3, 7, 7])
        batch = next(buf.get())
        self.assertEqual(len(batch.returns), 4)
        for obs, ret in zip(batch.observations, batch.returns):
            self.assertEqual(ret.item(), [3, 4, 7, 11][int(obs.item())])
        buf.reset()
        pack(buf, [[], paths[0]+paths[1]], [1000, 2])
        self.assertEqual(buf.returns.size, 4)
        with self.assertRaises(RuntimeError):
            pack(buf, [[], paths[1]], [0, 0])

    def test_shop_can_span_an_update_without_stalling_another_arena(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from types import SimpleNamespace
        from unittest.mock import Mock
        import numpy as np
        from gymnasium import spaces
        from stable_baselines3.common.buffers import RolloutBuffer
        from arena_ppo import ArenaPPO

        leave_shop = Event()
        shop, fighting = Mock(), Mock()
        obs = np.zeros(2, dtype=np.float32)
        shop.step.return_value = (obs, 10, True, False, {})
        shop.reset.side_effect = lambda: leave_shop.wait(3)
        fighting.step.return_value = (obs, 1, False, False, {})
        fighting.session.hold.return_value = {}
        fighting.encode.return_value = obs
        space = spaces.Box(-1, 1, shape=(2,))
        buffer = RolloutBuffer(4, space, space, n_envs=2)
        policy = Mock(side_effect=lambda x: (x, x[:, :1], x[:, 0]))
        policy.predict_values.side_effect = lambda x: x[:, :1]
        model = SimpleNamespace(policy=policy, action_space=space, device="cpu", num_timesteps=0,
                                _last_obs=np.zeros((2, 2), np.float32), _last_episode_starts=np.ones(2))
        with ThreadPoolExecutor(1) as first, ThreadPoolExecutor(1) as second:
            env = SimpleNamespace(threads=[first, second], envs=[shop, fighting], num_envs=2,
                                  views=[Mock(), Mock()], samples=0, stop=Event(), pending={},
                                  update_speed=Mock(), completed_wave=Mock())
            try:
                self.assertTrue(ArenaPPO.collect_rollouts(model, env, Mock(), buffer, 4))
                self.assertEqual(fighting.step.call_count, 7)
                fighting.session.hold.assert_called_once_with(True, allow_terminal=True)
                self.assertFalse(env.pending[0].done())
                self.assertEqual(model.num_timesteps, 8)
                self.assertEqual(buffer.rewards.sum(), 17)
                from training import RefreshMovement
                model._total_timesteps = 11
                valid = fighting.step.return_value
                fighting.step.side_effect = [valid, RefreshMovement(), valid, valid]
                fighting.session.frame = {}
                fighting.encode.return_value = np.ones(2, dtype=np.float32)
                self.assertTrue(ArenaPPO.collect_rollouts(model, env, Mock(), buffer, 4))
                self.assertEqual(model.num_timesteps, 11)
                self.assertEqual(buffer.rewards.size, 3)
                self.assertEqual(fighting.step.call_count, 11)
                self.assertEqual(env.samples, 11)
                self.assertEqual(buffer.returns[0, 0], 1)
                self.assertEqual(buffer.observations[1, 0, 0], 1)
                self.assertTrue(buffer.episode_starts[1, 0])
            finally:
                leave_shop.set()
