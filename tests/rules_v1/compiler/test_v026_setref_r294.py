"""R294 / C 249 工单 §4-a：`bounded_set` + `itemType: "ref"` 的**集合引用成员**。

工单原话：「对**默认、实例覆盖**和**集合引用成员**复用按 kind 解析」。

之前编译器**明确拒** `itemType: "ref"`（诊断写"ref 元素尚未接"）。本轮：
- 放行 `itemType: "ref"`，但**要求字段带合法 `refKind`**
  （`CardField` 本来就有 `refKind`，是**字段级**的）；
- **集合的默认成员**按同一张 kind 表核目标存在性（`card` → `initialSetup.cards`、
  `flow` → `flows`、对象类 kind → `definitions` 的 kind）；
- 建不出表的 kind（`match`/`player`/`location`）**不核**（与 R280 口径一致）。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import AuthorPackage, Definition  # noqa: E402


def build(attrs) -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.6", semanticVersion="0.2.6",
        packageId="pkg-setref-r294", revision=1,
        definitions=(
            Definition(kind="material", id="playingCard",
                       body={"cardAttributes": attrs}),
            Definition(kind="region", id="table"),
            Definition(kind="region", id="sideboard"),
        ),
        flows=({"id": "main", "states": ["s1"]},),
        initialSetup={
            "cards": [{"id": "left", "definitionId": "playingCard"},
                      {"id": "right", "definitionId": "playingCard"}],
            "placements": [{"member": "left", "region": "table"},
                           {"member": "right", "region": "table"}],
        },
    )


def messages(diagnostics):
    return " ".join(d.message for d in diagnostics)


class SetRefMembersTest(unittest.TestCase):
    def test_ref_items_with_valid_targets_pass(self):
        """集合里放**真实存在**的卡 id → 通过（之前被"ref 元素尚未接"拒）。"""
        attrs = {"links": {"type": "bounded_set", "itemType": "ref",
                           "refKind": "card", "maxCount": 3,
                           "default": ["left", "right"]}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        self.assertEqual([d.message for d in diagnostics], [],
                         f"合法集合引用被误拒：{messages(diagnostics)}")

    def test_ref_items_with_ghost_target_rejected(self):
        """集合里放**不存在**的 id → 拒，并列出可用 id。"""
        attrs = {"links": {"type": "bounded_set", "itemType": "ref",
                           "refKind": "card", "maxCount": 3,
                           "default": ["left", "ghost"]}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        joined = messages(diagnostics)
        self.assertIn("ghost", joined, f"悬空集合引用没被拒：{joined}")
        self.assertIn("不存在", joined)

    def test_ref_items_use_the_declared_kind_table(self):
        """`refKind: "region"` 用它自己的表：卡 id 不算。"""
        attrs = {"places": {"type": "bounded_set", "itemType": "ref",
                            "refKind": "region", "maxCount": 2,
                            "default": ["left"]}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        self.assertIn("不存在", messages(diagnostics))

    def test_region_ref_items_with_real_regions_pass(self):
        attrs = {"places": {"type": "bounded_set", "itemType": "ref",
                            "refKind": "region", "maxCount": 2,
                            "default": ["table", "sideboard"]}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        self.assertEqual([d.message for d in diagnostics], [])

    def test_empty_default_is_fine(self):
        attrs = {"links": {"type": "bounded_set", "itemType": "ref",
                           "refKind": "card", "maxCount": 2, "default": []}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        self.assertEqual([d.message for d in diagnostics], [])

    def test_unbuilt_kind_members_not_checked(self):
        """`player` 建不出表 → 成员不核、不误拒。"""
        attrs = {"seats": {"type": "bounded_set", "itemType": "ref",
                           "refKind": "match", "maxCount": 2,
                           "default": ["p1"]}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        self.assertNotIn("不存在", messages(diagnostics))


if __name__ == "__main__":
    unittest.main()
