import importlib.util
import unittest
from unittest.mock import Mock, patch

from training import Episodes, RefreshMovement, outcome, reward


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

    def test_wave_twenty_is_last(self):
        game = Mock()
        policy = Mock()
        policy.choose.side_effect = lambda row: dict(row, index=0)
        shop = sample(wave=None, wave_ended=True, control_ready=False, seq=3,
                      offers=[dict(id="go", action="go")])
        last = sample(arena_id=2, wave=20, seq=4, picked_seq=3, gold=0)
        game.states.return_value = iter([shop, last, sample(arena_id=3)])
        session = Episodes(game, job=dict(waves=20, policy=policy))
        session.frame = sample(wave=19, wave_ended=True)
        self.assertEqual(session.reset(), last)
        self.assertEqual(policy.choose.call_args.args[0]["remaining"], 1)
        session.frame = dict(last, wave_ended=True, run_won=True)
        self.assertEqual(session.reset()["wave"], 1)
        game.client.sendall.assert_called_with(b"RESET|2|50\n")
        policy.choose.assert_called_once()

    def test_practice_repeats_twice_then_starts_fresh(self):
        game = Mock()
        game.states.return_value = iter([sample(arena_id=2, wave=6), sample(arena_id=3, wave=6),
                                         sample(arena_id=4)])
        session = Episodes(game, job=dict(waves=20, practice_from=6))
        session.frame = sample(wave=6)
        session.wave_start = session.equipment(session.frame)
        for i in (1, 2):
            session.frame["deaths"] = 1
            self.assertEqual(session.reset()["wave"], 6)
            self.assertEqual(session.repeats, i)
            game.client.sendall.assert_called_with(f"REPEAT|{i}\nRESET|{i}|50\n".encode())
        session.frame["deaths"] = 1
        self.assertEqual(session.reset()["wave"], 1)
        self.assertFalse(session.practice)
        game.client.sendall.assert_called_with(b"RESET|3|50\n")

    def test_practice_excludes_evaluation_and_checks_inventory(self):
        game = Mock()
        game.states.return_value = iter([sample(arena_id=2)])
        session = Episodes(game, job=dict(waves=20, practice_from=6, variant="C"))
        session.frame = sample(wave=6, deaths=1)
        self.assertEqual(session.reset()["wave"], 1)
        game.client.sendall.assert_called_with(b"RESET|1|50\n")
        game.states.return_value = iter([sample(arena_id=2, wave=6)])
        session = Episodes(game, job=dict(waves=20, practice_from=6))
        session.frame = sample(wave=6, deaths=1, weapons=["pistol"])
        session.wave_start = session.equipment(session.frame)
        with self.assertRaisesRegex(RuntimeError, "inventory"):
            session.reset()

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

    def dashboard(self, *rows):
        game = Mock()
        game.states.return_value = iter(rows)
        log = Mock()
        log.open.return_value = unittest.mock.MagicMock()
        session = Episodes(game, job=dict(index=3, movement_log=log))
        session.frame = sample()
        return session

    def test_refresh_after_expiry_and_loss_of_control(self):
        for ack in (None, 1):
            fresh = sample(seq=9, ms=370, mode="MANUAL", last_action_seq=ack)
            session = self.dashboard(fresh, sample(seq=10, ms=420, last_action_seq=9))
            with self.assertRaises(RefreshMovement):
                session.step((1, 0))
            self.assertIs(session.frame, fresh)
            self.assertIsNone(session.step((0, 1))[2])
            self.assertEqual(session.refreshes, 0)
            session.game.client.sendall.assert_called_with(b"9|AI|0.0000000|1.0000000|1.000\n")

    def test_late_death_and_persistent_pause(self):
        pause = sample(seq=2, ms=100, paused=True, control_ready=False, last_action_seq=1)
        session = self.dashboard(pause, dict(pause, deaths=1))
        self.assertEqual(session.step((0, 0))[2], "death")
        for bad in (dict(pause, ms=980), dict(pause, control_locked=True),
                    dict(pause, training=False), dict(pause, arena_id=2)):
            session = self.dashboard(pause, bad)
            with self.assertRaises(RuntimeError) as error:
                session.step((0, 0))
            self.assertNotIsInstance(error.exception, RefreshMovement)
            session.game.client.sendall.assert_called_once()

    def test_sync_drains_expired_frames_before_retrying(self):
        stale = sample(seq=145342, ms=362, mode="MANUAL", sync_seq=-1)
        fresh = dict(stale, seq=145362, ms=2000, sync_seq=145333)
        session = self.dashboard(stale, dict(stale, seq=145349, ms=709),
                                 dict(stale, seq=145355, ms=1633),
                                 dict(stale, seq=145361, ms=1939), fresh,
                                 sample(seq=145363, ms=2050, last_action_seq=145362))
        session.frame = sample(seq=145333)
        with self.assertRaises(RefreshMovement):
            session.step((1, 0))
        self.assertIs(session.frame, fresh)
        self.assertEqual(session.refreshes, 1)
        self.assertEqual(session.game.client.sendall.call_count, 2)
        session.game.client.sendall.assert_called_with(b"SYNC|1|145333\n")
        self.assertIsNone(session.step((0, 1))[2])
        session.game.client.sendall.assert_called_with(b"145362|AI|0.0000000|1.0000000|1.000\n")

    def test_sync_respects_stop_and_terminal_messages(self):
        stale = sample(seq=9, ms=370, mode="MANUAL", sync_seq=-1)
        for changes in (dict(control_locked=True), dict(ppo_hold=True), dict(training=False),
                        dict(arena_id=2), dict(sync_seq=1, ms=1200, paused=True)):
            session = self.dashboard(stale, dict(stale, **changes))
            with self.assertRaises(RuntimeError) as error:
                session.step((0, 0))
            self.assertNotIsInstance(error.exception, RefreshMovement)
        session = self.dashboard(stale, dict(stale, deaths=1))
        self.assertEqual(session.step((0, 0))[2], "death")
        with patch("training.time.monotonic", side_effect=[0, 3.1]):
            with self.assertRaisesRegex(RuntimeError, "sync timed out"):
                self.dashboard(stale, stale).step((0, 0))

    def test_refresh_limit(self):
        session = self.dashboard(*(sample(seq=i+1, ms=i*400) for i in range(1, 5)))
        for _ in range(3):
            with self.assertRaises(RefreshMovement):
                session.step((0, 0))
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            session.step((0, 0))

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
