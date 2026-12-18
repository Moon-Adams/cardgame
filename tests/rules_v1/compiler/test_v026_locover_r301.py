"""R301：`location` 的**实例覆盖**也按复合键形状校验（§4-d 的对称缺口）。

632 我给 `location` 的**字段默认值**做了复合键校验，但**实例覆盖**
（`initialSetup.cards[].values`）没做 —— 而 R286 的通用 `ref` 覆盖分支写的是
"**必须是对象 id 字符串或 null**"（那是给单 id 的 ref 用的）。

**实测到的后果（本轮发现的真缺陷）**：`location` 的实例覆盖**根本没法用** ——
- 写**正确的复合键** `{mapId, locationId}` → 被那句"必须是对象 id 字符串"**误拒**；
- 写**裸字符串** → 反而**通过**（形状全错）。

本轮把 `location` 从那段里分出来，按 §4-d 同一套形状校验。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import AuthorPackage, Definition  # noqa: E402

ATTRS = {"spot": {"type": "ref", "refKind": "location",
                  "default": {"mapId": "board", "locationId": "a1"},
                  "nullable": True}}


def build(override) -> AuthorPackage:
    card = {"id": "left", "definitionId": "playingCard"}
    if override is not None:
        card["values"] = {"spot": override}
    return AuthorPackage(
        schemaVersion="0.2.6", semanticVersion="0.2.6",
        packageId="pkg-locover-r301", revision=1,
        definitions=(
            Definition(kind="material", id="playingCard",
                       body={"cardAttributes": ATTRS}),
            Definition(kind="region", id="table"),
        ),
        flows=({"id": "main", "states": ["s1"]},),
        initialSetup={
            "cards": [card],
            "placements": [{"member": "left", "region": "table"}],
        },
    )


def messages(diagnostics):
    return " ".join(d.message for d in diagnostics)


class LocationOverrideTest(unittest.TestCase):
    def test_composite_override_passes(self):
        """**修好之后**：正确的复合键覆盖 → 通过（之前被误拒）。"""
        _c, diagnostics = compile_package(
            build({"mapId": "board", "locationId": "b2"}), {}, {})
        self.assertEqual([d.message for d in diagnostics], [],
                         f"合法复合键覆盖被误拒：{messages(diagnostics)}")

    def test_bare_string_override_rejected(self):
        """**裸字符串**覆盖 → 拒（之前反而通过，形状全错）。"""
        _c, diagnostics = compile_package(build("a1"), {}, {})
        joined = messages(diagnostics)
        self.assertIn("复合键", joined, f"裸字符串覆盖没被拒：{joined}")

    def test_missing_location_id_rejected(self):
        _c, diagnostics = compile_package(build({"mapId": "board"}), {}, {})
        self.assertIn("复合键", messages(diagnostics))

    def test_empty_parts_rejected(self):
        _c, diagnostics = compile_package(
            build({"mapId": "", "locationId": "a1"}), {}, {})
        self.assertIn("复合键", messages(diagnostics))

    def test_null_override_still_ok(self):
        _c, diagnostics = compile_package(build(None), {}, {})
        self.assertEqual([d.message for d in diagnostics], [])


if __name__ == "__main__":
    unittest.main()
