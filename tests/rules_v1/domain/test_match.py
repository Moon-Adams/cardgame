"""TASK-03 Match 放置协调验收测试（含 Codex QA-T03-01—04/06/07 反例）。"""
from __future__ import annotations

import unittest

from rules_v1.model.instance import MatchState, PlacementRecord, PositionStamp, RegionState
from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain import match as md
from rules_v1.domain import region as reg


def _match(**kw):
    return MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0", **kw)


class TestInsertUnplaced(unittest.TestCase):
    def test_insert_and_duplicate_rejected(self):
        m = md.create_region(_match(), "H", "hand")
        m = md.insert_unplaced(m, "c9", "H")
        self.assertEqual(m.region("H").members, ("c9",))
        self.assertEqual(m.placements["c9"].membership_revision, 1)
        with self.assertRaises(BusinessFailure):
            md.insert_unplaced(m, "c9", "H")

    def test_insert_already_placed_rejected(self):
        # QA-T03-04：成员已有直接区域时首次放入拒绝
        m = md.create_region(_match(), "H", "hand")
        m = md.insert_unplaced(m, "c9", "H")
        m = md.create_region(m, "D", "discard")
        with self.assertRaises(BusinessFailure):
            md.insert_unplaced(m, "c9", "D")

    def test_insert_facing(self):
        # QA-T03-03：首次放入接收朝向
        m = md.create_region(_match(), "H", "hand")
        m = md.insert_unplaced(m, "c9", "H", facing="face_down")
        self.assertEqual(m.placements["c9"].facing, "face_down")

    def test_capacity_failure(self):
        m = md.create_region(_match(), "D", "discard", capacities={"members": 1})
        m = md.insert_unplaced(m, "d1", "D")
        before = m
        with self.assertRaises(BusinessFailure):
            md.insert_unplaced(m, "d2", "D")
        self.assertEqual(before.placements, m.placements)

    def test_unplaced_reentry_version(self):
        # QA-T03-02：无区域期间保留的版本在再放入时递增而非重置
        m = _match()
        m = m.with_region(RegionState("H", "m1", "d"))
        m = m.with_placement("c9", PlacementRecord(None, "face_up", 9))
        m2 = md.insert_unplaced(m, "c9", "H")
        self.assertEqual(m2.placements["c9"].membership_revision, 10)


class TestTransferMembers(unittest.TestCase):
    def test_transfer(self):
        m = md.create_region(_match(), "H", "hand")
        m = md.create_region(m, "D", "discard")
        m = md.insert_unplaced(m, "c9", "H")
        m2 = md.transfer_members(m, "H", "D", ["c9"])
        self.assertEqual(m2.region("H").members, ())
        self.assertEqual(m2.region("D").members, ("c9",))
        self.assertEqual(m2.placements["c9"].region_id, "D")

    def test_same_region_no_duplicate(self):
        # QA-T03-01：同区转移不产生重复成员，版本不变
        m = md.create_region(_match(), "H", "hand")
        m = md.insert_unplaced(m, "c9", "H")
        rev = m.placements["c9"].membership_revision
        m2 = md.transfer_members(m, "H", "H", ["c9"])
        self.assertEqual(m2.region("H").members, ("c9",))
        self.assertEqual(m2.placements["c9"].membership_revision, rev)

    def test_duplicate_member_rejected(self):
        m = md.create_region(_match(), "H", "hand")
        m = md.create_region(m, "D", "discard")
        m = md.insert_unplaced(m, "c9", "H")
        with self.assertRaises(BusinessFailure):
            md.transfer_members(m, "H", "D", ["c9", "c9"])

    def test_transfer_facing_preserved(self):
        # QA-T03-03：跨区默认继承原朝向
        m = md.create_region(_match(), "H", "hand")
        m = md.create_region(m, "D", "discard")
        m = md.insert_unplaced(m, "c9", "H", facing="face_down")
        m2 = md.transfer_members(m, "H", "D", ["c9"])
        self.assertEqual(m2.placements["c9"].facing, "face_down")

    def test_cross_match_rejected(self):
        m = _match()
        m = md.create_region(m, "H", "hand")
        m = md.create_region(m, "D", "discard")
        m = md.insert_unplaced(m, "c9", "H")
        # 构造外局区域（防御性：transfer 须拒绝跨局）
        m = m.with_region(RegionState("E", "m2", "d"))
        with self.assertRaises(BusinessFailure):
            md.transfer_members(m, "H", "E", ["c9"])


