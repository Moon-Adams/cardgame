"""R257 / C 244 工单第 3 条：`derive` 的**类型**校验。

C 原句：「核**结果节点、类型**、依赖环，诊断带字段路径」。

588 只核了结构、可达与 neverDeclared，**类型完全没核** —— 于是
把一个 `boolean` 节点派生给 `integer` 字段、或字面量 `"abc"` 声明成 `integer`，
都能通过。本轮核两条：

① **结果节点的 `type` 必须与字段声明类型一致**；
② **字面量节点的 `literal` 值必须与它自己声明的 `type` 一致**。

**依赖环仍未做**（见交接未做项）。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import AuthorPackage, Definition  # noqa: E402


def build(attributes) -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.6", semanticVersion="0.2.6",
        packageId="pkg-derivetype-r257", revision=1,
        definitions=(
            Definition(kind="material", id="playingCard",
                       body={"cardAttributes": attributes}),
            Definition(kind="region", id="table"),
        ),
        flows=({"id": "main", "states": ["s1"]},),
        initialSetup={
            "cards": [{"id": "left", "definitionId": "playingCard"}],
            "placements": [{"member": "left", "region": "table"}],
        },
    )


def messages(diagnostics):
    return " ".join(d.message for d in diagnostics)


def derive_of(field_type, node_type, literal=None):
    node = {"id": "n1", "kind": "literal", "type": node_type}
    if literal is not None:
        node["literal"] = literal
    return {"calc": {"type": field_type, "source": "derived",
                     "derive": {"nodes": [node], "result": "n1"}}}


class DeriveTypeTest(unittest.TestCase):
    def test_integer_into_integer_ok(self):
        _c, diagnostics = compile_package(
            build(derive_of("integer", "integer", 0)), {}, {})
        self.assertEqual(diagnostics, [], f"合法 integer 派生被拒：{diagnostics}")

    def test_boolean_into_bool_ok(self):
        _c, diagnostics = compile_package(
            build(derive_of("bool", "bool", True)), {}, {})
        self.assertEqual(diagnostics, [], f"合法 bool 派生被拒：{diagnostics}")

    def test_result_type_mismatch_rejected(self):
        """**① 结果节点类型与字段类型不符** —— C 点名要核。"""
        _c, diagnostics = compile_package(
            build(derive_of("integer", "bool", True)), {}, {})
        joined = messages(diagnostics)
        self.assertIn("与字段声明类型不符", joined,
                      f"没拒绝类型不符：{joined}")
        self.assertIn("integer", joined)
        self.assertIn("bool", joined)

    def test_string_into_integer_rejected(self):
        _c, diagnostics = compile_package(
            build(derive_of("integer", "enum", "abc")), {}, {})
        self.assertIn("与字段声明类型不符", messages(diagnostics))

    def test_literal_value_type_mismatch_rejected(self):
        """**② 字面量值与它自己声明的 type 不符**。"""
        _c, diagnostics = compile_package(
            build(derive_of("integer", "integer", "not-a-number")), {}, {})
        joined = messages(diagnostics)
        self.assertIn("literal 值为", joined,
                      f"没拒绝字面量类型不符：{joined}")

    def test_bool_literal_as_integer_rejected(self):
        """布尔不算整数（与 default/覆盖两侧纪律一致）。"""
        _c, diagnostics = compile_package(
            build(derive_of("integer", "integer", True)), {}, {})
        self.assertIn("literal 值为", messages(diagnostics))

    def test_enum_from_string_ok(self):
        attrs = {"suit": {"type": "enum", "enumValues": ["spade", "heart"],
                          "source": "derived",
                          "derive": {"nodes": [
                              {"id": "n1", "kind": "literal",
                               "type": "enum", "literal": "spade"}],
                              "result": "n1"}}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        self.assertEqual(diagnostics, [], f"合法 enum 派生被拒：{diagnostics}")


class FormalShapeTest(unittest.TestCase):
    """**R272 / C 249**：正式的 ExprNode.type 是 **ValueTypeDecl 对象**
    （形如 { + chr(34) + 	ype + chr(34) + :  + chr(34) + ool + chr(34) + }），
    literal 是 **TypedValue 对象**（{type, value}）。
    我 590 曾把它们当字符串比较（还用 oolean），导致**正式表达式被误拒**。
    """

    FORMAL = {
        "nodes": [
            {"id": "r", "kind": "read", "type": {"type": "integer"},
             "readFrom": "self", "readField": "rank"},
            {"id": "five", "kind": "constant", "type": {"type": "integer"},
             "literal": {"type": "integer", "value": 5}},
            {"id": "h", "kind": "tool", "type": {"type": "bool"},
             "tool": "gt",
             "args": [{"param": "a", "from": "r"},
                       {"param": "b", "from": "five"}]},
        ],
        "result": "h",
    }

    def test_formal_derived_expression_is_accepted(self):
        attrs = {"rank": {"type": "integer", "default": 8},
                 "high": {"type": "bool", "source": "derived",
                          "derive": self.FORMAL}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        self.assertEqual([d.message for d in diagnostics], [],
                         "正式派生表达式被误拒")

    def test_formal_result_type_mismatch_still_rejected(self):
        """正整数：正式形状下**类型不符仍要拒**。"""
        bad = dict(self.FORMAL)
        bad["nodes"] = list(self.FORMAL["nodes"])
        bad["nodes"][2] = dict(bad["nodes"][2], type={"type": "integer"})
        attrs = {"rank": {"type": "integer", "default": 8},
                 "high": {"type": "bool", "source": "derived",
                          "derive": bad}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        self.assertIn("与字段声明类型不符", messages(diagnostics))


if __name__ == "__main__":
    unittest.main()
