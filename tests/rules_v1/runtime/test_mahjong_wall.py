"""17E 摸打与牌墙：纯机制，不含任何麻将业务数值。

依据来自 `docs/12` 的 17E ready 项；**场景调研没有麻将条目**，
因此本片只做「牌墙有序、摸一张、打一张、墙空可判定」，
不涉及役/符/番、立直、和牌解释或流局条件。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.mahjong_wall import (
    discard, draw_one, take_turn, wall_exhausted, wall_size,
)

TILES = ("m1", "m2", "m3", "p1", "p2")


def state(tiles: tuple[str, ...] = TILES) -> MatchState:
    st = MatchState(match_id="g", package_ref="p",
                    semantic_version="1.0.0", lifecycle="running", players=("p1",))
    st = match_domain.create_region(st, "wall", "wall")
    st = match_domain.create_region(st, "hand", "hand")
    st = match_domain.create_region(st, "discard", "discard")
    for tile in tiles:
        st = match_domain.insert_unplaced(st, tile, "wall")
    return st


class TestWall(unittest.TestCase):
    def test_wall_size_counts_tiles(self):
        self.assertEqual(wall_size(state(), "wall"), len(TILES))

    def test_fresh_wall_is_not_exhausted(self):
        self.assertFalse(wall_exhausted(state(), "wall"))

    def test_empty_wall_is_exhausted(self):
        self.assertTrue(wall_exhausted(state(()), "wall"))

    def test_unknown_wall_is_rejected(self):
        with self.assertRaises(BusinessFailure):
            wall_size(state(), "nope")


class TestDraw(unittest.TestCase):
    def test_draw_takes_from_the_wall_head(self):
        """牌墙**顺序有意义**：摸的是墙头，不是任意一张。"""
        moved, drawn = draw_one(state(), "wall", "hand")
        self.assertEqual(drawn, "m1")
        self.assertEqual(wall_size(moved, "wall"), len(TILES) - 1)

    def test_draw_puts_the_tile_into_the_hand(self):
        moved, drawn = draw_one(state(), "wall", "hand")
        self.assertIn(drawn, moved.region("hand").members)

    def test_successive_draws_follow_wall_order(self):
        st = state()
        drawn = []
        for _ in range(3):
            st, tile = draw_one(st, "wall", "hand")
            drawn.append(tile)
        self.assertEqual(drawn, ["m1", "m2", "m3"])

    def test_empty_wall_returns_none_not_an_error(self):
        """墙空是**正常终止条件**，不是异常。

        抛异常会迫使调用方每次摸牌前自己判断，反而容易漏判。
        """
        moved, drawn = draw_one(state(()), "wall", "hand")
        self.assertIsNone(drawn)
        self.assertEqual(wall_size(moved, "wall"), 0)

    def test_drawing_from_an_empty_wall_changes_nothing(self):
        before = state(("m1",))
        st, _ = draw_one(before, "wall", "hand")
        st, _ = draw_one(st, "wall", "hand")      # 第二次墙空
        self.assertEqual(st.region("hand").members, ("m1",))


class TestDiscard(unittest.TestCase):
    def test_discard_moves_a_hand_tile_to_the_pile(self):
        st, _ = draw_one(state(), "wall", "hand")
        st = discard(st, "hand", "discard", "m1")
        self.assertNotIn("m1", st.region("hand").members)
        self.assertIn("m1", st.region("discard").members)

    def test_cannot_discard_a_tile_not_in_hand(self):
        """凭空打出一张没摸到的牌必须被拒。"""
        with self.assertRaises(BusinessFailure):
            discard(state(), "hand", "discard", "m1")

    def test_same_tile_cannot_be_discarded_twice(self):
        st, _ = draw_one(state(), "wall", "hand")
        st = discard(st, "hand", "discard", "m1")
        with self.assertRaises(BusinessFailure):
            discard(st, "hand", "discard", "m1")


class TestFullTurn(unittest.TestCase):
    def test_turn_draws_then_discards(self):
        result = take_turn(state(), "wall", "hand", "discard", "m1")
        self.assertEqual(result.drawn, "m1")
        self.assertEqual(result.discarded, "m1")
        self.assertEqual(result.wall_remaining, len(TILES) - 1)

    def test_turn_without_a_named_discard_does_not_choose_for_the_player(self):
        """不替玩家挑打哪张——那是业务决定。"""
        result = take_turn(state(), "wall", "hand", "discard", None)
        self.assertEqual(result.drawn, "m1")
        self.assertIsNone(result.discarded)
        # 摸到的牌仍在手里，没被自动打掉
        self.assertIn("m1", result.state.region("hand").members)

    def test_turn_on_an_exhausted_wall_reports_no_draw(self):
        result = take_turn(state(()), "wall", "hand", "discard", None)
        self.assertIsNone(result.drawn)
        self.assertIsNone(result.discarded)
        self.assertEqual(result.wall_remaining, 0)

    def test_wall_drains_across_repeated_turns(self):
        st = state(("m1", "m2"))
        result = take_turn(st, "wall", "hand", "discard", "m1")
        self.assertEqual(result.wall_remaining, 1)
        result = take_turn(result.state, "wall", "hand", "discard", "m2")
        self.assertEqual(result.wall_remaining, 0)
        self.assertTrue(wall_exhausted(result.state, "wall"))


if __name__ == "__main__":
    unittest.main()
