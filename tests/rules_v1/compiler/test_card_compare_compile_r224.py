"""R224 / PLAN 89：**正式比点文件**能编译 —— `readFrom` 可以指向**卡牌实例 id**。

C 224 原文：「正式比点文件编译仍拒绝 left、right」。
根因：`_check_expressions` 的读取校验只认**定义 id**，而比点图里的
`readFrom` 指向的是**实例 id**（`initialSetup.cards` 里的 `left`/`right`）。

本测试用**与作者文件同形**的包（0.2.5 + material 定义 + 两个实例 + 比点查询）
真跑 `compile_package`，断言：能编译、`cardIndex` 的 `initialValues` 是**完整开局值**、
`readPlans` 带上 `instanceId`。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import (  # noqa: E402
    AuthorPackage, Definition, export_compiled)


def build(doc: dict) -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.5",
        semanticVersion="0.2.5",
        packageId="pkg-cmp",
        revision=1,
        definitions=tuple(
            Definition(kind=str(one.get("kind", "") or ""),
                       id=str(one.get("id", "") or ""),
                       body=one.get("body"))
            for one in (doc.get("definitions") or ())
        ),
        flows=tuple(doc.get("flows") or ()),
        events=tuple(doc.get("events") or ()),
        queries=tuple(doc.get("queries") or ()),
        patterns=tuple(doc.get("patterns") or ()),
        initialSetup=doc.get("initialSetup"),
    )


def compare_doc(right_rank: int | None = None) -> dict:
    """一份**正式比点包**：两个卡牌实例 + `left.rank > right.rank` 查询。"""
    cards = [{"id": "left", "definitionId": "playingCard", "values": {"rank": 8}}]
    right: dict = {"id": "right", "definitionId": "playingCard"}
    if right_rank is not None:
        right["values"] = {"rank": right_rank}
    cards.append(right)
    return {
        "schemaVersion": "0.2.5",
        "semanticVersion": "0.2.5",
        "packageId": "pkg-cmp",
        "definitions": [
            {"kind": "material", "id": "playingCard",
             "body": {"cardAttributes": {
                 "rank": {"type": "integer", "default": 5},
             }}},
            {"kind": "region", "id": "table"},
        ],
        "flows": [{"id": "main", "states": ["s1"]}],
        "initialSetup": {"cards": cards},
        "queries": [{
            "id": "cmpLeft",
            # `readFrom` 指向**实例 id**（不是定义 id）
            "expression": {
                "basis": "committed_state",
                "nodes": [
                    {"id": "l", "kind": "read", "type": {"type": "integer"},
                     "readFrom": "left", "readField": "rank"},
                    {"id": "r", "kind": "read", "type": {"type": "integer"},
                     "readFrom": "right", "readField": "rank"},
                    {"id": "c", "kind": "tool", "type": {"type": "bool"},
                     "tool": "gt",
                     "args": [{"param": "a", "from": "l"},
                              {"param": "b", "from": "r"}]},
                ],
                "exits": [],
            },
        }],
    }


def codes(diagnostics) -> list[str]:
    return [getattr(one, "code", "") for one in diagnostics]


class OfficialCompareFileTest(unittest.TestCase):
    def test_compare_file_compiles(self):
        """**核心**：readFrom 指向实例 id 的比点包必须能编译。"""
        compiled, diagnostics = compile_package(
            build(compare_doc()), {}, {})
        self.assertIsNotNone(
            compiled,
            "正式比点文件被拒：" + str([d.message for d in diagnostics])[:400])

    def test_initial_values_are_complete(self):
        """`initialValues` 是**完整开局值**（默认 5 叠加覆盖），不是只有覆盖。"""
        compiled, diagnostics = compile_package(
            build(compare_doc()), {}, {})
        self.assertIsNotNone(compiled, codes(diagnostics)[:3])
        index = export_compiled(compiled)["cardIndex"]
        self.assertEqual(index["instances"]["left"]["initialValues"],
                         {"rank": 8})
        # right 没写覆盖 → **完整开局值是默认 5**
        self.assertEqual(index["instances"]["right"]["initialValues"],
                         {"rank": 5})

    def test_override_nine_reaches_the_index(self):
        compiled, _ = compile_package(build(compare_doc(9)), {}, {})
        self.assertIsNotNone(compiled)
        index = export_compiled(compiled)["cardIndex"]
        self.assertEqual(index["instances"]["right"]["initialValues"],
                         {"rank": 9})

    def test_explicit_zero_is_kept_in_initial_values(self):
        compiled, _ = compile_package(build(compare_doc(0)), {}, {})
        self.assertIsNotNone(compiled)
        index = export_compiled(compiled)["cardIndex"]
        self.assertEqual(index["instances"]["right"]["initialValues"],
                         {"rank": 0})

    def test_read_plan_records_instance_id(self):
        compiled, _ = compile_package(build(compare_doc()), {}, {})
        self.assertIsNotNone(compiled)
        plans = export_compiled(compiled)["readPlans"]
        hits = [one for one in plans if one.get("instanceId") == "left"]
        self.assertTrue(hits, f"readPlans 该带 instanceId：{plans}")

    def test_read_from_undeclared_instance_field_is_rejected(self):
        """实例**没有**声明的字段仍然要被拒（不能因为认了实例就什么都放过）。"""
        doc = compare_doc()
        doc["queries"][0]["expression"]["nodes"][0]["readField"] = "suit"
        compiled, diagnostics = compile_package(build(doc), {}, {})
        self.assertIsNone(compiled)
        self.assertIn("COMPILE-006", codes(diagnostics))
        self.assertIn("未声明字段",
                      " ".join(one.message for one in diagnostics))

    def test_read_from_unknown_instance_is_rejected(self):
        doc = compare_doc()
        doc["queries"][0]["expression"]["nodes"][0]["readFrom"] = "nobody"
        compiled, diagnostics = compile_package(build(doc), {}, {})
        self.assertIsNone(compiled)
        self.assertIn("COMPILE-007", codes(diagnostics))


if __name__ == "__main__":
    unittest.main()
