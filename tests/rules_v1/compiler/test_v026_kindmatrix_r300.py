"""R300：**把「哪些 `refKind` 有静态表、哪些没有」固定住**（防回退）。

这一批（628—634）反复收窄过 `_KIND_TABLE`，我希望能用一条测试把**最终口径**钉死，
免得将来又被"加个 kind 就有表"的直觉带回去。

## 最终口径（每条都有依据）

| `refKind` | 有静态表？ | 表来源 / 不核的理由 |
| --- | --- | --- |
| `card` | **有** | `initialSetup.cards[].id`（实例） |
| `flow` | **有** | 顶层 `flows[].id` —— 运行端 `MatchRuntime.flow_states` 的键就是它 |
| `region` | **有** | `definitions` 里 `kind == "region"` —— `initialize_match` 第 331 行认它 |
| `player` | **有** | `definitions` 里 `kind == "player"` —— `initialize_match` 第 333 行认它 |
| `real_state` | **无** | 虽在 `definitionKind` 里，但 `initialize_match` **不认**作宿主 |
| `map` / `pawn` / `site_piece` / `die` / `marker` / `resource` | **无** | **不是合法的 `Definition.kind`**（`definitionKind` 不含它们），作者包里没有声明位置 |
| `match` | **无** | 运行期身份，作者包里没有静态 id |
| `location` | **无（复合键）** | 用 `{mapId, locationId}` 复合形状，不是单个 id |

`map` 等六种要能核，**必须由 B 定义作者侧声明形状** —— 这是我反复确认过的结论。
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
        packageId="pkg-matrix-r300", revision=1,
        definitions=(
            Definition(kind="material", id="playingCard",
                       body={"cardAttributes": attrs}),
            Definition(kind="region", id="table"),
            Definition(kind="player", id="p1"),
        ),
        flows=({"id": "main", "states": ["s1"]},),
        initialSetup={
            "cards": [{"id": "left", "definitionId": "playingCard"}],
            "placements": [{"member": "left", "region": "table"}],
        },
    )


def messages(diagnostics):
    return " ".join(d.message for d in diagnostics)


def ghost(kind: str):
    attrs = {"x": {"type": "ref", "refKind": kind,
                   "default": "definitelyGhost", "nullable": True}}
    _c, diagnostics = compile_package(build(attrs), {}, {})
    return messages(diagnostics)


class KindTableMatrixTest(unittest.TestCase):
    # ---- 有静态表的四种：幽灵目标必须被拒 ----
    def test_card_has_table(self):
        self.assertIn("不存在", ghost("card"))

    def test_flow_has_table(self):
        self.assertIn("不存在", ghost("flow"))

    def test_region_has_table(self):
        self.assertIn("不存在", ghost("region"))

    def test_player_has_table(self):
        self.assertIn("不存在", ghost("player"))

    # ---- 没有静态表的：不核（不误拒） ----
    def test_real_state_has_no_table(self):
        self.assertNotIn("不存在", ghost("real_state"))

    def test_marker_has_no_table(self):
        self.assertNotIn("不存在", ghost("marker"))

    def test_map_has_no_table(self):
        self.assertNotIn("不存在", ghost("map"))

    def test_pawn_has_no_table(self):
        self.assertNotIn("不存在", ghost("pawn"))

    def test_match_has_no_table(self):
        self.assertNotIn("不存在", ghost("match"))

    def test_resource_has_no_table(self):
        self.assertNotIn("不存在", ghost("resource"))


if __name__ == "__main__":
    unittest.main()
