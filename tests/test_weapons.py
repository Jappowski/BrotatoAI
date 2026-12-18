import importlib.util
import unittest

from weapon_math import ARMED, dps, measured, inputs, forecast, build_inputs


def gun(hit=3, name="weapon_smg_1"):
    stats = dict(damage=hit, interval=1/6, shots=1, crit=0.01, multiplier=1.5, accuracy=0.7,
                 range=400, min_range=0, piercing=0, bounce=0, scaling={"stat_ranged_damage": 0.5})
    return dict(id=name, tier=0, ranged=True, current=stats, base=stats, elapsed=4, dealt=12)


class WeaponTests(unittest.TestCase):
    def test_direct_and_wave_dps(self):
        w = gun()
        self.assertAlmostEqual(dps(w["current"]), 18.09)
        self.assertAlmostEqual(measured(w), 3)
        self.assertIsNone(measured(dict(w, elapsed=0)))

    def test_scaling_range_and_purchase(self):
        state = dict(loadout=[gun()], stats={})
        ranged = dict(action="upgrade", effects={"stat_ranged_damage": 2, "stat_range": 20})
        delta = forecast(state, ranged)
        self.assertAlmostEqual(delta["percent"], 100/3)
        self.assertEqual(delta["reach"], 20)
        melee = dict(ranged, effects={"stat_melee_damage": 2})
        self.assertEqual(forecast(state, melee)["dps"], 0)
        self.assertGreater(build_inputs(state, dict(ranged, forecast=delta))["delta/dps"], 0)
        self.assertEqual(forecast(state, dict(action="buy", weapon=gun()))["percent"], 100)
        self.assertEqual(state["loadout"][0]["current"]["damage"], 3)

    def test_combine_replaces_two(self):
        state = dict(loadout=[gun(), gun()], stats={})
        offer = dict(action="combine", id="weapon_smg_1", weapon=gun(4, "weapon_smg_2"))
        self.assertAlmostEqual(forecast(state, offer)["percent"], -100/3)
        self.assertEqual(len(state["loadout"]), 2)

    def test_padding_and_slot_limit(self):
        self.assertEqual(inputs([]), [0] * (ARMED-391))
        self.assertEqual(inputs([gun()]*6), inputs([gun()]*7))
        self.assertEqual(len(inputs([gun()]*6)), ARMED-391)

    @unittest.skipUnless(importlib.util.find_spec("stable_baselines3"), "Optional PPO dependencies")
    def test_migration_preserves_actor_critic_and_learns_new_inputs(self):
        import torch
        from parallel import ArenaPPO, migrate
        from brotato_env import BrotatoEnv
        torch.set_num_threads(1)
        from threats import AWARE
        from weapon_effects import ENHANCED
        for width in (167, 391, ARMED, AWARE):
            def model(size):
                return ArenaPPO("MlpPolicy", BrotatoEnv(size=size), device="cpu", n_steps=4, batch_size=4)
            old = model(width)
            old.num_timesteps = 205000
            obs = torch.rand(12, ENHANCED)
            def update(m, x):
                m.policy.optimizer.zero_grad()
                a, v, _ = m.policy(x, deterministic=True)
                (a.sum()+v.sum()).backward()
                m.policy.optimizer.step()
            update(old, obs[:, :width])
            new = migrate(old, model(ENHANCED))
            self.assertEqual(new.num_timesteps, 205000)
            for x, y in zip(old.policy(obs[:, :width], deterministic=True), new.policy(obs, deterministic=True)):
                torch.testing.assert_close(x, y, atol=1e-5, rtol=1e-5)
            update(new, obs)
            for net in (new.policy.mlp_extractor.policy_net, new.policy.mlp_extractor.value_net):
                self.assertGreater(net[0].weight[:, width:].abs().sum().item(), 0)
