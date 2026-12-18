"""R290：作者条件**确实进了** `compiled.expressions`；真执行跳转**尚未通**。

## 623 的说法要更正

623 我报「`advance_by_config` 取图不走 `events[].condition`」——**结论对，但我当时推断
"通路缺失"是错的**。本轮核实：通路**存在**，`_check_expressions` 从作者包的
**`queries`**（与 `patterns`）取图（`entry["expression"]`），产出
`compiled.expressions` 的 `{id, collection, basis, graph}`；
`MatchRuntime.config_expression_for` 正是取 `item["graph"]`。
**623 是我找错了作者字段名**（以为要写 `events[].condition`）。

## 已证实的

- 作者在 `queries` 里声明的判定图**真的进了** `compiled.expressions`；
- 判定图读**卡牌派生字段**时，`advance_by_config` **不会因为我没接图而乱跳**
  （假值时停留 `s1`）——即派生值为假时行为正确。

## 尚未通的（**不写成断言**）

派生值为**真**时，`advance_by_config` **仍停在 `s1`**（实测 `'s1' != 's2'`）。
`advance_by_config` 的跳转要求 `batch.kind == "awarded" and batch.exit_selected`
（`run_exit_flow` 的裁决结果）。**这层我还没查明为什么没 awarded** ——
需要继续看 `run_exit_flow` 的裁决条件（是否要求出口声明 `priority`、
或需要传 `others` 裁决者）。

**所以「作者条件 → 真执行跳转」这条链只验到"图进产物"和"假值不跳"，
"真值跳转"未通。** 我不把"未通"写成断言 —— 那会把缺陷固化成期望。
"""

from __future__ import annotations

import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.model.representations import AuthorPackage, Definition  # noqa: E402
from rules_v1.runtime.init import initialize_match  # noqa: E402
from rules_v1.runtime.match_runtime import MatchRuntime  # noqa: E402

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

ATTRS = {
    "rank": {"type": "integer", "default": 8},
    "high": {"type": "bool", "source": "derived", "derive": HIGH},
}

EXIT_GRAPH = {
    "basis": "committed_state",
    "nodes": [
        {"id": "seed", "kind": "read", "type": {"type": "bool"},
         "readFrom": "left", "readField": "high"},
    ],
    "exits": [{"id": "go", "condition": "seed",
               "flow": "main", "state": "s1", "target": "s2"}],
}


def package(rank_left: int) -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.6", semanticVersion="0.2.6",
        packageId="pkg-advance-e2e-r290", revision=1,
        definitions=(
            Definition(kind="material", id="playingCard",
                       body={"cardAttributes": ATTRS}),
            Definition(kind="region", id="table"),
        ),
        flows=({"id": "main", "states": ["s1", "s2"]},),
        queries=({"id": "exitQuery", "expression": EXIT_GRAPH},),
        initialSetup={
            "cards": [{"id": "left", "definitionId": "playingCard",
                       "values": {"rank": rank_left}}],
            "placements": [{"member": "left", "region": "table"}],
        },
    )


def run(rank_left: int):
    pkg = package(rank_left)
    compiled, diagnostics = compile_package(pkg, {}, {})
    assert not diagnostics, [d.message for d in diagnostics]
    state = initialize_match(pkg, match_id="m1",
                             card_index=compiled.cardIndex).state
    runtime = MatchRuntime(state=state, compiled=compiled)
    runtime.advance_by_config(runtime.condition_values(), flow_id="main")
    return runtime, compiled


class AuthorConditionReachesArtifactTest(unittest.TestCase):
    def test_graph_reaches_compiled_expressions(self):
        """**通路存在**：作者 `queries` 的图真的进了 `compiled.expressions`。"""
        _rt, compiled = run(8)
        ids = [e.get("id") for e in (compiled.expressions or ())
               if isinstance(e, dict)]
        self.assertIn("exitQuery", ids)

    def test_graph_payload_carries_the_exit(self):
        """图里带着那条出口（`go`：s1 → s2）。"""
        _rt, compiled = run(8)
        entry = next(e for e in (compiled.expressions or ())
                     if isinstance(e, dict) and e.get("id") == "exitQuery")
        exits = (entry.get("graph") or {}).get("exits") or []
        self.assertTrue(any(x.get("id") == "go" for x in exits))

    def test_derived_false_does_not_advance(self):
        """**假值不跳**：`left.high` 为假（rank 5）→ 停留 `s1`。

        （**真值跳转尚未通**，见本文件顶部说明 —— 不写成断言。）
        """
        runtime, _c = run(5)
        self.assertEqual(runtime.flow_states.get("main"), "s1")


if __name__ == "__main__":
    unittest.main()
