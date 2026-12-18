"""17B 飞行棋首小片：多棋子、同格共存、入狱与取消续步。

本片只做机制。超步回退、撞子送回、连掷、终点判定属「待 A」，不在本片。
"""
from __future__ import annotations

import random
import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.dice import roll_many
from rules_v1.runtime.flight_turn import (
    Board, Token, add_token, move_token, player_is_skipped, release_from_jail,
    roll_and_move, send_to_jail,
)
from rules_v1.runtime.path_rules import MapState


def board() -> Board:
    result = Board()
    result = add_token(result, Token("t1", "p1", "A"))
    result = add_token(result, Token("t2", "p2", "A"))
    return result


def path() -> MapState:
    return MapState(map_id="b", locations=tuple("ABCDEFGH"), is_ring=False)


class TestMultipleTokens(unittest.TestCase):
    def test_each_player_can_hold_several_tokens(self):
        start = add_token(board(), Token("t3", "p1", "B"))
        self.assertEqual(len(start.of_player("p1")), 2)
        self.assertEqual(len(start.of_player("p2")), 1)

    def test_duplicate_token_id_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            add_token(board(), Token("t1", "p3", "C"))

    def test_token_needs_an_owner(self):
        with self.assertRaises(BusinessFailure):
            add_token(board(), Token("t9", "", "C"))


class TestCoexistence(unittest.TestCase):
    """同格多棋子共存：本版允许，不做撞子送回。"""

    def test_two_tokens_share_a_cell(self):
        self.assertEqual(len(board().tokens_at("A")), 2)

    def test_moving_one_leaves_the_other_in_place(self):
        moved = move_token(board(), path(), "t1", 2)
        self.assertEqual(moved.tokens["t1"].location, "C")
        self.assertEqual(moved.tokens["t2"].location, "A")
        self.assertEqual(len(moved.tokens_at("A")), 1)

    def test_moving_onto_an_occupied_cell_is_allowed(self):
        start = add_token(board(), Token("t3", "p3", "A"))
        moved = move_token(start, path(), "t1", 2)
        onto = move_token(moved, path(), "t3", 2)
        self.assertEqual(len(onto.tokens_at("C")), 2)


class TestJailAndSkip(unittest.TestCase):
    def test_jailed_token_cannot_move(self):
        jailed = send_to_jail(board(), "t2")
        with self.assertRaises(BusinessFailure):
            move_token(jailed, path(), "t2", 1)

    def test_player_is_skipped_only_when_all_tokens_jailed(self):
        one = add_token(board(), Token("t3", "p2", "B"))
        # 只有一枚在狱中：不跳过（入狱针对棋子，跳过针对回合）
        self.assertFalse(player_is_skipped(send_to_jail(one, "t2"), "p2"))
        both = send_to_jail(send_to_jail(one, "t2"), "t3")
        self.assertTrue(player_is_skipped(both, "p2"))

    def test_release_restores_the_turn(self):
        jailed = send_to_jail(board(), "t2")
        self.assertTrue(player_is_skipped(jailed, "p2"))
        released = release_from_jail(jailed, "t2")
        self.assertFalse(player_is_skipped(released, "p2"))
        self.assertEqual(move_token(released, path(), "t2", 1).tokens["t2"].location, "B")

    def test_player_without_tokens_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            player_is_skipped(board(), "nobody")

    def test_unknown_token_is_rejected(self):
        for action in (send_to_jail, release_from_jail):
            with self.subTest(action=action.__name__):
                with self.assertRaises(BusinessFailure):
                    action(board(), "nope")


class TestRollAndMove(unittest.TestCase):
    def test_moves_by_roll_total(self):
        roll = roll_many(random.Random(1), count=2, faces=6)
        moved = roll_and_move(board(), path(), roll, "t1")
        expected = path().locations[roll.value]
        self.assertEqual(moved.tokens["t1"].location, expected)

    def test_skipped_player_does_not_move(self):
        both = board()
        both = send_to_jail(both, "t2")
        both = add_token(both, Token("t3", "p2", "B"))
        both = send_to_jail(both, "t3")
        roll = roll_many(random.Random(1), count=2, faces=6)
        stayed = roll_and_move(both, path(), roll, "t2")
        self.assertEqual(stayed.tokens["t2"].location, "A")

    def test_overshoot_on_a_line_is_rejected(self):
        roll = roll_many(random.Random(1), count=2, faces=6)
        with self.assertRaises(BusinessFailure):
            # 从 H（最后一格）再前进必定越界
            move_token(board(), path(), "t1", 99)


if __name__ == "__main__":
    unittest.main()
