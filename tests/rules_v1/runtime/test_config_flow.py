"""EC-04 第 3—4 条：配置驱动路径与 Flow 实例身份。"""
from __future__ import annotations

import json
import unittest

from rules_v1.compiler import compile_package
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.runtime.match_runtime import MatchRuntime

NODES = [
    {"id": "r", "kind": "read", "type": {"type": "integer"},
     "readFrom": "game", "readField": "pc"},
    {"id": "t", "kind": "constant", "type": {"type": "integer"},
     "literal": {"type": "integer", "value": 3}},
    {"id": "c", "kind": "tool", "type": {"type": "bool"}, "tool": "ge",
     "args": [{"param": "a", "from": "r"}, {"param": "b", "from": "t"}]},
]

VALUES = {"game": {"pc": 2}}


def author(threshold: int, *, exits=None) -> AuthorPackage:
    nodes = json.loads(json.dumps(NODES))
    nodes[1]["literal"]["value"] = threshold
    graph = {"basis": "committed_state", "nodes": nodes,
             "exits": exits or [{"id": "e1", "flow": "main", "state": "s1",
                                 "condition": "c", "target": "s2"}]}
    return AuthorPackage(
        schemaVersion="0.2.0", semanticVersion="0.2.0", packageId="p", revision=1,
        definitions=(Definition(kind="match", id="game", fields=("pc",)),),
        flows=({"id": "main", "states": ["s1", "s2", "s3"]},),
        queries=({"id": "q1", "expression": graph},),
    )


def runtime(threshold: int, *, exits=None) -> MatchRuntime:
    compiled, diags = compile_package(author(threshold, exits=exits), {}, {})
    assert not diags, [d.message for d in diags]
    return MatchRuntime(
        state=MatchState(match_id="m1", package_ref="pkg",
                         semantic_version="0.2.0", lifecycle="running"),
        compiled=compiled,
    )


class TestConfigDrivenExits(unittest.TestCase):
    """02 §7 的最小验收：阈值 3 停留，改 2 进入目标**新实例**。"""

    def test_threshold_not_reached_keeps_state_and_instance(self):
        rt = runtime(3)
        before_state, before_instance = rt.state_instance, rt.flow_instance("main")
        batch = rt.advance_by_config(VALUES)
        self.assertEqual(batch.kind, "held")
        self.assertEqual(rt.state_instance, before_state)
        self.assertEqual(rt.flow_instance("main"), before_instance)

    def test_threshold_reached_enters_target_with_new_instance(self):
        rt = runtime(2)
        before_instance = rt.flow_instance("main")
        batch = rt.advance_by_config(VALUES)
        self.assertEqual(batch.kind, "awarded")
        self.assertEqual(rt.state_instance, "s2")
        self.assertNotEqual(rt.flow_instance("main"), before_instance)

    def test_compiled_config_is_what_drives_the_transition(self):
        """同一份输入、只改阈值 3→2，行为随配置改变（不是硬编码）。"""
        self.assertEqual(runtime(3).advance_by_config(VALUES).kind, "held")
        self.assertEqual(runtime(2).advance_by_config(VALUES).kind, "awarded")

    def test_conflict_does_not_transition(self):
        exits = [
            {"id": "e1", "flow": "main", "state": "s1", "condition": "c", "target": "s2"},
            {"id": "e2", "flow": "main", "state": "s1", "condition": "c", "target": "s3"},
        ]
        rt = runtime(2, exits=exits)
        batch = rt.advance_by_config(VALUES)
        self.assertEqual(batch.kind, "paused")
        self.assertEqual(rt.state_instance, "s1")

    def test_broken_condition_is_rejected_at_compile_time(self):
        """悬空条件节点在**编译期**就拒绝，不会变成运行期的另一分支。

        运行期「任一出口出错则不选别的出口」由 test_exit_flow 覆盖。
        """
        exits = [
            {"id": "e1", "flow": "main", "state": "s1", "condition": "c", "target": "s2"},
            {"id": "e2", "flow": "main", "state": "s1", "condition": "missing",
             "target": "s3"},
        ]
        compiled, diags = compile_package(author(2, exits=exits), {}, {})
        self.assertIsNone(compiled)
        self.assertTrue(any("missing" in d.message for d in diags))


