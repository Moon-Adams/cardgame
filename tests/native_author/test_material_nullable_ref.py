"""M005-NULL-MODEL-C497 已有可空单值引用的主动清空。

具名：*按 C497 仅验 home 显式清空、保存重开、恢复地点及不可空和集合拒绝保稿。
只跑新增具名方法。*

契约依据（`author-package.schema.json` 的 `CardField.allOf`）：

- `type=ref` 且 `nullable=true` → `default` **可以是** `null`；
- `type=ref` 但没声明 `nullable` → `default` **不得**为 `null`；
- `bounded_set` 的 `default` **永远是数组**，空列表 `[]` 与 `null` **含义不同**。

本片只交**模型**（`material_refs.clear_reference`）：不改对话框、不改物料窗、
不接 UI。既有 `edit_reference` 的普通调用与"拒绝隐式空值"行为保持不变。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_nullable_ref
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


class ClearReferenceTests(unittest.TestCase):
    """`clear_reference`：清空、保元数据、保稿、拒绝面。"""

    def setUp(self) -> None:
        self.project = ra.load_sample_project()
        self.index = mr.reference_index(self.project)
        self.package = material_package()

    def _filled(self, map_id: str = "boardB",
                location_id: str = "port") -> dict:
        """先用已签的 `edit_reference` 把 home 写成真实地点。"""
        result = mr.edit_reference(
            self.package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location(map_id, location_id)}, self.index)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        return result.package

    # ---- 主路径 ----

    def test_clear_writes_explicit_null(self) -> None:
        """清空后 `default` 键**仍在**且为 `null`，不是删键。"""
        filled = self._filled()
        self.assertEqual(attributes(filled)["home"]["default"],
                         location("boardB", "port"))
        result = mr.clear_reference(filled, CARD, "home")
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        home = attributes(result.package)["home"]
        self.assertIn("default", home, "要写显式 null，不是删掉 default 键")
        self.assertIsNone(home["default"])
        self.assertEqual(home["type"], "ref")
        self.assertEqual(home["refKind"], "location")

    def test_clear_keeps_nullable_and_other_fields(self) -> None:
        """`nullable`、同卡其他字段与整包其他内容都保留。"""
        filled = self._filled()
        before = json.dumps(attributes(filled)["cost"], sort_keys=True)
        result = mr.clear_reference(filled, CARD, "home")
        self.assertTrue(result.ok)
        home = attributes(result.package)["home"]
        self.assertTrue(home["nullable"], "nullable 必须保留")
        self.assertEqual(json.dumps(attributes(result.package)["cost"],
                                    sort_keys=True), before,
                         "同卡其他字段不能被清空动到")
        # 物料数量与 id 不变
        self.assertEqual([one["id"] for one in result.package["materials"]],
                         [one["id"] for one in filled["materials"]])

    def test_clear_does_not_mutate_input(self) -> None:
        """只在副本上改：输入包字节不变。"""
        filled = self._filled()
        before = json.dumps(filled, sort_keys=True, ensure_ascii=False)
        mr.clear_reference(filled, CARD, "home")
        self.assertEqual(before, json.dumps(filled, sort_keys=True,
                                            ensure_ascii=False))
        self.assertEqual(attributes(filled)["home"]["default"],
                         location("boardB", "port"), "原稿不能被清掉")

    def test_restore_location_after_clear(self) -> None:
        """清空后还能再选回有效地点（清空不是单向门）。"""
        cleared = mr.clear_reference(self._filled(), CARD, "home")
        self.assertTrue(cleared.ok)
        again = mr.edit_reference(
            cleared.package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location("boardA", "camp")}, self.index)
        self.assertTrue(again.ok, [d.message for d in again.diagnostics])
        self.assertEqual(attributes(again.package)["home"]["default"],
                         location("boardA", "camp"))

    # ---- 保存重开 ----

    def test_save_and_reopen_keeps_explicit_null(self) -> None:
        """真实落盘重开：`default` 键仍在且为 `null`，nullable 与 cost 都对。"""
        cleared = mr.clear_reference(self._filled(), CARD, "home")
        self.assertTrue(cleared.ok, [d.message for d in cleared.diagnostics])
        with tempfile.TemporaryDirectory(prefix="m005-null_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(cleared.package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            raw = target.read_text(encoding="utf-8")
            reopened = md.read_material_package(raw)
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        home = attributes(reopened.package)["home"]
        self.assertIn("default", home, "重开后 default 键仍要在")
        self.assertIsNone(home["default"], "重开后仍是显式 null")
        self.assertTrue(home["nullable"])
        self.assertEqual(attributes(reopened.package)["cost"],
                         {"type": "integer", "default": 3})

    # ---- 拒绝面 ----

    def test_not_nullable_rejected(self) -> None:
        """没声明 `nullable=true` → 拒绝，且定位到字段。"""
        package = copy.deepcopy(self.package)
        attributes(package)["home"].pop("nullable")
        result = mr.clear_reference(package, CARD, "home")
        self.assertFalse(result.ok, "不可空字段不能被清成 null")
        self.assertIsNone(result.package)
        self.assertIn(".home", result.diagnostics[0].path)
        self.assertIn("nullable", result.diagnostics[0].message)

    def test_nullable_must_be_boolean_true(self) -> None:
        """`"true"` 这种字符串不算 nullable 为真。"""
        package = copy.deepcopy(self.package)
        attributes(package)["home"]["nullable"] = "true"
        result = mr.clear_reference(package, CARD, "home")
        self.assertFalse(result.ok, "字符串 'true' 不该被当成布尔真")

    def test_set_rejected_because_empty_list_differs_from_null(self) -> None:
        """集合的清空是空数组，与 null 含义不同 → 本入口拒绝。"""
        package = copy.deepcopy(self.package)
        attributes(package)["posts"] = {
            "type": "bounded_set", "refKind": "location", "itemType": "ref",
            "nullable": True, "maxCount": 3,
            "default": [location("boardA", "port")]}
        result = mr.clear_reference(package, CARD, "posts")
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertIn("空数组", result.diagnostics[0].message)
        self.assertIn("null", result.diagnostics[0].message)

    def test_missing_field_rejected(self) -> None:
        result = mr.clear_reference(self.package, CARD, "nope")
        self.assertFalse(result.ok)
        self.assertIn("只清已有的", result.diagnostics[0].message)

    def test_non_reference_field_rejected(self) -> None:
        result = mr.clear_reference(self.package, CARD, "cost")
        self.assertFalse(result.ok)
        self.assertIn("不是单值引用", result.diagnostics[0].message)

    def test_derived_field_rejected(self) -> None:
        package = copy.deepcopy(self.package)
        attributes(package)["ghost"] = {
            "type": "ref", "refKind": "location", "nullable": True,
            "source": "derived",
            "derive": {"nodes": [{"kind": "const", "value": 1}],
                       "result": "x"}}
        result = mr.clear_reference(package, CARD, "ghost")
        self.assertFalse(result.ok)
        self.assertIn("derived", result.diagnostics[0].message)

    def test_real_state_rejected(self) -> None:
        """运行态引用仍不写进模板。"""
        package = copy.deepcopy(self.package)
        attributes(package)["state"] = {
            "type": "ref", "refKind": "real_state", "nullable": True,
            "default": "x"}
        result = mr.clear_reference(package, CARD, "state")
        self.assertFalse(result.ok)
        self.assertIn("运行态", result.diagnostics[0].message)

    def test_missing_material_rejected(self) -> None:
        result = mr.clear_reference(self.package, "nope", "home")
        self.assertFalse(result.ok)
        self.assertIn("没有物料", result.diagnostics[0].message)

    def test_rejection_preserves_input(self) -> None:
        """所有拒绝路径都不改输入包。"""
        package = copy.deepcopy(self.package)
        attributes(package)["home"].pop("nullable")
        before = json.dumps(package, sort_keys=True, ensure_ascii=False)
        for field in ("home", "cost", "nope"):
            result = mr.clear_reference(package, CARD, field)
            self.assertFalse(result.ok)
            self.assertIsNone(result.package, "失败不给新包")
        self.assertEqual(before, json.dumps(package, sort_keys=True,
                                            ensure_ascii=False))

    # ---- 既有入口行为不变 ----

    def test_edit_reference_still_rejects_implicit_null(self) -> None:
        """`edit_reference` 仍拒绝隐式空值：清空只能走 `clear_reference`。"""
        result = mr.edit_reference(
            self.package, CARD, "home",
            {"type": "ref", "refKind": "location", "default": None},
            self.index)
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertIn("default", result.diagnostics[0].path)


if __name__ == "__main__":
    unittest.main()
