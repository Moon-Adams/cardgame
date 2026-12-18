"""M018 地图实例地点引用回归（C394 派给前向）。

行内四点（逐条对应 C394）：

1. **两个地图实例有同名地点时，按所选实例给候选**——`boardA`/`boardB` 同用
   `route` 定义，地点名完全相同，候选必须靠 `mapId` 区分；
2. **错属**（`boardC` 只有 `elsewhere`，却要 `camp`）应具名定位；
3. **传模板 ID**（`route` 是定义 ID 不是实例 ID）应具名拒绝；
4. **合法非首地点**可另存重开，并在**初始化中读取**（`port` 是 `route` 的第二个地点，
   避免"只有第一个能存"这种假通过）。

契约依据：作者侧 location 引用是 `{"mapId","locationId"}`，两键必填、
`additionalProperties: false`、`pattern: "^\\S+$"`
（`packages/contracts/schema/rules-v1/0.2.9/author-package.schema.json` 820-838）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_locations
```
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tools"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import rules_assembly as ra      # noqa: E402
from native_author import rules_document as rd      # noqa: E402
from native_author import rules_locations as rl    # noqa: E402


def sample_project() -> dict:
    return ra.load_sample_project()


def card_values(project: dict, card_id: str) -> dict:
    for one in project["document"]["initialSetup"]["cards"]:
        if one.get("id") == card_id:
            return one.get("values") or {}
    raise AssertionError(f"没有卡实例 {card_id}")


class CandidateTests(unittest.TestCase):
    def test_map_instances_are_instances_not_definitions(self) -> None:
        """候选只来自**实例**；同定义的多个实例各自列出。"""
        project = sample_project()
        self.assertEqual(rl.map_instance_ids(project),
                         ["boardA", "boardB", "boardC"])
        self.assertNotIn("route", rl.map_instance_ids(project),
                         "定义 ID 不能当实例")

    def test_same_named_locations_distinguished_by_instance(self) -> None:
        """boardA 与 boardB 同定义、地名全同 → 候选靠 mapId 区分。"""
        project = sample_project()
        a = rl.location_candidates(project, "boardA")
        b = rl.location_candidates(project, "boardB")
        self.assertEqual([one["locationId"] for one in a],
                         [one["locationId"] for one in b],
                         "两个实例的地名应相同（同定义）")
        self.assertEqual({one["mapId"] for one in a}, {"boardA"})
        self.assertEqual({one["mapId"] for one in b}, {"boardB"})
        self.assertIn({"mapId": "boardA", "locationId": "camp"}, a)
        self.assertIn({"mapId": "boardB", "locationId": "camp"}, b)

    def test_other_definition_gives_its_own_locations(self) -> None:
        project = sample_project()
        c = rl.location_candidates(project, "boardC")
        self.assertEqual(c, [{"mapId": "boardC", "locationId": "elsewhere"}])

    def test_template_id_is_rejected_by_name(self) -> None:
        """传模板（定义）ID → 具名拒绝，且提示正确形状。"""
        project = sample_project()
        with self.assertRaises(ValueError) as caught:
            rl.location_candidates(project, "route")
        self.assertIn("定义 ID", str(caught.exception))
        self.assertIn("实例", str(caught.exception))

    def test_non_map_instance_is_rejected(self) -> None:
        """非地图实例（token 定义的 pawnA）→ 具名拒绝。"""
        project = sample_project()
        with self.assertRaises(ValueError) as caught:
            rl.location_candidates(project, "pawnA")
        self.assertIn("不是地图", str(caught.exception))


class FieldTests(unittest.TestCase):
    def test_location_fields_found_from_snapshot_definition(self) -> None:
        """`left`/`right` 的模板 `black` **只在物料快照里**，也要能列出地点字段。"""
        project = sample_project()
        # 原文里没有 black 定义，确认这是快照来源
        ids = [one.get("id") for one in
               project["document"]["definitions"]]
        self.assertNotIn("black", ids, "前提：black 只存在于快照")
        fields = {one["field"]: one for one in
                  rl.location_fields(project, "left")}
        self.assertEqual(set(fields), {"berth", "home", "depot"})
        self.assertEqual(fields["home"]["layout"], "object")
        self.assertEqual(fields["berth"]["layout"], "object_array")

    def test_non_location_field_is_rejected(self) -> None:
        """`cost` 是整数，不是地点引用 → 具名拒绝并列出可选字段。"""
        project = sample_project()
        result = rl.set_location(project, "right", "cost", "boardA", "camp")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LOC-001")
        self.assertIn("berth", result.diagnostics[0]["message"])


class WriteTests(unittest.TestCase):
    def test_set_home_writes_object_form(self) -> None:
        project = sample_project()
        result = rl.set_location(project, "right", "home", "boardA", "camp")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(card_values(result.package, "right")["home"],
                         {"mapId": "boardA", "locationId": "camp"})
        # 原工程不被就地改写
        self.assertEqual(card_values(project, "right")["home"], None)

    def test_set_berth_keeps_object_array_form(self) -> None:
        """`bounded_set` 的 `berth` 仍是**单键对象数组**（样例既有形状）。

        C395 `QA-M018-SET-MEMBER01`：集合字段必须显式给操作；v1 无论原有几项
        都写成单元素列表，会把其余成员丢掉。所以这里用 `append`。
        """
        project = sample_project()
        before = card_values(project, "right")["berth"]
        result = rl.set_location(project, "right", "berth", "boardB", "post",
                                 operation="append")
        self.assertTrue(result.ok, result.diagnostics)
        after = card_values(result.package, "right")["berth"]
        self.assertEqual(after, before + [{"mapId": "boardB",
                                           "locationId": "post"}],
                         "原有成员与顺序都要保留，新项追加在末尾")

    def test_set_berth_without_operation_is_refused(self) -> None:
        """集合字段不给操作必须拒——静默写单元素正是被报的缺陷。"""
        project = sample_project()
        result = rl.set_location(project, "right", "berth", "boardB", "post")
        self.assertFalse(result.ok, "集合字段不许无操作直接写")
        self.assertIn("必须指定操作", str(result.diagnostics[0]["message"]))


class SetMemberTests(unittest.TestCase):
    """C395 `QA-M018-SET-MEMBER01`：集合成员的操作与目标身份。"""

    def _two_member(self) -> dict:
        """`right.berth` = [boardB/camp, boardA/port]（C395 原例的初值）。"""
        from native_author import rules_cards as rc
        setup = rc.edit_override(
            sample_project(), "right", "berth", "set",
            [{"mapId": "boardB", "locationId": "camp"},
             {"mapId": "boardA", "locationId": "port"}])
        self.assertTrue(setup.ok, setup.diagnostics)
        return setup.package

    def _members(self, package: dict) -> list[dict]:
        return card_values(package, "right")["berth"]

    def test_replace_second_member_keeps_first(self) -> None:
        """C395 原例：把第二项改成 boardA/post，第一项 boardB/camp 必须还在。"""
        package = self._two_member()
        result = rl.set_location(
            package, "right", "berth", "boardA", "post", operation="replace",
            target={"mapId": "boardA", "locationId": "port"})
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(self._members(result.package),
                         [{"mapId": "boardB", "locationId": "camp"},
                          {"mapId": "boardA", "locationId": "post"}],
                         "替换第二项，顺序与第一项都保留")

    def test_append_then_remove(self) -> None:
        package = self._two_member()
        added = rl.set_location(package, "right", "berth", "boardB", "port",
                                operation="append")
        self.assertTrue(added.ok, added.diagnostics)
        self.assertEqual([one["locationId"] for one in self._members(added.package)],
                         ["camp", "port", "port"], "追加在末尾")
        removed = rl.set_location(
            added.package, "right", "berth", "boardB", "camp",
            operation="remove",
            target={"mapId": "boardB", "locationId": "camp"})
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual([one["locationId"] for one in self._members(removed.package)],
                         ["port", "port"], "移除指定成员，其余顺序不变")

    def test_duplicate_append_refused(self) -> None:
        package = self._two_member()
        result = rl.set_location(package, "right", "berth", "boardA", "port",
                                 operation="append")
        self.assertFalse(result.ok, "重复成员必须拒")
        self.assertIn("不能重复", str(result.diagnostics[0]["message"]))

    def test_replace_missing_target_refused(self) -> None:
        package = self._two_member()
        result = rl.set_location(
            package, "right", "berth", "boardA", "post", operation="replace",
            target={"mapId": "boardB", "locationId": "nope"})
        self.assertFalse(result.ok, "目标不在集合里必须拒并保旧")
        self.assertEqual(len(self._members(result.package)), 2)

    def test_single_value_home_keeps_five_arg_call(self) -> None:
        """单值 `home` 仍走原五参调用，写成对象而不是数组。"""
        result = rl.set_location(sample_project(), "right", "home",
                                 "boardA", "port")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(card_values(result.package, "right")["home"],
                         {"mapId": "boardA", "locationId": "port"})


class InheritedMemberTests(unittest.TestCase):
    """C396 `QA-M018-INHERITED-SET01`：继承来的成员不能被追加丢掉。"""

    def test_inherited_members_are_visible(self) -> None:
        """`left` 没覆盖 `berth`，实际继承模板默认 `[boardB/port]`。"""
        from native_author import rules_cards as rc
        project = sample_project()
        self.assertEqual(rc.read_override(project, "left", "berth")["mode"],
                         "inherit")
        self.assertEqual(rl.current_members(project, "left", "berth"),
                         [{"mapId": "boardB", "locationId": "port"}],
                         "继承值要能作为有效成员读到")

    def test_append_to_inherited_keeps_template_member(self) -> None:
        """原例：继承 `[boardB/port]` 后追加 `boardC/elsewhere` → 两项都在。"""
        result = rl.set_location(sample_project(), "left", "berth",
                                 "boardC", "elsewhere", operation="append")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(card_values(result.package, "left")["berth"],
                         [{"mapId": "boardB", "locationId": "port"},
                          {"mapId": "boardC", "locationId": "elsewhere"}],
                         "继承成员必须保留在新值里")

    def test_explicit_empty_array_does_not_refill_default(self) -> None:
        """显式空数组是**空**，追加只得到新项，不补回模板默认。"""
        from native_author import rules_cards as rc
        project = rc.edit_override(sample_project(), "left", "berth",
                                   "set", []).package
        self.assertEqual(rl.current_members(project, "left", "berth"), [])
        result = rl.set_location(project, "left", "berth", "boardC",
                                 "elsewhere", operation="append")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(card_values(result.package, "left")["berth"],
                         [{"mapId": "boardC", "locationId": "elsewhere"}])

    def test_explicit_null_does_not_refill_default(self) -> None:
        """显式 `null` 也是空，追加不补回默认。"""
        from native_author import rules_cards as rc
        project = rc.edit_override(sample_project(), "left", "berth",
                                   "null").package
        self.assertEqual(rl.current_members(project, "left", "berth"), [])
        result = rl.set_location(project, "left", "berth", "boardC",
                                 "elsewhere", operation="append")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(card_values(result.package, "left")["berth"],
                         [{"mapId": "boardC", "locationId": "elsewhere"}])

    def test_setting_one_field_keeps_others(self) -> None:
        """只动被点的那个字段，别的字段原样保留。"""
        project = sample_project()
        before = card_values(project, "right")["berth"]
        result = rl.set_location(project, "right", "home", "boardA", "camp")
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(card_values(result.package, "right")["berth"], before)

    def test_wrong_instance_location_is_located(self) -> None:
        """**错属**：boardC 只有 elsewhere，要 camp → 具名定位到字段路径。"""
        project = sample_project()
        result = rl.set_location(project, "right", "home", "boardC", "camp")
        self.assertFalse(result.ok)
        diagnostic = result.diagnostics[0]
        self.assertEqual(diagnostic["code"], "LOC-002")
        self.assertIn("boardC", diagnostic["message"])
        self.assertIn("elsewhere", diagnostic["message"])
        self.assertIn("home", diagnostic["path"])
        # 失败保旧
        self.assertEqual(card_values(result.package, "right")["home"], None)

    def test_template_id_write_is_rejected(self) -> None:
        project = sample_project()
        result = rl.set_location(project, "right", "home", "route", "camp")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LOC-001")
        self.assertIn("定义 ID", result.diagnostics[0]["message"])

    def test_whitespace_reference_is_rejected(self) -> None:
        """契约 `^\\S+$`：带空白的引用不能写入。"""
        project = sample_project()
        result = rl.set_location(project, "right", "home", "boardA", "ca mp")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "LOC-001")


class ReopenAndInitTests(unittest.TestCase):
    def test_non_first_location_survives_save_and_reopen(self) -> None:
        """**合法非首地点**（port 是 route 的第二个）可另存重开。"""
        project = sample_project()
        result = rl.set_location(project, "right", "home", "boardA", "port")
        self.assertTrue(result.ok, result.diagnostics)

        directory = Path(tempfile.mkdtemp(prefix="m018loc_"))
        try:
            target = directory / "地点 工程.json"
            saved = rd.save_rules_project(result.package, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            self.assertEqual(card_values(back.package, "right")["home"],
                             {"mapId": "boardA", "locationId": "port"})
        finally:
            for one in directory.glob("*"):
                one.unlink()
            directory.rmdir()

    def test_reopened_location_is_read_during_initialization(self) -> None:
        """重开后**实际初始化**读到的就是这个地点（不是只看文件里写着）。"""
        from region_event_session import RegionEventSessionManager

        project = sample_project()
        result = rl.set_location(project, "right", "home", "boardA", "port")
        self.assertTrue(result.ok, result.diagnostics)

        assembled = ra.assemble_project(result.package)
        self.assertTrue(assembled.ok, assembled.diagnostics)
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": assembled.document, "planSource": "author",
            "entries": [{"eventId": "qaFace"}], "selections": [],
        })
        self.assertTrue(opened.get("ok"),
                        opened.get("diagnostics") or opened.get("error"))
        # 初始化后的卡片把字段放在 `values` 里，值是运行时的 `LocationRef`
        # （`mapRef{kind:"map",instanceId}` + `locationId`，见 identity.schema.json）
        values = opened["cards"]["right"]["values"]
        home = values.get("home")
        self.assertIsNotNone(home, "初始化后应能读到 home")
        self.assertEqual(home.locationId, "port", "地点是我写的那个非首地点")
        self.assertEqual(home.mapRef.kind, "map",
                         "运行时形状要求地图引用 kind 固定为 map")
        self.assertEqual(home.mapRef.instanceId, "boardA",
                         "记住的是**哪张地图实例**，不是定义")
        # 基线对照：没写的字段仍是模板默认（berth 指向 boardB）
        berth = values.get("berth")
        self.assertEqual([one.mapRef.instanceId for one in berth], ["boardB"])


if __name__ == "__main__":
    unittest.main()