class TestPositionStamp(unittest.TestCase):
    def _m(self):
        m = _match()
        m = m.with_region(RegionState("A", "m1", "d", members=("a", "b")))
        m = m.with_region(RegionState("B", "m1", "d"))
        m = m.with_placement("a", PlacementRecord("A", "face_up", 9))
        m = m.with_placement("b", PlacementRecord("A", "face_up", 9))
        return m

    def test_unmoved_member_stamp_kept(self):
        # QA-T03-02：未移动成员版本保持，移动成员版本递增
        m = self._m()
        m2 = md.transfer_members(m, "A", "B", ["a"])
        self.assertEqual(m2.position_stamp("b"), PositionStamp("b", 9, "A", 0))
        self.assertEqual(m2.position_stamp("a"), PositionStamp("a", 10, "B", 0))

    def test_reorder_keeps_position(self):
        # QA-T03-02：重排不改变位置戳
        m = self._m()
        a_region = reg.reorder(m.region("A"), ["b", "a"])
        m2 = m.with_region(a_region)
        self.assertEqual(m2.position_stamp("a"), PositionStamp("a", 9, "A", 0))
        self.assertEqual(m2.position_stamp("b"), PositionStamp("b", 9, "A", 0))
        self.assertEqual(m2.region("A").members, ("b", "a"))


class TestExchange(unittest.TestCase):
    def test_full_exchange(self):
        m = _match()
        m = md.create_region(m, "A", "d", capacities={"members": 1})
        m = md.create_region(m, "B", "d", capacities={"members": 1})
        m = md.insert_unplaced(m, "a1", "A")
        m = md.insert_unplaced(m, "b1", "B")
        m2 = md.exchange(m, "A", "B", ["a1"], ["b1"])
        self.assertEqual(m2.region("A").members, ("b1",))
        self.assertEqual(m2.region("B").members, ("a1",))


class TestArrangeSeats(unittest.TestCase):
    def test_seat_swap(self):
        # QA-T03-06：合法换座成功
        m = _match(players=("p1", "p2"), seats={"p1": "s1", "p2": "s2"})
        m2 = md.arrange_seats(m, {"p1": "s2", "p2": "s1"})
        self.assertEqual(m2.seats, {"p1": "s2", "p2": "s1"})

    def test_unknown_player_rejected(self):
        # QA-T03-06：未知玩家入席拒绝
        m = _match(players=("p1", "p2"))
        with self.assertRaises(BusinessFailure):
            md.arrange_seats(m, {"p3": "s3"})


class TestSetRegionSpace(unittest.TestCase):
    def test_cross_match_space_rejected(self):
        # QA-T03-07：空间映射拒绝外局地图
        m = md.create_region(_match(), "R", "r")
        space = {"mapRef": {"matchId": "m2", "kind": "map", "instanceId": "map1"},
                 "locationId": "loc1"}
        with self.assertRaises(BusinessFailure):
            md.set_region_space(m, "R", space)

    def test_same_match_space_ok(self):
        m = md.create_region(_match(), "R", "r")
        space = {"mapRef": {"matchId": "m1", "kind": "map", "instanceId": "map1"},
                 "locationId": "loc1"}
        m2 = md.set_region_space(m, "R", space)
        self.assertEqual(m2.region("R").mapping_revision, 1)


if __name__ == "__main__":
    unittest.main()
