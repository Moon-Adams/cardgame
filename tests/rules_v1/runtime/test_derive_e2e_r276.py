"""R276 / C 250：「**当前产物缺派生图**」—— 端到端读派生值。

工单原话：「编译保留 `derive.nodes/result`」「以正式例验两张 rank 为 8/5、
派生 high 为真/假」。

607 试过把 `derive` 直接塞进产物，结果 `TypeError: unhashable type: 'dict'`
（产物在别处被当可哈希值处理）。**本轮改成 JSON 字符串 `deriveJson`** ——
完全不可变、可哈希、可序列化；读取端 `card_field` 再 `json.loads` 还原。

本测试走**完整链路**：作者包 → `compile_package` → 产物带 `deriveJson` →
`initialize_match` → `card_field` 求值 → 得到真/假。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import (  # noqa: E402
    AuthorPackage, Definition, export_compiled)
from rules_v1.runtime.init import card_field, initialize_match  # noqa: E402

# high = rank > 5（正式形状：type 是 ValueTypeDecl、literal 是 TypedValue）
HIGH = {
    "nodes": [
        {"id": "r", "kind": "read", "type": {"type": "integer"},
         "readFrom": "self", "readField": "rank"},
        {"id": "five", "kind": "constant", "type": {"type": "integer"},
         "literal": {"type": "integer", "value": 5}},
        {"id": "h", "kind": "tool", "type": {"type": "bool"}, "tool": "gt",
         "args": [{"param": "a", "from": "r"},
                  {"param": "b", "from": "five"}]},
    ],
    "result": "h",
}


def package() -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.6", semanticVersion="0.2.6",
        packageId="pkg-derive-e2e-r276", revision=1,
        definitions=(
            Definition(kind="material", id="playingCard",
                       body={"cardAttributes": {
                           "rank": {"type": "integer", "default": 8},
                           "high": {"type": "bool", "source": "derived",
                                    "derive": HIGH}}}),
            Definition(kind="region", id="table"),
        ),
        flows=({"id": "main", "states": ["s1"]},),
        initialSetup={
            "cards": [{"id": "left", "definitionId": "playingCard",
                       "values": {"rank": 8}},
                      {"id": "right", "definitionId": "playingCard",
                       "values": {"rank": 5}}],
            "placements": [{"member": "left", "region": "table"},
                           {"member": "right", "region": "table"}],
        },
    )


class DerivedEndToEndTest(unittest.TestCase):
    def _setup(self):
        pkg = package()
        compiled, diagnostics = compile_package(pkg, {}, {})
        self.assertEqual([d.message for d in diagnostics], [])
        state = initialize_match(pkg, match_id="m1",
                                 card_index=compiled.cardIndex).state
        return compiled, state

    def test_artifact_keeps_derive_json(self):
        """**C 250 第 1 条**：产物必须保留派生图。"""
        compiled, _ = self._setup()
        decl = compiled.cardIndex["definitions"]["playingCard"]["high"]
        self.assertIn("deriveJson", decl)
        self.assertIsInstance(decl["deriveJson"], str)
        self.assertIn("nodes", decl["deriveJson"])

    def test_export_uses_derive_object_not_derive_json(self):
        """**R285 / C 252 起**：导出对外只给 `derive` 对象，**不出现 `deriveJson`**
        （工单原话「验导出的 high（**包括不出现 `deriveJson`**）」）。

        产物内部仍用 `deriveJson`（不可变、可哈希）承载节点图；导出时转换。
        **这不是放宽测试预期** —— 被检查的导出形状本身按 C 252 明确了。
        """
        compiled, _ = self._setup()
        payload = export_compiled(compiled)
        decl = payload["cardIndex"]["definitions"]["playingCard"]["high"]
        self.assertNotIn("deriveJson", decl, "导出里不该出现 deriveJson")
        self.assertIn("derive", decl, "导出里应有 derive 对象")
        self.assertIn("nodes", decl["derive"])
        self.assertEqual(decl["derive"]["result"], "h")

    def test_official_example_rank8_true(self):
        """**工单正式例**：rank 8 → high 真。"""
        compiled, state = self._setup()
        got = card_field(state, "left", "high",
                         compiled.cardIndex["definitions"],
                         card_index=compiled.cardIndex)
        self.assertIs(got, True)

    def test_official_example_rank5_false(self):
        """**工单正式例**：rank 5 → high 假。"""
        compiled, state = self._setup()
        got = card_field(state, "right", "high",
                         compiled.cardIndex["definitions"],
                         card_index=compiled.cardIndex)
        self.assertIs(got, False)

    def test_ranks_still_readable_end_to_end(self):
        compiled, state = self._setup()
        defs = compiled.cardIndex["definitions"]
        self.assertEqual(card_field(state, "left", "rank", defs,
                                    card_index=compiled.cardIndex), 8)
        self.assertEqual(card_field(state, "right", "rank", defs,
                                    card_index=compiled.cardIndex), 5)


if __name__ == "__main__":
    unittest.main()
