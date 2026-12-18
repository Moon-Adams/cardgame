"""R244 / 89 第 4 项：`fixed` 字段的**运行时读取**。

契约第 2 条：「**fixed 始终读取定义 default**」「`cardIndex.instances[].initialValues`
仅含实例字段」。

R243 只做到"fixed 不进初值表、不接受开局覆盖" —— 但那意味着**运行时读一张牌时
`fixed` 字段直接缺失**（`KeyError`）。本轮把「始终读定义 default」接上。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.runtime.init import initialize_match  # noqa: E402
from rules_v1.model.representations import AuthorPackage, Definition  # noqa: E402


def build(attributes, cards=None) -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.6", semanticVersion="0.2.6",
        packageId="pkg-fixed-r244", revision=1,
        definitions=(
            Definition(kind="material", id="playingCard",
                       body={"cardAttributes": attributes}),
            Definition(kind="region", id="table"),
        ),
        flows=({"id": "main", "states": ["s1"]},),
        initialSetup={
            "cards": cards if cards is not None else [
                {"id": "left", "definitionId": "playingCard"},
                {"id": "right", "definitionId": "playingCard"},
            ],
            "placements": [
                {"member": "left", "region": "table"},
                {"member": "right", "region": "table"},
            ],
        },
    )


ATTRS = {
    "rank": {"type": "integer", "default": 8},                        # instance
    "faces": {"type": "integer", "default": 6, "source": "fixed"},    # fixed
    "high": {"type": "bool", "default": True, "source": "fixed"},     # fixed bool
}


class FixedFieldRuntimeTest(unittest.TestCase):
    def _state(self, cards=None):
        package = build(ATTRS, cards)
        compiled, diagnostics = compile_package(package, {}, {})
        self.assertEqual(diagnostics, [], f"编译出诊断：{diagnostics}")
        return initialize_match(package, match_id="m1",
                                card_index=compiled.cardIndex).state

    def test_fixed_field_readable_at_runtime(self):
        """**契约原句**：fixed 始终读取定义 default —— 运行时必须读得到。"""
        state = self._state()
        self.assertEqual(state.cardValues["left"]["faces"], 6,
                         f"读到：{state.cardValues.get('left')}")

    def test_fixed_bool_readable_at_runtime(self):
        state = self._state()
        self.assertIs(state.cardValues["left"]["high"], True)

    def test_instance_override_does_not_change_fixed(self):
        """fixed 不受开局覆盖影响（覆盖已在编译期被拒；这里验值不被改）。"""
        state = self._state()
        self.assertEqual(state.cardValues["left"]["faces"], 6)
        self.assertEqual(state.cardValues["right"]["faces"], 6)

    def test_instance_field_still_overridable(self):
        cards = [
            {"id": "left", "definitionId": "playingCard",
             "values": {"rank": 8}},
            {"id": "right", "definitionId": "playingCard",
             "values": {"rank": 5}},
        ]
        state = self._state(cards)
        self.assertEqual(state.cardValues["left"]["rank"], 8)
        self.assertEqual(state.cardValues["right"]["rank"], 5)
        # fixed 两张都是 6
        self.assertEqual(state.cardValues["left"]["faces"], 6)
        self.assertEqual(state.cardValues["right"]["faces"], 6)

    def test_two_matches_do_not_share(self):
        package = build(ATTRS)
        compiled, _ = compile_package(package, {}, {})
        one = initialize_match(package, match_id="m1",
                               card_index=compiled.cardIndex).state
        two = initialize_match(package, match_id="m2",
                               card_index=compiled.cardIndex).state
        self.assertIsNot(one.cardValues, two.cardValues)
        self.assertEqual(one.cardValues["left"]["faces"], 6)
        self.assertEqual(two.cardValues["left"]["faces"], 6)


if __name__ == "__main__":
    unittest.main()
