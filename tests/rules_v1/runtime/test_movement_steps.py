"""R10-04 验收：移动发生身份与步工作闸门。

覆盖：A→B 后地点派生一个二阶工作、二阶未结清不能到 C、结清后只续一次；相同路线的新移动
使用新的发生 ID 不碰旧步键；强制移送取消旧续步且其他棋子不变；steps>1 明确拒绝；
位置/进度/工作一起产出；完成需要最后一步工作也结清。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.query.map import MapState
from rules_v1.runtime.movement import (
    StepWork, advance, begin_move, is_complete, location_work_key, relocate,
)

OWNERS = {"piece1": "p1", "piece2": "p2"}


def _state() -> MatchState:
    state = MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0")
    for region_id in ("A", "B", "C", "Jail"):
        state = match_domain.create_region(state, region_id, "region")
    state = match_domain.insert_unplaced(state, "piece1", "A")
    state = match_domain.insert_unplaced(state, "piece2", "A")
    return state


def _map() -> MapState:
    return MapState(map_id="m", locations=("A", "B", "C"), is_ring=False)


class TestStepGate(unittest.TestCase):
    def _begin(self, occurrence: str = "move-1"):
        return begin_move(_state(), "piece1", _map(), "C", OWNERS, "p1", occurrence)

    def test_advance_returns_position_progress_and_work(self):
        state = _state()
        progress = self._begin()
        state, progress, work = advance(state, progress, StepWork())
        self.assertEqual(state.placements["piece1"].region_id, "B")
        self.assertEqual(progress.position, "B")
        self.assertEqual(progress.index, 1)
        self.assertEqual(work.pending, ("m:move-1:0:A->B:location",))

    def test_second_order_work_blocks_next_step(self):
        state = _state()
        progress = self._begin()
        state, progress, work = advance(state, progress, StepWork())
        location = location_work_key(progress)
        work = work.settle(location, children=("second-order",))
        with self.assertRaises(BusinessFailure):
            advance(state, progress, work)  # 二阶未结清
        work = work.settle("second-order")
        self.assertTrue(work.sealed)
        state, progress, work = advance(state, progress, work)
        self.assertEqual(state.placements["piece1"].region_id, "C")
        self.assertTrue(progress.done)

    def test_completion_requires_last_step_work_settled(self):
        state = _state()
        progress = self._begin()
        state, progress, work = advance(state, progress, StepWork())
        work = work.settle(location_work_key(progress))
        state, progress, work = advance(state, progress, work)
        self.assertTrue(progress.done)
        self.assertFalse(is_complete(progress, work))  # 最后一步自有工作未结清
        work = work.settle(location_work_key(progress))
        self.assertTrue(is_complete(progress, work))

    def test_multi_step_request_rejected(self):
        state = _state()
        progress = self._begin()
        with self.assertRaises(BusinessFailure):
            advance(state, progress, StepWork(), steps=2)

    def test_duplicate_settle_rejected(self):
        state = _state()
        progress = self._begin()
        _, progress, work = advance(state, progress, StepWork())
        work = work.settle(location_work_key(progress))
        with self.assertRaises(BusinessFailure):
            work.settle(location_work_key(progress))

    def test_unsettled_work_blocks_before_first_step_is_not_required(self):
        """起点未登记工作：首次推进只要求工作集已封口（空即可）。"""
        state = _state()
        progress = self._begin()
        self.assertTrue(StepWork().sealed)
        state, progress, _ = advance(state, progress, StepWork())
        self.assertEqual(progress.position, "B")


class TestGuardsFromProbe(unittest.TestCase):
    def test_unrelated_empty_work_cannot_continue(self):
        state = _state()
        progress = begin_move(state, "piece1", _map(), "C", OWNERS, "p1", "move-1")
        state, progress, work = advance(state, progress, StepWork())
        with self.assertRaises(BusinessFailure):
            advance(state, progress, StepWork())  # 无关空工作集续步

    def test_position_aba_invalidates_continuation(self):
        state = _state()
        progress = begin_move(state, "piece1", _map(), "C", OWNERS, "p1", "move-1")
        state, progress, work = advance(state, progress, StepWork())
        work = work.settle(location_work_key(progress))
        away = match_domain.transfer_members(state, "B", "A", ("piece1",))
        returned = match_domain.transfer_members(away, "A", "B", ("piece1",))
        with self.assertRaises(BusinessFailure):
            advance(returned, progress, work)  # 位置戳变化后的陈旧续步

    def test_cancelled_move_is_not_arrival(self):
        state = _state()
        progress = begin_move(state, "piece1", _map(), "C", OWNERS, "p1", "move-1")
        state, progress, work = advance(state, progress, StepWork())
        work = work.settle(location_work_key(progress))
        _, cancelled = relocate(state, progress, "A")
        self.assertFalse(is_complete(cancelled, work))

    def test_new_movement_first_step_accepts_old_sealed_work(self):
        state = _state()
        first = begin_move(state, "piece1", _map(), "B", OWNERS, "p1", "move-1")
        state, done, work = advance(state, first, StepWork())
        work = work.settle(location_work_key(done))
        back = match_domain.transfer_members(state, "B", "A", ("piece1",))
        second = begin_move(back, "piece1", _map(), "B", OWNERS, "p1", "move-2")
        moved, completed, work2 = advance(back, second, work)  # 旧工作集不阻塞新移动首步
        work2 = work2.settle(location_work_key(completed))
        self.assertTrue(is_complete(completed, work2))
        self.assertEqual(moved.placements["piece1"].region_id, "B")


class TestCurrentStepSeal(unittest.TestCase):
    """R11-01：同一次移动里，前一步的旧封口工作不能放行续步或完成。"""

    def test_old_step_work_cannot_continue_nor_complete(self):
        state = _state()
        target = match_domain.create_region(state, "D", "region")
        board = MapState(map_id="m", locations=("A", "B", "C", "D"))
        progress = begin_move(target, "piece1", board, "D", OWNERS, "p1", "move-1")
        # 第一步到 B 并结清 B 的地点工作
        state, progress, work = advance(target, progress, StepWork())
        work_b = work.settle(location_work_key(progress))
        # 第二步到 C（用本步封口），C 的地点工作留在 pending
        state, progress, work = advance(state, progress, work_b)
        work_c_open = work
        self.assertEqual(work_c_open.pending, ("m:move-1:1:B->C:location",))
        # 把 B 的旧工作集（已封口）传给续步：必须拒绝
        with self.assertRaises(BusinessFailure):
            advance(state, progress, work_b)
        # 结清 C 并到 D，然后拿 C 的旧封口集合判断完成：必须为 False
        work_c = work_c_open.settle(location_work_key(progress))
        state, progress, work_d_open = advance(state, progress, work_c)
        self.assertTrue(progress.done)
        self.assertFalse(is_complete(progress, work_c))
        work_d = work_d_open.settle(location_work_key(progress))
        self.assertTrue(is_complete(progress, work_d))


class TestOccurrenceIdentity(unittest.TestCase):
    def test_new_move_same_route_has_different_keys(self):
        state = _state()
        first = begin_move(state, "piece1", _map(), "B", OWNERS, "p1", "move-1")
        key_first = first.step_key
        # 模拟棋子回到 A 后的第二次相同移动
        second = begin_move(state, "piece1", _map(), "B", OWNERS, "p1", "move-2")
        self.assertNotEqual(key_first, second.step_key)
        self.assertIn("move-1", key_first)
        self.assertIn("move-2", second.step_key)

    def test_occurrence_is_required(self):
        with self.assertRaises(BusinessFailure):
            begin_move(_state(), "piece1", _map(), "C", OWNERS, "p1", "")

    def test_old_work_set_does_not_block_new_move(self):
        state = _state()
        progress = begin_move(state, "piece1", _map(), "B", OWNERS, "p1", "move-1")
        state, progress, old_work = advance(state, progress, StepWork())
        new_progress = begin_move(state, "piece2", _map(), "B", OWNERS, "p2", "move-2")
        # 旧工作集针对 move-1；新移动用自己的步键，不受其影响
        self.assertNotIn(new_progress.step_key, old_work.settled)


class TestRelocate(unittest.TestCase):
    def test_relocation_cancels_current_and_remaining_steps(self):
        state = _state()
        progress = begin_move(state, "piece1", _map(), "C", OWNERS, "p1", "move-1")
        state, progress, work = advance(state, progress, StepWork())
        state, progress = relocate(state, progress, "Jail")
        self.assertEqual(state.placements["piece1"].region_id, "Jail")
        self.assertTrue(progress.cancelled)
        with self.assertRaises(BusinessFailure):
            advance(state, progress, work)
        self.assertEqual(state.placements["piece2"].region_id, "A")

    def test_new_move_after_relocation_uses_new_occurrence(self):
        state = _state()
        progress = begin_move(state, "piece1", _map(), "C", OWNERS, "p1", "move-1")
        state, progress = relocate(state, progress, "B")
        next_move = begin_move(state, "piece1", _map(), "A", OWNERS, "p1", "move-2")
        self.assertEqual(next_move.origin, "B")
        self.assertIn("move-2", next_move.step_key)


if __name__ == "__main__":
    unittest.main()
