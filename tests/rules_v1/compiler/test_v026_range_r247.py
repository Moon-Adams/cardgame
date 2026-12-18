"""R247 / 89 第 4 项：`integerMin` / `integerMax` 校验。

契约第 1 条要求「**按字段声明检验上下界顺序**」，
第 2 条要求「结果必须可达、**类型和值域符合声明**」。

之前 `integerMin`/`integerMax` 只是"允许出现"、**完全没校验** ——
声明 `integerMin: 10, default: 1` 能一路编译通过，那是错的。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import AuthorPackage, Definition  # noqa: E402


def build(attributes, cards=None, version="0.2.6") -> AuthorPackage:
    return AuthorPackage(
        schemaVersion=version, semanticVersion=version,
        packageId="pkg-range-r247", revision=1,
        definitions=(
            Definition(kind="material", id="playingCard",
                       body={"cardAttributes": attributes}),
            Definition(kind="region", id="table"),
        ),
        flows=({"id": "main", "states": ["s1"]},),
        initialSetup={
            "cards": cards if cards is not None else [
                {"id": "left", "definitionId": "playingCard"},
            ],
            "placements": [{"member": "left", "region": "table"}],
        },
    )


def messages(diagnostics):
    return " ".join(d.message for d in diagnostics)


class IntegerRangeTest(unittest.TestCase):
    def test_valid_range_recorded(self):
        attrs = {"rank": {"type": "integer", "default": 5,
                          "integerMin": 1, "integerMax": 13}}
        compiled, diagnostics = compile_package(build(attrs), {}, {})
        self.assertEqual(diagnostics, [], f"合法范围被拒：{diagnostics}")
        declared = compiled.cardIndex["definitions"]["playingCard"]["rank"]
        self.assertEqual(declared["integerMin"], 1)
        self.assertEqual(declared["integerMax"], 13)

    def test_reversed_bounds_rejected(self):
        """**契约原句**：检验上下界顺序。"""
        attrs = {"rank": {"type": "integer", "default": 5,
                          "integerMin": 13, "integerMax": 1}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        joined = messages(diagnostics)
        self.assertIn("上下界顺序颠倒", joined, f"没拒绝颠倒范围：{joined}")

    def test_default_below_min_rejected(self):
        attrs = {"rank": {"type": "integer", "default": 1,
                          "integerMin": 10}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        joined = messages(diagnostics)
        self.assertIn("不在声明范围", joined, f"没拒绝 default 越界：{joined}")

    def test_default_above_max_rejected(self):
        attrs = {"rank": {"type": "integer", "default": 99,
                          "integerMax": 13}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        joined = messages(diagnostics)
        self.assertIn("不在声明范围", joined, f"没拒绝 default 越界：{joined}")

    def test_min_not_integer_rejected(self):
        attrs = {"rank": {"type": "integer", "default": 5,
                          "integerMin": "1"}}
        _c, diagnostics = compile_package(build(attrs), {}, {})
        joined = messages(diagnostics)
        self.assertIn("integerMin 必须是整数", joined,
                      f"没拒绝非整数 min：{joined}")

    def test_override_outside_range_rejected(self):
        """覆盖值也要落在声明范围内。"""
        attrs = {"rank": {"type": "integer", "default": 5,
                          "integerMin": 1, "integerMax": 13}}
        cards = [{"id": "left", "definitionId": "playingCard",
                  "values": {"rank": 99}}]
        _c, diagnostics = compile_package(build(attrs, cards), {}, {})
        joined = messages(diagnostics)
        self.assertIn("不在声明范围", joined,
                      f"没拒绝越界覆盖：{joined}")

    def test_override_inside_range_ok(self):
        attrs = {"rank": {"type": "integer", "default": 5,
                          "integerMin": 1, "integerMax": 13}}
        cards = [{"id": "left", "definitionId": "playingCard",
                  "values": {"rank": 13}}]
        _c, diagnostics = compile_package(build(attrs, cards), {}, {})
        self.assertEqual(diagnostics, [], f"边界值 13 该允许：{diagnostics}")

    def test_025_has_no_range_keys(self):
        """0.2.5 不能声明范围（旧严格语义不变）。"""
        attrs = {"rank": {"type": "integer", "default": 5,
                          "integerMin": 1}}
        _c, diagnostics = compile_package(build(attrs, version="0.2.5"),
                                          {}, {})
        joined = messages(diagnostics)
        self.assertIn("integerMin", joined,
                      f"0.2.5 没拒绝 integerMin：{joined}")


if __name__ == "__main__":
    unittest.main()
