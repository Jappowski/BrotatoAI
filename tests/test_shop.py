import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call

from build_policy import BuildPolicy
from dashboard import offer_name, price_label
from training import Episodes, replacement_button
from weapon_math import forecast


def weapon(name, group, hit=5):
    return dict(id=name, sets=[group], ranged=True,
                current=dict(range=410, damage=hit, interval=1, crit=0, shots=1,
                             multiplier=2, scaling={}, piercing=0, bounce=0))


def shop():
    gear = [weapon("old", "gun"), weapon("other", "gun")]
    return dict(stats={}, wallet=10, seq=2, ms=50, items=[], weapons=["old", "other"],
                loadout=gear, sets={"gun": 2}, bonuses={"gun": [{}, {}, {"stat_range": 10}]},
                offers=[dict(action="go", id="go", price=0, effects={}),
                        dict(action="sell", id="old", slot=0, refund=5, price=-5, effects={}),
                        dict(action="buy", id="new", weapon=weapon("new", "blade", 8),
                             price=15, shop_slot=9, available=False, effects={})])


class ShopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.policy = BuildPolicy(Path(temp.name), frozen=True)

    def test_exact_budget_and_slot_bonus(self):
        state = self.policy.choose(shop())
        trade = state["offers"][-1]
        self.assertEqual((trade["action"], trade["price"]), ("replace", 10))
        self.assertEqual(trade["forecast"]["bonuses"], {"stat_range": -10})
        self.assertEqual(trade["forecast"]["reach"], -10)
        self.assertEqual(trade["forecast"]["dps"], 3)
        self.assertEqual(offer_name(trade), "Old -> New")
        self.assertEqual(price_label(trade), "15 - 5 = 10")
        self.assertEqual(state["offers"][1]["forecast"]["dps"], -5)
        self.assertEqual(price_label(state["offers"][1]), "+5")

    def test_full_inventory_does_not_require_a_free_slot(self):
        state = shop()
        state["loadout"] += [weapon("other", "gun") for _ in range(4)]
        state["weapons"] += ["other"] * 4
        state["wallet"] = 100
        self.assertEqual(self.policy.choose(state)["offers"][-1]["action"], "replace")

    def test_insufficient_budget_and_last_weapon(self):
        raw = shop()
        raw["wallet"] -= 1
        self.assertEqual(len(self.policy.choose(raw)["offers"]), 3)
        raw["loadout"].pop()
        raw["weapons"].pop()
        state = self.policy.choose(raw)
        self.assertFalse(state["offers"][1]["available"])
        self.assertIsNone(forecast(state, state["offers"][1]))
        self.assertEqual(state["index"], 0)

    def test_lock_does_not_loop(self):
        raw = shop()
        raw["remaining"] = 2
        raw["offers"].append(dict(id="new", action="lock", shop_slot=9, price=0,
                                  cost=15, effects={}, tier=1))
        self.assertTrue(self.policy.choose(raw)["offers"][3].get("available", True))
        raw["toggled"] = {(9, "new")}
        raw["offers"][3]["action"] = "unlock"
        self.assertFalse(self.policy.choose(raw)["offers"][3]["available"])
        raw["toggled"].clear()
        self.assertTrue(self.policy.choose(raw)["offers"][3].get("available", True))

    def merge_shop(self, count=6, hit=9, budget=15):
        state = shop()
        state["wallet"] = budget
        state["loadout"] = [weapon("old", "gun") for _ in range(count)]
        state["weapons"] = ["old"] * count
        state["offers"][1] = dict(action="combine", id="old", weapon=weapon("old2", "gun", 9),
                                  price=0, effects={})
        state["offers"][2].update(refill_ok=True, weapon=weapon("new", "blade", hit))
        return state

    def test_merge_requires_full_inventory_and_immediate_upgrade(self):
        for state in (self.merge_shop(3), self.merge_shop(5), self.merge_shop(hit=1),
                      self.merge_shop(budget=14)):
            self.assertIsNone(self.policy.choose(state)["scores"][1])
        state = self.merge_shop()
        state["stats"]["max_melee_weapons"] = 0
        state["offers"][2]["weapon"]["ranged"] = False
        self.assertIsNone(self.policy.choose(state)["scores"][1])
        state = self.merge_shop()
        state["offers"][2]["refill_ok"] = False
        self.assertIsNone(self.policy.choose(state)["scores"][1])
        state = self.merge_shop()
        decision = self.policy.choose(state)
        merge = decision["offers"][1]
        self.assertEqual(merge["refill"]["id"], "new")
        self.assertEqual(merge["price"], 15)
        self.assertEqual(merge["forecast"]["dps"], 8)
        self.assertIsNotNone(decision["scores"][1])

    def test_merge_then_buy_exact_offer_without_interleaving(self):
        for changed in (False, True):
            raw = self.merge_shop()
            decision = dict(self.policy.choose(raw), index=1)
            policy = Mock()
            policy.choose.side_effect = [decision, dict(seq=4, index=0, offers=[raw["offers"][0]])]
            base = dict(training=True, arena_id=1, control_ready=False)
            fresh = dict(raw["offers"][2], available=True, price=16 if changed else 15)
            merged = ["old"]*4 + ["old2"]
            rows = [dict(base, **raw), dict(base, picked_seq=2, seq=3, ms=450, wallet=15,
                    weapons=merged, offers=[raw["offers"][0], fresh])]
            if not changed:
                rows.append(dict(base, picked_seq=3, seq=4, ms=850, wallet=0,
                                 weapons=merged+["new"], offers=[raw["offers"][0]]))
            rows.append(dict(base, arena_id=2, control_ready=True, wave=2))
            game = Mock()
            game.states.return_value = iter(rows)
            session = Episodes(game, job=dict(waves=10, policy=policy))
            session.setup = (None, None, None)
            session.advance(dict(wave=1, arena_id=1))
            self.assertEqual(game.client.sendall.call_args_list[0], call(b"PICK|2|1|2\n"))
            self.assertEqual("failed" in session.decisions[0], changed)
            if not changed:
                self.assertEqual(game.client.sendall.call_args_list[1], call(b"PICK|3|1\n"))
                self.assertEqual(session.decisions[0]["after"], 0)

    def test_horizon_is_bounded_and_legacy_weight_cannot_dominate(self):
        self.policy.weights["go/go/remaining"] = 1e6
        decision = self.policy.choose(dict(shop(), remaining=19))
        self.assertEqual(decision["horizon"], 1)
        self.assertLessEqual(decision["scores"][0], .18)
        self.assertEqual(self.policy.choose(dict(shop(), remaining=9))["scores"], decision["scores"])

    def test_recheck_before_purchase(self):
        state = self.policy.choose(shop())
        trade = state["offers"][-1]
        item = dict(state["offers"][2], available=True)
        for changes in (dict(price=14), dict(shop_slot=8), dict(id="other"), dict(available=False)):
            self.assertIsNone(replacement_button(dict(offers=[dict(item, **changes)], wallet=20), trade))
        self.assertIsNone(replacement_button(dict(offers=[item], wallet=14), trade))

    def test_two_commands_one_learning_decision(self):
        for changed in (False, True):
            raw = shop()
            decision = self.policy.choose(raw)
            decision["index"] = 3
            frame = dict(training=True, arena_id=1, control_ready=False)
            fresh = dict(raw["offers"][2], available=True, price=19 if changed else 15)
            policy = Mock()
            policy.choose.side_effect = [decision, dict(seq=4, index=0, offers=[raw["offers"][0]])]
            rows = [dict(frame, **raw), dict(frame, picked_seq=2, seq=3, wallet=15, weapons=["other"]),
                    dict(frame, picked_seq=2, seq=4, ms=600, wallet=15, weapons=["other"],
                         offers=[raw["offers"][0], fresh]),
                    dict(frame, picked_seq=4, seq=5, wallet=0, weapons=["other", "new"]),
                    dict(frame, arena_id=2, control_ready=True, wave=2)]
            game = Mock()
            game.states.return_value = iter(rows)
            session = Episodes(game, job=dict(waves=3, policy=policy))
            session.setup = (None, None, None)
            session.advance(dict(wave=1, arena_id=1))
            self.assertEqual(game.client.sendall.call_args_list,
                             [call(b"PICK|2|1\n"), call(b"PICK|4|0\n" if changed else b"PICK|4|1\n")])
            self.assertEqual("failed" in session.decisions[0], changed)
            if not changed:
                self.assertEqual(len(session.decisions), 1)
                self.assertEqual(session.decisions[0]["after"], 0)
