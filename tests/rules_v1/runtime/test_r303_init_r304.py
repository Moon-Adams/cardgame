"""R303 / R304：修 C 255 报的**两个缺陷**。

## C 255 原文

> 「DS627—636。普通推进已按本局派生牌值正确选出口。卡牌集合覆盖、玩家目标及位置覆盖的
> 基本形状已验；**开局仍丢位置**，**非可空引用仍误收 null**。」

## 缺陷一：非可空引用仍误收 null（R303）

实例覆盖的 `ref` 分支原来**无条件**接受 `None`（只看 `value is None` 就存下来），
**从不看 `nullable`** —— 于是没写 `nullable: true` 的引用也能被覆盖成 null。

## 缺陷二：开局仍丢位置（R304）

`initialize_card_values` 里有一句 `if isinstance(value, (Mapping, tuple)): continue`。
`refKind: "location"` 的合法值正是**复合键** `{mapId, locationId}` —— 一个 `Mapping` ——
**于是位置初值在开局时被静默丢掉**（实测 `cardValues` 里根本没有该字段）。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import AuthorPackage, Definition  # noqa: E402
from rules_v1.runtime.init import initialize_match  # noqa: E402

SPOT = {"type": "ref", "refKind": "location",
        "default": {"mapId": "m1", "locationId": "a1"}, "nullable": True}
OWN = {"type": "ref", "refKind": "player", "default": "p1"}


def build(attrs, values=None) -> AuthorPackage:
    card = {"id": "left", "definitionId": "playingCard"}
    if values is not None:
        card["values"] = values
    return AuthorPackage(
        schemaVersion="0.2.6", semanticVersion="0.2.6",
        packageId="pkg-r303", revision=1,
        definitions=(
            Definition(kind="material", id="playingCard",
                       body={"cardAttributes": attrs}),
            Definition(kind="region", id="table"),
            Definition(kind="player", id="p1"),
        ),
        flows=({"id": "main", "states": ["s1"]},),
        initialSetup={
            "cards": [card],
            "placements": [{"member": "left", "region": "table"}],
        },
    )


def messages(diagnostics):
    return " ".join(d.message for d in diagnostics)


class NonNullableRefRejectsNullTest(unittest.TestCase):
    """**R303 / C 255**：非可空引用不能收 null。"""

    def test_non_nullable_ref_override_to_null_rejected(self):
        pkg = build({"own": OWN}, {"own": None})
        _c, diagnostics = compile_package(pkg, {}, {})
        self.assertIn("非可空", messages(diagnostics),
                      "非可空引用收 null 没被拒")

    def test_nullable_ref_override_to_null_ok(self):
        attrs = {"own": {"type": "ref", "refKind": "player",
                         "default": "p1", "nullable": True}}
        pkg = build(attrs, {"own": None})
        _c, diagnostics = compile_package(pkg, {}, {})
        self.assertEqual([d.message for d in diagnostics], [],
                         f"可空引用的 null 覆盖被误拒：{messages(diagnostics)}")


class LocationInitialValueKeptTest(unittest.TestCase):
    """**R304 / C 255**：开局不能丢位置。"""

    def test_location_default_survives_initialization(self):
        pkg = build({"spot": SPOT})
        compiled, diagnostics = compile_package(pkg, {}, {})
        self.assertEqual([d.message for d in diagnostics], [])
        state = initialize_match(pkg, match_id="m1",
                                 card_index=compiled.cardIndex).state
        fields = state.cardValues.get("left") or {}
        self.assertIn("spot", fields, f"开局丢了位置：{fields}")
        self.assertEqual(fields["spot"],
                         {"mapId": "m1", "locationId": "a1"})

    def test_location_override_survives_initialization(self):
        pkg = build({"spot": SPOT},
                    {"spot": {"mapId": "m2", "locationId": "b7"}})
        compiled, diagnostics = compile_package(pkg, {}, {})
        self.assertEqual([d.message for d in diagnostics], [])
        state = initialize_match(pkg, match_id="m1",
                                 card_index=compiled.cardIndex).state
        fields = state.cardValues.get("left") or {}
        self.assertEqual(fields.get("spot"),
                         {"mapId": "m2", "locationId": "b7"},
                         f"位置覆盖没进初值：{fields}")

    def test_composite_value_is_a_copy_not_shared(self):
        """初值里的复合键应当是**拷贝** —— 改它不该影响编译产物。"""
        pkg = build({"spot": SPOT})
        compiled, _d = compile_package(pkg, {}, {})
        state = initialize_match(pkg, match_id="m1",
                                 card_index=compiled.cardIndex).state
        got = state.cardValues["left"]["spot"]
        got["locationId"] = "MUTATED"
        again = initialize_match(pkg, match_id="m2",
                                 card_index=compiled.cardIndex).state
        self.assertEqual(again.cardValues["left"]["spot"]["locationId"], "a1",
                         "初值与产物共享了同一个对象")


if __name__ == "__main__":
    unittest.main()
