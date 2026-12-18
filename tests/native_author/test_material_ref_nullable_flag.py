"""M005-NULL-FLAG-C498 单值引用的「允许为空」声明开关。

具名：*按 C498 补单，仅验单值允许为空及恢复、当前为 null 时拒绝收紧保稿。
只跑新增具名方法。*

范围（C498 补单）：

- `material_refs.set_reference_nullable(package, material_id, field, enabled)`
  只改**已有、非派生、可持久化**单值 `ref` 的 `nullable` 布尔声明；
- **只改声明、不动当前值**：放开许可不会把作者选好的地点清掉；
- 当前 `default` 已是显式 `null` 时**拒绝关闭**（编译器 `COMPILE-011` 要求
  "显式为 null 必须同时声明 nullable: true"），提示先选目标；
- 沿用持久化种类限制：集合与 `real_state` 不写；
- `edit_reference` 的普通写入与 `clear_reference` 的主动清空**相互独立**。

数据都用已签接口（`edit_reference` / `clear_reference`）建立，不调用在途界面。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_ref_nullable_flag
```
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md          # noqa: E402
from native_author import material_refs as mr              # noqa: E402
from native_author import rules_assembly as ra             # noqa: E402

MATERIAL_EXAMPLE = (ROOT / "packages/contracts/schema/native-author/1.1.0"
                    / "examples" / "material.json")
CARD = "lighthouse_card"


def location(map_id: str, location_id: str) -> dict:
    return {"mapId": map_id, "locationId": location_id}


def material_package() -> dict:
    return json.loads(MATERIAL_EXAMPLE.read_text(encoding="utf-8"))


def attributes(package: dict) -> dict:
    for one in package["materials"]:
        if one.get("id") == CARD:
            return one["body"]["cardAttributes"]
    raise AssertionError(f"没有物料 {CARD}")


class NullableFlagTests(unittest.TestCase):
    """开关本身：开、关、只改声明、保稿。"""

    def setUp(self) -> None:
        self.project = ra.load_sample_project()
        self.index = mr.reference_index(self.project)
        self.package = material_package()

    def _with_location(self, map_id: str = "boardB",
                       location_id: str = "port") -> dict:
        """用已签的 `edit_reference` 放一个真实地点。"""
        result = mr.edit_reference(
            self.package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location(map_id, location_id)}, self.index)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        return result.package

    def test_disable_keeps_current_value(self) -> None:
        """关闭「允许为空」只改声明，地点原样保留。"""
        base = self._with_location()
        result = mr.set_reference_nullable(base, CARD, "home", False)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        home = attributes(result.package)["home"]
        self.assertIs(home.get("nullable"), False)
        self.assertEqual(home.get("default"), location("boardB", "port"),
                         "关闭许可不能把作者选好的地点弄丢")
        self.assertEqual(home.get("type"), "ref")
        self.assertEqual(home.get("refKind"), "location")

    def test_enable_keeps_current_value(self) -> None:
        """重新开启同样只改声明。"""
        base = self._with_location()
        off = mr.set_reference_nullable(base, CARD, "home", False)
        self.assertTrue(off.ok)
        on = mr.set_reference_nullable(off.package, CARD, "home", True)
        self.assertTrue(on.ok, [d.message for d in on.diagnostics])
        home = attributes(on.package)["home"]
        self.assertIs(home.get("nullable"), True)
        self.assertEqual(home.get("default"), location("boardB", "port"))

    def test_does_not_mutate_input(self) -> None:
        base = self._with_location()
        before = json.dumps(base, sort_keys=True, ensure_ascii=False)
        mr.set_reference_nullable(base, CARD, "home", False)
        self.assertEqual(before, json.dumps(base, sort_keys=True,
                                            ensure_ascii=False))
        self.assertIs(attributes(base)["home"].get("nullable"), True,
                      "原稿的 nullable 不能被改掉")

    def test_save_and_reopen_keeps_location_and_others(self) -> None:
        """存盘重开：地点、nullable、其他字段都对。"""
        base = self._with_location()
        off = mr.set_reference_nullable(base, CARD, "home", False)
        self.assertTrue(off.ok, [d.message for d in off.diagnostics])
        with tempfile.TemporaryDirectory(prefix="m005-flag_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(off.package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            reopened = md.read_material_package(
                target.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        attrs = attributes(reopened.package)
        self.assertIs(attrs["home"].get("nullable"), False)
        self.assertEqual(attrs["home"].get("default"),
                         location("boardB", "port"), "地点要活过重开")
        self.assertEqual(attrs["cost"], {"type": "integer", "default": 3},
                         "其他字段不能被这步动到")


class NullableFlagRejectionTests(unittest.TestCase):
    """拒绝面：显式 null 时不许收紧，集合/派生/运行态/非引用都不开放。"""

    def setUp(self) -> None:
        self.project = ra.load_sample_project()
        self.index = mr.reference_index(self.project)
        self.package = material_package()

    def _with_location(self) -> dict:
        result = mr.edit_reference(
            self.package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location("boardB", "port")}, self.index)
        self.assertTrue(result.ok)
        return result.package

    def test_disable_refused_while_explicit_null(self) -> None:
        """当前是显式 null → 拒绝关闭，给字段诊断且输入不变。"""
        cleared = mr.clear_reference(self._with_location(), CARD, "home")
        self.assertTrue(cleared.ok)
        self.assertIsNone(attributes(cleared.package)["home"]["default"])
        before = json.dumps(cleared.package, sort_keys=True, ensure_ascii=False)
        result = mr.set_reference_nullable(cleared.package, CARD, "home", False)
        self.assertFalse(result.ok, "显式 null 上不能关掉许可")
        self.assertIsNone(result.package)
        self.assertIn(".home", result.diagnostics[0].path, "诊断要定位到字段")
        self.assertIn("显式 null", result.diagnostics[0].message)
        self.assertIn("先选", result.diagnostics[0].message,
                      "要提示先选目标，而不是替作者做决定")
        self.assertEqual(before, json.dumps(cleared.package, sort_keys=True,
                                            ensure_ascii=False))

    def test_enable_allowed_while_explicit_null(self) -> None:
        """反方向是合法的：null 上再开一次许可不该被拒。"""
        cleared = mr.clear_reference(self._with_location(), CARD, "home")
        self.assertTrue(cleared.ok)
        result = mr.set_reference_nullable(cleared.package, CARD, "home", True)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        self.assertIsNone(attributes(result.package)["home"]["default"])

    def test_set_rejected(self) -> None:
        """集合的 nullable 管成员，不归这个入口。"""
        package = copy.deepcopy(self.package)
        attributes(package)["posts"] = {
            "type": "bounded_set", "refKind": "location", "itemType": "ref",
            "nullable": True, "maxCount": 3,
            "default": [location("boardA", "port")]}
        result = mr.set_reference_nullable(package, CARD, "posts", False)
        self.assertFalse(result.ok)
        self.assertIn("集合", result.diagnostics[0].message)
        self.assertIn("单值", result.diagnostics[0].message)

    def test_derived_rejected(self) -> None:
        package = copy.deepcopy(self.package)
        attributes(package)["ghost"] = {
            "type": "ref", "refKind": "location", "nullable": True,
            "source": "derived",
            "derive": {"nodes": [{"kind": "const", "value": 1}],
                       "result": "x"}}
        result = mr.set_reference_nullable(package, CARD, "ghost", False)
        self.assertFalse(result.ok)
        self.assertIn("derived", result.diagnostics[0].message)

    def test_real_state_rejected(self) -> None:
        package = copy.deepcopy(self.package)
        attributes(package)["state"] = {
            "type": "ref", "refKind": "real_state", "nullable": True,
            "default": "x"}
        result = mr.set_reference_nullable(package, CARD, "state", True)
        self.assertFalse(result.ok)
        self.assertIn("运行态", result.diagnostics[0].message)

    def test_non_reference_rejected(self) -> None:
        result = mr.set_reference_nullable(self.package, CARD, "cost", True)
        self.assertFalse(result.ok)
        self.assertIn("不是引用", result.diagnostics[0].message)

    def test_missing_field_rejected(self) -> None:
        result = mr.set_reference_nullable(self.package, CARD, "nope", True)
        self.assertFalse(result.ok)
        self.assertIn("只改已有的", result.diagnostics[0].message)

    def test_non_boolean_enabled_rejected(self) -> None:
        """`enabled` 必须是布尔：字符串 `"true"` 不算。"""
        result = mr.set_reference_nullable(self.package, CARD, "home", "true")
        self.assertFalse(result.ok)
        self.assertIn("布尔", result.diagnostics[0].message)


class NullableFlagIndependenceTests(unittest.TestCase):
    """与 `edit_reference` / `clear_reference` 相互独立。"""

    def setUp(self) -> None:
        self.project = ra.load_sample_project()
        self.index = mr.reference_index(self.project)
        self.package = material_package()
        filled = mr.edit_reference(
            self.package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location("boardB", "port")}, self.index)
        self.assertTrue(filled.ok)
        self.base = filled.package

    def test_write_still_works_after_disabling(self) -> None:
        """关掉许可后仍能正常写入地点（两条能力互不挡）。"""
        off = mr.set_reference_nullable(self.base, CARD, "home", False)
        self.assertTrue(off.ok)
        written = mr.edit_reference(
            off.package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location("boardA", "camp")}, self.index)
        self.assertTrue(written.ok, [d.message for d in written.diagnostics])
        home = attributes(written.package)["home"]
        self.assertEqual(home["default"], location("boardA", "camp"))
        self.assertIs(home.get("nullable"), False, "写入不该顺手改许可")

    def test_clear_still_works_while_enabled(self) -> None:
        """开着许可时仍能主动清空，且清空不改许可。"""
        cleared = mr.clear_reference(self.base, CARD, "home")
        self.assertTrue(cleared.ok, [d.message for d in cleared.diagnostics])
        home = attributes(cleared.package)["home"]
        self.assertIsNone(home["default"])
        self.assertIs(home.get("nullable"), True, "清空不该顺手关掉许可")


if __name__ == "__main__":
    unittest.main()
