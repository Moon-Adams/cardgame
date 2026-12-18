"""M017 同模板卡实例与单实例覆盖回归（模型层）。

行内验收：**同模板登记两牌，一张改值不影响另一张**；
**继承、显式空集合及适用的 null 往返可区分**；取消或非法输入保原值。
实际摆放/朝向由 M019 验，不在本项。

契约依据（网页端 `cardForm.ts` + 冻结 0.2.9 + 随包样例的实际写法）：
- 实例在 `initialSetup.cards[]`，形状 `{id, definitionId, values?}`；
  网页端 UI 模型叫 `overrides`，但**文档键是 `values`**（样例 `right` 即如此）。
- 模板可能来自 `document.definitions` **或** 物料快照（行内「模板列表读 M002 已有快照」）。
- 批量登记不接受空行/空 ID、至少一个。

页接线在规则窗（行文「规则窗实例/覆盖页接」），本文件不测窗口。
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import material_document as md  # noqa: E402
from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_cards as rc  # noqa: E402


def sample() -> dict:
    return ra.load_sample_project()


class ReadTests(unittest.TestCase):
    def test_sample_has_two_cards_from_one_template(self) -> None:
        cards = rc.read_cards(sample())
        self.assertEqual([one["cardId"] for one in cards], ["left", "right"])
        self.assertEqual({one["definitionId"] for one in cards}, {"black"},
                         "两张牌同一个模板")

    def test_read_override_three_states(self) -> None:
        project = sample()
        self.assertEqual(rc.read_override(project, "right", "home")["mode"],
                         "null", "样例 right.home 是**显式 null**")
        self.assertEqual(rc.read_override(project, "left", "cost")["mode"],
                         "inherit", "left 没有 cost 覆盖 = 继承")

    def test_read_override_unknown_card(self) -> None:
        self.assertIsNone(rc.read_override(sample(), "nope", "cost"))


class AppendTests(unittest.TestCase):
    def test_append_third_instance_from_snapshot_template(self) -> None:
        """模板在**物料快照**里也要能当模板（只看 document 会误判没有）。"""
        result = rc.edit_cards(sample(), "black", ["extra"], operation="append")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual([one["cardId"] for one in rc.read_cards(result.package)],
                         ["left", "right", "extra"])

    def test_appended_instance_inherits_everything(self) -> None:
        result = rc.edit_cards(sample(), "black", ["extra"], operation="append")
        self.assertTrue(result.ok, result.diagnostics)
        card = next(one for one in rc.read_cards(result.package)
                    if one["cardId"] == "extra")
        self.assertEqual(card["overrides"], {}, "新实例不写 values = 全部继承")

    def test_append_blank_id_rejected(self) -> None:
        result = rc.edit_cards(sample(), "black", [""], operation="append")
        self.assertFalse(result.ok)
        self.assertIn("空行", str(result.diagnostics[0]))

    def test_append_duplicate_id_rejected(self) -> None:
        result = rc.edit_cards(sample(), "black", ["left"], operation="append")
        self.assertFalse(result.ok)
        self.assertIn("已存在", str(result.diagnostics[0]))

    def test_append_intra_batch_duplicate_rejected(self) -> None:
        """C369 `QA-M017-ID01`：`newcard,newcard` 整批拒绝（v1 会登记两张同 ID）。"""
        project = sample()
        before = json.dumps(project, sort_keys=True)
        result = rc.edit_cards(project, "black", ["newcard", "newcard"],
                               operation="append")
        self.assertFalse(result.ok, "同批重复必须拒")
        self.assertIsNone(result.package)
        self.assertIn("重复", str(result.diagnostics[0]))
        self.assertIn("newcard", str(result.diagnostics[0]))
        self.assertEqual(json.dumps(project, sort_keys=True), before)

    def test_append_blank_item_in_batch_rejected_with_position(self) -> None:
        """`newcard,,third` 整批拒绝并指出空项位置（v1 静默略过）。"""
        result = rc.edit_cards(sample(), "black", ["newcard", "", "third"],
                               operation="append")
        self.assertFalse(result.ok, "空项必须拒，不能静默跳过")
        self.assertIn("instanceIds[1]", str(result.diagnostics[0]))

    def test_append_two_legal_ids_still_work(self) -> None:
        result = rc.edit_cards(sample(), "black", ["newcard", "third"],
                               operation="append")
        self.assertTrue(result.ok, result.diagnostics)
        ids = [one["id"] for one in
               result.package["document"]["initialSetup"]["cards"]]
        self.assertIn("newcard", ids)
        self.assertIn("third", ids)

    def test_append_unknown_template_rejected(self) -> None:
        result = rc.edit_cards(sample(), "nope", ["x"], operation="append")
        self.assertFalse(result.ok)
        self.assertIn("没有这个物料定义", str(result.diagnostics[0]))

    def test_map_definition_is_not_a_card_template(self) -> None:
        """C369 `QA-M017-TEMPLATE01`：`route` 是地图定义，不能当卡模板。"""
        result = rc.edit_cards(sample(), "route", ["map-card"],
                               operation="append")
        self.assertFalse(result.ok, "地图定义必须拒")
        self.assertIsNone(result.package)
        self.assertIn("不能当卡牌模板", str(result.diagnostics[0]))

    def test_non_card_definitions_are_excluded(self) -> None:
        ids = rc._template_ids(sample()["document"], sample())
        self.assertIn("black", ids, "有 cardAttributes 的才是卡模板")
        self.assertNotIn("route", ids)
        self.assertNotIn("token", ids)

    def test_public_template_ids_for_window_selector(self) -> None:
        """C375：前向窗口读模板列表只调这一个接口，口径与模型一致。"""
        ids = rc.card_template_ids(sample())
        self.assertIn("black", ids)
        self.assertNotIn("route", ids, "route 不在候选里")
        self.assertEqual(ids, sorted(ids), "顺序稳定，便于窗口保留完整 ID")
        self.assertEqual(ids, sorted(rc._template_ids(sample()["document"],
                                                      sample())))

    def test_append_empty_list_rejected(self) -> None:
        result = rc.edit_cards(sample(), "black", [], operation="append")
        self.assertFalse(result.ok)
        self.assertIn("至少写一个", str(result.diagnostics[0]))


class OverrideIsolationTests(unittest.TestCase):
    """一张改值不影响另一张 —— 本项核心验收。"""

    def setUp(self) -> None:
        appended = rc.edit_cards(sample(), "black", ["extra"],
                                 operation="append")
        self.assertTrue(appended.ok, appended.diagnostics)
        self.package = appended.package

    def test_set_on_one_card_does_not_touch_others(self) -> None:
        result = rc.edit_override(self.package, "extra", "cost", "set", 9)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(rc.read_override(result.package, "extra", "cost"),
                         {"mode": "set", "value": 9})
        self.assertEqual(rc.read_override(result.package, "left", "cost")["mode"],
                         "inherit", "另一张牌不受影响")
        self.assertEqual(rc.read_override(result.package, "right", "home")["mode"],
                         "null", "原来那张的显式 null 也不能丢")

    def test_input_not_mutated(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        rc.edit_override(self.package, "extra", "cost", "set", 9)
        self.assertEqual(json.dumps(self.package, sort_keys=True), before)


class OverrideModeTests(unittest.TestCase):
    """继承 / 显式 null / 显式值（含空集合）必须可区分且往返保真。"""

    def test_inherit_removes_key(self) -> None:
        result = rc.edit_override(sample(), "right", "home", "inherit")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(rc.read_override(result.package, "right", "home"),
                         {"mode": "inherit", "value": None})

    def test_explicit_null_is_not_inherit(self) -> None:
        cleared = rc.edit_override(sample(), "right", "home", "inherit")
        self.assertTrue(cleared.ok, cleared.diagnostics)
        back = rc.edit_override(cleared.package, "right", "home", "null")
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(rc.read_override(back.package, "right", "home"),
                         {"mode": "null", "value": None},
                         "显式 null 与继承必须分开")

    def test_empty_list_is_explicit_value(self) -> None:
        result = rc.edit_override(sample(), "right", "berth", "set", [])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(rc.read_override(result.package, "right", "berth"),
                         {"mode": "set", "value": []},
                         "空集合是**显式值**，不是继承")

    def test_set_arbitrary_value(self) -> None:
        result = rc.edit_override(sample(), "right", "berth", "set",
                                  [{"mapId": "boardA", "locationId": "port"}])
        self.assertTrue(result.ok, result.diagnostics)
        state = rc.read_override(result.package, "right", "berth")
        self.assertEqual(state["mode"], "set")
        self.assertEqual(state["value"],
                         [{"mapId": "boardA", "locationId": "port"}])

    def test_inherit_when_already_inherited_is_ok_and_idempotent(self) -> None:
        result = rc.edit_override(sample(), "left", "cost", "inherit")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(rc.read_override(result.package, "left", "cost")["mode"],
                         "inherit")

    def test_illegal_mode_rejected(self) -> None:
        result = rc.edit_override(sample(), "right", "home", "boom")
        self.assertFalse(result.ok)
        self.assertIn("覆盖模式必须是", str(result.diagnostics[0]))

    def test_unknown_card_rejected(self) -> None:
        result = rc.edit_override(sample(), "nope", "cost", "set", 1)
        self.assertFalse(result.ok)
        self.assertIn("不存在", str(result.diagnostics[0]))

    def test_blank_field_rejected(self) -> None:
        result = rc.edit_override(sample(), "right", "   ", "set", 1)
        self.assertFalse(result.ok)
        self.assertIn("字段名必填", str(result.diagnostics[0]))


class DeclarationValidationTests(unittest.TestCase):
    """C369 `QA-M017-DECL01`：覆盖必须按模板声明验证（编辑阶段就拒）。"""

    def _set(self, field: str, mode: str, value: object = None):
        project = sample()
        before = json.dumps(project, sort_keys=True)
        result = rc.edit_override(project, "left", field, mode, value)
        if not result.ok:
            self.assertEqual(json.dumps(project, sort_keys=True), before,
                             "被拒时不许改传入工程")
        return result

    def test_string_for_integer_rejected(self) -> None:
        result = self._set("cost", "set", "19")
        self.assertFalse(result.ok, "cost 是整数，不许写字符串")
        self.assertIsNone(result.package)

    def test_explicit_null_on_non_nullable_rejected(self) -> None:
        result = self._set("cost", "null")
        self.assertFalse(result.ok, "cost 未声明可空")
        self.assertIn("nullable", str(result.diagnostics[0]))

    def test_undeclared_field_rejected(self) -> None:
        result = self._set("cots", "set", 19)
        self.assertFalse(result.ok, "未声明字段不许写")
        self.assertIn("未在模板", str(result.diagnostics[0]))

    def test_bool_for_integer_rejected(self) -> None:
        result = self._set("cost", "set", True)
        self.assertFalse(result.ok, "bool 不能冒充整数")

    def test_legal_integer_accepted(self) -> None:
        result = self._set("cost", "set", 19)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(rc.read_override(result.package, "left", "cost"),
                         {"mode": "set", "value": 19})

    def test_nullable_ref_null_accepted(self) -> None:
        result = self._set("home", "null")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(rc.read_override(result.package, "left", "home")["mode"],
                         "null")

    def test_empty_set_accepted(self) -> None:
        result = self._set("berth", "set", [])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(rc.read_override(result.package, "left", "berth"),
                         {"mode": "set", "value": []})

    def test_set_beyond_max_count_rejected(self) -> None:
        too_many = [{"mapId": "boardB", "locationId": "port"}] * 4
        result = self._set("berth", "set", too_many)
        self.assertFalse(result.ok, "超过 maxCount 3 必须拒")
        self.assertIn("maxCount", str(result.diagnostics[0]))

    def test_inherit_only_removes_this_instance_key(self) -> None:
        project = sample()
        cleared = rc.edit_override(project, "right", "home", "inherit")
        self.assertTrue(cleared.ok, cleared.diagnostics)
        self.assertEqual(
            rc.read_override(cleared.package, "right", "home")["mode"], "inherit",
            "该键应回到继承")
        self.assertEqual(
            rc.read_override(cleared.package, "right", "berth")["mode"], "set",
            "同实例其他覆盖不许被清")
        self.assertEqual(
            rc.read_override(cleared.package, "left", "depot")["mode"], "inherit",
            "别的实例不许被改")

    # ── C375：引用目标存在性 + 旧坏覆盖可修 ────────────────────────────
    def test_legal_location_reference_accepted(self) -> None:
        result = self._set("home", "set",
                           {"mapId": "boardB", "locationId": "camp"})
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(rc.read_override(result.package, "left", "home"),
                         {"mode": "set",
                          "value": {"mapId": "boardB", "locationId": "camp"}})

    def test_unknown_location_rejected(self) -> None:
        """`ValueRules` 用真实索引后，未声明的 locationId 必须拒。"""
        result = self._set("home", "set",
                           {"mapId": "boardB", "locationId": "nope"})
        self.assertFalse(result.ok, "未知地点必须拒")
        self.assertIsNone(result.package)

    def test_unknown_map_instance_rejected(self) -> None:
        result = self._set("home", "set",
                           {"mapId": "nope", "locationId": "port"})
        self.assertFalse(result.ok, "未知地图实例必须拒")

    def test_inherit_clears_old_broken_override(self) -> None:
        """旧文件里的坏覆盖（未声明字段 `cots`）要能用 inherit 清掉。"""
        project = sample()
        card = project["document"]["initialSetup"]["cards"][0]
        card["values"] = {"cots": 19, "cost": 5}
        cleared = rc.edit_override(project, "left", "cots", "inherit")
        self.assertTrue(cleared.ok, cleared.diagnostics)
        self.assertEqual(
            rc.read_override(cleared.package, "left", "cots")["mode"], "inherit")
        self.assertEqual(
            rc.read_override(cleared.package, "left", "cost")["value"], 5,
            "同实例其他覆盖保留")


class PlayerReferenceTests(unittest.TestCase):
    """C376 `QA-M017-DECL01` 续：`refKind: player` 要按种类表核目标存在性。

    C375 的原例：`owner` 合法值 `backup`；`table` 是**错误种类**（它是区域）；
    `absent-player` 根本不存在。三者都必须在这里分辨出来，而不是等编译才报。
    """

    def _package(self) -> dict:
        project = sample()
        document = project["document"]
        snapshot = project["materialImports"][0]
        black = next(one for one in snapshot["materials"]
                     if one["id"] == "black")
        black["body"]["cardAttributes"]["owner"] = {
            "type": "ref", "refKind": "player", "nullable": True,
            "default": "backup"}
        document["definitions"].extend([
            {"kind": "player", "id": "backup", "fields": []},
            {"kind": "player", "id": "captain", "fields": []}])
        snapshot["contentDigest"] = md.identity_of(snapshot)
        return project

    def test_legal_player_id_accepted(self) -> None:
        result = rc.edit_override(self._package(), "left", "owner", "set",
                                  "backup")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(rc.read_override(result.package, "left", "owner"),
                         {"mode": "set", "value": "backup"})

    def test_wrong_kind_rejected(self) -> None:
        """`table` 是区域，不是玩家。"""
        result = rc.edit_override(self._package(), "left", "owner", "set",
                                  "table")
        self.assertFalse(result.ok, "错误种类必须拒")
        self.assertIsNone(result.package)
        self.assertIn("不存在", str(result.diagnostics[0]))

    def test_absent_player_rejected(self) -> None:
        result = rc.edit_override(self._package(), "left", "owner", "set",
                                  "absent-player")
        self.assertFalse(result.ok, "不存在的玩家必须拒")

    def test_legal_location_still_accepted(self) -> None:
        """新增种类表后，既有的地点索引不能坏。"""
        result = rc.edit_override(self._package(), "left", "home", "set",
                                  {"mapId": "boardB", "locationId": "camp"})
        self.assertTrue(result.ok, result.diagnostics)

    def test_kind_table_has_all_supported_kinds(self) -> None:
        project = self._package()
        table = rc._kind_table(project, project["document"])
        self.assertEqual(set(table), {"card", "flow", "player", "region"},
                         "每个受支持的种类都要给集合，空也要给")
        self.assertEqual(table["player"], {"backup", "captain"})
        self.assertEqual(table["card"], {"left", "right"})


class RemoveTests(unittest.TestCase):
    def test_remove_instance(self) -> None:
        result = rc.edit_cards(sample(), "black", ["right"], operation="remove")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual([one["cardId"] for one in rc.read_cards(result.package)],
                         ["left"])

    def test_remove_missing_rejected(self) -> None:
        result = rc.edit_cards(sample(), "black", ["nope"], operation="remove")
        self.assertFalse(result.ok)
        self.assertIn("不存在", str(result.diagnostics[0]))

    def test_unknown_operation_rejected(self) -> None:
        self.assertFalse(rc.edit_cards(sample(), "black", ["x"],
                                       operation="boom").ok)


class RoundTripTests(unittest.TestCase):
    def test_save_and_reopen_keeps_states(self) -> None:
        import shutil
        import tempfile
        from native_author import rules_document as rd
        appended = rc.edit_cards(sample(), "black", ["extra"],
                                 operation="append")
        self.assertTrue(appended.ok, appended.diagnostics)
        with_set = rc.edit_override(appended.package, "extra", "cost",
                                    "set", 9)
        self.assertTrue(with_set.ok, with_set.diagnostics)
        directory = Path(tempfile.mkdtemp(prefix="cards_"))
        try:
            target = directory / "卡实例 工程.json"
            saved = rd.save_rules_project(with_set.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            self.assertEqual(rc.read_override(back.package, "extra", "cost"),
                             {"mode": "set", "value": 9})
            self.assertEqual(rc.read_override(back.package, "right", "home"),
                             {"mode": "null", "value": None})
            self.assertEqual(rc.read_override(back.package, "left", "cost")["mode"],
                             "inherit")
        finally:
            shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
