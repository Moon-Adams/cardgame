"""17D UNO 首小片：发牌、弃牌堆、颜色/数字/功能牌匹配判定。

本片只做发牌与匹配。方向变化、跳过、反转、罚抽转嫁、选色、挑战、宣告 UNO、
结算与目标分均不在本片（依赖 A 的数值或需额外提交窗口设计）。
"""
from __future__ import annotations

import random
import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.uno_turn import (
    ACTIONS, COLORS, DECK_SIZE, Discard, WILDS, can_play, deal,
    deal_with_start_color, draw_one, full_deck, play,
)


def red_five() -> Discard:
    return Discard.start({"color": "red", "number": 5})


class TestDeck(unittest.TestCase):
    def test_deck_is_108_cards(self):
        self.assertEqual(len(full_deck()), 108)
        self.assertEqual(DECK_SIZE, 108)

    def test_each_color_has_one_zero_and_two_of_the_rest(self):
        deck = full_deck()
        for color in COLORS:
            with self.subTest(color=color):
                zeros = [c for c in deck if c.get("color") == color
                         and c.get("number") == 0]
                self.assertEqual(len(zeros), 1)
                fives = [c for c in deck if c.get("color") == color
                         and c.get("number") == 5]
                self.assertEqual(len(fives), 2)

    def test_every_color_has_two_of_each_action(self):
        deck = full_deck()
        for color in COLORS:
            for action in ACTIONS:
                count = len([c for c in deck if c.get("color") == color
                             and c.get("action") == action])
                self.assertEqual(count, 2, f"{color}/{action}")

    def test_four_of_each_wild(self):
        deck = full_deck()
        for kind in WILDS:
            self.assertEqual(
                len([c for c in deck if c.get("action") == kind]), 4, kind)


class TestMatching(unittest.TestCase):
    """颜色、数字、功能三条任一命中即可出。"""

    def test_same_color_plays(self):
        self.assertTrue(can_play({"color": "red", "number": 3}, red_five()))

    def test_same_number_plays(self):
        self.assertTrue(can_play({"color": "blue", "number": 5}, red_five()))

    def test_other_color_and_number_does_not_play(self):
        self.assertFalse(can_play({"color": "green", "number": 7}, red_five()))

    def test_wild_always_plays(self):
        for kind in WILDS:
            with self.subTest(kind=kind):
                self.assertTrue(can_play({"color": None, "action": kind}, red_five()))

    def test_action_matches_by_color(self):
        discard = Discard.start({"color": "red", "action": "skip"})
        self.assertTrue(can_play({"color": "red", "number": 2}, discard))

    def test_action_matches_by_same_action(self):
        discard = Discard.start({"color": "red", "action": "skip"})
        self.assertTrue(can_play({"color": "blue", "action": "skip"}, discard))

    def test_active_color_governs_after_wild(self):
        discard = Discard.start({"color": None, "action": "wild"}, "green")
        self.assertTrue(can_play({"color": "green", "number": 1}, discard))
        self.assertFalse(can_play({"color": "red", "number": 1}, discard))


class TestDiscard(unittest.TestCase):
    def test_wild_start_requires_explicit_color(self):
        with self.assertRaises(BusinessFailure):
            Discard.start({"color": None, "action": "wild"})

    def test_wild_start_rejects_unknown_color(self):
        with self.assertRaises(BusinessFailure):
            Discard.start({"color": None, "action": "wild"}, "purple")

    def test_playing_a_card_moves_the_top(self):
        updated = play({"color": "red", "number": 9}, red_five())
        self.assertEqual(updated.top["number"], 9)
        self.assertEqual(updated.active_color, "red")

    def test_playing_wild_sets_active_color(self):
        updated = play({"color": None, "action": "wild"}, red_five(), "blue")
        self.assertEqual(updated.active_color, "blue")

    def test_illegal_card_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            play({"color": "green", "number": 7}, red_five())


class TestDeal(unittest.TestCase):
    def test_three_players_seven_cards_each(self):
        result = deal(random.Random(1), players=3)
        self.assertEqual([len(hand) for hand in result.hands], [7, 7, 7])

    def test_starter_is_not_in_any_hand(self):
        result = deal(random.Random(1), players=2)
        starter = result.discard.top
        for hand in result.hands:
            self.assertNotIn(starter, list(hand))

    def test_same_seed_is_reproducible(self):
        first = deal(random.Random(9), players=2)
        second = deal(random.Random(9), players=2)
        self.assertEqual(first.hands, second.hands)

    def test_fewer_than_two_players_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            deal(random.Random(1), players=1)

    def test_zero_hand_size_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            deal(random.Random(1), hand_size=0)

    def test_rng_without_shuffle_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            deal(object())

    def test_wild_starter_requires_a_chosen_color(self):
        """翻到万能起始牌时不静默换牌，而是要求显式给色。"""
        result = deal_with_start_color(random.Random(1), players=2, chosen="blue")
        self.assertEqual(result.discard.active_color,
                         "blue" if result.discard.top.get("action") in WILDS
                         else result.discard.top.get("color"))


class TestDrawIsNotPenaltyTransfer(unittest.TestCase):
    """G11 检验场景：被罚抽不能默认叠加一张 +2 转嫁。"""

    def test_draw_only_moves_cards_to_the_target_player(self):
        result = deal(random.Random(2), players=2)
        before = [len(hand) for hand in result.hands]
        after, drawn = draw_one(result, 0, 2)
        self.assertEqual(len(drawn), 2)
        self.assertEqual(len(after.hands[0]), before[0] + 2)
        self.assertEqual(len(after.hands[1]), before[1])

    def test_draw_does_not_create_any_effect_on_others(self):
        """抽牌不产生"下家受罚"这类副作用——它只是转移牌。"""
        result = deal(random.Random(2), players=2)
        after, _ = draw_one(result, 0, 1)
        self.assertEqual(len(after.hands[1]), len(result.hands[1]))

    def test_unknown_player_index_is_rejected(self):
        result = deal(random.Random(2), players=2)
        with self.assertRaises(BusinessFailure):
            draw_one(result, 5, 1)

    def test_bool_count_is_rejected(self):
        result = deal(random.Random(2), players=2)
        with self.assertRaises(BusinessFailure):
            draw_one(result, 0, True)      # type: ignore[arg-type]

    def test_drawing_more_than_stock_is_rejected(self):
        result = deal(random.Random(2), players=2)
        with self.assertRaises(BusinessFailure):
            draw_one(result, 0, len(result.stock) + 1)


if __name__ == "__main__":
    unittest.main()
