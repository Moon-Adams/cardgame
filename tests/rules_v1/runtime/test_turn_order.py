"""同设备多玩家依次操作（hot-seat）：跨包通用的回合顺序。

依据来自 docs/12 的 17F ready 项，**不是**场景调研——
`新规则书/场景调研/` 无麻将与狼人杀条目。本片只做机制，不涉及任何包的规则。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.turn_order import TurnOrder


def order() -> TurnOrder:
    return TurnOrder.start(("p1", "p2", "p3"))


class TestCurrentPlayer(unittest.TestCase):
    def test_first_member_starts(self):
        self.assertEqual(order().current, "p1")

    def test_current_player_may_act(self):
        order().require_current("p1")      # 不抛异常即通过

    def test_other_players_are_rejected(self):
        for player in ("p2", "p3"):
            with self.subTest(player=player):
                with self.assertRaises(BusinessFailure):
                    order().require_current(player)

    def test_unknown_player_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            order().require_current("nobody")


class TestAdvance(unittest.TestCase):
    def test_advances_in_declared_order(self):
        turn = order()
        self.assertEqual(turn.advance().current, "p2")
        self.assertEqual(turn.advance().advance().current, "p3")

    def test_wraps_and_increments_round(self):
        turn = order()
        for _ in range(3):
            turn = turn.advance()
        self.assertEqual(turn.current, "p1")
        self.assertEqual(turn.round_number, 2)

    def test_skipping_moves_past_a_member(self):
        self.assertEqual(order().advance(skipped=("p2",)).current, "p3")

    def test_skipping_does_not_change_members(self):
        skipped = order().advance(skipped=("p2",))
        self.assertEqual(skipped.members, ("p1", "p2", "p3"))

    def test_skipping_the_last_member_wraps(self):
        turn = order().advance().advance()          # 现在 p3
        self.assertEqual(turn.advance(skipped=("p1",)).current, "p2")

    def test_skipping_unknown_member_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            order().advance(skipped=("ghost",))

    def test_skipping_everyone_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            order().advance(skipped=("p1", "p2", "p3"))

    def test_consecutive_skips_alternate_and_accumulate_rounds(self):
        """p1 起连续跳过 p2：只在 p1 与 p3 之间交替，每绕一圈轮次 +1。"""
        turn = order()
        seen = []
        for _ in range(3):
            turn = turn.advance(skipped=("p2",))
            seen.append((turn.current, turn.round_number))
        self.assertEqual(seen, [("p3", 1), ("p1", 2), ("p3", 2)])


class TestConstruction(unittest.TestCase):
    def test_empty_members_rejected(self):
        with self.assertRaises(BusinessFailure):
            TurnOrder.start(())

    def test_duplicate_members_rejected(self):
        with self.assertRaises(BusinessFailure):
            TurnOrder.start(("p1", "p1"))

    def test_out_of_range_index_rejected(self):
        with self.assertRaises(BusinessFailure):
            TurnOrder(members=("p1", "p2"), current_index=5)

    def test_two_player_game_is_supported(self):
        turn = TurnOrder.start(("p1", "p2"))
        self.assertEqual(turn.advance().current, "p2")
        self.assertEqual(turn.advance().advance().current, "p1")


class TestIntegrationWithSkipRules(unittest.TestCase):
    """与 17B 的「全部棋子入狱才跳过」衔接：跳过由调用方判定，本模块只执行跳过。"""

    def test_caller_decides_who_is_skipped(self):
        in_jail = {"p2"}
        turn = order().advance(skipped=tuple(in_jail))
        self.assertEqual(turn.current, "p3")
        turn.require_current("p3")

    def test_released_player_is_no_longer_skipped(self):
        in_jail: set[str] = set()
        self.assertEqual(order().advance(skipped=tuple(in_jail)).current, "p2")


if __name__ == "__main__":
    unittest.main()
