"""R277 / C 249 工单第 3 条：**字段级**依赖环（first→second→first）。

工单原话：「从每个 `self.readField` 建立**定义内**的字段依赖，检查
**first→second→first**，报告**完整字段路径**」。

605 只做了**节点级**环（同一字段的节点图内）。**字段级**环是另一回事：
字段 A 的 derive 读字段 B，字段 B 的 derive 又读字段 A —— 两个字段互相依赖，
求值永远算不出来。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import AuthorPackage, Definition  # noqa: E402


def derive_reading(field_name: str) -> dict:
    """一个只读 `field_name` 的派生图（正式形状）。"""
    return {
        "nodes": [
            {"id": "r", "kind": "read", "type": {"type": "integer"},
             "readFrom": "self", "readField": field_name},
        ],
        "result": "r",
    }


def build(attrs) -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.6", semanticVersion="0.2.6",
        packageId="pkg-fieldcycle-r277", revision=1,
        definitions=(
            Definition(kind="material", id="playingCard",
                       body={"cardAttributes": attrs}),
            Definition(kind="region", id="table"),
        ),
        flows=({"id": "main", "states": ["s1"]},),
        initialSetup={"cards": [{"id": "left", "definitionId": "playingCard"}],
                      "placements": [{"member": "left", "region": "table"}]},
    )


def messages(diagnostics):
    return " ".join(d.message for d in diagnostics)


class FieldLevelCycleTest(unittest.TestCase):
    def test_two_fields_cycle_rejected(self):
        """**核心**：first 读 second、second 读 first → 报字段级环。"""
        attrs = {
            "first": {"type": "integer", "source": "derived",
                      "derive": derive_reading("second")},
            "second": {"type": "integer", "source": "derived",
                       "derive": derive_reading("first")},
        }
        _c, diagnostics = compile_package(build(attrs), {}, {})
        joined = messages(diagnostics)
        self.assertIn("字段级", joined, f"两字段互相依赖没被报：{joined}")
        self.assertIn("first", joined)
        self.assertIn("second", joined)

    def test_self_field_cycle_rejected(self):
        """字段读自己也算环。"""
        attrs = {"loop": {"type": "integer", "source": "derived",
                          "derive": derive_reading("loop")}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        self.assertIn("字段级", messages(diagnostics))

    def test_three_field_cycle_rejected(self):
        attrs = {
            "a": {"type": "integer", "source": "derived",
                  "derive": derive_reading("b")},
            "b": {"type": "integer", "source": "derived",
                  "derive": derive_reading("c")},
            "c": {"type": "integer", "source": "derived",
                  "derive": derive_reading("a")},
        }
        _c, diagnostics = compile_package(build(attrs), {}, {})
        self.assertIn("字段级", messages(diagnostics))

    def test_acyclic_field_chain_ok(self):
        """**正例**：base（实例）→ first（派生）→ second（派生）不构成环。"""
        attrs = {
            "base": {"type": "integer", "default": 5},
            "first": {"type": "integer", "source": "derived",
                      "derive": derive_reading("base")},
            "second": {"type": "integer", "source": "derived",
                       "derive": derive_reading("first")},
        }
        _c, diagnostics = compile_package(build(attrs), {}, {})
        self.assertNotIn("字段级", messages(diagnostics))

    def test_reading_a_non_derived_field_is_not_a_cycle(self):
        """读一个普通实例字段不是环。"""
        attrs = {
            "rank": {"type": "integer", "default": 8},
            "calc": {"type": "integer", "source": "derived",
                     "derive": derive_reading("rank")},
        }
        _c, diagnostics = compile_package(build(attrs), {}, {})
        self.assertNotIn("字段级", messages(diagnostics))


if __name__ == "__main__":
    unittest.main()
