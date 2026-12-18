"""M005-FIELD-SOURCE-C498 卡牌字段来源的固定值与实例值。

具名：*按 C498 补单，仅验引用来源固定与实例往返、已有写入或重置时拒绝固定、
派生只读。只跑新增具名方法。*

契约与编译依据：

- `CardField.source` 合法值为 `fixed` / `instance` / `derived`；
- **省略 `source` 等价于 `instance`**（`compile.py` 口径），所以"当前来源"
  按 `decl.get("source") or "instance"` 读；
- `source=fixed` 时不得同时有 `writes` / `resets`；
- `derived` 字段只读。

实测事实：`material_document.validate_material_package` **不**校验 `source`
的枚举（`bogus` 也能过），也不校验 `fixed` + `writes` 冲突——真正的约束在
编译器里。所以本模块自带这两道检查。

本文件用**独立样例**（1.1.0 物料样例），不调用另一张补单新增的
`set_reference_nullable`。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_material_field_source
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

from native_author import material_document as md            # noqa: E402
from native_author import material_field_source as mfs        # noqa: E402

MATERIAL_EXAMPLE = (ROOT / "packages/contracts/schema/native-author/1.1.0"
                    / "examples" / "material.json")
CARD = "lighthouse_card"


def material_package() -> dict:
    return json.loads(MATERIAL_EXAMPLE.read_text(encoding="utf-8"))


def attributes(package: dict) -> dict:
    for one in package["materials"]:
        if one.get("id") == CARD:
            return one["body"]["cardAttributes"]
    raise AssertionError(f"没有物料 {CARD}")


class SourceRoundTripTests(unittest.TestCase):
    """缺省来源 → fixed → instance，存盘重开。"""

    def setUp(self) -> None:
        self.package = material_package()

    def test_default_source_is_instance(self) -> None:
        """样例没写 `source`，按编译器口径就是 `instance`。"""
        self.assertNotIn("source", attributes(self.package)["home"],
                         "样例 home 本来没有 source 键")
        self.assertEqual(mfs.DEFAULT_FIELD_SOURCE, "instance")

    def test_missing_source_to_fixed(self) -> None:
        """缺省 → fixed：写进显式来源，其余元数据不动。"""
        result = mfs.set_field_source(self.package, CARD, "home", "fixed")
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        home = attributes(result.package)["home"]
        self.assertEqual(home.get("source"), "fixed")
        self.assertEqual(result.detail.get("was"), "instance",
                         "缺省来源要按 instance 记账")
        # 其余元数据保留
        self.assertIn("default", home)
        self.assertIs(home.get("nullable"), True)
        self.assertEqual(home.get("type"), "ref")
        self.assertEqual(home.get("refKind"), "location")

    def test_fixed_back_to_instance(self) -> None:
        """fixed → instance 往返。"""
        fixed = mfs.set_field_source(self.package, CARD, "home", "fixed")
        self.assertTrue(fixed.ok)
        back = mfs.set_field_source(fixed.package, CARD, "home", "instance")
        self.assertTrue(back.ok, [d.message for d in back.diagnostics])
        self.assertEqual(attributes(back.package)["home"].get("source"),
                         "instance")

    def test_does_not_mutate_input(self) -> None:
        before = json.dumps(self.package, sort_keys=True, ensure_ascii=False)
        mfs.set_field_source(self.package, CARD, "home", "fixed")
        self.assertEqual(before, json.dumps(self.package, sort_keys=True,
                                            ensure_ascii=False))
        self.assertNotIn("source", attributes(self.package)["home"])

    def test_save_and_reopen(self) -> None:
        """存盘重开：来源保留，其他字段不变。"""
        fixed = mfs.set_field_source(self.package, CARD, "home", "fixed")
        self.assertTrue(fixed.ok)
        with tempfile.TemporaryDirectory(prefix="m005-src_") as holder:
            target = Path(holder) / "material.json"
            saved = md.save_material_package(fixed.package, target)
            self.assertTrue(saved.ok, [d.message for d in saved.diagnostics])
            reopened = md.read_material_package(
                target.read_text(encoding="utf-8"))
            self.assertTrue(reopened.ok,
                            [d.message for d in reopened.diagnostics])
        attrs = attributes(reopened.package)
        self.assertEqual(attrs["home"].get("source"), "fixed")
        self.assertIn("default", attrs["home"])
        self.assertIs(attrs["home"].get("nullable"), True)
        self.assertEqual(attrs["cost"], {"type": "integer", "default": 3},
                         "其他字段不能被这步动到")

    def test_set_field_source_works(self) -> None:
        """`itemType=ref` 的集合也能改来源，容量元数据保留。"""
        package = copy.deepcopy(self.package)
        attributes(package)["posts"] = {
            "type": "bounded_set", "refKind": "location", "itemType": "ref",
            "maxCount": 3, "minCount": 0,
            "default": [{"mapId": "boardA", "locationId": "port"}]}
        result = mfs.set_field_source(package, CARD, "posts", "fixed")
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        posts = attributes(result.package)["posts"]
        self.assertEqual(posts.get("source"), "fixed")
        self.assertEqual(posts.get("maxCount"), 3)
        self.assertEqual(posts.get("minCount"), 0)
        self.assertEqual(posts.get("itemType"), "ref")


class SourceConflictTests(unittest.TestCase):
    """有 writes / resets 时拒绝转 fixed，且不静默清除授权。"""

    def setUp(self) -> None:
        self.package = material_package()

    def test_writes_blocks_fixed(self) -> None:
        package = copy.deepcopy(self.package)
        attributes(package)["home"]["writes"] = {"H.WRITE": ["set"]}
        before = json.dumps(package, sort_keys=True, ensure_ascii=False)
        result = mfs.set_field_source(package, CARD, "home", "fixed")
        self.assertFalse(result.ok, "有写入授权就不能转固定")
        self.assertIsNone(result.package)
        self.assertIn(".home", result.diagnostics[0].path)
        self.assertIn("writes", result.diagnostics[0].message)
        # 不得静默删掉授权
        self.assertEqual(before, json.dumps(package, sort_keys=True,
                                            ensure_ascii=False))
        self.assertIn("writes", attributes(package)["home"],
                      "授权必须原样保留，不能替作者丢")

    def test_resets_blocks_fixed(self) -> None:
        package = copy.deepcopy(self.package)
        attributes(package)["home"]["resets"] = {"X": 1}
        result = mfs.set_field_source(package, CARD, "home", "fixed")
        self.assertFalse(result.ok)
        self.assertIn("resets", result.diagnostics[0].message)

    def test_instance_allowed_with_writes(self) -> None:
        """反方向合法：有授权时仍可设为 instance。"""
        package = copy.deepcopy(self.package)
        attributes(package)["home"]["writes"] = {"H.WRITE": ["set"]}
        result = mfs.set_field_source(package, CARD, "home", "instance")
        self.assertTrue(result.ok, [d.message for d in result.diagnostics])
        home = attributes(result.package)["home"]
        self.assertEqual(home.get("source"), "instance")
        self.assertIn("writes", home, "授权要保留")


class SourceRejectionTests(unittest.TestCase):
    """派生只读与各类非法输入。"""

    def setUp(self) -> None:
        self.package = material_package()

    def test_derived_field_is_read_only(self) -> None:
        package = copy.deepcopy(self.package)
        attributes(package)["ghost"] = {
            "type": "ref", "refKind": "location", "nullable": True,
            "source": "derived",
            "derive": {"nodes": [{"kind": "const", "value": 1}],
                       "result": "x"}}
        result = mfs.set_field_source(package, CARD, "ghost", "fixed")
        self.assertFalse(result.ok)
        self.assertIn("derived", result.diagnostics[0].message)

    def test_derived_argument_rejected(self) -> None:
        """参数也不接受 `derived`：来源由派生表达式决定。"""
        result = mfs.set_field_source(self.package, CARD, "home", "derived")
        self.assertFalse(result.ok)
        self.assertIn("fixed/instance", result.diagnostics[0].message)

    def test_unknown_source_rejected(self) -> None:
        result = mfs.set_field_source(self.package, CARD, "home", "bogus")
        self.assertFalse(result.ok)
        self.assertIn("fixed/instance", result.diagnostics[0].message)

    def test_non_reference_field_rejected(self) -> None:
        result = mfs.set_field_source(self.package, CARD, "cost", "fixed")
        self.assertFalse(result.ok)
        self.assertIn("不是引用", result.diagnostics[0].message)

    def test_non_reference_set_rejected(self) -> None:
        """`itemType` 不是 ref 的集合不归这个入口。"""
        package = copy.deepcopy(self.package)
        attributes(package)["nums"] = {
            "type": "bounded_set", "itemType": "integer", "maxCount": 2,
            "default": [1]}
        result = mfs.set_field_source(package, CARD, "nums", "fixed")
        self.assertFalse(result.ok)
        self.assertIn("itemType=ref", result.diagnostics[0].message)

    def test_missing_field_rejected(self) -> None:
        result = mfs.set_field_source(self.package, CARD, "nope", "fixed")
        self.assertFalse(result.ok)
        self.assertIn("只改已有的", result.diagnostics[0].message)

    def test_missing_material_rejected(self) -> None:
        result = mfs.set_field_source(self.package, "nope", "home", "fixed")
        self.assertFalse(result.ok)
        self.assertIn("没有物料", result.diagnostics[0].message)


if __name__ == "__main__":
    unittest.main()
