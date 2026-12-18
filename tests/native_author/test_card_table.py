"""N2 自定义制牌表：模型层测试（纯函数，不启窗口）。

覆盖细则第一步/第二步的接口与拒绝门：
- `parse_enum_field`：保原序/原字符串、不 trim/不去重、空成员与空默认值拒绝；
- `apply_card_field_changes`：add/set/remove 原子、类型变更不借 set、枚举缩域后默认必须仍在域、
  未触碰的 source/null/derived/扩展字段原样保留；
- `build_combinations`：笛卡尔积最后一列变化最快、稳定可见 ID、重复取值具名拒绝、不截断数量；
- `apply_card_rows`：新行 ID 与既有/本批重名整批拒、已有行原位更新不重建、失败原子。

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

from native_author import card_table as ct  # noqa: E402
from native_author import material_document as md  # noqa: E402


def _package_with_card(card_id: str = "c", cost: str = "3") -> dict:
    package = md.empty_material_package("table-pack")
    created = md.add_card_material(package, card_id)
    assert created.ok, created.diagnostics
    package = created.package
    field = md.add_integer_field(package, card_id, "cost", cost)
    assert field.ok, field.diagnostics
    return field.package


class ParseEnumTests(unittest.TestCase):
    def test_keeps_order_and_strings(self) -> None:
        declaration, problems = md.parse_enum_field(["红桃", "黑桃", " 带空格 "], "黑桃")
        self.assertEqual(problems, [])
        self.assertEqual(declaration["enumValues"], ["红桃", "黑桃", " 带空格 "],
                         "不 trim、不去重、保原序")
        self.assertEqual(declaration["default"], "黑桃")
        self.assertEqual(declaration["type"], "enum")

    def test_rejects_empty_members(self) -> None:
        _, problems = md.parse_enum_field([], "A")
        self.assertTrue(problems)
        self.assertIn("不能为空", problems[0].message)

    def test_rejects_empty_string_member(self) -> None:
        _, problems = md.parse_enum_field(["A", ""], "A")
        self.assertTrue(problems)
        self.assertIn("空字符串", problems[0].message)

    def test_rejects_duplicates_without_dedupe(self) -> None:
        _, problems = md.parse_enum_field(["A", "A"], "A")
        self.assertTrue(problems)
        self.assertIn("重复", problems[0].message)

    def test_rejects_missing_default(self) -> None:
        _, problems = md.parse_enum_field(["A"], "")
        self.assertTrue(problems)
        self.assertIn("不会自动选首项", problems[0].message)

    def test_rejects_default_outside(self) -> None:
        _, problems = md.parse_enum_field(["A", "B"], "C")
        self.assertTrue(problems)
        self.assertIn("不在成员", problems[0].message)


class FieldChangeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.package = _package_with_card()

    def test_add_integer_and_enum(self) -> None:
        result = md.apply_card_field_changes(self.package, "c", [
            md.FieldChange("add", "rank", "integer", integer_text="13"),
            md.FieldChange("add", "suit", "enum",
                           enum_values=("红桃", "黑桃"), enum_value="红桃"),
        ])
        self.assertTrue(result.ok, result.diagnostics)
        attributes = result.package["materials"][0]["body"]["cardAttributes"]
        self.assertEqual(attributes["rank"], {"type": "integer", "default": 13})
        self.assertEqual(attributes["suit"]["enumValues"], ["红桃", "黑桃"])

    def test_set_preserves_other_metadata(self) -> None:
        package = json.loads(json.dumps(self.package))
        package["materials"][0]["body"]["cardAttributes"]["cost"]["source"] = "模板"
        result = md.apply_card_field_changes(package, "c", [
            md.FieldChange("set", "cost", "integer", integer_text="0"),
        ])
        self.assertTrue(result.ok, result.diagnostics)
        declaration = result.package["materials"][0]["body"]["cardAttributes"]["cost"]
        self.assertEqual(declaration["default"], 0, "0 是合法整数")
        self.assertEqual(declaration["source"], "模板", "其它元数据必须保留")

    def test_rejects_duplicate_add(self) -> None:
        result = md.apply_card_field_changes(self.package, "c", [
            md.FieldChange("add", "cost", "integer", integer_text="1"),
        ])
        self.assertFalse(result.ok)
        self.assertIn("已存在", result.diagnostics[0].message)

    def test_rejects_set_on_missing(self) -> None:
        result = md.apply_card_field_changes(self.package, "c", [
            md.FieldChange("set", "nope", "integer", integer_text="1"),
        ])
        self.assertFalse(result.ok)
        self.assertIn("不存在", result.diagnostics[0].message)

    def test_type_change_not_via_set(self) -> None:
        result = md.apply_card_field_changes(self.package, "c", [
            md.FieldChange("set", "cost", "enum", enum_values=("A",), enum_value="A"),
        ])
        self.assertFalse(result.ok)
        self.assertIn("类型", result.diagnostics[0].message)

    def test_remove_is_explicit_not_null(self) -> None:
        added = md.apply_card_field_changes(self.package, "c", [
            md.FieldChange("add", "rank", "integer", integer_text="5"),
        ])
        removed = md.apply_card_field_changes(added.package, "c", [
            md.FieldChange("remove", "rank"),
        ])
        self.assertTrue(removed.ok, removed.diagnostics)
        attributes = removed.package["materials"][0]["body"]["cardAttributes"]
        self.assertNotIn("rank", attributes, "删除必须是缺键，不能写 null")

    def test_remove_missing_rejected(self) -> None:
        result = md.apply_card_field_changes(self.package, "c", [
            md.FieldChange("remove", "nope"),
        ])
        self.assertFalse(result.ok)

    def test_duplicate_field_in_one_batch_rejected(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        result = md.apply_card_field_changes(self.package, "c", [
            md.FieldChange("add", "hp", "integer", integer_text="1"),
            md.FieldChange("add", "hp", "integer", integer_text="2"),
        ])
        self.assertFalse(result.ok)
        self.assertEqual(json.dumps(self.package, sort_keys=True), before, "失败不得改动原包")

    def test_atomic_batch(self) -> None:
        """一个坏变更 → 整批不采用。"""
        before = json.dumps(self.package, sort_keys=True)
        result = md.apply_card_field_changes(self.package, "c", [
            md.FieldChange("add", "good", "integer", integer_text="1"),
            md.FieldChange("add", "bad", "integer", integer_text="true"),
        ])
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertEqual(json.dumps(self.package, sort_keys=True), before)

    def test_enum_narrow_keeps_default_in_domain(self) -> None:
        added = md.apply_card_field_changes(self.package, "c", [
            md.FieldChange("add", "suit", "enum",
                           enum_values=("红桃", "黑桃"), enum_value="红桃"),
        ])
        # 缩域到只剩黑桃：默认值红桃不在域 → 必须拒（不替作者换首项）
        narrowed = md.apply_card_field_changes(added.package, "c", [
            md.FieldChange("set", "suit", "enum", enum_values=("黑桃",), enum_value="黑桃"),
        ])
        self.assertTrue(narrowed.ok, narrowed.diagnostics)
        # 但若作者想把默认留在原值而域里没有它，必须报错
        bad = md.apply_card_field_changes(added.package, "c", [
            md.FieldChange("set", "suit", "enum", enum_values=("梅花",), enum_value="红桃"),
        ])
        self.assertFalse(bad.ok)
        self.assertIn("不在成员", bad.diagnostics[0].message)

    def test_keeps_untouched_unknown_and_null(self) -> None:
        package = json.loads(json.dumps(self.package))
        body = package["materials"][0]["body"]
        body["x-note"] = "保留"
        body["cardAttributes"]["home"] = {
            "type": "ref", "refKind": "location", "nullable": True, "default": None}
        result = md.apply_card_field_changes(package, "c", [
            md.FieldChange("add", "rank", "integer", integer_text="2"),
        ])
        self.assertTrue(result.ok, result.diagnostics)
        result_body = result.package["materials"][0]["body"]
        self.assertEqual(result_body["x-note"], "保留")
        self.assertEqual(result_body["cardAttributes"]["home"]["default"], None)
        self.assertTrue(result_body["cardAttributes"]["home"]["nullable"])


class CombinationTests(unittest.TestCase):
    def test_cartesian_last_column_fastest(self) -> None:
        fields = [ct.ColumnSpec("a", "enum", ("x", "y")),
                  ct.ColumnSpec("n", "integer")]
        draft = ct.build_combinations(fields, [["x", "y"], ["1", "2", "3"]], "r", 1)
        self.assertTrue(draft.ok, draft.diagnostics)
        self.assertEqual(draft.total, 6)
        self.assertEqual([one.row_id for one in draft.rows],
                         ["r1", "r2", "r3", "r4", "r5", "r6"])
        # 最后一列（n）变化最快
        self.assertEqual([one.values["n"] for one in draft.rows[:3]], ["1", "2", "3"])
        self.assertEqual(draft.rows[0].values["a"], draft.rows[2].values["a"])

    def test_52_is_not_a_constant(self) -> None:
        """52 只是验例：同样的接口能生成任意有限数量。"""
        fields = [ct.ColumnSpec("suit", "enum", ("黑桃", "红桃", "梅花", "方片")),
                  ct.ColumnSpec("rank", "integer")]
        draft = ct.build_combinations(fields, [["黑桃", "红桃", "梅花", "方片"],
                                              [str(i) for i in range(1, 14)]], "card_", 1)
        self.assertEqual(draft.total, 52)
        small = ct.build_combinations(
            [ct.ColumnSpec("element", "enum", ("火", "水")),
             ct.ColumnSpec("power", "integer")], [["火", "水"], ["10", "20"]], "spell_", 1)
        self.assertEqual(small.total, 4, "非扑克小批同一条代码路径")

    def test_rejects_duplicate_values(self) -> None:
        draft = ct.build_combinations([ct.ColumnSpec("s", "enum", ("红桃",))],
                                      [["红桃", "红桃"]], "x", 1)
        self.assertFalse(draft.ok)
        self.assertIn("重复取值", draft.diagnostics[0].message)

    def test_rejects_bad_prefix_and_start(self) -> None:
        fields = [ct.ColumnSpec("s", "enum", ("A",))]
        self.assertFalse(ct.build_combinations(fields, [["A"]], "", 1).ok)
        self.assertFalse(ct.build_combinations(fields, [["A"]], "x", -1).ok)

    def test_rejects_empty_value_list(self) -> None:
        draft = ct.build_combinations([ct.ColumnSpec("s", "enum", ("A",))], [[]], "x", 1)
        self.assertFalse(draft.ok)

    def test_rejects_mismatched_lengths(self) -> None:
        draft = ct.build_combinations([ct.ColumnSpec("s", "enum", ("A",))],
                                      [["A"], ["B"]], "x", 1)
        self.assertFalse(draft.ok)


class ApplyRowsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.package = _package_with_card("keep")

    def test_new_rows_appended_in_draft_order(self) -> None:
        rows = [ct.DraftRow("b", ct.ROW_NEW,
                            [md.FieldChange("add", "cost", "integer", integer_text="1")]),
                ct.DraftRow("a", ct.ROW_NEW,
                            [md.FieldChange("add", "cost", "integer", integer_text="2")])]
        result = ct.apply_card_rows(self.package, rows)
        self.assertTrue(result.ok, result.diagnostics)
        ids = [str(one["id"]) for one in result.package["materials"]]
        self.assertEqual(ids, ["keep", "b", "a"], "新行按草稿顺序尾追加")

    def test_duplicate_with_existing_rejected_batchwise(self) -> None:
        rows = [ct.DraftRow("keep", ct.ROW_NEW,
                            [md.FieldChange("add", "x", "integer", integer_text="1")])]
        result = ct.apply_card_rows(self.package, rows)
        self.assertFalse(result.ok)
        self.assertIn("重名", result.diagnostics[0].message)

    def test_duplicate_within_batch_rejected(self) -> None:
        rows = [ct.DraftRow("n1", ct.ROW_NEW, []), ct.DraftRow("n1", ct.ROW_NEW, [])]
        result = ct.apply_card_rows(self.package, rows)
        self.assertFalse(result.ok)

    def test_existing_row_updates_in_place(self) -> None:
        rows = [ct.DraftRow("keep", ct.ROW_EXISTING,
                            [md.FieldChange("set", "cost", "integer", integer_text="9")])]
        result = ct.apply_card_rows(self.package, rows)
        self.assertTrue(result.ok, result.diagnostics)
        ids = [str(one["id"]) for one in result.package["materials"]]
        self.assertEqual(ids, ["keep"], "已有行原位更新，不新增")
        self.assertEqual(result.package["materials"][0]["body"]
                         ["cardAttributes"]["cost"]["default"], 9)

    def test_existing_row_missing_definition(self) -> None:
        rows = [ct.DraftRow("ghost", ct.ROW_EXISTING, [])]
        result = ct.apply_card_rows(self.package, rows)
        self.assertFalse(result.ok)

    def test_failure_is_atomic(self) -> None:
        before = json.dumps(self.package, sort_keys=True)
        rows = [ct.DraftRow("ok_row", ct.ROW_NEW,
                            [md.FieldChange("add", "cost", "integer", integer_text="1")]),
                ct.DraftRow("bad_row", ct.ROW_NEW,
                            [md.FieldChange("add", "cost", "integer", integer_text="")])]
        result = ct.apply_card_rows(self.package, rows)
        self.assertFalse(result.ok)
        self.assertEqual(json.dumps(self.package, sort_keys=True), before, "整批不采用")

    def test_keeps_assets_and_unknown_body(self) -> None:
        package = json.loads(json.dumps(self.package))
        package["materials"][0]["body"]["x-keep"] = "v"
        # 真实素材必须 assets 与 files **成对**且摘要一致（正式校验器会核，不能只造一半）
        import base64
        import hashlib
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==")
        digest = "sha256:" + hashlib.sha256(png).hexdigest()
        package["files"] = [{"packagePath": "assets/a1.png", "mediaType": "image/png",
                             "contentDigest": digest,
                             "dataBase64": base64.b64encode(png).decode("ascii")}]
        package["assets"] = [{"assetId": "a1", "packagePath": "assets/a1.png",
                              "mediaType": "image/png", "contentDigest": digest}]
        rows = [ct.DraftRow("new_one", ct.ROW_NEW,
                            [md.FieldChange("add", "cost", "integer", integer_text="1")])]
        result = ct.apply_card_rows(package, rows)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["materials"][0]["body"]["x-keep"], "v")
        self.assertEqual(len(result.package["assets"]), 1, "素材不被重建")

    def test_empty_rows_is_noop(self) -> None:
        result = ct.apply_card_rows(self.package, [])
        self.assertTrue(result.ok)
        self.assertEqual(result.package, self.package)


if __name__ == "__main__":
    unittest.main()