class TestFlowInstanceIdentity(unittest.TestCase):
    """02 §5：状态定义与实例身份分开；重入新实例，恢复保留原实例。"""

    def test_reentry_into_same_definition_is_a_new_instance(self):
        rt = runtime(2)
        first = rt.flow_instance("main")
        second = rt.enter_state("main", "s2")
        self.assertNotEqual(first, second)
        self.assertEqual(rt.flow_states["main"], "s2")

    def test_recovery_keeps_existing_instance(self):
        rt = runtime(2)
        original = rt.flow_instance("main")
        rt.enter_state("main", "s2")
        rt.restore_flow_state("main", "s2", original, sequence=2)
        self.assertEqual(rt.flow_instance("main"), original)

    def test_instance_identity_differs_from_state_definition(self):
        rt = runtime(2)
        rt.enter_state("main", "s2")
        self.assertEqual(rt.flow_states["main"], "s2")          # 状态定义
        self.assertTrue(rt.flow_instance("main").startswith("main#"))  # 实例身份

    def test_unknown_flow_is_rejected(self):
        rt = runtime(2)
        with self.assertRaises(Exception):
            rt.enter_state("nope", "s1")


class TestStaticL0Unchanged(unittest.TestCase):
    def test_flow_without_config_has_no_expression(self):
        legacy = AuthorPackage(
            schemaVersion="0.1.9", semanticVersion="0.1.9", packageId="legacy",
            revision=1,
            definitions=(Definition(kind="match", id="game", fields=("pc",)),),
            flows=({"id": "main", "states": ["s1", "s2"]},),
        )
        compiled, _ = compile_package(legacy, {}, {})
        rt = MatchRuntime(
            state=MatchState(match_id="m1", package_ref="pkg",
                             semantic_version="0.1.9", lifecycle="running"),
            compiled=compiled,
        )
        self.assertIsNone(rt.config_expression_for("main"))
        self.assertEqual(rt.state_instance, "s1")

class TestExitsScopedToCurrentState(unittest.TestCase):
    """02 §3：一次判定针对**同一个实状态实例与同一判定事项**。

    其他流程或其他状态的出口不参与本次判定，否则会造成虚假冲突或误跳转。
    """

    MULTI = [
        {"id": "e_s1", "flow": "main", "state": "s1", "condition": "c", "target": "s2"},
        {"id": "e_s2", "flow": "main", "state": "s2", "condition": "c", "target": "s3"},
    ]

    def _runtime(self) -> MatchRuntime:
        pkg = author(2, exits=self.MULTI)
        compiled, diags = compile_package(pkg, {}, {})
        assert not diags, [d.message for d in diags]
        return MatchRuntime(
            state=MatchState(match_id="m1", package_ref="pkg",
                             semantic_version="0.2.0", lifecycle="running"),
            compiled=compiled,
        )

    def test_only_current_state_exits_are_judged(self):
        rt = self._runtime()
        self.assertEqual(rt.state_instance, "s1")
        batch = rt.advance_by_config(VALUES)
        # s1 的出口与 s2 的出口都指向同一条件；若不过滤会误报冲突
        self.assertEqual(batch.kind, "awarded")
        self.assertEqual(batch.winner, "e_s1")
        self.assertEqual(batch.outcome.conflicted, ())

    def test_next_state_uses_its_own_exit(self):
        rt = self._runtime()
        rt.advance_by_config(VALUES)
        self.assertEqual(rt.state_instance, "s2")
        second = rt.advance_by_config(VALUES)
        self.assertEqual(second.winner, "e_s2")
        self.assertEqual(rt.state_instance, "s3")

    def test_no_false_transition_without_matching_state_exit(self):
        """当前状态没有出口时不跳转。"""
        rt = self._runtime()
        rt.advance_by_config(VALUES)      # s1 -> s2
        rt.advance_by_config(VALUES)      # s2 -> s3
        third = rt.advance_by_config(VALUES)   # s3 没有出口
        self.assertEqual(third.kind, "held")
        self.assertEqual(rt.state_instance, "s3")

if __name__ == "__main__":
    unittest.main()
