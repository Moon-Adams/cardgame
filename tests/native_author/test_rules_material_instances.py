"""M016 非卡物料实例回归（模型层）。

行内验收：逐个或同定义批量登记、删除，**重开仍能找到定义和实例**；
以 pawnA 类素材验证**真实初始化为 token 成员**，合法 ID 可用、重名或已引用移除拒绝。

契约依据：`reports/codex/TASK-00-15/20261208-round370/m016.md` 与已验输入
`m016-input.json`。样例里 `token` 只在**已导入快照**里、`route`/`otherRoute` 在原文里，
所以候选定义必须两处都看。

规则窗页接线归 `rules_window.py`（当前由返修线持有），本文件只测模型。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import material_document as md  # noqa: E402
from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_document as rd  # noqa: E402
from native_author import rules_material_instances as rmi  # noqa: E402

INPUT = (ROOT / "reports" / "codex" / "TASK-00-15" / "20261208-round370"
         / "m016-input.json")


def sample() -> dict:
    return json.loads(INPUT.read_text(encoding="utf-8"))


class ReadTests(unittest.TestCase):
    def test_lists_all_four_instances(self) -> None:
        got = rmi.read_instances(sample())
        self.assertEqual([one["instanceId"] for one in got],
                         ["boardA", "boardB", "boardC", "pawnA"])

    def test_categories_are_real(self) -> None:
        got = {one["instanceId"]: one["category"]
               for one in rmi.read_instances(sample())}
        self.assertEqual(got["boardA"], "map", "route 是地图")
        self.assertEqual(got["boardC"], "map", "otherRoute 也是地图")
        self.assertEqual(got["pawnA"], "pawn", "token 是棋子")

    def test_template_from_snapshot_is_resolved(self) -> None:
        """`token` 只在快照里；只看 document 会误判"模板不存在"。"""
        definitions = rmi._material_definitions(sample())
        self.assertIn("token", definitions)
        self.assertNotIn("token", [one.get("id")
                                   for one in sample()["document"]["definitions"]])

    def test_placement_reported(self) -> None:
        got = {one["instanceId"]: one["placements"]
               for one in rmi.read_instances(sample())}
        self.assertEqual(len(got["pawnA"]), 1)
        self.assertEqual(got["pawnA"][0]["region"], "table")
        self.assertEqual(got["pawnA"][0]["facing"], "face_down")


class BaselineTests(unittest.TestCase):
    """细则是「现成装配在此输入返回 done，table 含 left、pawnA」。"""

    def test_initial_state_reads_pawnA_as_token_member(self) -> None:
        checked = ra.inspect_initial_state(sample())
        self.assertTrue(checked.ok, checked.diagnostics)
        self.assertEqual(checked.summary["regions"]["table"], ["left", "pawnA"])
        self.assertEqual(checked.summary["regions"]["discard"], ["right"])


class AppendTests(unittest.TestCase):
    def test_append_two_by_definition(self) -> None:
        result = rmi.edit_instances(sample(), "token", ["pawnB", "pawnC"])
        self.assertTrue(result.ok, result.diagnostics)
        ids = [one["instanceId"] for one in rmi.read_instances(result.package)]
        self.assertEqual(ids, ["boardA", "boardB", "boardC", "pawnA",
                               "pawnB", "pawnC"])

    def test_appended_instances_have_no_placement(self) -> None:
        result = rmi.edit_instances(sample(), "token", ["pawnB"])
        self.assertTrue(result.ok, result.diagnostics)
        found = {one["instanceId"]: one
                 for one in rmi.read_instances(result.package)}
        self.assertEqual(found["pawnB"]["placements"], [])

    def test_map_can_register_instances(self) -> None:
        """m016 第 5 条：开局非卡集合接受 map。"""
        result = rmi.edit_instances(sample(), "route", ["boardD"])
        self.assertTrue(result.ok, result.diagnostics)
        found = {one["instanceId"]: one
                 for one in rmi.read_instances(result.package)}
        self.assertEqual(found["boardD"]["category"], "map")

    def test_single_append(self) -> None:
        result = rmi.edit_instances(sample(), "token", ["pawnB"])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(len(rmi.read_instances(result.package)), 5)

    def test_input_not_mutated(self) -> None:
        project = sample()
        before = json.dumps(project, sort_keys=True)
        rmi.edit_instances(project, "token", ["pawnB"])
        self.assertEqual(json.dumps(project, sort_keys=True), before)


class RemoveTests(unittest.TestCase):
    def test_remove_unused_instance(self) -> None:
        """先加两个未用实例，再移除一个（细则第 4 条）。"""
        added = rmi.edit_instances(sample(), "token", ["pawnB", "pawnC"])
        self.assertTrue(added.ok, added.diagnostics)
        removed = rmi.edit_instances(added.package, "token", ["pawnC"],
                                     operation="remove")
        self.assertTrue(removed.ok, removed.diagnostics)
        ids = [one["instanceId"] for one in rmi.read_instances(removed.package)]
        self.assertEqual(ids, ["boardA", "boardB", "boardC", "pawnA", "pawnB"])

    def test_remove_placed_instance_refused_with_location(self) -> None:
        """pawnA 在 table 有摆放 → 拒并指到那条 placement。"""
        result = rmi.edit_instances(sample(), "token", ["pawnA"],
                                    operation="remove")
        self.assertFalse(result.ok)
        message = str(result.diagnostics[0])
        self.assertIn("placements[", message)
        self.assertIn("pawnA", message)
        self.assertIn("table", message)

    def test_remove_missing_refused(self) -> None:
        self.assertFalse(rmi.edit_instances(sample(), "token", ["nope"],
                                            operation="remove").ok)

    def test_remove_wrong_template_refused(self) -> None:
        result = rmi.edit_instances(sample(), "route", ["pawnA"],
                                    operation="remove")
        self.assertFalse(result.ok)
        self.assertIn("模板", str(result.diagnostics[0]))


class RejectTests(unittest.TestCase):
    def _refused(self, definition_id, ids, operation="append") -> str:
        result = rmi.edit_instances(sample(), definition_id, ids,
                                    operation=operation)
        self.assertFalse(result.ok, f"{definition_id} {ids} 应被拒")
        return " ".join(str(one) for one in result.diagnostics)

    def test_card_template_points_to_m017(self) -> None:
        message = self._refused("black", ["extra"])
        self.assertIn("M017", message, "卡模板要指向 M017")

    def test_unknown_template(self) -> None:
        self.assertIn("没有这个物料定义", self._refused("nope", ["x"]))

    def test_batch_duplicate(self) -> None:
        message = self._refused("token", ["p1", "p1"])
        self.assertIn("批内重名", message)

    def test_conflict_with_existing_instance(self) -> None:
        self.assertIn("已被开局非卡实例占用", self._refused("token", ["pawnA"]))

    def test_conflict_with_card_id(self) -> None:
        self.assertIn("已被开局牌占用", self._refused("token", ["left"]))

    def test_blank_item(self) -> None:
        self.assertIn("空行", self._refused("token", ["   "]))

    def test_empty_batch(self) -> None:
        self.assertIn("至少写一个", self._refused("token", []))

    def test_unknown_operation(self) -> None:
        self.assertFalse(rmi.edit_instances(sample(), "token", ["x"],
                                            operation="boom").ok)

    def test_batch_with_one_bad_keeps_project(self) -> None:
        """批中有错**整批**保旧。"""
        project = sample()
        before = json.dumps(project, sort_keys=True)
        result = rmi.edit_instances(project, "token", ["fresh", "pawnA"])
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertEqual(json.dumps(project, sort_keys=True), before)


class ReopenTests(unittest.TestCase):
    def test_instances_survive_save_and_reopen(self) -> None:
        added = rmi.edit_instances(sample(), "token", ["pawnB", "pawnC"])
        self.assertTrue(added.ok, added.diagnostics)
        removed = rmi.edit_instances(added.package, "token", ["pawnC"],
                                     operation="remove")
        self.assertTrue(removed.ok, removed.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="m016_"))
        try:
            target = directory / "实例 工程.json"
            saved = rd.save_rules_project(removed.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            got = {one["instanceId"]: one["definitionId"]
                   for one in rmi.read_instances(back.package)}
            self.assertEqual(got["pawnB"], "token", "重开仍能找到定义与实例")
            self.assertNotIn("pawnC", got)
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_assembly_still_sees_pawnA_after_append(self) -> None:
        added = rmi.edit_instances(sample(), "route", ["boardD"])
        self.assertTrue(added.ok, added.diagnostics)
        checked = ra.inspect_initial_state(added.package)
        self.assertTrue(checked.ok, checked.diagnostics)
        self.assertEqual(checked.summary["regions"]["table"], ["left", "pawnA"])


class DefinitionIdConflictTests(unittest.TestCase):
    """QA-M016-ID01：**定义 ID 也算占用**（原文 + 导入快照）。"""

    def _refused(self, ids) -> str:
        result = rmi.edit_instances(sample(), "token", ids)
        self.assertFalse(result.ok, f"{ids} 应被拒")
        return " ".join(str(one) for one in result.diagnostics)

    def test_region_definition_id_refused(self) -> None:
        message = self._refused(["table"])
        self.assertIn("region 定义", message)

    def test_snapshot_definition_id_refused(self) -> None:
        """`token` 只在快照里，也必须算占用。"""
        self.assertIn("token", self._refused(["token"]))

    def test_map_definition_id_refused(self) -> None:
        self.assertIn("route", self._refused(["route"]))

    def test_card_definition_id_refused(self) -> None:
        self.assertIn("black", self._refused(["black"]))

    def test_two_unused_ids_still_work(self) -> None:
        result = rmi.edit_instances(sample(), "token", ["pawnX", "pawnY"])
        self.assertTrue(result.ok, result.diagnostics)

    def test_batch_with_one_conflict_refuses_all(self) -> None:
        project = sample()
        result = rmi.edit_instances(project, "token", ["pawnX", "black"])
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertEqual(len(rmi.read_instances(project)), 4, "整批不许动")


class MapReferenceTests(unittest.TestCase):
    """QA-M016-MAP01：在用地图实例不能删，路径要准确。"""

    def _refused(self, definition_id, ids) -> str:
        result = rmi.edit_instances(sample(), definition_id, ids,
                                    operation="remove")
        self.assertFalse(result.ok, f"{ids} 应被拒")
        return " ".join(str(one) for one in result.diagnostics)

    def test_referenced_by_definition_default(self) -> None:
        message = self._refused("route", ["boardA"])
        self.assertIn("home", message, "boardA 被 black.home 默认值引用")
        self.assertIn("port", message)

    def test_referenced_by_collection_default(self) -> None:
        message = self._refused("route", ["boardB"])
        self.assertIn("berth", message)

    def test_explicit_override_is_located(self) -> None:
        """right 显式覆盖了 berth → 路径要指到那张牌那一项。"""
        project = sample()
        for index, card in enumerate(project["document"]["initialSetup"]["cards"]):
            if card["id"] == "right":
                card["values"] = {"berth": [{"mapId": "boardZ2",
                                             "locationId": "port"}]}
        added = rmi.edit_instances(project, "route", ["boardZ2"])
        self.assertTrue(added.ok, added.diagnostics)
        result = rmi.edit_instances(added.package, "route", ["boardZ2"],
                                    operation="remove")
        self.assertFalse(result.ok)
        message = " ".join(str(one) for one in result.diagnostics)
        self.assertIn("values.berth", message)
        self.assertIn("显式覆盖", message)

    def test_unreferenced_map_deletable(self) -> None:
        result = rmi.edit_instances(sample(), "otherRoute", ["boardC"],
                                    operation="remove")
        self.assertTrue(result.ok, result.diagnostics)

    def test_new_unused_map_deletable(self) -> None:
        added = rmi.edit_instances(sample(), "route", ["boardZ"])
        self.assertTrue(added.ok, added.diagnostics)
        removed = rmi.edit_instances(added.package, "route", ["boardZ"],
                                     operation="remove")
        self.assertTrue(removed.ok, removed.diagnostics)

    def test_plain_text_with_same_name_is_not_a_reference(self) -> None:
        project = sample()
        project["document"]["definitions"].append({
            "kind": "material", "id": "noteCard",
            "body": {"cardAttributes": {
                "label": {"type": "text", "default": "boardA"}}}})
        references = rmi._map_references(project)
        self.assertEqual([one["where"] for one in references
                          if one["mapId"] == "boardA"],
                         ["定义 black.home 的默认值"])

    def test_placement_check_runs_before_map_check(self) -> None:
        """pawnA 不是地图，走摆放检查；地图实例走引用检查，两者都不许串。"""
        result = rmi.edit_instances(sample(), "token", ["pawnA"],
                                    operation="remove")
        self.assertFalse(result.ok)
        self.assertIn("placements[", str(result.diagnostics[0]))

    def test_both_cards_overriding_home_still_refuses_boardA(self) -> None:
        """C372 原例：两张牌都显式覆盖 `home` 后，仍须因**定义默认值**拒删 boardA。

        v2 按每张牌遍历、实例有覆盖时跳过默认值，于是 boardA 变成"没人引用"，
        删除成功但候选重编译报 `COMPILE-011`（`black.body.cardAttributes.home.default`
        仍指向 boardA）。修法是默认值与实例覆盖两趟独立收集。
        """
        project = sample()
        for card in project["document"]["initialSetup"]["cards"]:
            card["values"] = {"home": {"mapId": "boardB",
                                       "locationId": "camp"}}
        references = rmi._map_references(project)
        self.assertIn("定义 black.home 的默认值",
                      [one["where"] for one in references
                       if one["mapId"] == "boardA"],
                      "默认值引用不得因实例覆盖而消失")
        result = rmi.edit_instances(project, "route", ["boardA"],
                                    operation="remove")
        self.assertFalse(result.ok, "两张牌都覆盖 home 也不许删 boardA")
        message = " ".join(str(one) for one in result.diagnostics)
        self.assertIn("black.home", message)
        self.assertIn("port", message)

    def test_both_overrides_keep_idle_map_deletable(self) -> None:
        """对照：覆盖 home 不影响与引用无关的空闲地图。"""
        project = sample()
        for card in project["document"]["initialSetup"]["cards"]:
            card["values"] = {"home": {"mapId": "boardB",
                                       "locationId": "camp"}}
        result = rmi.edit_instances(project, "otherRoute", ["boardC"],
                                    operation="remove")
        self.assertTrue(result.ok, result.diagnostics)


class DefinitionConflictTests(unittest.TestCase):
    """C381 `QA-M016-UI-DEFINITION01`：同 ID 被不同来源声明成不同种类。

    原例：原文 `token` 是 map、快照 `token` 是 pawn。装配端按来源分别解析，
    候选与登记必须共用这条判定，不能凭"原文覆盖快照"当成单一有效定义。
    """

    def _conflicted(self) -> dict:
        project = sample()
        project["document"]["definitions"].append({
            "kind": "material", "id": "twin",
            "body": {"materialKind": "map",
                     "map": {"locations": ["here"]}}})
        project["materialImports"][0]["materials"].append({
            "kind": "material", "id": "twin",
            "body": {"materialKind": "pawn", "cardAttributes": {}}})
        return project

    def test_conflict_lists_both_sources(self) -> None:
        conflicts = rmi.definition_conflicts(self._conflicted())
        self.assertIn("twin", conflicts)
        entries = conflicts["twin"]
        self.assertEqual({kind for _source, kind in entries}, {"map", "pawn"})
        self.assertIn("原文", [source for source, _kind in entries])

    def test_registration_refused_on_conflict(self) -> None:
        result = rmi.edit_instances(self._conflicted(), "twin", ["t1"])
        self.assertFalse(result.ok, "同名不同种类必须阻止登记")
        message = " ".join(str(one) for one in result.diagnostics)
        self.assertIn("twin", message)
        self.assertIn("map", message)
        self.assertIn("pawn", message)

    def test_same_kind_in_both_sources_is_not_a_conflict(self) -> None:
        """对照：两个来源种类相同时不算冲突，仍可登记。"""
        project = sample()
        project["document"]["definitions"].append({
            "kind": "material", "id": "twin",
            "body": {"materialKind": "map",
                     "map": {"locations": ["here"]}}})
        project["materialImports"][0]["materials"].append({
            "kind": "material", "id": "twin",
            "body": {"materialKind": "map",
                     "map": {"locations": ["here"]}}})
        self.assertNotIn("twin", rmi.definition_conflicts(project))
        project["materialImports"][0]["contentDigest"] = md.identity_of(
            project["materialImports"][0])
        result = rmi.edit_instances(project, "twin", ["t1"])
        self.assertTrue(result.ok, result.diagnostics)

    def test_same_kind_but_extension_differs_is_a_conflict(self) -> None:
        """C383：同为 pawn、仅一侧加扩展字段，也必须在登记前拒。

        C381 只比种类；C383 要求按**完整有效定义深比较**，扩展字段也参与。
        """
        project = sample()
        project["document"]["definitions"].append({
            "kind": "material", "id": "twin3",
            "body": {"materialKind": "pawn", "cardAttributes": {}}})
        project["materialImports"][0]["materials"].append({
            "kind": "material", "id": "twin3",
            "body": {"materialKind": "pawn", "cardAttributes": {},
                     "note": "只在这一侧多一个扩展字段"}})
        conflicts = rmi.definition_conflicts(project)
        self.assertIn("twin3", conflicts, "扩展字段不同也要算冲突")
        result = rmi.edit_instances(project, "twin3", ["t1"])
        self.assertFalse(result.ok, "内容不等值时必须阻止登记")
        message = " ".join(str(one) for one in result.diagnostics)
        self.assertIn("不等值", message)
        self.assertIn("原文", message)

    def _with_snapshot_pawn(self, *, name: str | None = None) -> dict:
        """造一个**快照供给**的 pawn，可选地在原文一侧加顶层 `name`。"""
        project = sample()
        # 原文非卡定义形如样例的 token：只有 materialKind，不带 cardAttributes
        project["materialImports"][0]["materials"].append({
            "kind": "material", "id": "snapTok",
            "body": {"materialKind": "pawn"}})
        document_side = {"kind": "material", "id": "snapTok",
                         "body": {"materialKind": "pawn"}}
        if name is not None:
            document_side["name"] = name
        project["document"]["definitions"].append(document_side)
        return project

    def test_top_level_name_only_difference_is_a_conflict(self) -> None:
        """C384：原文只在**顶层**多一个 `name`、body 完全等值，也算不等值。

        装配按整条定义比较，会因 `name` 差异拒绝；编辑器不能只看 `kind` + `body`。
        """
        project = self._with_snapshot_pawn(name="只在规则原文的名字")
        self.assertIn("snapTok", rmi.definition_conflicts(project),
                      "顶层 name 不同也要算冲突")
        result = rmi.edit_instances(project, "snapTok", ["n1"])
        self.assertFalse(result.ok, "顶层异值必须阻止登记")

    def test_identical_whole_definition_is_not_a_conflict(self) -> None:
        """对照：整条完全等值（含顶层）时不冲突，能登记。"""
        project = self._with_snapshot_pawn()
        self.assertNotIn("snapTok", rmi.definition_conflicts(project))
        project["materialImports"][0]["contentDigest"] = md.identity_of(
            project["materialImports"][0])
        result = rmi.edit_instances(project, "snapTok", ["n1"])
        self.assertTrue(result.ok, result.diagnostics)

    def test_card_versus_non_card_mixed_sources_is_a_conflict(self) -> None:
        """C384：原文同 ID 是卡模板、快照是 pawn，必须报混合来源冲突。

        v1 只要 ID 里出现 `card` 就整组跳过，于是这条真实冲突被漏掉，
        窗口和模型都接受登记，而实际装配失败。
        """
        project = sample()
        project["document"]["definitions"].append({
            "kind": "material", "id": "twin4",
            "body": {"cardAttributes": {"cost": {"type": "integer",
                                                 "default": 1}}}})
        project["materialImports"][0]["materials"].append({
            "kind": "material", "id": "twin4",
            "body": {"materialKind": "pawn"}})
        conflicts = rmi.definition_conflicts(project)
        self.assertIn("twin4", conflicts, "卡/非卡混合来源必须算冲突")
        kinds = {kind for _source, kind in conflicts["twin4"]}
        self.assertEqual(kinds, {"card", "pawn"})
        result = rmi.edit_instances(project, "twin4", ["x1"])
        self.assertFalse(result.ok, "混合来源必须阻止登记")

    def test_pure_card_template_is_left_to_m017(self) -> None:
        """对照：全部来源都是卡模板时不进非卡冲突表（归 M017）。"""
        project = sample()
        project["document"]["definitions"].append({
            "kind": "material", "id": "pureCard",
            "body": {"cardAttributes": {"cost": {"type": "integer",
                                                 "default": 1}}}})
        project["materialImports"][0]["materials"].append({
            "kind": "material", "id": "pureCard",
            "body": {"cardAttributes": {"cost": {"type": "integer",
                                                 "default": 2}}}})
        self.assertNotIn("pureCard", rmi.definition_conflicts(project),
                         "纯卡模板的差异由 M017 处理")


if __name__ == "__main__":
    unittest.main()
