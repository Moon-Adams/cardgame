"""R286 / C 249 工单第 4 条：「对**默认、实例覆盖**和集合引用成员**复用**按 kind 解析」。

R278/R280 只核了字段声明的 `default`，**实例覆盖（`initialSetup.cards[].values`）
完全没核** —— 而且 `ref` 的覆盖值（字符串或 `null`）之前一路落进
「必须是整数」分支被**误拒**。

本轮按同一种子表核覆盖值：`card` 查 `initialSetup.cards`、`flow` 查 `flows`、
对象类 kind 查 `ids_by_kind`；**建不出表的 kind（match/player/location）不核**。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import AuthorPackage, Definition  # noqa: E402


def build(attrs, values_by_card) -> AuthorPackage:
    cards = []
    for cid, vals in values_by_card.items():
        one = {"id": cid, "definitionId": "playingCard"}
        if vals is not None:
            one["values"] = vals
        cards.append(one)
    return AuthorPackage(
        schemaVersion="0.2.6", semanticVersion="0.2.6",
        packageId="pkg-override-ref-r286", revision=1,
        definitions=(
            Definition(kind="material", id="playingCard",
                       body={"cardAttributes": attrs}),
            Definition(kind="region", id="table"),
            Definition(kind="real_state", id="token"),
        ),
        flows=({"id": "main", "states": ["s1"]},),
        initialSetup={
            "cards": cards,
            "placements": [{"member": c["id"], "region": "table"}
                           for c in cards],
        },
    )


REF_CARD = {"partner": {"type": "ref", "refKind": "card",
                        "default": "left", "nullable": True}}


def messages(diagnostics):
    return " ".join(d.message for d in diagnostics)


class OverrideRefTest(unittest.TestCase):
    def test_valid_override_to_existing_card_ok(self):
        """覆盖成真实存在的卡 → 通过。"""
        _c, diagnostics = compile_package(
            build(REF_CARD, {"left": None, "right": {"partner": "left"}}),
            {}, {})
        self.assertEqual([d.message for d in diagnostics], [])

    def test_override_to_missing_card_rejected(self):
        """**新覆盖**：覆盖成不存在的卡 → 拒（之前**完全不核**）。"""
        _c, diagnostics = compile_package(
            build(REF_CARD, {"left": None, "right": {"partner": "ghost"}}),
            {}, {})
        joined = messages(diagnostics)
        self.assertIn("指向的对象不存在", joined, f"悬空覆盖没被拒：{joined}")
        self.assertIn("ghost", joined)

    def test_null_override_accepted(self):
        """`null` 覆盖（**可空**引用）要能通过 —— 之前会被"必须是整数"误拒。

        **R303 / C 255 补充**：C 255 报「**非可空引用仍误收 null**」。
        本用例的 `REF_CARD` **确实**声明了 `nullable`，所以它这是**正确**路径；
        "非可空也收 null" 那个缺陷由 `test_r303_init_r304.py` 单独钉住。
        """
        _c, diagnostics = compile_package(
            build(REF_CARD, {"left": None, "right": {"partner": None}}),
            {}, {})
        self.assertEqual([d.message for d in diagnostics], [],
                         f"可空引用的 null 覆盖被误拒：{messages(diagnostics)}")

    def test_non_string_override_rejected_with_clear_message(self):
        """覆盖成整数 → 明确说"必须是对象 id 字符串或 null"，不是"必须是整数"。"""
        _c, diagnostics = compile_package(
            build(REF_CARD, {"left": None, "right": {"partner": 7}}), {}, {})
        joined = messages(diagnostics)
        self.assertIn("必须是对象 id 字符串或 null", joined)

    def test_real_state_override_not_checked(self):
        # **R299**：`initialize_match` **只把 region / player 当宿主**，
        # `real_state` 它不认 —— 所以按工单「与已声明宿主对应」的口径，
        # `real_state` 的覆盖**也不核**（没有表可查）。
        attrs = {"tok": {"type": "ref", "refKind": "real_state",
                         "default": "token", "nullable": True}}
        _c, diagnostics = compile_package(
            build(attrs, {"left": None, "right": {"tok": "table"}}), {}, {})
        self.assertNotIn("指向的对象不存在", messages(diagnostics))

    def test_unbuilt_kind_override_not_checked(self):
        """`player` 建不出表 —— 覆盖也不核、不误拒。"""
        attrs = {"seat": {"type": "ref", "refKind": "match",
                          "default": None, "nullable": True}}
        _c, diagnostics = compile_package(
            build(attrs, {"left": None, "right": {"seat": "p1"}}), {}, {})
        self.assertNotIn("指向的对象不存在", messages(diagnostics))


if __name__ == "__main__":
    unittest.main()
