"""类型化字段模型测试（N2 批）：bool / 有限集合 / match self 引用。

覆盖细则第 1 步与第 4 步的模型面：

- `validate_typed_default`：bool 用原生布尔、整数排 bool、集合容量/唯一性/成员类型；
- `_apply_one_change` 扩展：add/set/remove 三种操作 + 声明补丁；
- 只读门：derived、source=derived、其余 refKind、显式 null、未知类型一律不改不删；
- 拒绝原例：字符串 "false"、bool 充整数、重复成员、member 超容、self 以外的引用值、
  match 值不是 self、域外成员、minCount>maxCount、缺 maxCount；
- `[]` 与缺字段不同、`false` 与 `0` 不同、True 与 1 不算重复。

运行：.venv/Scripts/python.exe -B -m unittest discover -s tests/native_author -t .
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import material_document as md  # noqa: E402


def _package() -> dict:
    package = md.empty_material_package("typed")
    package = md.add_card_material(package, "c").package
    return package


def _attrs(package: dict, material_id: str = "c") -> dict:
    return md.find_material(package, material_id)["body"]["cardAttributes"]


def _add(package: dict, material_id: str, change: md.FieldChange):
    return md.apply_card_field_changes(package, material_id, [change])


class ValidateTypedDefaultTests(unittest.TestCase):
    def test_bool_requires_native_boolean(self) -> None:
        self.assertEqual(md.validate_typed_default({"type": "bool"}, True), [])
        self.assertEqual(md.validate_typed_default({"type": "bool"}, False), [])
        for wrong in ("false", "true", 0, 1, None, [], {}):
            with self.subTest(wrong=wrong):
                problems = md.validate_typed_default({"type": "bool"}, wrong)
                self.assertTrue(problems, f"{wrong!r} 不该被当成 bool")

    def test_integer_excludes_bool(self) -> None:
        self.assertEqual(md.validate_typed_default({"type": "integer"}, 0), [])
        self.assertEqual(md.validate_typed_default({"type": "integer"}, -5), [])
        for wrong in (True, False, "0", 1.5):
            with self.subTest(wrong=wrong):
                self.assertTrue(md.validate_typed_default({"type": "integer"}, wrong))

    def test_integer_bounds(self) -> None:
        declaration = {"type": "integer", "integerMin": 0, "integerMax": 3}
        self.assertEqual(md.validate_typed_default(declaration, 0), [])
        self.assertEqual(md.validate_typed_default(declaration, 3), [])
        self.assertTrue(md.validate_typed_default(declaration, -1))
        self.assertTrue(md.validate_typed_default(declaration, 4))

    def test_set_requires_native_array(self) -> None:
        declaration = {"type": "bounded_set", "itemType": "integer", "maxCount": 3}
        self.assertEqual(md.validate_typed_default(declaration, []), [],
                         "空集合是合法值，和缺字段不同")
        for wrong in ("[0,2]", 0, None, {"a": 1}):
            with self.subTest(wrong=wrong):
                self.assertTrue(md.validate_typed_default(declaration, wrong))

    def test_set_capacity(self) -> None:
        declaration = {"type": "bounded_set", "itemType": "integer",
                       "maxCount": 2, "minCount": 1}
        self.assertEqual(md.validate_typed_default(declaration, [1]), [])
        self.assertEqual(md.validate_typed_default(declaration, [1, 2]), [])
        self.assertTrue(md.validate_typed_default(declaration, []), "少于 minCount")
        self.assertTrue(md.validate_typed_default(declaration, [1, 2, 3]), "超 maxCount")

    def test_set_requires_max_count(self) -> None:
        problems = md.validate_typed_default(
            {"type": "bounded_set", "itemType": "integer"}, [])
        self.assertTrue(problems)
        self.assertIn("maxCount", problems[0].message)

    def test_min_count_cannot_exceed_max(self) -> None:
        problems = md.validate_typed_default(
            {"type": "bounded_set", "itemType": "integer",
             "minCount": 3, "maxCount": 2}, [1, 2])
        self.assertTrue(problems)
        self.assertIn("大于", problems[0].message)

    def test_set_uniqueness_by_type_and_value(self) -> None:
        """True 与 1 不算重复；两个 True 才算。"""
        integers = {"type": "bounded_set", "itemType": "integer", "maxCount": 4}
        self.assertEqual(md.validate_typed_default(integers, [1, 2]), [])
        booleans = {"type": "bounded_set", "itemType": "bool", "maxCount": 4}
        self.assertEqual(md.validate_typed_default(booleans, [True, False]), [])
        duplicates = md.validate_typed_default(booleans, [True, True])
        self.assertTrue(duplicates)
        self.assertIn("重复", duplicates[0].message)

    def test_set_member_types(self) -> None:
        integers = {"type": "bounded_set", "itemType": "integer", "maxCount": 4}
        self.assertTrue(md.validate_typed_default(integers, [True]))
        booleans = {"type": "bounded_set", "itemType": "bool", "maxCount": 4}
        self.assertTrue(md.validate_typed_default(booleans, [1]))
        enums = {"type": "bounded_set", "itemType": "enum", "maxCount": 4,
                 "enumValues": ["红桃", " 梅,花 "]}
        self.assertEqual(md.validate_typed_default(enums, ["红桃", " 梅,花 "]), [],
                         "枚举成员保原字符串（含空格/逗号）")
        self.assertTrue(md.validate_typed_default(enums, ["黑桃"]))

    def test_ref_kinds(self) -> None:
        self.assertEqual(md.validate_typed_default(
            {"type": "ref", "refKind": "match"}, "self"), [])
        self.assertTrue(md.validate_typed_default(
            {"type": "ref", "refKind": "match"}, "c"),
            "match 只接受 self，不接受包内 materialId")
        for read_only in ("player", "region", "flow", "card", "location", "real_state"):
            with self.subTest(kind=read_only):
                problems = md.validate_typed_default(
                    {"type": "ref", "refKind": read_only}, "anything")
                self.assertTrue(problems)
                self.assertIn("只读", problems[0].message)

    def test_derived_is_read_only(self) -> None:
        problems = md.validate_typed_default({"type": "derived"}, 1)
        self.assertTrue(problems)


class TypedChangeTests(unittest.TestCase):
    def test_bool_false_is_a_real_value(self) -> None:
        """默认 false 不得读成缺键。"""
        package = _package()
        result = _add(package, "c", md.FieldChange("add", "enabled", "bool",
                                                   typed_value=False))
        self.assertTrue(result.ok, result.diagnostics)
        attributes = _attrs(result.package)
        self.assertIn("enabled", attributes)
        self.assertIs(attributes["enabled"]["default"], False)
        self.assertNotIsInstance(attributes["enabled"]["default"], int) \
            if False else None
        self.assertIs(type(attributes["enabled"]["default"]), bool)

    def test_string_false_rejected(self) -> None:
        result = _add(_package(), "c", md.FieldChange("add", "enabled", "bool",
                                                      typed_value="false"))
        self.assertFalse(result.ok)
        self.assertIn("true/false", result.diagnostics[0].message)

    def test_integer_set(self) -> None:
        result = _add(_package(), "c", md.FieldChange(
            "add", "nums", "bounded_set", typed_value=[0, 2],
            declaration_patch={"itemType": "integer", "maxCount": 3}))
        self.assertTrue(result.ok, result.diagnostics)
        attributes = _attrs(result.package)
        self.assertEqual(attributes["nums"]["default"], [0, 2])
        self.assertEqual(attributes["nums"]["maxCount"], 3)
        self.assertEqual(attributes["nums"]["itemType"], "integer")

    def test_bool_set_with_false(self) -> None:
        result = _add(_package(), "c", md.FieldChange(
            "add", "flags", "bounded_set", typed_value=[False, True],
            declaration_patch={"itemType": "bool", "maxCount": 2}))
        self.assertTrue(result.ok, result.diagnostics)
        defaults = _attrs(result.package)["flags"]["default"]
        self.assertEqual(defaults, [False, True])
        self.assertIs(type(defaults[0]), bool)

    def test_enum_set_keeps_original_strings(self) -> None:
        result = _add(_package(), "c", md.FieldChange(
            "add", "suits", "bounded_set", typed_value=[" 梅,花 ", "红桃"],
            declaration_patch={"itemType": "enum", "maxCount": 4,
                               "enumValues": [" 梅,花 ", "红桃"]}))
        self.assertTrue(result.ok, result.diagnostics)
        attributes = _attrs(result.package)["suits"]
        self.assertEqual(attributes["default"], [" 梅,花 ", "红桃"])
        self.assertEqual(attributes["enumValues"], [" 梅,花 ", "红桃"])

    def test_match_ref_self(self) -> None:
        result = _add(_package(), "c", md.FieldChange(
            "add", "target", "ref", typed_value="self",
            declaration_patch={"refKind": "match"}))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(_attrs(result.package)["target"],
                         {"type": "ref", "refKind": "match", "default": "self"})

    def test_match_ref_rejects_material_id(self) -> None:
        result = _add(_package(), "c", md.FieldChange(
            "add", "target", "ref", typed_value="c",
            declaration_patch={"refKind": "match"}))
        self.assertFalse(result.ok)

    def test_match_ref_set_collection(self) -> None:
        result = _add(_package(), "c", md.FieldChange(
            "add", "targets", "bounded_set", typed_value=["self"],
            declaration_patch={"itemType": "ref", "refKind": "match",
                               "maxCount": 2}))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(_attrs(result.package)["targets"]["default"], ["self"])

    def test_empty_collection_differs_from_missing(self) -> None:
        result = _add(_package(), "c", md.FieldChange(
            "add", "nums", "bounded_set", typed_value=[],
            declaration_patch={"itemType": "integer", "maxCount": 3}))
        self.assertTrue(result.ok, result.diagnostics)
        attributes = _attrs(result.package)
        self.assertIn("nums", attributes)
        self.assertEqual(attributes["nums"]["default"], [])

    def test_duplicate_members_rejected(self) -> None:
        result = _add(_package(), "c", md.FieldChange(
            "add", "nums", "bounded_set", typed_value=[1, 1],
            declaration_patch={"itemType": "integer", "maxCount": 3}))
        self.assertFalse(result.ok)
        self.assertIn("重复", result.diagnostics[0].message)

    def test_over_capacity_rejected(self) -> None:
        result = _add(_package(), "c", md.FieldChange(
            "add", "nums", "bounded_set", typed_value=[1, 2, 3],
            declaration_patch={"itemType": "integer", "maxCount": 2}))
        self.assertFalse(result.ok)
        self.assertIn("maxCount", result.diagnostics[0].message)

    def test_capacity_zero_with_members_rejected(self) -> None:
        package = _add(_package(), "c", md.FieldChange(
            "add", "nums", "bounded_set", typed_value=[1],
            declaration_patch={"itemType": "integer", "maxCount": 1})).package
        narrowed = md.apply_card_field_changes(package, "c", [
            md.FieldChange("set", "nums", "bounded_set", typed_value=[1],
                           declaration_patch={"maxCount": 0})])
        self.assertFalse(narrowed.ok, "容量收紧到 0 但仍有成员必须拒")

    def test_narrow_to_zero_then_empty(self) -> None:
        package = _add(_package(), "c", md.FieldChange(
            "add", "nums", "bounded_set", typed_value=[1],
            declaration_patch={"itemType": "integer", "maxCount": 1})).package
        emptied = md.apply_card_field_changes(package, "c", [
            md.FieldChange("set", "nums", "bounded_set", typed_value=[])])
        self.assertTrue(emptied.ok, emptied.diagnostics)
        narrowed = md.apply_card_field_changes(emptied.package, "c", [
            md.FieldChange("set", "nums", "bounded_set", typed_value=[],
                           declaration_patch={"maxCount": 0})])
        self.assertTrue(narrowed.ok, narrowed.diagnostics)
        self.assertEqual(_attrs(narrowed.package)["nums"]["maxCount"], 0)

    def test_set_keeps_other_metadata(self) -> None:
        package = _add(_package(), "c", md.FieldChange(
            "add", "enabled", "bool", typed_value=True)).package
        attributes = _attrs(package)
        attributes["enabled"]["label"] = "启用"
        attributes["enabled"]["x-author"] = "保留"
        result = md.apply_card_field_changes(package, "c", [
            md.FieldChange("set", "enabled", "bool", typed_value=False)])
        self.assertTrue(result.ok, result.diagnostics)
        updated = _attrs(result.package)["enabled"]
        self.assertIs(updated["default"], False)
        self.assertEqual(updated["label"], "启用")
        self.assertEqual(updated["x-author"], "保留")

    def test_remove_typed_field(self) -> None:
        package = _add(_package(), "c", md.FieldChange(
            "add", "enabled", "bool", typed_value=True)).package
        result = md.apply_card_field_changes(package, "c", [
            md.FieldChange("remove", "enabled")])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertNotIn("enabled", _attrs(result.package))

    def test_ground_truth_failures_are_atomic(self) -> None:
        package = _add(_package(), "c", md.FieldChange(
            "add", "enabled", "bool", typed_value=True)).package
        before = json.dumps(package, sort_keys=True)
        bad = md.apply_card_field_changes(package, "c", [
            md.FieldChange("set", "enabled", "bool", typed_value="yes"),
            md.FieldChange("add", "nums", "bounded_set", typed_value=[1, 1],
                           declaration_patch={"itemType": "integer", "maxCount": 2})])
        self.assertFalse(bad.ok)
        self.assertEqual(json.dumps(package, sort_keys=True), before,
                         "整批失败不得改动原包")


class ReadOnlyTypedTests(unittest.TestCase):
    """只读门：derived / 其余 refKind / 显式 null / 未知类型。"""

    def _with(self, declaration: dict) -> dict:
        package = _package()
        _attrs(package)["field"] = declaration
        return package

    def test_derived_cannot_be_edited(self) -> None:
        package = self._with({"type": "derived", "source": "cost*2"})
        for change in (md.FieldChange("set", "field", "integer", integer_text="5"),
                       md.FieldChange("remove", "field")):
            with self.subTest(op=change.operation):
                self.assertFalse(md.apply_card_field_changes(
                    package, "c", [change]).ok)

    def test_source_derived_cannot_be_edited(self) -> None:
        package = self._with({"type": "integer", "source": "derived",
                              "derive": {"nodes": [], "result": "x"}})
        result = md.apply_card_field_changes(package, "c", [
            md.FieldChange("set", "field", "integer", integer_text="1")])
        self.assertFalse(result.ok)
        self.assertIn("只读", result.diagnostics[0].message)

    def test_other_ref_kinds_are_read_only(self) -> None:
        for kind in ("player", "region", "flow", "card", "location", "real_state"):
            with self.subTest(kind=kind):
                package = self._with({"type": "ref", "refKind": kind,
                                      "default": None})
                result = md.apply_card_field_changes(package, "c", [
                    md.FieldChange("set", "field", "ref", typed_value="self",
                                   declaration_patch={"refKind": "match"})])
                self.assertFalse(result.ok)

    def test_other_ref_kind_cannot_be_removed(self) -> None:
        for kind in ("player", "region", "flow", "card"):
            with self.subTest(kind=kind):
                package = self._with({"type": "ref", "refKind": kind, "default": None})
                self.assertFalse(md.apply_card_field_changes(
                    package, "c", [md.FieldChange("remove", "field")]).ok)

    def test_null_default_is_read_only(self) -> None:
        package = self._with({"type": "ref", "refKind": "match",
                              "nullable": True, "default": None})
        result = md.apply_card_field_changes(package, "c", [
            md.FieldChange("set", "field", "ref", typed_value="self")])
        self.assertFalse(result.ok)
        self.assertIn("null", result.diagnostics[0].message)

    def test_unknown_type_is_read_only(self) -> None:
        package = self._with({"type": "mystery"})
        self.assertFalse(md.apply_card_field_changes(
            package, "c", [md.FieldChange("remove", "field")]).ok)

    def test_other_cards_untouched(self) -> None:
        package = _package()
        package = md.add_card_material(package, "other").package
        result = md.apply_card_field_changes(package, "c", [
            md.FieldChange("add", "enabled", "bool", typed_value=True)])
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(_attrs(result.package, "other"), {},
                         "只改目标卡，别的卡保持")


if __name__ == "__main__":
    unittest.main()
