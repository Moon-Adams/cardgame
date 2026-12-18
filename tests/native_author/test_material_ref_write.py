"""M005-HWRITE-SET-C500 实例引用的 `H.WRITE` 赋值授权。

具名：*按 C500 只验实例引用的 H.WRITE set 授权和撤销、保留其他权限与固定值
拒绝。*

依据（rules-v1 0.2.9 `CardField` + `compiler/compile.py` +
`runtime/region_method_plan.py` 第 386–393 行）：

- 授权读法就是字段声明上的 `writes["H.WRITE"]`，操作必须在列表里；
- 卡牌允许的操作是 `set`/`add`/`subtract`/`reset`，本入口只动 `set`；
- `source=fixed` 时不得有 `writes`，所以固定值不能借此获权。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_ref_write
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

from native_author import material_document as md              # noqa: E402
from native_author import material_field_source as mfs          # noqa: E402
from native_author import material_ref_write as mrw             # noqa: E402
from native_author import material_refs as mr                   # noqa: E402
from native_author import rules_assembly as ra                  # noqa: E402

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


class WriteGrantTests(unittest.TestCase):
    """授权：开启、幂等、存盘重开、撤销、保留其它权限。"""

    def setUp(self) -> None:
        self.project = ra.load_sample_project()
        self.index = mr.reference_index(self.project)
        package = material_package()
        filled = mr.edit_reference(
            package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location("boardB", "port")}, self.index)
        self.assertTrue(filled.ok, [d.message for d in filled.diagnostics])
        self.package = filled.package

    def test_grant_adds_set(self) -> None:
        """开启后 `writes["H.WRITE"]` 含 `set`，值不动。"""
        result = mrw.set_reference_write(self.package, CARD, "home", True)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        home = attributes(result.package)["home"]
        self.assertEqual(home.get("writes"), {"H.WRITE": ["set"]})
        self.assertEqual(home.get("default"), location("boardB", "port"),
                         "授权不能动值")
        self.assertIs(home.get("nullable"), True)

    def test_grant_is_idempotent(self) -> None:
        """重复开启不重复添加。"""
        once = mrw.set_reference_write(self.package, CARD, "home", True)
        self.assertTrue(once.ok)
        twice = mrw.set_reference_write(once.package, CARD, "home", True)
        self.assertTrue(twice.ok)
        self.assertEqual(attributes(twice.package)["home"].get("writes"),
                         {"H.WRITE": ["set"]}, "不能出现两个 set")

    def test_does_not_mutate_input(self) -> None:
        before = json.dumps(self.package, sort_keys=True, ensure_ascii=False)
        mrw.set_reference_write(self.package, CARD, "home", True)
        self.assertEqual(before, json.dumps(self.package, sort_keys=True,
                                            ensure_ascii=False))
        self.assertNotIn("writes", attributes(self.package)["home"])

    def test_save_and_reopen_keeps_grant(self) -> None:
        granted = mrw.set_reference_write(self.package, CARD, "home", True)
        self.assertTrue(granted.ok)
        with tempfile.TemporaryDirectory(prefix="m005-hw_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(granted.package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            reopened = md.read_material_package(
                target.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        attrs = attributes(reopened.package)
        self.assertEqual(attrs["home"].get("writes"), {"H.WRITE": ["set"]})
        self.assertEqual(attrs["home"].get("default"),
                         location("boardB", "port"))
        self.assertEqual(attrs["cost"], {"type": "integer", "default": 3})

    def test_revoke_keeps_other_operations(self) -> None:
        """撤销 `set` 时同方法其它操作保留。"""
        package = copy.deepcopy(self.package)
        attributes(package)["home"]["writes"] = {
            "H.WRITE": ["set", "add", "reset"]}
        result = mrw.set_reference_write(package, CARD, "home", False)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        self.assertEqual(attributes(result.package)["home"].get("writes"),
                         {"H.WRITE": ["add", "reset"]})

    def test_revoke_last_drops_empty_keys(self) -> None:
        """撤销最后一项后去掉方法键与空 `writes`，不留空壳。"""
        package = copy.deepcopy(self.package)
        attributes(package)["home"]["writes"] = {"H.WRITE": ["set"]}
        result = mrw.set_reference_write(package, CARD, "home", False)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        home = attributes(result.package)["home"]
        self.assertNotIn("writes", home, "空的 writes 不该留着")
        self.assertIn("default", home, "值要保留")

    def test_revoke_keeps_other_methods(self) -> None:
        """其它方法的授权保留。"""
        package = copy.deepcopy(self.package)
        attributes(package)["home"]["writes"] = {
            "H.WRITE": ["set"], "T.FORM": ["set"]}
        result = mrw.set_reference_write(package, CARD, "home", False)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        self.assertEqual(attributes(result.package)["home"].get("writes"),
                         {"T.FORM": ["set"]})

    def test_set_field_can_be_granted(self) -> None:
        """`itemType=ref` 的集合也能授权，成员与容量保留。"""
        package = copy.deepcopy(self.package)
        attributes(package)["posts"] = {
            "type": "bounded_set", "refKind": "location", "itemType": "ref",
            "maxCount": 3, "minCount": 0,
            "default": [location("boardA", "port"),
                        location("boardB", "port")]}
        result = mrw.set_reference_write(package, CARD, "posts", True)
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        posts = attributes(result.package)["posts"]
        self.assertEqual(posts.get("writes"), {"H.WRITE": ["set"]})
        self.assertEqual([one["mapId"] for one in posts["default"]],
                         ["boardA", "boardB"])
        self.assertEqual(posts.get("maxCount"), 3)


class WriteGrantRejectionTests(unittest.TestCase):
    """固定值、派生、运行态与非引用都不能获权。"""

    def setUp(self) -> None:
        self.project = ra.load_sample_project()
        self.index = mr.reference_index(self.project)
        package = material_package()
        filled = mr.edit_reference(
            package, CARD, "home",
            {"type": "ref", "refKind": "location",
             "default": location("boardB", "port")}, self.index)
        self.assertTrue(filled.ok)
        self.package = filled.package

    def test_fixed_source_cannot_be_granted(self) -> None:
        """固定值不接受写入：先转 fixed 再授权要被拒。"""
        fixed = mfs.set_field_source(self.package, CARD, "home", "fixed")
        self.assertTrue(fixed.ok, [d.message for d in fixed.diagnostics])
        before = json.dumps(fixed.package, sort_keys=True, ensure_ascii=False)
        result = mrw.set_reference_write(fixed.package, CARD, "home", True)
        self.assertFalse(result.ok, "固定值不能拿实例赋值授权")
        self.assertIsNone(result.package)
        self.assertIn("fixed", result.diagnostics[0].message)
        self.assertEqual(before, json.dumps(fixed.package, sort_keys=True,
                                            ensure_ascii=False))

    def test_derived_field_cannot_be_granted(self) -> None:
        package = copy.deepcopy(self.package)
        attributes(package)["ghost"] = {
            "type": "ref", "refKind": "location", "nullable": True,
            "source": "derived",
            "derive": {"nodes": [{"kind": "const", "value": 1}],
                       "result": "x"}}
        result = mrw.set_reference_write(package, CARD, "ghost", True)
        self.assertFalse(result.ok)
        self.assertIn("derived", result.diagnostics[0].message)

    def test_real_state_cannot_be_granted(self) -> None:
        package = copy.deepcopy(self.package)
        attributes(package)["state"] = {
            "type": "ref", "refKind": "real_state", "nullable": True,
            "default": "x"}
        result = mrw.set_reference_write(package, CARD, "state", True)
        self.assertFalse(result.ok)
        self.assertIn("运行态", result.diagnostics[0].message)

    def test_non_reference_field_rejected(self) -> None:
        result = mrw.set_reference_write(self.package, CARD, "cost", True)
        self.assertFalse(result.ok)
        self.assertIn("不是引用", result.diagnostics[0].message)

    def test_non_reference_set_rejected(self) -> None:
        package = copy.deepcopy(self.package)
        attributes(package)["nums"] = {
            "type": "bounded_set", "itemType": "integer", "maxCount": 2,
            "default": [1]}
        result = mrw.set_reference_write(package, CARD, "nums", True)
        self.assertFalse(result.ok)
        self.assertIn("itemType=ref", result.diagnostics[0].message)

    def test_missing_field_rejected(self) -> None:
        result = mrw.set_reference_write(self.package, CARD, "nope", True)
        self.assertFalse(result.ok)
        self.assertIn("只改已有的", result.diagnostics[0].message)

    def test_non_boolean_enabled_rejected(self) -> None:
        result = mrw.set_reference_write(self.package, CARD, "home", "true")
        self.assertFalse(result.ok)
        self.assertIn("布尔", result.diagnostics[0].message)


if __name__ == "__main__":
    unittest.main()
