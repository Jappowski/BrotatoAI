import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from adaptive import credit, simulate
from build_policy import BuildPolicy
from threats import approach, inputs, AWARE, ARMED
from training import Episodes


def scene():
    return dict(players=[dict(x=0, y=0, hp=10, max_hp=12)], enemies=[],
                projectiles=[dict(x=300, y=0, vx=-400, vy=0)], healing=[], materials=[],
                gold=0, damage_taken=0, kills=0, time_left=5)


def store():
    weapon = dict(id="weapon_smg_1", ranged=True, tier=0, sets=[],
                  current=dict(scaling={"stat_ranged_damage": 1}, damage=10, interval=.2,
                               range=400, crit=0, multiplier=2, shots=1, piercing=0, bounce=0))
    offers = [dict(action="go", id="go", effects={}, price=0),
              dict(action="reroll", id="reroll", effects={}, price=7)]
    for i, (stat, value, price) in enumerate([("ranged_damage", 5, 90), ("ranged_damage", 4, 50),
                                              ("ranged_damage", 4, 50), ("melee_damage", 10, 10)]):
        offers.append(dict(action="buy", shop_slot=i, id=f"item_{i}", effects={"stat_"+stat:value}, price=price))
    return dict(stats=dict(stat_max_hp=20), wallet=100, weapons=[weapon["id"]], loadout=[weapon],
                items=[], offers=offers, seq=1, ms=1, rerolls=3, previous_price=5)


class PredictionTests(unittest.TestCase):
    def test_swept_hit_and_miss(self):
        t, gap, hit = approach(300, 0, -400, 0, 40)
        self.assertAlmostEqual(t, .75)
        self.assertEqual(gap, -40)
        self.assertAlmostEqual(hit, .65)
        self.assertGreater(approach(300, 50, -400, 0, 40)[2], 1)
        self.assertGreater(approach(300, 0, 400, 0, 40)[2], 1)
        self.assertEqual(approach(0, 0, 0, 0, 40)[2], 0)

    def test_risk_by_direction(self):
        frame = scene()
        values = inputs(frame)
        self.assertEqual(len(values), AWARE-ARMED)
        self.assertGreater(values[1], values[3])
        self.assertGreater(values[0], values[5])
        self.assertEqual(len(inputs(dict(frame, players=[]))), len(values))
        frame["players"][0]["vx"] = -400
        self.assertEqual(inputs(frame)[9], 0)

    def test_passive_synergy_and_health(self):
        state = dict(store(), needs={}, remaining=5)
        self.assertGreater(simulate(state, [state["offers"][2]])[0], 0)
        self.assertEqual(simulate(state, [state["offers"][5]])[0], 0)
        self.assertGreater(simulate(state, [dict(action="upgrade", effects={"stat_armor":3})])[1], 0)

    def test_adaptive_comparison_uses_same_source_and_freezes_reference(self):
        from ab_train import plan
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = dict(starts=dict(A=250000, B=250000), adaptive=True, transfer=True,
                          source=str(root/"source.zip"), steps=10000)
            self.assertEqual(plan(root, "A", config), (root/"source.zip", 0))
            self.assertEqual(plan(root, "B", config), (root/"source.zip", 10000))

    def test_long_shop_and_identical_state_guard(self):
        for stuck in (False, True):
            game = Mock()
            policy = Mock()
            seen = []
            def choose(row):
                seen.append(row["exit_loop"])
                index = 0 if row["exit_loop"] or row["wallet"] == 0 else 1
                return dict(index=index, offers=row["offers"], wallet=row["wallet"],
                            seq=row["seq"], ms=row["ms"])
            policy.choose.side_effect = choose
            rows = []
            count = 3 if stuck else 27
            for i in range(count):
                rows.append(dict(training=True, seq=i+1, ms=i*400, picked_seq=i, arena_id=1,
                                 wallet=26 if stuck else 26-i, offers=store()["offers"][:2]))
            rows.append(dict(training=True, arena_id=2, control_ready=True, wave=2,
                             picked_seq=count, wallet=0))
            game.states.return_value = iter(rows)
            session = Episodes(game, job=dict(waves=2, policy=policy))
            session.setup = (None, None, None)
            session.advance(dict(wave=1, arena_id=1))
            self.assertEqual(len(session.decisions), count)
            self.assertEqual(seen[-1], stuck)
            self.assertEqual(session.decisions[-1]["index"], 0)

    def test_kit_sent_once_per_reset(self):
        game = Mock()
        policy = Mock()
        policy.starter.return_value = "other"
        row = dict(training=True, wave=1, ms=10, control_ready=True, character="c", weapon="base",
                   difficulty=3, arena_id=10, stats={}, starters=[{"id":"other"}])
        game.states.return_value = iter([row, dict(row, arena_id=11, weapon="other", reset_pending=False)])
        env = Episodes(game, job=dict(starter_mode="AI", setup=("c","base",3), policy=policy))
        self.assertEqual(env.reset()["weapon"], "other")
        game.client.sendall.assert_called_once_with(b"KIT|10|other\nRESET|10|10\n")


