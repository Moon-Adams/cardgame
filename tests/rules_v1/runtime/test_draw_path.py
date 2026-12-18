"""TASK-15 第六批验收：抽牌/罚牌原子组合与分叉/终点精确路径。

覆盖：按牌堆顺序抽 N 张、不足/非正/同区/未知区域拒绝且不改状态、目标容量不足拒绝；
分叉图最短路径与确定顺序、不可达拒绝、起点即终点；直线精确到达与超步拒绝、环上绕圈。
未覆盖：罚抽后的回合跳过等规则内容（A）、撞子回退公式（A）。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.query.map import MapState
from rules_v1.runtime.draw_atomic import draw_penalty, draw_top
from rules_v1.runtime.path_rules import advance_exact, branch_path, exact_landing


def _state(pile_capacity: int | None = None) -> MatchState:
    state = MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0")
    capacity = {"members": pile_capacity} if pile_capacity is not None else None
    state = match_domain.create_region(state, "deck", "deck", ordered=True)
    state = match_domain.create_region(state, "hand", "hand", capacities=capacity)
    for card in ("U1", "U2", "U3", "U4"):
        state = match_domain.insert_unplaced(state, card, "deck")
    return state


class TestDrawTop(unittest.TestCase):
    def test_draws_top_cards_in_pile_order(self):
        state, drawn = draw_top(_state(), "deck", "hand", 2)
        self.assertEqual(drawn, ("U1", "U2"))
        self.assertEqual(state.regions["hand"].members, ("U1", "U2"))
        self.assertEqual(state.regions["deck"].members, ("U3", "U4"))

    def test_penalty_alias_behaves_the_same(self):
        state, drawn = draw_penalty(_state(), "deck", "hand", 1)
        self.assertEqual(drawn, ("U1",))
        self.assertEqual(state.regions["deck"].members, ("U2", "U3", "U4"))

    def test_insufficient_pile_rejected_without_change(self):
        state = _state()
        with self.assertRaises(BusinessFailure):
            draw_top(state, "deck", "hand", 5)
        self.assertEqual(len(state.regions["deck"].members), 4)
        self.assertEqual(state.regions["hand"].members, ())

    def test_invalid_arguments_rejected(self):
        state = _state()
        for count in (0, -1, 1.5, True):
            with self.assertRaises(BusinessFailure):
                draw_top(state, "deck", "hand", count)  # type: ignore[arg-type]
        with self.assertRaises(BusinessFailure):
            draw_top(state, "deck", "deck", 1)
        with self.assertRaises(BusinessFailure):
            draw_top(state, "nowhere", "hand", 1)

    def test_target_capacity_rejected_without_change(self):
        state = _state(pile_capacity=1)
        with self.assertRaises(BusinessFailure):
            draw_top(state, "deck", "hand", 2)
        self.assertEqual(len(state.regions["deck"].members), 4)


class TestBranchPath(unittest.TestCase):
    BRANCHES = {"start": ("a", "b"), "a": ("mid",), "b": ("mid",), "mid": ("finish",),
                "finish": ()}

    def test_shortest_path_is_deterministic(self):
        route = branch_path(self.BRANCHES, "start", "finish")
        self.assertEqual(route, ("start", "a", "mid", "finish"))  # 同层按名取 a

    def test_start_equals_target(self):
        self.assertEqual(branch_path(self.BRANCHES, "mid", "mid"), ("mid",))

    def test_unreachable_and_unknown_rejected(self):
        with self.assertRaises(BusinessFailure):
            branch_path({"start": ("dead",), "dead": ()}, "start", "finish")
        with self.assertRaises(BusinessFailure):
            branch_path(self.BRANCHES, "ghost", "finish")


class TestExactLanding(unittest.TestCase):
    def _line(self) -> MapState:
        return MapState(map_id="m", locations=("A", "B", "C", "D", "Finish"))

    def test_exact_landing_requires_landing_on_finish(self):
        line = self._line()
        self.assertTrue(exact_landing(line, "A", 4, "Finish"))
        self.assertFalse(exact_landing(line, "A", 3, "Finish"))  # 差一步
        with self.assertRaises(BusinessFailure):
            exact_landing(line, "A", 6, "Finish")  # 超步

    def test_advance_exact_returns_visited_route(self):
        self.assertEqual(advance_exact(self._line(), "A", 2), ("A", "B", "C"))
        self.assertEqual(advance_exact(self._line(), "A", 0), ("A",))

    def test_ring_wraps_without_overshoot(self):
        ring = MapState(map_id="r", locations=("A", "B", "C"), is_ring=True)
        self.assertTrue(exact_landing(ring, "A", 4, "B"))
        self.assertEqual(advance_exact(ring, "A", 4), ("A", "B", "C", "A", "B"))


if __name__ == "__main__":
    unittest.main()
