"""TASK-13 内核侧第二批验收：设施升级/回收与随机源随段提交。

覆盖：设施等级以区域库存表达（升级 +1、上限拒绝、区域未知拒绝、回收删除键、
未建回收拒绝、失败不改状态、容量键约束生效）；随机源状态随 HostState 提交，
重启后继续同一序列（不重复、不跳号），载荷损坏明确拒绝。
未覆盖：设施代价与返还（规则包，TASK-15）、设施可视化编辑（E）。
"""
from __future__ import annotations

import random
import shutil
import tempfile
import unittest
from dataclasses import replace as dc_replace
from pathlib import Path

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.facilities import (
    facility_level, list_facilities, recycle_facility, upgrade_facility,
)
from rules_v1.runtime.movement import roll_dice
from rules_v1.runtime.host_runtime import (
    HostLifecycle, HostState, capture_rng, restore_rng,
)
from rules_v1.runtime.recovery import commit_host, recover_host
from rules_v1.runtime.store import SQLiteStore


def _state() -> MatchState:
    state = MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0")
    state = match_domain.create_region(state, "A", "region", capacities={"facility:wall": 2})
    state = match_domain.create_region(state, "B", "region")
    return state


class TestFacilities(unittest.TestCase):
    def test_upgrade_increments_level(self):
        state = _state()
        state = upgrade_facility(state, "A", "wall")
        self.assertEqual(facility_level(state.regions["A"], "wall"), 1)
        state = upgrade_facility(state, "A", "wall")
        self.assertEqual(facility_level(state.regions["A"], "wall"), 2)
        self.assertEqual(list_facilities(state.regions["A"]), (("wall", 2),))

    def test_upgrade_respects_max_level(self):
        state = _state()
        for _ in range(2):  # 容量键 facility:wall 上限为 2
            state = upgrade_facility(state, "A", "wall")
        with self.assertRaises(BusinessFailure):
            upgrade_facility(state, "A", "wall")
        self.assertEqual(facility_level(state.regions["A"], "wall"), 2)

    def test_upgrade_respects_explicit_max_level(self):
        state = _state()
        state = upgrade_facility(state, "B", "tower", max_level=1)
        with self.assertRaises(BusinessFailure):
            upgrade_facility(state, "B", "tower", max_level=1)
        self.assertEqual(facility_level(state.regions["B"], "tower"), 1)

    def test_unknown_region_rejected(self):
        with self.assertRaises(BusinessFailure):
            upgrade_facility(_state(), "Z", "wall")

    def test_recycle_removes_facility(self):
        state = upgrade_facility(_state(), "A", "wall")
        state = recycle_facility(state, "A", "wall")
        self.assertEqual(facility_level(state.regions["A"], "wall"), 0)
        self.assertEqual(list_facilities(state.regions["A"]), ())
        self.assertNotIn("facility:wall", state.regions["A"].stocks)

    def test_recycle_unbuilt_rejected_without_change(self):
        state = _state()
        with self.assertRaises(BusinessFailure):
            recycle_facility(state, "A", "wall")
        self.assertEqual(state.regions["A"].stocks, {})

    def test_failure_leaves_other_regions_untouched(self):
        state = upgrade_facility(_state(), "B", "tower")
        before = {rid: dict(region.stocks) for rid, region in state.regions.items()}
        with self.assertRaises(BusinessFailure):
            recycle_facility(state, "A", "wall")
        self.assertEqual({rid: dict(r.stocks) for rid, r in state.regions.items()}, before)


class TestRngPersistence(unittest.TestCase):
    def test_capture_and_restore_continue_same_sequence(self):
        rng = random.Random(11)
        payload = capture_rng(rng)
        first = [roll_dice(rng, 6) for _ in range(5)]
        restored = restore_rng(payload)
        self.assertEqual(first, [roll_dice(restored, 6) for _ in range(5)])

    def test_host_state_payload_roundtrip_keeps_rng(self):
        host = HostState(lifecycle=HostLifecycle(match_id="m1"),
                         rng=capture_rng(random.Random(3)))
        restored = HostState.from_payload(host.to_payload())
        self.assertEqual(restored.rng, host.rng)

    def test_rng_survives_restart(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = str(Path(tmp) / "m.db")
        rng = random.Random(21)
        payload = capture_rng(rng)  # 先固化状态，再让原随机源继续消耗
        expected = [roll_dice(rng, 6) for _ in range(3)]
        store = SQLiteStore(path)
        try:
            host = HostState(lifecycle=HostLifecycle(match_id="m1"), rng=payload)
            commit_host(store, "m1", 1, _state(), host)
        finally:
            store.close()
        reopened = SQLiteStore(path)
        try:
            recovered = recover_host(reopened, "m1")
        finally:
            reopened.close()
        resumed = restore_rng(recovered.rng)
        self.assertEqual(expected, [roll_dice(resumed, 6) for _ in range(3)])

    def test_malformed_rng_payload_rejected(self):
        with self.assertRaises(ValueError):
            restore_rng(None)
        with self.assertRaises(ValueError):
            restore_rng({"internal": []})


if __name__ == "__main__":
    unittest.main()
