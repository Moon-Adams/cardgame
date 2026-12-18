"""事件批次接入运行时：按源状态筛选、一次竞争、按定义顺序执行、提交边界。

对应能力 02 §3—4 与 REVIEW round35 QA-EC04-02 / QA-R3-14：

- 相容事件按**定义顺序**执行，`priority` 只用于解决竞争；
- 竞争同一实例时**只发生一次控制**（获选集合只有一个）；
- 绑定在别处状态的事件**不参与**；
- 条件写错给**可定位诊断**，不能当成"无条件成立"或"不触发"；
- 状态跳转纳入**控制提交边界**，revision 随之推进。
"""
from __future__ import annotations

import unittest

from rules_v1.compiler import compile_package
from rules_v1.model.instance import MatchState
from rules_v1.model.loader import load_method_catalog
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.runtime.match_runtime import MatchRuntime

CATALOG = load_method_catalog()


def runtime(events, states=("s1", "s2", "s3")) -> MatchRuntime:
    package = AuthorPackage(
        schemaVersion="0.2.0", semanticVersion="0.2.0",
        packageId="ev", revision=1,
        definitions=(Definition(kind="real_state", id="game", fields=("pc",)),),
        flows=({"id": "main", "states": list(states)},),
        events=tuple(events),
    )
    compiled, diagnostics = compile_package(package, CATALOG, {})
    assert not diagnostics, [d.message for d in diagnostics]
    return MatchRuntime(
        state=MatchState(match_id="m", package_ref="ev",
                         semantic_version="0.2.0", lifecycle="running"),
        compiled=compiled,
    )


NODES = [
    {"id": "r", "kind": "read", "type": {"type": "integer"},
     "readFrom": "game", "readField": "pc"},
    {"id": "t", "kind": "constant", "type": {"type": "integer"},
     "literal": {"type": "integer", "value": 5}},
    {"id": "c", "kind": "tool", "type": {"type": "bool"}, "tool": "ge",
     "args": [{"param": "a", "from": "r"}, {"param": "b", "from": "t"}]},
]


def graph(target, state="s1", exit_id="e1"):
    """一个指向 `target` 的出口图（条件恒定成立）。"""
    return {"basis": "committed_state",
            "nodes": [{"id": "k", "kind": "constant", "type": {"type": "bool"},
                       "literal": {"type": "bool", "value": True}}],
            "exits": [{"id": exit_id, "flow": "main", "state": state,
                       "condition": "k", "target": target}]}


def event(event_id, target, priority=1, binding_state="s1", exit_id="e1",
          condition=None):
    return {"id": event_id, "priority": priority, "flowId": "main",
            "binding": {"state": binding_state},
            "condition": {"graph": graph(target, binding_state, exit_id) if condition is None
                          else condition},
            "control": {"transition": target}}


class TestSourceStateFilter(unittest.TestCase):
    def test_event_bound_to_another_state_does_not_run(self):
        """当前 s1，事件绑定 s2 → 不参与，不能跳到 s3。"""
        rt = runtime([event("far", "s3", binding_state="s2")])
        rt.enter_state("main", "s1")
        result = rt.run_event_batch({})
        self.assertEqual(result["executed"], [])
        self.assertEqual(rt.flow_states["main"], "s1")

    def test_event_bound_to_current_state_runs(self):
        rt = runtime([event("near", "s2", binding_state="s1")])
        rt.enter_state("main", "s1")
        result = rt.run_event_batch({})
        self.assertEqual(result["executed"], ["near"])
        self.assertEqual(rt.flow_states["main"], "s2")


class TestCompetingEventsRespectPriority(unittest.TestCase):
    """同一源实例上的事件天然竞争，`priority` 用来选赢家。

    **相容事件的执行顺序**由 `select_events`/`run_batch` 这一层保证
    （见 test_event_batch.py），运行时这一层只处理"谁获选"。
    """

    def test_higher_priority_wins_the_contested_instance(self):
        rt = runtime([
            event("low", "s2", priority=1),
            event("high", "s3", priority=9),
        ])
        rt.enter_state("main", "s1")
        result = rt.run_event_batch({})
        self.assertEqual(result["executed"], ["high"])
        self.assertEqual(rt.flow_states["main"], "s3")


class TestCompetitionResolvesToASingleControl(unittest.TestCase):
    """两个事件竞争同一实例：只应发生一次控制。"""

    def test_only_one_event_exits_the_instance(self):
        rt = runtime([
            event("low", "s2", priority=1),
            event("high", "s3", priority=9),
        ])
        rt.enter_state("main", "s1")
        before = rt.flow_instance("main")
        result = rt.run_event_batch({})
        self.assertEqual(len(result["executed"]), 1,
                         f"只应有一次控制，实际 {result['executed']}")
        # 实例只换一次：main#1 → main#2
        after = rt.flow_instance("main")
        self.assertNotEqual(before, after)


class TestCompetitionCommitBoundary(unittest.TestCase):
    """QA-R3-14：状态跳转必须纳入提交边界，revision 随之推进。"""

    def test_revision_advances_when_control_happens(self):
        rt = runtime([event("go", "s2")])
        rt.enter_state("main", "s1")
        before_revision = rt.revision
        result = rt.run_event_batch({})
        self.assertEqual(result["executed"], ["go"])
        self.assertGreater(rt.revision, before_revision,
                           "控制已发生，revision 必须推进")

    def test_no_control_leaves_revision_alone(self):
        rt = runtime([event("far", "s3", binding_state="s2")])
        rt.enter_state("main", "s1")
        before = rt.revision
        rt.run_event_batch({})
        self.assertEqual(rt.revision, before)


class TestMalformedConditionIsDiagnosed(unittest.TestCase):
    def test_condition_that_is_not_a_graph_is_reported(self):
        """配置写成错误字符串 → 诊断，**不是**"无条件成立"。"""
        broken = event("bad", "s2")
        broken["condition"] = {"graph": "not-a-graph"}
        rt = runtime([broken])
        rt.enter_state("main", "s1")
        result = rt.run_event_batch({})
        self.assertEqual(result["executed"], [])
        self.assertTrue(any("bad" in item for item in result["diagnostics"]),
                        result["diagnostics"])
        self.assertEqual(rt.flow_states["main"], "s1")

    def test_missing_field_yields_a_diagnostic_not_silence(self):
        """条件真的去读 pc 时才可能因缺字段失败；常量图读不到字段。"""
        reading = {"basis": "committed_state", "nodes": NODES,
                   "exits": [{"id": "e1", "flow": "main", "state": "s1",
                              "condition": "c", "target": "s2"}]}
        rt = runtime([event("needs_field", "s2", condition=reading)])
        rt.enter_state("main", "s1")
        result = rt.run_event_batch({})        # 不给 pc
        self.assertEqual(result["executed"], [])
        self.assertTrue(result["diagnostics"],
                        "字段缺失必须给诊断，不能静默返回空结果")
        self.assertEqual(rt.flow_states["main"], "s1")


class TestEmptyBatch(unittest.TestCase):
    def test_no_events_is_a_no_op(self):
        rt = runtime([])
        rt.enter_state("main", "s1")
        result = rt.run_event_batch({})
        self.assertEqual(result["executed"], [])
        self.assertFalse(result["applied"])
        self.assertEqual(rt.flow_states["main"], "s1")


if __name__ == "__main__":
    unittest.main()
