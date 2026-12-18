"""不变量随机验证（性质测试，种子固定可复现）。

目的：用随机输入检查既有能力的**结构性不变量**，而不是再列例子。全部种子固定，失败可复现。

不变量：
1. 结算守恒：任意合法结算后，各资源在所有区域上的总量不变；余额永不为负。
2. 结算原子：被拒绝的结算不改变任何余额（深度相等）。
3. 移动位置：线性地图上走 k 步后位置恰为 route[k]；`done` 仅当 k == len(route)-1；工作未结清必被拒绝。
4. 游标单调：每次 `advance` 后 `remaining()` 严格变短；`paid` 一旦置位不再回退。
5. 提交单调：按 revision 递增提交后，`recover` 取到最新 revision 与对应回执。
6. 随机源可复现：同一 seed 的掷骰与洗牌结果一致。
"""
from __future__ import annotations

import random
import unittest
from dataclasses import replace

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.dice import roll_many
from rules_v1.runtime.movement import (
    StepWork, advance, begin_move, is_complete, location_work_key,
)
from rules_v1.runtime.recovery import commit_segment, recover
from rules_v1.runtime.recovery_cursor import RecoveryCursor, STAGES
from rules_v1.runtime.settlement import SettlementLeg, settle_regions
from rules_v1.runtime.store import SQLiteStore

LOCATIONS = ("A", "B", "C", "D", "E")
KINDS = ("gold", "silver")
REGIONS = ("F1", "F2", "F3")
OWNERS = {"token": "p1"}


class _Board:
    map_id = "linear"

    def path(self, origin, destination):
        if origin not in LOCATIONS or destination not in LOCATIONS:
            raise BusinessFailure("BUSINESS-001", "location not on map")
        start, end = LOCATIONS.index(origin), LOCATIONS.index(destination)
        if end < start:
            raise BusinessFailure("BUSINESS-001", "map has no reverse route")
        return LOCATIONS[start:end + 1]


def _state() -> MatchState:
    state = MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0",
                       lifecycle="active", players=("p1", "p2"))
    for region_id in LOCATIONS:
        state = match_domain.create_region(state, region_id, "location")
    return match_domain.insert_unplaced(state, "token", "A")


def _faction_state(rng: random.Random) -> MatchState:
    state = MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0")
    for region_id in REGIONS:
        state = match_domain.create_region(state, region_id, "faction")
    regions = dict(state.regions)
    for region_id in REGIONS:
        regions[region_id] = replace(regions[region_id], balances={
            kind: rng.randint(0, 8) for kind in KINDS})
    return replace(state, regions=regions)


def _totals(state: MatchState) -> dict:
    totals: dict[str, int] = {}
    for region in state.regions.values():
        for kind, amount in region.balances.items():
            totals[kind] = totals.get(kind, 0) + amount
    return totals


class TestSettlementInvariants(unittest.TestCase):
    def test_settlement_conserves_totals_and_never_negative(self):
        for seed in range(25):
            rng = random.Random(seed)
            state = _faction_state(rng)
            before = _totals(state)
            legs = tuple(
                SettlementLeg(rng.choice(REGIONS), rng.choice(REGIONS),
                              rng.choice(KINDS), rng.randint(1, 5))
                for _ in range(rng.randint(1, 4))
            )
            try:
                after = settle_regions(state, legs)
            except BusinessFailure:
                self.assertEqual(_totals(state), before)      # 拒绝：原状态不变
                continue
            self.assertEqual(_totals(after), before)          # 守恒
            for region in after.regions.values():
                for amount in region.balances.values():
                    self.assertGreaterEqual(amount, 0, "negative balance")
            self.assertEqual(_totals(state), before)          # 入参未被改

    def test_rejected_settlement_is_deeply_unchanged(self):
        for seed in range(15):
            rng = random.Random(100 + seed)
            state = _faction_state(rng)
            overdraw = (SettlementLeg("F1", "F2", "gold",
                                      state.regions["F1"].balances.get("gold", 0) + 1),)
            try:
                settle_regions(state, overdraw)
            except BusinessFailure:
                self.assertEqual(state, _faction_state(random.Random(100 + seed)))
            else:
                self.fail("overdraw accepted")


class TestMovementInvariants(unittest.TestCase):
    def test_position_matches_route_index(self):
        for destination in ("B", "C", "D", "E"):
            state = _state()
            progress = begin_move(state, "token", _Board(), destination,
                                  OWNERS, "p1", "move-1")
            work = StepWork()
            steps = 0
            while not progress.done:
                state, progress, work = advance(state, progress, work)
                steps += 1
                self.assertEqual(state.placements["token"].region_id,
                                 progress.route[steps])
                self.assertEqual(progress.done, steps == len(progress.route) - 1)
                self.assertFalse(is_complete(progress, work))   # 工作未结清
                work = work.settle(location_work_key(progress))
            self.assertTrue(is_complete(progress, work))

    def test_unsettled_work_always_blocks(self):
        for destination in ("C", "D"):
            state = _state()
            progress = begin_move(state, "token", _Board(), destination,
                                  OWNERS, "p1", "move-1")
            state, progress, work = advance(state, progress, StepWork())
            with self.assertRaises(BusinessFailure):
                advance(state, progress, work)      # 未结清 → 必须拒绝


class TestCursorInvariants(unittest.TestCase):
    def test_remaining_shrinks_monotonically(self):
        cursor = RecoveryCursor("R1")
        lengths = [len(cursor.remaining())]
        for stage in STAGES:
            if stage == "sealed":
                continue
            cursor = cursor.advance(stage)
            lengths.append(len(cursor.remaining()))
        self.assertEqual(lengths, sorted(lengths, reverse=True))
        self.assertEqual(lengths[-1], 1)           # 只剩 sealed

    def test_paid_never_reverts(self):
        cursor = RecoveryCursor("R1", stage="payment", paid=True)
        later = cursor.advance("result_control").mark_failed()
        self.assertTrue(later.paid)                       # 失败不丢已付
        self.assertFalse(RecoveryCursor("R1", stage="payment").paid)


class TestPersistenceInvariants(unittest.TestCase):
    def test_latest_revision_wins(self):
        store = SQLiteStore()
        try:
            for revision in range(1, 6):
                state = replace(_state(), match_id=f"m{revision}")
                self.assertTrue(commit_segment(
                    store, "m1", revision, state, receipts=((f"R{revision}", "ok"),)))
                recovered = recover(store, "m1")
                self.assertEqual(recovered.revision, revision)
                self.assertEqual(recovered.receipts.get(f"R{revision}"), "ok")
                self.assertIsNone(recovered.receipts.get(f"R{revision + 1}"))
        finally:
            store.close()


class TestRandomnessInvariants(unittest.TestCase):
    def test_same_seed_same_result(self):
        for seed in range(10):
            self.assertEqual(roll_many(random.Random(seed), 2, 6),
                             roll_many(random.Random(seed), 2, 6))


if __name__ == "__main__":
    unittest.main()
