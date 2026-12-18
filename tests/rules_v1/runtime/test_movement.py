"""TASK-13 内核侧第一批验收（已适配 R10-04 接口）。

覆盖：非本人/未知/原地移动拒绝；逐格推进且其他棋子不动；走完到终点；强制移送取消续步；
资源转换守恒与失败不变；骰子边界与参数拒绝；环图绕圈路线；归属映射缺失拒绝。
步工作闸门与移动发生 ID 的细项在 `test_movement_steps.py`。
未覆盖：设施返还/代价（规则包）、可视化编辑（E）。
"""
from __future__ import annotations

import random
import unittest
from dataclasses import replace

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.query.map import MapState
from rules_v1.runtime.movement import (
    StepWork, advance, begin_move, convert_resource, is_complete, location_work_key,
    relocate, roll_dice,
)

OWNERS = {"piece1": "p1", "piece2": "p2"}


def _line_map() -> MapState:
    return MapState(map_id="m", locations=("A", "B", "C", "D"))


def _ring_map() -> MapState:
    return MapState(map_id="r", locations=("A", "B", "C", "D"), is_ring=True)


def _state() -> MatchState:
    state = MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0",
                       players=("p1", "p2"), placements={})
    for region_id in ("A", "B", "C", "D", "Jail"):
        state = match_domain.create_region(state, region_id, "region")
    state = match_domain.insert_unplaced(state, "piece1", "A")
    state = match_domain.insert_unplaced(state, "piece2", "A")
    return state


def _advance_settled(state: MatchState, progress, work: StepWork):
    """推进并结清该步的地点处理工作（本切片每步都要结清）。"""
    state, progress, work = advance(state, progress, work)
    work = work.settle(location_work_key(progress))
    return state, progress, work


class TestBeginMove(unittest.TestCase):
    def test_plans_route_without_changing_state(self):
        state = _state()
        progress = begin_move(state, "piece1", _line_map(), "C", OWNERS, "p1", "move-1")
        self.assertEqual(progress.route, ("A", "B", "C"))
        self.assertEqual(progress.position, "A")
        self.assertEqual(progress.remaining, 2)
        self.assertFalse(progress.done)
        self.assertEqual(progress.step_key, "m:move-1:0:A->B")
        self.assertEqual(state.placements["piece1"].region_id, "A")  # 规划不改状态

    def test_rejects_other_players_piece(self):
        with self.assertRaises(BusinessFailure):
            begin_move(_state(), "piece2", _line_map(), "C", OWNERS, "p1", "move-1")

    def test_rejects_unknown_piece_and_same_region(self):
        with self.assertRaises(BusinessFailure):
            begin_move(_state(), "ghost", _line_map(), "C", OWNERS, "p1", "move-1")
        with self.assertRaises(BusinessFailure):
            begin_move(_state(), "piece1", _line_map(), "A", OWNERS, "p1", "move-1")

    def test_missing_owner_mapping_rejected(self):
        with self.assertRaises(BusinessFailure):
            begin_move(_state(), "piece1", _line_map(), "C", {}, "p1", "move-1")

    def test_ring_route_wraps(self):
        state = _state()
        progress = begin_move(state, "piece1", _ring_map(), "B", OWNERS, "p1", "move-1")
        self.assertEqual(progress.route, ("A", "B"))  # 环上较短方向
        wrapped = begin_move(state, "piece1", _ring_map(), "D", OWNERS, "p1", "move-2")
        self.assertEqual(wrapped.route, ("A", "D"))


class TestAdvance(unittest.TestCase):
    def test_stepwise_moves_only_that_piece(self):
        state = _state()
        progress = begin_move(state, "piece1", _line_map(), "C", OWNERS, "p1", "move-1")
        state, progress, work = advance(state, progress, StepWork())
        self.assertEqual(state.placements["piece1"].region_id, "B")
        self.assertEqual(state.placements["piece2"].region_id, "A")
        self.assertEqual(progress.index, 1)
        self.assertEqual(location_work_key(progress), "m:move-1:0:A->B:location")

    def test_advance_to_destination_requires_work_settled(self):
        state = _state()
        progress = begin_move(state, "piece1", _line_map(), "B", OWNERS, "p1", "move-1")
        state, progress, work = _advance_settled(state, progress, StepWork())
        self.assertEqual(state.placements["piece1"].region_id, "B")
        self.assertTrue(progress.done)
        self.assertTrue(is_complete(progress, work))
        self.assertIsNone(progress.step_key)

    def test_invalid_steps_rejected(self):
        progress = begin_move(_state(), "piece1", _line_map(), "C", OWNERS, "p1", "move-1")
        with self.assertRaises(BusinessFailure):
            advance(_state(), progress, StepWork(), steps=0)


class TestRelocate(unittest.TestCase):
    def test_relocation_cancels_remaining_steps(self):
        state = _state()
        progress = begin_move(state, "piece1", _line_map(), "D", OWNERS, "p1", "move-1")
        state, progress, work = _advance_settled(state, progress, StepWork())  # 到 B
        state, progress = relocate(state, progress, "Jail")
        self.assertEqual(state.placements["piece1"].region_id, "Jail")
        self.assertTrue(progress.cancelled)
        self.assertEqual(progress.remaining, 0)
        with self.assertRaises(BusinessFailure):
            advance(state, progress, work)
        self.assertEqual(state.placements["piece2"].region_id, "A")

    def test_relocate_to_unknown_region_rejected(self):
        progress = begin_move(_state(), "piece1", _line_map(), "C", OWNERS, "p1", "move-1")
        with self.assertRaises(BusinessFailure):
            relocate(_state(), progress, "Nowhere")


class TestResourceConversion(unittest.TestCase):
    def _state_with_balances(self) -> MatchState:
        state = _state()
        region = state.regions["A"]
        state = replace(state, regions={
            **state.regions,
            "A": replace(region, balances={"gold": 10, "gem": 1}),
        })
        return state

    def test_conversion_preserves_total_by_rate(self):
        state = self._state_with_balances()
        updated = convert_resource(state, "A", "gold", "gem", amount=4, rate=2)
        balances = updated.regions["A"].balances
        self.assertEqual(balances["gold"], 6)
        self.assertEqual(balances["gem"], 9)
        self.assertEqual(state.regions["A"].balances["gold"], 10)  # 原状态不变

    def test_insufficient_funds_rejected_without_change(self):
        state = self._state_with_balances()
        with self.assertRaises(BusinessFailure):
            convert_resource(state, "A", "gold", "gem", amount=11, rate=1)
        self.assertEqual(state.regions["A"].balances["gold"], 10)

    def test_invalid_arguments_rejected(self):
        state = self._state_with_balances()
        cases = (
            {"source_kind": "gold", "target_kind": "gem", "amount": 0, "rate": 1},
            {"source_kind": "gold", "target_kind": "gem", "amount": 1, "rate": 0},
            {"source_kind": "gold", "target_kind": "gold", "amount": 1, "rate": 1},
        )
        for case in cases:
            with self.assertRaises(BusinessFailure):
                convert_resource(state, "A", **case)


class TestDice(unittest.TestCase):
    def test_roll_within_bounds_and_deterministic(self):
        rng = random.Random(7)
        sequence = [roll_dice(rng, 6) for _ in range(50)]
        self.assertTrue(all(1 <= r <= 6 for r in sequence))
        replay = random.Random(7)
        self.assertEqual(sequence, [roll_dice(replay, 6) for _ in range(50)])

    def test_invalid_sides_rejected(self):
        with self.assertRaises(BusinessFailure):
            roll_dice(random.Random(1), 1)


if __name__ == "__main__":
    unittest.main()
