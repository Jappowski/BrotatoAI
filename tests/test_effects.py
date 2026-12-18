import importlib.util
import unittest

from weapon_effects import FIELDS, ENHANCED, profile, shop_inputs
from threats import AWARE


def wand():
    burn = dict(chance=1, damage=3, duration=3, spread=0, scaling={"stat_elemental_damage":1})
    return dict(id="weapon_wand_1", current={}, specials=[dict(key="effect_burning", value=0, burn=burn)])


class EffectsTests(unittest.TestCase):
    def test_nested_burn_and_trade(self):
        weapon = wand()
        values = profile(weapon, {})
        self.assertEqual(values["burn_chance"], 1)
        self.assertGreater(profile(weapon, {"stat_elemental_damage":3})["burn_damage"], values["burn_damage"])
        gun = dict(current=dict(lifesteal=.5))
        x = shop_inputs(dict(stats={}, loadout=[weapon]), dict(action="replace", weapon=gun, slot=0))
        self.assertEqual(x[len(FIELDS)+FIELDS.index("life_steal")], .5)
        self.assertEqual(x[len(FIELDS)+FIELDS.index("burn_chance")], -1)

    def test_slow_and_healing(self):
        w = dict(current={}, specials=[dict(key="timed_slow_on_hit", value=50),
                                      dict(key="effect_slow_in_zone", value=1),
                                      dict(key="consumable_heal", value=1)])
        values = profile(w, {})
        self.assertEqual(values["slow_hit"], .5)
        self.assertEqual(values["slow_zone"], 1)
        self.assertGreater(values["food_heal"], 0)

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "Optional shop network")
    def test_shop_network_migration(self):
        from adaptive import ValueNet
        old = [[[.1]*30 for _ in range(16)], [.05]*16]
        net = ValueNet(old)
        x = [1.]*30
        score = net.predict(x+[0.]*(2*len(FIELDS)))
        extended = x+[.25]*(2*len(FIELDS))
        self.assertEqual(score, net.predict(extended))
        net.train([(extended, -1.)])
        self.assertNotEqual(net.w[0,-1], 0.)

    @unittest.skipUnless(importlib.util.find_spec("gymnasium"), "Optional movement network")
    def test_preserve_old_timer_and_distinguish_long_waves(self):
        import numpy as np
        from brotato_env import observe
        row = dict(players=[dict(x=0,y=0,hp=10,max_hp=10)], gold=0, wave=20, time_left=90,
                   enemies=[], projectiles=[], materials=[], healing=[])
        full = observe(row, ENHANCED)
        self.assertEqual(len(full), ENHANCED)
        np.testing.assert_array_equal(full[:AWARE], observe(row, AWARE))
        self.assertEqual(full[-2], 1)
        self.assertGreater(full[-1], observe(dict(row, time_left=60), ENHANCED)[-1])
        self.assertEqual(observe(dict(row, time_left=30), ENHANCED)[1], .5)
