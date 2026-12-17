import importlib.util
import unittest
from unittest.mock import Mock, patch

from training import Episodes, outcome, reward


def sample(**changes):
    frame = dict(training=True, arena_id=1, ms=50, seq=1, wave=1, speed=1,
                 control_ready=True, mode="AI", paused=False, reset_pending=False,
                 gold=2, kills=0, damage_taken=0, time_left=15, difficulty=0,
                 character="test", weapon="test", enemies=[], projectiles=[],
                 materials=[], healing=[], players=[dict(x=0, y=0, hp=5, max_hp=10)])
    return dict(frame, **changes)


class EpisodeTests(unittest.TestCase):
    def test_rewards(self):
        self.assertAlmostEqual(reward(sample(), sample(gold=6, kills=1, damage_taken=2)), -0.9)
        self.assertEqual(outcome(sample(deaths=1, wave_ended=True)), "death")
        self.assertEqual(outcome(sample(wave_ended=True)), "cleared")

    def test_tree_bonus_only_once(self):
        tree = sample(trees_destroyed=1)
        self.assertEqual(reward(sample(), tree), 10 * reward(sample(), sample(gold=3)))
        self.assertEqual(reward(tree, tree), 0)
        self.assertEqual(reward(tree, sample(wave_ended=True, trees_destroyed=1)), 10)

    def test_shop_ack_and_wave_limit(self):
        game = Mock()
        policy = Mock()
        policy.choose.side_effect = lambda row: dict(row, index=0)
        shop = sample(wave=None, wave_ended=True, control_ready=False, seq=3,
                      offers=[dict(id="go", action="go")])
        second = sample(arena_id=2, wave=2, seq=5, picked_seq=3, gold=0)
        game.states.return_value = iter([shop, dict(shop, seq=4), second, sample(arena_id=3)])
        session = Episodes(game, job=dict(waves=2, policy=policy))
        session.frame = sample(wave_ended=True)
        self.assertEqual(session.reset(), second)
        game.client.sendall.assert_called_once_with(b"PICK|3|0\n")
        self.assertEqual(len(session.decisions), 1)
        session.frame = dict(second, wave_ended=True)
        self.assertEqual(session.reset()["wave"], 1)
        game.client.sendall.assert_called_with(b"RESET|2|50\n")

    def test_wrong_wave(self):
        game = Mock()
        game.states.return_value = iter([sample(wave=2)])
        with self.assertRaises(RuntimeError):
            Episodes(game).reset()
        game.client.sendall.assert_not_called()

    def test_setup_change(self):
        game = Mock()
        game.states.return_value = iter([sample(), sample(arena_id=2, weapon="changed")])
        with self.assertRaisesRegex(RuntimeError, "Loadout"):
            Episodes(game).reset()

    def test_stale_action(self):
        game = Mock()
        game.states.return_value = iter([sample(), sample(arena_id=2), sample(arena_id=2, ms=400)])
        session = Episodes(game)
        session.reset()
        with self.assertRaisesRegex(RuntimeError, "expired"):
            session.step((0, 0))

    @unittest.skipUnless(importlib.util.find_spec("gymnasium"), "Optional Gymnasium adapter")
    def test_gym(self):
        from brotato_env import BrotatoEnv
        with patch("brotato_env.connect") as conn:
            game = conn.return_value.__enter__.return_value
            game.states.return_value = iter([sample(), sample(arena_id=2, seq=2),
                                            sample(arena_id=2, seq=3, last_action_seq=2),
                                            sample(arena_id=2, seq=4, wave_ended=True)])
            with BrotatoEnv() as env:
                obs, info = env.reset()
                self.assertTrue(env.observation_space.contains(obs))
                self.assertFalse(env.step(env.action_space.sample())[2])
                obs, score, done, truncated, info = env.step((0, 0))
                self.assertTrue(done)
                self.assertFalse(truncated)
                self.assertEqual(score, 10.0)
                self.assertEqual(info["outcome"], "cleared")
