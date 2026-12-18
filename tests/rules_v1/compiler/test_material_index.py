"""`material_index` 的登记与校验：以契约发布的两个示例为真值。

作者侧真实输入取自 `reports/codex/TASK-00-15/20261129-round255/material-author-example.json`，
产物形状对照同目录 `material-index-example.json`。这样预期来自契约，
不是来自我的实现。
"""

from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.material_index import build_material_index  # noqa: E402
from rules_v1.model.representations import AuthorPackage, Definition  # noqa: E402

BASE = pathlib.Path("reports/codex/TASK-00-15/20261129-round255")


def author_example() -> dict:
    return json.loads((BASE / "material-author-example.json")
                      .read_text(encoding="utf-8"))


def collect():
    """收集报告，返回 (index, [(code, message, definition_id, field_path)])。"""
    seen: list[tuple] = []

    def report(code, message, definition_id="", field_path=""):
        seen.append((code, message, definition_id, field_path))

    return seen, report


def build(payload: dict):
    seen, report = collect()
    index = build_material_index(AuthorPackage(**payload), report)
    return index, seen


class BuildFromContractTest(unittest.TestCase):
    def test_material_index_matches_published_shape(self):
        index, problems = build(author_example())
        self.assertEqual(problems, [], [p[1] for p in problems])
        # 牌不进 materialIndex（牌沿用 cardIndex）
        self.assertEqual(sorted(index["definitions"]), ["route", "ship"])
        self.assertEqual(index["definitions"]["route"],
                         {"kind": "map",
                          "map": {"locations": ["start", "port"],
                                  "isRing": False}})
        self.assertEqual(index["definitions"]["ship"], {"kind": "pawn"})
        self.assertEqual(index["instances"],
                         {"left": "black", "right": "red",
                          "boardA": "route", "boardB": "route",
                          "boat": "ship"})

    def test_two_instances_share_one_map_definition(self):
        index, _p = build(author_example())
        self.assertEqual(index["instances"]["boardA"], "route")
        self.assertEqual(index["instances"]["boardB"], "route")

    def test_old_versions_have_no_material_index(self):
        payload = author_example()
        payload["schemaVersion"] = "0.2.6"
        payload["semanticVersion"] = "0.2.6"
        index, problems = build(payload)
        self.assertIsNone(index)
        self.assertEqual(problems, [])


class RejectsBadDeclarationsTest(unittest.TestCase):
    def test_duplicate_instance_id_rejected(self):
        payload = author_example()
        payload["initialSetup"]["materials"].append(
            {"id": "boardA", "definitionId": "route"})
        _i, problems = build(payload)
        self.assertTrue(any("重复" in p[1] for p in problems), problems)

    def test_card_and_material_share_id_space(self):
        payload = author_example()
        payload["initialSetup"]["materials"].append(
            {"id": "left", "definitionId": "ship"})
        _i, problems = build(payload)
        self.assertTrue(any("重复" in p[1] for p in problems), problems)

    def test_definition_id_cannot_stand_for_instance(self):
        payload = author_example()
        payload["initialSetup"]["materials"].append(
            {"id": "boardC", "definitionId": "boardA"})
        _i, problems = build(payload)
        self.assertTrue(any("定义 ID 不能代替实例 ID" in p[1]
                            for p in problems), problems)

    def test_unknown_material_definition_rejected(self):
        payload = author_example()
        payload["initialSetup"]["materials"].append(
            {"id": "boardZ", "definitionId": "ghost"})
        _i, problems = build(payload)
        self.assertTrue(any("不是已声明的物料定义" in p[1]
                            for p in problems), problems)

    def test_map_without_locations_rejected(self):
        payload = author_example()
        payload["definitions"][2]["body"]["map"]["locations"] = []
        _i, problems = build(payload)
        self.assertTrue(any("locations" in p[1] for p in problems), problems)

    def test_duplicate_locations_rejected(self):
        payload = author_example()
        payload["definitions"][2]["body"]["map"]["locations"] = ["port", "port"]
        _i, problems = build(payload)
        self.assertTrue(any("唯一" in p[1] for p in problems), problems)

    def test_blank_location_rejected(self):
        payload = author_example()
        payload["definitions"][2]["body"]["map"]["locations"] = ["port", "  "]
        _i, problems = build(payload)
        self.assertTrue(any("非空字符串" in p[1] for p in problems), problems)

    def test_material_without_kind_rejected(self):
        payload = author_example()
        payload["definitions"].append({"kind": "material", "id": "mystery",
                                       "body": {}})
        _i, problems = build(payload)
        self.assertTrue(any("materialKind" in p[1] for p in problems), problems)

    def test_card_instance_pointing_at_non_card_rejected(self):
        payload = author_example()
        payload["initialSetup"]["cards"].append(
            {"id": "odd", "definitionId": "route"})
        _i, problems = build(payload)
        self.assertTrue(any("非卡物料定义" in p[1] for p in problems), problems)

    def test_material_instance_pointing_at_card_rejected(self):
        payload = author_example()
        payload["initialSetup"]["materials"].append(
            {"id": "copy", "definitionId": "black"})
        _i, problems = build(payload)
        self.assertTrue(any("牌实例应写在" in p[1] for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
