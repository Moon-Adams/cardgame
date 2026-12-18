"""Independent G05A expectations for the 34-kind scorer and structure waits."""

import unittest

from rules_v1.query.tile_score import HAN, LIMITS, evaluate, shares, successor, waits


# 0–8 万, 9–17 筒, 18–26 索, 27–33 东南西北白发中.
NORMAL = (0, 1, 2, 3, 4, 5, 12, 13, 14, 19, 19, 24, 25, 26)
ROB = (0, 1, 2, 6, 7, 8, 9, 10, 11, 15, 15, 21, 22, 23)
TWICE = (0, 0, 1, 1, 2, 2, 12, 12, 13, 13, 14, 14, 24, 24)
ORPHANS = (0, 8, 9, 17, 18, 26, 27, 28, 29, 30, 31, 32, 33)


def rules(enabled=(*HAN, *LIMITS), **han):
    return dict(yakuDeclarations=list(enabled), settlement=dict(han={**HAN, **han}))


def evaluate_hand(tiles, winning, *, tsumo=False, situational=(), fixed=(), indicators=(), cfg=None, seat=28):
    facts = dict(win=winning, tsumo=tsumo, situational=situational, seat=seat,
                 wind=27, indicators=indicators)
    return evaluate(tiles, fixed, facts, rules() if cfg is None else cfg)


class TileScoreTests(unittest.TestCase):
    def test_each_shape_is_scored_and_best_real_payment_wins(self):
        best = evaluate_hand(TWICE, 12)
        self.assertEqual((best["layout"], best["han"], best["fu"], best["amount"]), ("普通", 4, 30, 7700))
        self.assertEqual(best["terms"], {"二杯口": 3, "平和": 1})
        seven = evaluate_hand(TWICE, 12, cfg=rules(["七对"]))
        self.assertEqual((seven["layout"], seven["han"], seven["fu"], seven["amount"]), ("七对", 2, 25, 1600))

    def test_closed_tsumo_vs_ron_and_configured_han(self):
        ron = evaluate_hand(NORMAL, 12)
        self.assertEqual((ron["terms"], ron["fu"], ron["amount"]), ({"平和": 1}, 30, 1000))
        extra = evaluate_hand(NORMAL, 12, cfg=rules(["平和"], 平和=2))
        self.assertEqual((extra["han"], extra["amount"]), (2, 2000))
        tsumo = evaluate_hand(NORMAL, 12, tsumo=True, situational=["立直", "一发"])
        self.assertEqual(tsumo["terms"], {"一发": 1, "平和": 1, "立直": 1, "门清自摸": 1})
        self.assertEqual((tsumo["han"], tsumo["fu"], tsumo["amount"]), (4, 20, 5200))
        self.assertEqual(shares(tsumo["base"], dealer=False, tsumo=True), [2600, 1300, 1300])
        self.assertEqual(shares(tsumo["base"], dealer=True, tsumo=True), [2600, 2600, 2600])

    def test_robbed_kan_fu_repeat_and_dora_without_yaku(self):
        rob = evaluate_hand(ROB, 22, situational=["抢杠"])
        self.assertEqual((rob["terms"], rob["fu"], rob["amount"]), ({"抢杠": 1}, 40, 1300))
        # Two identical indicators each count the single 4 索 in the hand.
        dora = evaluate_hand(ROB, 22, situational=["抢杠"], indicators=[20, 20])
        self.assertEqual((dora["terms"], dora["han"], dora["fu"], dora["amount"]),
                         ({"抢杠": 1, "宝牌": 2}, 3, 40, 5200))
        self.assertEqual(shares(dora["base"], dealer=False, tsumo=False, repeat=1), [5500])
        self.assertIsNone(evaluate_hand(ROB, 22, indicators=[20, 20]))

    def test_stacked_natural_limits_ignore_ordinary_and_bonus_han(self):
        tiles = (27,) * 3 + (28,) * 3 + (31,) * 3 + (32,) * 3 + (33,) * 2
        result = evaluate_hand(tiles, 33, tsumo=True, indicators=[32])
        self.assertEqual(result["terms"], {"四暗刻": 1, "字一色": 1})
        self.assertEqual((result["limits"], result["han"], result["base"], result["amount"]),
                         (2, 0, 16000, 64000))
        orphans = evaluate_hand((*ORPHANS, 33), 33)
        self.assertEqual((orphans["layout"], orphans["terms"], orphans["amount"]),
                         ("国士", {"国士": 1}, 32000))

    def test_structural_waits_cover_both_sides_and_respect_four_copies(self):
        common = (3, 4, 9, 10, 11, 24, 25, 26, 31, 31)
        hand = tuple(sorted((*common, 14, 15, 16)))
        self.assertEqual(waits(hand), {2, 5})
        self.assertEqual(waits(common, (2, 2, 2, 2)), {5})
        self.assertEqual(waits(ORPHANS), set(ORPHANS))
        self.assertEqual([successor(i) for i in (8, 17, 26, 30, 33)], [0, 9, 18, 27, 31])


if __name__ == "__main__":
    unittest.main()
