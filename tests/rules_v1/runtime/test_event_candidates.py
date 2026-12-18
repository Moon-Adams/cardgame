"""事件候选：priority / 事件级 ID / 多流程（round36 R36-04 四条）。

这四条都是「事件借普通出口建候选」带来的连带问题：
- 候选继承出口固定优先级 5，`event.priority` 没用上；
- 候选 id 用图内出口名，两个事件都用 `e1` 时后者覆盖前者；
- 只锁入口流程，另一流程的已配置事件跑不到；
- 纯 helper 按 priority 排序，打乱了定义顺序。
"""
from __future__ import annotations

import unittest

from rules_v1.compiler import compile_package
from rules_v1.model.instance import MatchState
from rules_v1.model.loader import load_method_catalog
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.runtime.event_batch import select_events
from rules_v1.runtime.match_runtime import MatchRuntime

CATALOG = load_method_catalog()


def event(event_id, target, priority=1, binding_state="s1", flow="main",
          exit_id="e1"):
    graph = {"basis": "committed_state",
             "nodes": [{"id": "k", "kind": "constant", "type": {"type": "bool"},
                        "literal": {"type": "bool", "value": True}}],
             "exits": [{"id": exit_id, "flow": flow, "state": binding_state,
                        "condition": "k", "target": target}]}
    return {"id": event_id, "priority": priority, "flowId": flow,
            "binding": {"state": binding_state},
            "condition": {"graph": graph},
            "control": {"transition": target}}


def runtime(events, flows=None) -> MatchRuntime:
    flows = flows or ({"id": "main", "states": ["s1", "s2", "s3"]},)
    package = AuthorPackage(
        schemaVersion="0.2.0", semanticVersion="0.2.0",
        packageId="ev", revision=1,
        definitions=(Definition(kind="real_state", id="game", fields=("pc",)),),
        flows=tuple(flows),
        events=tuple(events),
    )
    compiled, diagnostics = compile_package(package, CATALOG, {})
    assert not diagnostics, [d.message for d in diagnostics]
    built = MatchRuntime(
        state=MatchState(match_id="m", package_ref="ev",
                         semantic_version="0.2.0", lifecycle="running"),
        compiled=compiled)
    built.enter_state("main", "s1")
    return built


class TestEventPriorityEntersTheCandidate(unittest.TestCase):
    def test_swapping_priorities_swaps_the_winner(self):
        """R36-04 第 1 条：事件 priority 必须真的参与竞争。

        修之前两个事件都继承出口固定优先级 5，交换后赢家不变。
        """
        high_alpha = runtime([event("alpha", "s2", priority=9),
                              event("beta", "s3", priority=1)])
        self.assertEqual(high_alpha.run_event_batch({})["executed"], ["alpha"])

        high_beta = runtime([event("alpha", "s2", priority=1),
                             event("beta", "s3", priority=9)])
        self.assertEqual(high_beta.run_event_batch({})["executed"], ["beta"])


class TestEventIdentityIsNotTheLocalExitName(unittest.TestCase):
    def test_two_events_sharing_an_exit_id_do_not_overwrite(self):
        """R36-04 第 2 条：两个事件都用图内出口名 `e1`，靠事件级 ID 区分。"""
        built = runtime([event("first_high", "s2", priority=9, exit_id="e1"),
                         event("last_low", "s3", priority=1, exit_id="e1")])
        self.assertEqual(built.run_event_batch({})["executed"], ["first_high"])

    def test_the_lower_priority_one_wins_when_it_is_higher(self):
        built = runtime([event("first_low", "s2", priority=1, exit_id="e1"),
                         event("last_high", "s3", priority=9, exit_id="e1")])
        self.assertEqual(built.run_event_batch({})["executed"], ["last_high"])


class TestCompatibleFlowsBothRun(unittest.TestCase):
    def test_a_second_flow_with_a_live_instance_is_not_dropped(self):
        """R36-04 第 3 条：相容的两条流程各自都要执行自己的事件。"""
        flows = ({"id": "main", "states": ["s1", "s2"]},
                 {"id": "other", "states": ["s1", "s2"]})
        built = runtime([event("from_other", "s2", flow="other"),
                         event("from_main", "s2", flow="main")], flows=flows)
        built.enter_state("other", "s1")
        result = built.run_event_batch({})
        self.assertEqual(sorted(result["executed"]), ["from_main", "from_other"])
        self.assertEqual(built.flow_states["main"], "s2")
        self.assertEqual(built.flow_states["other"], "s2")


class TestHelperKeepsInputOrder(unittest.TestCase):
    def test_select_events_does_not_sort_by_priority(self):
        """R36-04 第 4 条：priority 解决竞争，不给相容事件排序。"""
        selected = select_events([{"id": "earlier", "priority": 9},
                                  {"id": "later", "priority": 1}],
                                 lambda e: True)
        self.assertEqual([item.event_id for item in selected],
                         ["earlier", "later"])


if __name__ == "__main__":
    unittest.main()
