"""`card_values` 的共用值校验：合法与非法输入的一组参数化用例。

这些预期取自 0.2.9 契约，而不是实现现状：

- 位置是复合键 `{mapId, locationId}`，**键集合恰为这两个**、两值**非空白**；
- 相等按 `(mapId, locationId)` 二元组判断，**JSON 键序不参与**；
- 默认值与实例覆盖服从同一套规则（本文件只测这些函数本身；
  两个入口是否真的一致由 `test_card_field_values_shared.py` 从入口侧核）。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler import card_values  # noqa: E402

MATERIAL_INDEX = {
    "definitions": {
        "route": {"kind": "map",
                  "map": {"locations": ["start", "port"], "isRing": False}},
        "ship": {"kind": "pawn"},
    },
    "instances": {"boardA": "route", "boardB": "route", "boat": "ship"},
}


class LocationPairTest(unittest.TestCase):
    def test_valid_pair(self):
        self.assertEqual(card_values.location_pair(
            {"mapId": "boardA", "locationId": "port"}),
            ("boardA", "port"))

    def test_key_order_does_not_matter(self):
        self.assertEqual(
            card_values.location_pair({"locationId": "port",
                                       "mapId": "boardA"}),
            ("boardA", "port"))

    def test_extra_key_rejected(self):
        self.assertIsNone(card_values.location_pair(
            {"mapId": "boardA", "locationId": "port", "extra": 1}))

    def test_missing_key_rejected(self):
        self.assertIsNone(card_values.location_pair({"mapId": "boardA"}))

    def test_blank_values_rejected(self):
        for blank in ("", "   ", None, 3):
            with self.subTest(blank=blank):
                self.assertIsNone(card_values.location_pair(
                    {"mapId": blank, "locationId": "port"}))

    def test_non_mapping_rejected(self):
        for value in ("boardA/port", ["boardA", "port"], None, 7):
            with self.subTest(value=value):
                self.assertIsNone(card_values.location_pair(value))


class DuplicateMemberTest(unittest.TestCase):
    def test_same_location_different_key_order_is_duplicate(self):
        """同一位置仅键序不同 → 判为重复（契约要求按二元组判等）。"""
        self.assertTrue(card_values.duplicate_member([
            {"mapId": "boardA", "locationId": "port"},
            {"locationId": "port", "mapId": "boardA"}]))

    def test_distinct_locations_are_not_duplicate(self):
        self.assertFalse(card_values.duplicate_member([
            {"mapId": "boardA", "locationId": "port"},
            {"mapId": "boardB", "locationId": "port"}]))

    def test_scalars_keep_value_equality(self):
        self.assertTrue(card_values.duplicate_member(["boat", "boat"]))
        self.assertFalse(card_values.duplicate_member(["boat", "raft"]))


class LocationTargetTest(unittest.TestCase):
    def test_declared_pair_passes(self):
        self.assertIsNone(card_values.location_target_problem(
            {"mapId": "boardB", "locationId": "start"}, MATERIAL_INDEX))

    def test_unknown_map_instance_rejected(self):
        problem = card_values.location_target_problem(
            {"mapId": "ghost", "locationId": "port"}, MATERIAL_INDEX)
        self.assertIn("不是已声明的地图实例", problem or "")

    def test_location_not_in_that_map_rejected(self):
        index = {"definitions": {"route": {"kind": "map",
                                          "map": {"locations": ["start"]}},
                                "other": {"kind": "map",
                                          "map": {"locations": ["port"]}}},
                 "instances": {"boardA": "route", "boardC": "other"}}
        problem = card_values.location_target_problem(
            {"mapId": "boardA", "locationId": "port"}, index)
        self.assertIn("不属于地图实例", problem or "")
        self.assertIsNone(card_values.location_target_problem(
            {"mapId": "boardC", "locationId": "port"}, index))

    def test_non_map_instance_rejected(self):
        problem = card_values.location_target_problem(
            {"mapId": "boat", "locationId": "port"}, MATERIAL_INDEX)
        self.assertIn("不是地图定义", problem or "")

    def test_without_index_only_shape_is_checked(self):
        """旧版本没有物料索引：只核形状，不猜存在性。"""
        self.assertIsNone(card_values.location_target_problem(
            {"mapId": "anything", "locationId": "anywhere"}, None))


class SetMemberTest(unittest.TestCase):
    def _decl(self, **over):
        decl = {"type": "bounded_set", "itemType": "ref", "refKind": "location"}
        decl.update(over)
        return decl

    def test_valid_location_member(self):
        self.assertIsNone(card_values.set_member_problem(
            self._decl(), {"mapId": "boardA", "locationId": "port"},
            material_index=MATERIAL_INDEX, kind_table=None,
            null_allowed=False))

    def test_bare_string_member_rejected(self):
        self.assertIsNotNone(card_values.set_member_problem(
            self._decl(), "boardA/port",
            material_index=MATERIAL_INDEX, kind_table=None,
            null_allowed=False))

    def test_null_member_only_when_nullable(self):
        self.assertIsNotNone(card_values.set_member_problem(
            self._decl(), None, material_index=MATERIAL_INDEX,
            kind_table=None, null_allowed=False))
        self.assertIsNone(card_values.set_member_problem(
            self._decl(nullable=True), None,
            material_index=MATERIAL_INDEX, kind_table=None, null_allowed=True))

    def test_scalar_member_types(self):
        for item_type, good, bad in (("integer", 3, True),
                                     ("bool", True, 1),
                                     ("enum", "a", "b")):
            with self.subTest(item_type=item_type):
                decl = {"itemType": item_type, "enumValues": ["a"]}
                self.assertIsNone(card_values.set_member_problem(
                    decl, good, material_index=None, kind_table=None,
                    null_allowed=False))
                self.assertIsNotNone(card_values.set_member_problem(
                    decl, bad, material_index=None, kind_table=None,
                    null_allowed=False))


class MatchRefTest(unittest.TestCase):
    def test_self_is_accepted(self):
        self.assertIsNone(card_values.ref_target_problem(
            {"type": "ref", "refKind": "match"}, "self",
            material_index=None, kind_table=None))

    def test_blank_rejected(self):
        self.assertIsNotNone(card_values.ref_target_problem(
            {"type": "ref", "refKind": "match"}, "  ",
            material_index=None, kind_table=None))


if __name__ == "__main__":
    unittest.main()
