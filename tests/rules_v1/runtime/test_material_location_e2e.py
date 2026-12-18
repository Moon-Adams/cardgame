"""89 完成点：同模板两张牌配不同地图位置 → 编译 → 建局 → 读回 → 两局隔离。

输入取自契约发布的作者例（`material-author-example.json`），按 PLAN 的验收输入改成：
两张牌同为 `black`，模板默认指向 `boardA`，只把 `right` 覆盖到 `boardB`。
**预期来自契约文本**，不是来自实现现状。

覆盖的入口：

| 入口 | 调用的函数 |
| --- | --- |
| 独立编译 | `compile_package` → 产物 `materialIndex` |
| 建局 | `initialize_match(..., material_index=...)` |
| 读值 | `card_field` |
| 普通试玩 | `compile_run_driver._material_index_of` 取索引后交给同一建局 |
| 作者调试 | `region_event_session._material_index_of` 同上 |
"""

from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.identity import LocationRef, ObjectRef  # noqa: E402
from rules_v1.model.representations import AuthorPackage, export_compiled  # noqa: E402
from rules_v1.runtime.init import card_field, initialize_match  # noqa: E402

BASE = pathlib.Path("reports/codex/TASK-00-15/20261129-round255")


def acceptance_package() -> AuthorPackage:
    """PLAN 的验收输入：两张同模板牌、两张都有 port 的地图。"""
    payload = json.loads((BASE / "material-author-example.json")
                         .read_text(encoding="utf-8"))
    payload["initialSetup"]["cards"] = [
        {"id": "left", "definitionId": "black"},
        {"id": "right", "definitionId": "black",
         "values": {"berth": [{"mapId": "boardB", "locationId": "port"}]}},
    ]
    payload["definitions"][0]["body"]["cardAttributes"]["berth"] = {
        "type": "bounded_set", "itemType": "ref", "refKind": "location",
        "maxCount": 2,
        "default": [{"mapId": "boardA", "locationId": "port"}],
    }
    return AuthorPackage(**payload)


class CompileAcceptanceTest(unittest.TestCase):
    """独立编译：产物同时带 cardIndex 与 materialIndex。"""

    def setUp(self):
        self.package = acceptance_package()
        self.compiled, self.diagnostics = compile_package(self.package, {}, {})

    def test_compiles_without_diagnostics(self):
        self.assertEqual([d.message for d in self.diagnostics], [])

    def test_material_index_has_both_maps_with_port(self):
        index = self.compiled.materialIndex
        self.assertEqual(index["instances"]["boardA"], "route")
        self.assertEqual(index["instances"]["boardB"], "route")
        locations = index["definitions"]["route"]["map"]["locations"]
        self.assertIn("port", locations)

    def test_card_overrides_land_in_card_index(self):
        instances = self.compiled.cardIndex["instances"]
        self.assertEqual(
            instances["left"]["initialValues"]["berth"],
            [{"mapId": "boardA", "locationId": "port"}])
        self.assertEqual(
            instances["right"]["initialValues"]["berth"],
            [{"mapId": "boardB", "locationId": "port"}])

    def test_export_keeps_both_indexes(self):
        artifact = export_compiled(self.compiled)
        self.assertIn("materialIndex", artifact)
        self.assertIn("cardIndex", artifact)


class CreateMatchAcceptanceTest(unittest.TestCase):
    """建局与读值：每张牌读到自己那一局的地图实例。"""

    def setUp(self):
        self.package = acceptance_package()
        self.compiled, _d = compile_package(self.package, {}, {})
        self.index = dict(self.compiled.materialIndex)

    def _match(self, match_id: str):
        return initialize_match(
            self.package, match_id,
            card_index=self.compiled.cardIndex,
            material_index=self.index).state

    def test_each_card_reads_its_own_map(self):
        state = self._match("m1")
        left = state.cardValues["left"]["berth"][0]
        right = state.cardValues["right"]["berth"][0]
        self.assertIsInstance(left, LocationRef)
        self.assertEqual(left.mapRef.instanceId, "boardA")
        self.assertEqual(right.mapRef.instanceId, "boardB")
        self.assertEqual(left.locationId, "port")
        self.assertEqual(right.locationId, "port")

    def test_card_field_returns_match_local_ref(self):
        state = self._match("m7")
        read = card_field(state, "right", "berth",
                          self.compiled.cardIndex.get("definitions"),
                          card_index=self.compiled.cardIndex)
        self.assertEqual(read[0].mapRef.matchId, "m7")
        self.assertEqual(read[0].mapRef.instanceId, "boardB")

    def test_location_refs_are_immutable(self):
        state = self._match("m1")
        ref = state.cardValues["left"]["berth"][0]
        with self.assertRaises(Exception):
            ref.locationId = "start"          # frozen dataclass

    def test_two_matches_do_not_share_location(self):
        first = self._match("m1")
        second = self._match("m2")
        self.assertNotEqual(first.cardValues["left"]["berth"][0].mapRef.matchId,
                            second.cardValues["left"]["berth"][0].mapRef.matchId)

    def test_replacing_member_in_first_match_leaves_second_and_compile_intact(self):
        """完成点：改第一局集合，第二局与编译初值保持原值。"""
        first = self._match("m1")
        second = self._match("m2")
        original = second.cardValues["left"]["berth"][0]
        compile_initial = self.compiled.cardIndex["instances"]["left"][
            "initialValues"]["berth"]

        first.cardValues["left"]["berth"] = [
            LocationRef(mapRef=original.mapRef, locationId="start")]

        self.assertEqual(first.cardValues["left"]["berth"][0].locationId, "start")
        self.assertEqual(second.cardValues["left"]["berth"][0].locationId, "port")
        self.assertEqual(compile_initial,
                         [{"mapId": "boardA", "locationId": "port"}])

    def test_without_material_index_values_stay_as_authored(self):
        """旧调用方不传 materialIndex：行为与以前一致（仍是作者写的值）。"""
        state = initialize_match(self.package, "old",
                                 card_index=self.compiled.cardIndex).state
        self.assertEqual(state.cardValues["left"]["berth"],
                         [{"mapId": "boardA", "locationId": "port"}])


class RealEntryWiringTest(unittest.TestCase):
    """两个真实调用方都从产物取 materialIndex 并交给同一建局函数。"""

    def test_playtest_driver_exposes_material_index(self):
        import compile_run_driver as driver
        compiled, _d = compile_package(acceptance_package(), {}, {})
        index = driver._material_index_of(compiled)
        self.assertEqual(index["instances"]["boardA"], "route")

    def test_author_debug_session_exposes_material_index(self):
        import region_event_session as session
        compiled, _d = compile_package(acceptance_package(), {}, {})
        index = session._material_index_of(compiled)
        self.assertEqual(index["instances"]["boardB"], "route")

    def test_old_artifact_yields_no_material_index(self):
        import compile_run_driver as driver
        payload = acceptance_package()
        old = AuthorPackage(**{**payload.__dict__, "schemaVersion": "0.2.6",
                               "semanticVersion": "0.2.6"})
        compiled, _d = compile_package(old, {}, {})
        self.assertIsNone(driver._material_index_of(compiled))


if __name__ == "__main__":
    unittest.main()
