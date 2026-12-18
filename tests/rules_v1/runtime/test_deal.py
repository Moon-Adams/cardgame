"""17C 发牌与底牌：三人 54 张、每人 17 张 + 3 张底牌。

业务依据：G01 斗地主（场景调研）。本片只做发牌机制——
叫地主与底分、倍数封顶、终局结算依赖 A 的产品数值，不在本片。
"""
from __future__ import annotations

import random
import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.deal import (
    DECK_SIZE, HAND_SIZE, KITTY_SIZE, RANKS, SUITS, Deal, deal, full_deck,
    kitty_to_landlord,
)


class TestDeck(unittest.TestCase):
    def test_deck_has_54_unique_cards(self):
        deck = full_deck()
        self.assertEqual(len(deck), DECK_SIZE)
        self.assertEqual(len(set(deck)), DECK_SIZE)

    def test_deck_composition(self):
        deck = full_deck()
        self.assertEqual(len(RANKS) * len(SUITS), 52)
        self.assertIn("小王", deck)
        self.assertIn("大王", deck)

    def test_every_rank_has_four_suits(self):
        deck = full_deck()
        for rank in RANKS:
            count = sum(1 for card in deck if card.startswith(rank) and card != "小王")
            self.assertEqual(count, len(SUITS), rank)


class TestDeal(unittest.TestCase):
    def test_three_hands_of_seventeen_plus_kitty_of_three(self):
        result = deal(random.Random(1))
        self.assertEqual([len(hand) for hand in result.hands],
                         [HAND_SIZE] * 3)
        self.assertEqual(len(result.kitty), KITTY_SIZE)

    def test_deal_covers_the_whole_deck_without_duplicates(self):
        result = deal(random.Random(7))
        issued = [card for hand in result.hands for card in hand]
        issued += list(result.kitty)
        self.assertEqual(len(issued), DECK_SIZE)
        self.assertEqual(set(issued), set(full_deck()))

    def test_same_seed_is_reproducible(self):
        first = deal(random.Random(42))
        second = deal(random.Random(42))
        self.assertEqual(first.hands, second.hands)
        self.assertEqual(first.kitty, second.kitty)

    def test_different_seeds_differ(self):
        first = deal(random.Random(1))
        second = deal(random.Random(2))
        self.assertNotEqual(first.hands, second.hands)

    def test_wrong_player_count_is_rejected(self):
        for players in (2, 4):
            with self.subTest(players=players):
                with self.assertRaises(BusinessFailure):
                    deal(random.Random(1), players=players)

    def test_bool_player_count_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            deal(random.Random(1), players=True)        # type: ignore[arg-type]

    def test_wrong_deck_size_is_rejected_before_shuffling(self):
        with self.assertRaises(BusinessFailure):
            deal(random.Random(1), deck=full_deck()[:-1])

    def test_duplicate_cards_in_deck_are_rejected(self):
        broken = list(full_deck())
        broken[0] = broken[1]
        with self.assertRaises(BusinessFailure):
            deal(random.Random(1), deck=broken)

    def test_rng_without_shuffle_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            deal(object())


class TestKitty(unittest.TestCase):
    def test_landlord_receives_the_kitty(self):
        result = deal(random.Random(3))
        merged = kitty_to_landlord(result, 1)
        self.assertEqual(len(merged), HAND_SIZE + KITTY_SIZE)
        for card in result.kitty:
            self.assertIn(card, merged)

    def test_kitty_cards_are_not_in_other_hands(self):
        result = deal(random.Random(5))
        for index, hand in enumerate(result.hands):
            if index == 0:
                continue
            for card in result.kitty:
                self.assertNotIn(card, hand)

    def test_unknown_landlord_index_is_rejected(self):
        result = deal(random.Random(1))
        with self.assertRaises(BusinessFailure):
            kitty_to_landlord(result, 3)

    def test_total_is_always_54(self):
        for seed in (1, 2, 3, 99):
            with self.subTest(seed=seed):
                self.assertEqual(deal(random.Random(seed)).total, DECK_SIZE)


if __name__ == "__main__":
    unittest.main()
