"""EC-NEXT-07 07-2 完成门：同一新工具在 0.2.0 被拒、0.2.1 可识别。

设计（next07-design.md 07-2）完成门原文：
「**同一新工具在 0.2.0 被拒、0.2.1 接齐后通过**，旧工具仍按原版本校验。」

本批 0.2.1 的 `consecutive_numeric` 状态是 **declared**（运行端未接齐不标 implemented），
所以「通过」指的是**目录能识别该工具**（不再报 unknown tool），
而"未接齐"仍由既有 declared 诊断表达——两条要分别断言，不能混成"已可用"。
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "python"))

from rules_v1.model import expression as expression_model   # noqa: E402
from rules_v1.model.expression import (                     # noqa: E402
    from_dict,
    load_tools,
    validate,
)


def graph_with(tool: str, params: list[str]):
    """最小图：整数集合常量 + step 常量 + 目标工具接出口。"""
    return from_dict({
        "basis": "committed_state",
        "nodes": [
            {"id": "values", "kind": "constant",
             "type": {"type": "bounded_set", "itemType": "integer"},
             "literal": {"type": "bounded_set", "value": [3, 4, 5]}},
            {"id": "step", "kind": "constant", "type": {"type": "integer"},
             "literal": {"type": "integer", "value": 1}},
            {"id": "n", "kind": "tool", "type": {"type": "bool"}, "tool": tool,
             "args": [{"param": p, "from": f} for p, f in zip(params,
                                                             ["values", "step"])]},
        ],
        "exits": [{"id": "e", "flow": "main", "state": "s1",
                   "condition": "n", "target": "s2"}],
    })


class CatalogVersionTest(unittest.TestCase):
    """目录按版本分离。"""

    def test_default_tools_is_0_2_0(self) -> None:
        self.assertNotIn("consecutive_numeric", expression_model.TOOLS)
        self.assertEqual(len(expression_model.TOOLS), 19)

    def test_0_2_1_has_new_tool(self) -> None:
        tools = load_tools("0.2.1")
        self.assertIn("consecutive_numeric", tools)
        self.assertEqual(tools["consecutive_numeric"]["params"], ("values", "step"))
        self.assertEqual(tools["consecutive_numeric"]["result"], "bool")

    def test_0_2_1_keeps_old_tools_unchanged(self) -> None:
        old = load_tools("0.2.0")
        new = load_tools("0.2.1")
        for name, meta in old.items():
            self.assertEqual(new[name], meta, f"{name} 在 0.2.1 不应变化")

    def test_unknown_version_raises(self) -> None:
        for bad in ("9.9.9", "0.3.0", ""):
            with self.subTest(version=bad):
                with self.assertRaises(ValueError):
                    load_tools(bad)

    def test_load_tools_does_not_mutate_global(self) -> None:
        before = dict(expression_model.TOOLS)
        load_tools("0.2.1")
        self.assertEqual(expression_model.TOOLS, before,
                         "load_tools 不得改动全局 TOOLS")


class SameToolAcrossVersionsTest(unittest.TestCase):
    """完成门：同一新工具 0.2.0 被拒 / 0.2.1 识别。"""

    def test_0_2_0_rejects_new_tool_as_unknown(self) -> None:
        """0.2.0 目录里没有该工具 → 明确 unknown tool。"""
        graph = graph_with("consecutive_numeric", ["values", "step"])
        problems = validate(graph, tools=load_tools("0.2.0"))
        self.assertTrue(any("unknown tool: consecutive_numeric" in p for p in problems),
                        f"0.2.0 应报 unknown tool，实际 {problems}")

    def test_0_2_1_accepts_new_tool_as_implemented(self) -> None:
        """0.2.1 已是 implemented：既不报 unknown，也不报未接线。"""
        graph = graph_with("consecutive_numeric", ["values", "step"])
        problems = validate(graph, tools=load_tools("0.2.1"))
        self.assertFalse(any("unknown tool" in p for p in problems),
                         f"0.2.1 不应报 unknown tool，实际 {problems}")
        self.assertFalse(
            any("declared but not wired" in p for p in problems),
            f"0.2.1 已 implemented，不应报未接线，实际 {problems}")
        self.assertEqual(problems, [], f"0.2.1 合法图应无诊断，实际 {problems}")

    def test_0_2_1_enforces_param_count(self) -> None:
        """两参必填：少给参数要报数量不符。"""
        graph = graph_with("consecutive_numeric", ["values"])
        problems = validate(graph, tools=load_tools("0.2.1"))
        self.assertTrue(any("expects 2 args, got 1" in p for p in problems),
                        f"应报参数个数，实际 {problems}")

    def test_old_consecutive_unchanged_in_both_versions(self) -> None:
        """旧 consecutive 在两版都按原契约（3 参）。"""
        for version in ("0.2.0", "0.2.1"):
            with self.subTest(version=version):
                tools = load_tools(version)
                self.assertEqual(tools["consecutive"]["params"],
                                 ("values", "order", "step"))
                self.assertEqual(tools["consecutive"]["status"], "implemented")


class CatalogFilesTest(unittest.TestCase):
    """0.2.1 目录文件本身自洽，且 0.2.0 未被改动。"""

    def test_0_2_1_version_json(self) -> None:
        path = ROOT / "packages/contracts/schema/rules-v1/0.2.1/version.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["schemaVersion"], "0.2.1")
        self.assertEqual(payload["supersedes"], "0.2.0")
        self.assertFalse(payload["frozen"])

    def test_0_2_1_schema_ids_rewritten(self) -> None:
        base = ROOT / "packages/contracts/schema/rules-v1/0.2.1"
        for path in sorted(base.glob("*.schema.json")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("/0.2.0/", text,
                             f"{path.name} 不应残留 0.2.0 的 $id/$ref")

    def test_0_2_0_bytes_unchanged(self) -> None:
        """0.2.0 的 tool-catalog 仍是 19 个工具、无新工具。"""
        path = (ROOT / "packages/contracts/schema/rules-v1/0.2.0"
                / "tool-catalog.json")
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("consecutive_numeric", payload["tools"])
        self.assertEqual(len(payload["tools"]), 19)


if __name__ == "__main__":
    unittest.main()
