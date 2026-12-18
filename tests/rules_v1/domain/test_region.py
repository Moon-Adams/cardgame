"""TASK-03 Region 区域内容方法测试（含 Codex QA-T03-05 反例）。"""
from __future__ import annotations

import unittest

from rules_v1.model.instance import RegionState
from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain import region as reg


def _region(region_id: str, match_id: str = "m1", definition_id: str = "d",
            members: tuple[str, ...] = (), capacities: dict | None = None) -> RegionState:
    return RegionState(region_id=region_id, match_id=match_id, definition_id=definition_id,
                       members=members, capacities=capacities or {})


class TestAdjustQuantity(unittest.TestCase):
    def test_balance_adjust(self):
        s = _region("H")
        s = reg.adjust_quantity(s, "balance", "gold", 10)
        self.assertEqual(s.balances["gold"], 10)
        s = reg.adjust_quantity(s, "balance", "gold", -4)
        self.assertEqual(s.balances["gold"], 6)

    def test_negative_rejected(self):
        with self.assertRaises(BusinessFailure):
            reg.adjust_quantity(_region("H"), "balance", "gold", -1)

    def test_fractional_stock_rejected(self):
        # QA-T03-05：库存增量必须为整数
        with self.assertRaises(BusinessFailure):
            reg.adjust_quantity(_region("H"), "stock", "house", 0.5)

    def test_quantity_capacity_rejected(self):
        # QA-T03-05：最终量超过容量拒绝
        s = _region("H", capacities={"gold": 1})
        s = reg.adjust_quantity(s, "balance", "gold", 1)
        with self.assertRaises(BusinessFailure):
            reg.adjust_quantity(s, "balance", "gold", 1)

    def test_stock_adjust(self):
        s = reg.adjust_quantity(_region("H"), "stock", "house", 3)
        self.assertEqual(s.stocks["house"], 3)


class TestReorder(unittest.TestCase):
    def test_reorder(self):
        s = _region("H", members=("c1", "c2", "c3"))
        s2 = reg.reorder(s, ["c3", "c1", "c2"])
        self.assertEqual(s2.members, ("c3", "c1", "c2"))
        self.assertEqual(s2.order_version, 1)

    def test_reorder_must_cover_exactly(self):
        s = _region("H", members=("c1", "c2", "c3"))
        with self.assertRaises(BusinessFailure):
            reg.reorder(s, ["c1", "c2"])

    def test_reorder_duplicate_rejected(self):
        s = _region("H", members=("c1", "c2"))
        with self.assertRaises(BusinessFailure):
            reg.reorder(s, ["c1", "c1"])


if __name__ == "__main__":
    unittest.main()
