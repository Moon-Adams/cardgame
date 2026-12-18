"""M024 第二片：区域容量目标读取回归（`material_capabilities`）。

契约依据：`packages/editor/src/rules-v1/capacitySelection.ts`（**只读**适配）——
① 列出规则工程里可编辑的 region 及不可编辑原因；
② 判断某 `definitionId` 是否有效选择，**失效 id 不得悄悄落到第一项**；
③ `diagnostics` 只放"文档不可用"，"没有区域"属**可用性说明**（不阻断编译/运行）。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_capabilities
```
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))

from native_author import material_capabilities as mc  # noqa: E402
from native_author import rules_document as rd  # noqa: E402


def project_with(regions: list[dict]) -> dict:
    """一份最小规则工程，只带 region 定义。"""
    project = rd.new_rules_project()
    project["document"]["definitions"] = regions
    return project


def region(identifier: str, *, members=None, with_capacities=True) -> dict:
    body: dict = {"fields": []}
    if with_capacities:
        body["capacities"] = {} if members is None else {"members": members}
    return {"kind": "region", "id": identifier, "body": body}


class ListingTests(unittest.TestCase):
    def test_valid_capacity_is_editable(self) -> None:
        out = mc.capacity_targets(project_with([region("table", members=4)]))
        self.assertEqual(len(out["targets"]), 1)
        one = out["targets"][0]
        self.assertTrue(one["editable"])
        self.assertEqual(one["members"], 4)

    def test_zero_capacity_is_editable_and_meaningful(self) -> None:
        out = mc.capacity_targets(project_with([region("table", members=0)]))
        one = out["targets"][0]
        self.assertTrue(one["editable"], "0 是有含义的合法容量")
        self.assertEqual(one["members"], 0)

    def test_missing_members_is_not_defaulted(self) -> None:
        out = mc.capacity_targets(project_with([region("table")]))
        one = out["targets"][0]
        self.assertFalse(one["editable"])
        self.assertIn("不补默认值", one["reason"])
        self.assertNotIn("members", one)

    def test_invalid_member_value_is_not_fixed(self) -> None:
        out = mc.capacity_targets(project_with([region("table", members="3")]))
        one = out["targets"][0]
        self.assertFalse(one["editable"])
        self.assertIn("不修正", one["reason"])

    def test_negative_and_too_large_rejected(self) -> None:
        for bad in (-1, 2 ** 53):
            out = mc.capacity_targets(project_with([region("t", members=bad)]))
            self.assertFalse(out["targets"][0]["editable"], bad)
            self.assertIn("不修正", out["targets"][0]["reason"])

    def test_bool_is_not_an_integer_capacity(self) -> None:
        out = mc.capacity_targets(project_with([region("t", members=True)]))
        self.assertFalse(out["targets"][0]["editable"], "布尔不是整数")

    def test_only_region_kind_listed(self) -> None:
        players = [{"kind": "player", "id": "p1", "body": {"fields": ["x"]}}]
        out = mc.capacity_targets(project_with(
            [region("table", members=2)] + players))
        self.assertEqual([one["id"] for one in out["targets"]], ["table"])

    def test_label_prefers_name_then_id(self) -> None:
        named = region("table", members=1)
        named["body"]["label"] = "桌面"
        out = mc.capacity_targets(project_with([named]))
        self.assertEqual(out["targets"][0]["label"], "桌面")
        plain = mc.capacity_targets(project_with([region("zone", members=1)]))
        self.assertEqual(plain["targets"][0]["label"], "zone")


class GuidanceTests(unittest.TestCase):
    def test_no_region_is_guidance_not_error(self) -> None:
        """「包里没有 region」是**可用性说明**，不是作者错误。"""
        out = mc.capacity_targets(project_with([]))
        self.assertEqual(out["targets"], [])
        self.assertEqual(out["diagnostics"], [], "不得阻断编译/运行")
        self.assertTrue(out["guidance"], "要给出可用性说明")

    def test_broken_document_is_a_diagnostic(self) -> None:
        out = mc.capacity_targets({"document": None})
        self.assertTrue(out["diagnostics"], "文档不可用才算真错误")

    def test_not_a_mapping_is_a_diagnostic(self) -> None:
        self.assertTrue(mc.capacity_targets(None)["diagnostics"])

    def test_missing_definitions_is_guidance(self) -> None:
        out = mc.capacity_targets({"document": {}})
        self.assertEqual(out["diagnostics"], [])
        self.assertIn("definitions", out["guidance"])


class SelectionTests(unittest.TestCase):
    def test_valid_selection_returns_target(self) -> None:
        got = mc.read_capacity_selection(
            project_with([region("table", members=3), region("hand", members=1)]),
            "hand")
        self.assertTrue(got["ok"])
        self.assertEqual(got["target"]["members"], 1)

    def test_invalid_id_does_not_fall_back_to_first(self) -> None:
        got = mc.read_capacity_selection(
            project_with([region("table", members=3)]), "nope")
        self.assertFalse(got["ok"], "失效 id 不许悄悄落到第一项")
        self.assertIsNone(got["target"])
        self.assertIn("不会自动落到第一项", str(got["diagnostics"][0]))

    def test_invalid_id_message_lists_available(self) -> None:
        got = mc.read_capacity_selection(
            project_with([region("table", members=3),
                          region("hand", members=1)]), "nope")
        message = str(got["diagnostics"][0])
        self.assertIn("table", message)
        self.assertIn("hand", message)

    def test_selection_when_no_targets(self) -> None:
        got = mc.read_capacity_selection(project_with([]), "table")
        self.assertFalse(got["ok"])
        self.assertTrue(got["diagnostics"])

    def test_editable_false_target_is_not_selectable(self) -> None:
        """不可编辑的目标**不是有效选择**（C378 `QA-M024-CAP01`）。

        v1 只要 id 命中就 `ok=True`，于是作者能选中一个根本不能写的目标，
        点写入才被拒。现在与 `set_capacity` 的写入判据一致：`ok=False` + 具名原因。
        清单（`capacity_targets`）仍然列出它供**查看**。
        """
        project = project_with([region("table")])
        got = mc.read_capacity_selection(project, "table")
        self.assertFalse(got["ok"], "不可编辑的区域不能被当成有效选择")
        self.assertIsNone(got["target"])
        message = str(got["diagnostics"][0])
        self.assertIn("table", message)
        self.assertIn("不可编辑", message)
        # 清单里仍然看得到它（查看与选中分开）
        listed = {one["id"]: one for one in mc.capacity_targets(project)["targets"]}
        self.assertIn("table", listed)
        self.assertFalse(listed["table"]["editable"])

    def test_editable_target_is_selectable(self) -> None:
        """对照：`zero.members=0` 是合法可编辑目标。"""
        got = mc.read_capacity_selection(project_with([region("zero",
                                                              members=0)]),
                                         "zero")
        self.assertTrue(got["ok"], got["diagnostics"])
        self.assertEqual(got["target"]["members"], 0)


if __name__ == "__main__":
    unittest.main()