@unittest.skipUnless(importlib.util.find_spec("numpy"), "Optional PPO dependencies")
class ShopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.policy = BuildPolicy(self.root, frozen=True, adaptive=True)

    def test_bundle_and_unlimited_reroll(self):
        decision = self.policy.choose(store())
        self.assertEqual(decision["offers"][1]["next_price"], 9)
        self.assertEqual(decision["offers"][3]["bundle"], ["item_1", "item_2"])
        self.assertNotIn("bundle", decision["offers"][2])
        legacy = BuildPolicy(self.root).choose(store())
        self.assertFalse(legacy["offers"][1]["available"])
        self.assertEqual(legacy["offers"][2]["id"], "item_0")
        self.assertEqual(self.policy.choose(dict(store(), exit_loop=True))["index"], 0)

    def test_frozen_starter_separates_characters_and_difficulties(self):
        a = store()["loadout"][0]
        b = dict(a, id="weapon_other_1")
        self.policy.adaptive.starts = {"c/3/weapon_other_1":[3,.9], "d/3/weapon_smg_1":[5,.7],
                                       "c/4/weapon_smg_1":[5,.5]}
        self.assertEqual(self.policy.starter("c", 3, [a,b], {}, "AI"), b["id"])
        self.assertEqual(self.policy.starter("c", 4, [a,b], {}, "AI"), a["id"])
        self.assertEqual(self.policy.starter("d", 3, [a,b], {}, "AI"), a["id"])

    def test_credit_and_serialization(self):
        p = BuildPolicy(self.root, adaptive=True)
        a = dict(self.policy.choose(store()), index=3, after=50)
        b = dict(self.policy.choose(store()), index=5, after=90)
        self.assertGreater(credit([a])[0][1], credit([b])[0][1])
        result = dict(wave=2, character="c", difficulty=3, weapon="w", earned=32, kills=10,
                      trees_destroyed=1, damage_taken=3)
        p.wave_result(1, [a], result, "cleared", 2)
        path = self.root/"latest.zip"
        p.save(path)
        q = BuildPolicy(self.root, path, frozen=True, adaptive=True)
        self.assertEqual(q.adaptive.starts["c/3/w"][0], 1)
        self.assertEqual(p.adaptive.net.save(), q.adaptive.net.save())
        self.assertTrue(any(q.adaptive.net.save()[1]))
        q.wave_result(1, [b], result, "death", 2)
        self.assertEqual(p.adaptive.net.save(), q.adaptive.net.save())

    @unittest.skipUnless(importlib.util.find_spec("gymnasium"), "Optional PPO dependencies")
    def test_legacy_prefix(self):
        import numpy as np
        from brotato_env import observe
        row = scene()
        new = observe(row, AWARE)
        self.assertEqual(len(new), AWARE)
        np.testing.assert_array_equal(new[:ARMED], observe(row, ARMED))
