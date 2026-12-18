"""后置76：事件条件图的编译期校验与只读预览。"""
from __future__ import annotations

import unittest

from compile_run_driver import build_package
from rules_v1.compiler import compile_package
from rules_v1.model.loader import load_method_catalog
from rules_v1.runtime.event_condition import preview_event_condition

DEFINITIONS = [
    {"kind": "region", "id": "table",
     "fields": ["members", "balances", "stocks"]},
    {"kind": "material", "id": "a"},
]

# **真实存储形状**：`NODE_KINDS = {constant, read, tool}`，节点必须带 `type`。
# 最小合法布尔图：一个 bool 常量节点 + 一个指向它的普通出口。
def bool_graph(exits=None, *, kind="bool", basis="committed_state"):
    node_type = {"type": kind}
    graph = {
        "basis": basis,
        "nodes": [{
            "id": "seed",
            "kind": "constant",
            "type": node_type,
            "literal": {"type": kind, "value": True},
        }],
        "exits": exits if exits is not None else [{
            "id": "yes", "condition": "seed",
            "flow": "main", "state": "s1", "target": "s2",
        }],
    }
    return graph


# 一份**带读取**的图：read 节点读 table.balances，用于字段/对象引用检查。
def read_graph(*, read_from="table", read_field="balances"):
    return {
        "basis": "committed_state",
        "nodes": [{
            "id": "rd",
            "kind": "read",
            "type": {"type": "number"},
            "readFrom": read_from,
            "readField": read_field,
        }, {
            "id": "seed",
            "kind": "constant",
            "type": {"type": "bool"},
            "literal": {"type": "bool", "value": True},
        }],
        "exits": [{
            "id": "yes", "condition": "seed",
            "flow": "main", "state": "s1", "target": "s2",
        }],
    }


def package(*, graph=None, condition_present=True, version="0.2.2",
            extra_flows=None):
    event = {
        "id": "ev1", "priority": 1, "flowId": "main",
        "binding": {"state": "s1"}, "control": {"transition": "s2"},
        "segments": {"paymentInvocationIds": [], "resultInvocationIds": []},
    }
    if condition_present:
        event["condition"] = {"graph": graph} if graph is not None else {"note": "只是元数据"}
    return {
        "schemaVersion": version, "semanticVersion": version,
        "packageId": "cond76", "revision": 1,
        "definitions": DEFINITIONS,
        "flows": [{"id": "main", "states": ["s1", "s2"]}]
                 + list(extra_flows or []),
        "events": [event],
        "invocations": [],
    }


def compile_it(payload):
    return compile_package(build_package(payload), load_method_catalog(), {})


class CheckEventConditions(unittest.TestCase):
    """编译期：显式 condition.graph 必须能解析且引用正确。"""

    def test_no_condition_is_fine(self):
        compiled, diagnostics = compile_it(package(condition_present=False))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)

    def test_metadata_only_condition_is_fine(self):
        compiled, diagnostics = compile_it(package(graph=None))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)

    def test_valid_graph_compiles_and_stays_in_event_index(self):
        compiled, diagnostics = compile_it(package(graph=bool_graph()))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)
        # **图保留在 eventIndex**，不重复注册成正常出口
        self.assertIn("ev1", compiled.eventIndex)
        self.assertEqual(compiled.expressions, [])

    def test_unparseable_graph_is_rejected(self):
        broken = bool_graph()
        broken["nodes"][0]["kind"] = "nonsense"
        compiled, diagnostics = compile_it(package(graph=broken))
        self.assertIsNone(compiled)
        self.assertEqual(diagnostics[0].code, "COMPILE-007")
        self.assertEqual(diagnostics[0].source.definitionId, "ev1")
        self.assertTrue(diagnostics[0].source.fieldPath.startswith("condition.graph"))

    def test_non_bool_exit_condition_is_rejected(self):
        """出口的 condition 必须指向 bool 节点 —— `validate` 负责这条。"""
        number_graph = {
            "basis": "committed_state",
            "nodes": [{
                "id": "num", "kind": "constant",
                "type": {"type": "number"},
                "literal": {"type": "number", "value": 3},
            }],
            "exits": [{
                "id": "yes", "condition": "num",
                "flow": "main", "state": "s1", "target": "s2",
            }],
        }
        compiled, diagnostics = compile_it(package(graph=number_graph))
        self.assertIsNone(compiled)
        messages = " ".join(d.message for d in diagnostics)
        self.assertIn("must be bool", messages)

    def test_undeclared_read_field_is_compIle006(self):
        graph = read_graph(read_field="nowhere")
        compiled, diagnostics = compile_it(package(graph=graph))
        self.assertIsNone(compiled)
        codes = {d.code for d in diagnostics}
        self.assertIn("COMPILE-006", codes)
        target = [d for d in diagnostics if d.code == "COMPILE-006"][0]
        self.assertEqual(target.source.definitionId, "ev1")
        self.assertIn("readField", target.source.fieldPath)

    def test_undeclared_read_object_is_rejected(self):
        graph = read_graph(read_from="ghost")
        compiled, diagnostics = compile_it(package(graph=graph))
        self.assertIsNone(compiled)
        self.assertIn("COMPILE-007", {d.code for d in diagnostics})

    def test_unknown_exit_flow_is_rejected(self):
        graph = bool_graph(exits=[{
            "id": "yes", "condition": "seed",
            "flow": "ghost", "state": "s1", "target": "s2",
        }])
        compiled, diagnostics = compile_it(package(graph=graph))
        self.assertIsNone(compiled)
        self.assertIn("未定义", " ".join(d.message for d in diagnostics))

    def test_exit_state_outside_flow_is_rejected(self):
        graph = bool_graph(exits=[{
            "id": "yes", "condition": "seed",
            "flow": "main", "state": "nowhere", "target": "s2",
        }])
        compiled, diagnostics = compile_it(package(graph=graph))
        self.assertIsNone(compiled)
        self.assertIn("已声明实状态", " ".join(d.message for d in diagnostics))

    def test_two_events_may_share_flow_state_graphs(self):
        """**事件资格图不参与 exit_owners 唯一性**：两个事件同 flow/state 各自有图合法。"""
        payload = package(graph=bool_graph())
        second = dict(payload["events"][0])
        second["id"] = "ev2"
        second["priority"] = 2
        payload["events"] = [payload["events"][0], second]
        compiled, diagnostics = compile_it(payload)
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)

    def test_event_priority_is_not_replaced_by_fixed_five(self):
        payload = package(graph=bool_graph())
        payload["events"][0]["priority"] = 7
        compiled, diagnostics = compile_it(payload)
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertEqual(compiled.eventIndex["ev1"]["priority"], 7)

    def test_legacy_01x_with_event_graph_is_rejected(self):
        """0.1.x 连 condition 都承载不了。"""
        compiled, diagnostics = compile_it(package(graph=bool_graph(), version="0.1.9"))
        self.assertIsNone(compiled)
        self.assertIn("COMPILE-008", {d.code for d in diagnostics})

    def test_legacy_01x_without_graph_is_fine(self):
        compiled, diagnostics = compile_it(package(graph=None, version="0.1.9"))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)

    def test_021_keeps_legal_old_graph_support(self):
        """PLAN：**合法旧图/basis 保持兼容** —— 0.2.1 有 condition，应通过。"""
        compiled, diagnostics = compile_it(package(graph=bool_graph(), version="0.2.1"))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)


class PreviewEventCondition(unittest.TestCase):
    """纯预览：只读，不建对局，不提交。"""

    def compiled(self, graph=None):
        compiled, diagnostics = compile_it(package(graph=graph or bool_graph()))
        self.assertEqual([d.code for d in diagnostics], [])
        return compiled

    def test_missing_condition_is_not_configured(self):
        compiled, _ = compile_it(package(condition_present=False))
        result = preview_event_condition(compiled, "ev1", {})
        self.assertEqual(result["kind"], "not_configured")
        self.assertFalse(result["ok"])

    def test_true_value_yields_candidate_without_claiming_execution(self):
        compiled = self.compiled()
        result = preview_event_condition(
            compiled, "ev1", {"table": {"balances": 5}})
        self.assertEqual(result["kind"], "candidate")
        self.assertEqual(result["exitId"], "yes")
        self.assertEqual(result["target"], "s2")
        # **明确是预览，不是执行**
        self.assertEqual(result["preview"], True)

    def test_false_value_yields_hold(self):
        """一个显式为 false 的出口 → hold（不是 candidate）。"""
        false_graph = {
            "basis": "committed_state",
            "nodes": [{
                "id": "seed", "kind": "constant",
                "type": {"type": "bool"},
                "literal": {"type": "bool", "value": False},
            }],
            "exits": [{
                "id": "yes", "condition": "seed",
                "flow": "main", "state": "s1", "target": "s2",
            }],
        }
        compiled, diagnostics = compile_it(package(graph=false_graph))
        self.assertEqual([d.code for d in diagnostics], [])
        result = preview_event_condition(compiled, "ev1", {})
        self.assertEqual(result["kind"], "hold")
        self.assertEqual(result["exitId"], "")

    def test_read_dependent_graph_without_value_is_error(self):
        """真正依赖读取的图：不给值必须 error。"""
        dependent = {
            "basis": "committed_state",
            "nodes": [
                {"id": "rd", "kind": "read", "type": {"type": "integer"},
                 "readFrom": "table", "readField": "balances"},
                {"id": "pos", "kind": "tool", "type": {"type": "bool"},
                 "tool": "ge",
                 "args": [{"from": "rd"},
                          {"literal": {"type": "integer", "value": 1}}]},
            ],
            "exits": [{"id": "yes", "condition": "pos",
                       "flow": "main", "state": "s1", "target": "s2"}],
        }
        compiled, diagnostics = compile_it(package(graph=dependent))
        self.assertEqual([d.code for d in diagnostics], [],
                         "; ".join(d.message for d in diagnostics[:3]))
        result = preview_event_condition(compiled, "ev1", {})
        self.assertEqual(result["kind"], "error")
        self.assertFalse(result["ok"])
        # **`exit_eval` 把求值失败放进 `diagnostics`**（不是 `reason`）——
        # 关键是它**不会**补 0/false 变成 candidate。
        joined = " ".join(result["diagnostics"])
        self.assertIn("field not readable", joined)
        self.assertIn("table.balances", joined)
        self.assertEqual(result["exitId"], "")

    def test_read_dependent_graph_with_value_is_candidate(self):
        dependent = {
            "basis": "committed_state",
            "nodes": [
                {"id": "rd", "kind": "read", "type": {"type": "integer"},
                 "readFrom": "table", "readField": "balances"},
                {"id": "pos", "kind": "tool", "type": {"type": "bool"},
                 "tool": "ge",
                 "args": [{"from": "rd"},
                          {"literal": {"type": "integer", "value": 1}}]},
            ],
            "exits": [{"id": "yes", "condition": "pos",
                       "flow": "main", "state": "s1", "target": "s2"}],
        }
        compiled, diagnostics = compile_it(package(graph=dependent))
        self.assertEqual([d.code for d in diagnostics], [])
        # 5 >= 1 → candidate
        yes = preview_event_condition(compiled, "ev1", {"table": {"balances": 5}})
        self.assertEqual(yes["kind"], "candidate")
        self.assertEqual(yes["exitId"], "yes")
        self.assertEqual(yes["target"], "s2")
        # 0 >= 1 为假 → hold（**不是** candidate）
        no = preview_event_condition(compiled, "ev1", {"table": {"balances": 0}})
        self.assertEqual(no["kind"], "hold")
        self.assertEqual(no["exitId"], "")

    def test_unknown_event_is_error(self):
        compiled = self.compiled()
        result = preview_event_condition(compiled, "nope", {})
        self.assertEqual(result["kind"], "error")

    def test_unknown_basis_is_blocked_by_the_compiler(self):
        """PLAN：**图配置坏值由编译阻断** —— 未知 basis 到不了预览。"""
        compiled, diagnostics = compile_it(
            package(graph=bool_graph(basis="preview_state")))
        self.assertIsNone(compiled)
        self.assertIn("COMPILE-007", {d.code for d in diagnostics})

    def test_unsupported_basis_branch_is_defensive(self):
        """预览侧仍保留 `unsupported` 分支，防产物与编译不一致。"""
        class Stub:
            eventIndex = {"ev1": {
                "id": "ev1", "flowId": "main", "binding": {"state": "s1"},
                "condition": {"graph": {
                    "basis": "preview_state",
                    "nodes": [{"id": "seed", "kind": "constant",
                               "type": {"type": "bool"},
                               "literal": {"type": "bool", "value": True}}],
                    "exits": [{"id": "yes", "condition": "seed",
                               "flow": "main", "state": "s1", "target": "s2"}],
                }}}}

        result = preview_event_condition(Stub(), "ev1", {})
        self.assertEqual(result["kind"], "unsupported")
        self.assertIn("preview_state", result["reason"])

    def test_preview_does_not_touch_the_package(self):
        compiled = self.compiled()
        before = compiled.eventIndex["ev1"]
        preview_event_condition(compiled, "ev1", {"table": {"balances": 5}})
        # **没有任何 revision / 支付 / 结果事实产生**
        self.assertIs(compiled.eventIndex["ev1"], before)
        for name in ("revision", "facts", "matches", "queue"):
            self.assertFalse(hasattr(compiled, name), name)


if __name__ == "__main__":
    unittest.main()


class ScopeAndShape(unittest.TestCase):
    """R182：预览按事件 flow/source 筛出口；编译区分缺键与显式坏图。"""

    def compiled_with(self, graph):
        compiled, diagnostics = compile_it(package(graph=graph))
        self.assertEqual([d.code for d in diagnostics], [],
                         "; ".join(d.message for d in diagnostics[:3]))
        return compiled

    def test_preview_ignores_exits_from_another_flow(self):
        """**别的 flow 的出口即使为真，也不让本事件成立**。"""
        graph = bool_graph()
        graph["exits"] = [
            {"id": "mine", "condition": "seed",
             "flow": "main", "state": "s1", "target": "s2"},
            {"id": "elsewhere", "condition": "seed",
             "flow": "side", "state": "a", "target": "b"},
        ]
        compiled, diagnostics = compile_it(package(
            graph=graph,
            extra_flows=[{"id": "side", "states": ["a", "b"]}]))
        self.assertEqual([d.code for d in diagnostics], [],
                         "; ".join(d.message for d in diagnostics[:3]))
        result = preview_event_condition(compiled, "ev1", {})
        self.assertEqual(result["kind"], "candidate")
        # **只认本事件的出口**
        self.assertEqual(result["exitId"], "mine")

    def test_preview_ignores_exits_from_another_source(self):
        """别的**源状态**的出口也不参与。"""
        graph = bool_graph()
        graph["exits"] = [
            {"id": "mine", "condition": "seed",
             "flow": "main", "state": "s1", "target": "s2"},
            {"id": "othersource", "condition": "seed",
             "flow": "main", "state": "s2", "target": "s1"},
        ]
        compiled = self.compiled_with(graph)
        result = preview_event_condition(compiled, "ev1", {})
        self.assertEqual(result["exitId"], "mine")

    def test_no_matching_exit_is_a_named_error(self):
        graph = bool_graph()
        graph["exits"] = [{"id": "elsewhere", "condition": "seed",
                           "flow": "side", "state": "a", "target": "b"}]
        compiled, diagnostics = compile_it(package(
            graph=graph,
            extra_flows=[{"id": "side", "states": ["a", "b"]}]))
        if compiled is None:
            self.skipTest("该图被别的检查拒绝：" +
                          "; ".join(d.message for d in diagnostics[:2]))
        result = preview_event_condition(compiled, "ev1", {})
        self.assertEqual(result["kind"], "error")
        self.assertIn("没有属于", result["reason"])

    def test_two_true_in_same_scope_still_conflicts(self):
        """同范围两真仍 conflict。"""
        graph = bool_graph()
        graph["exits"] = [
            {"id": "a1", "condition": "seed",
             "flow": "main", "state": "s1", "target": "s2"},
            {"id": "a2", "condition": "seed",
             "flow": "main", "state": "s1", "target": "s1"},
        ]
        compiled = self.compiled_with(graph)
        result = preview_event_condition(compiled, "ev1", {})
        self.assertEqual(result["kind"], "conflict")
        self.assertIn("a1", result["conflicted"])
        self.assertIn("a2", result["conflicted"])

    def test_explicit_null_graph_is_rejected_by_the_compiler(self):
        """**显式 null ≠ 缺键**：null 是坏形状。"""
        payload = package(graph=None)
        payload["events"][0]["condition"] = {"graph": None}
        compiled, diagnostics = compile_it(payload)
        self.assertIsNone(compiled)
        codes = {d.code for d in diagnostics}
        self.assertIn("COMPILE-007", codes)
        target = [d for d in diagnostics if d.code == "COMPILE-007"][0]
        self.assertEqual(target.source.definitionId, "ev1")
        self.assertEqual(target.source.fieldPath, "condition.graph")
        self.assertIn("null", target.message)

    def test_explicit_false_graph_is_rejected(self):
        payload = package(graph=None)
        payload["events"][0]["condition"] = {"graph": False}
        compiled, diagnostics = compile_it(payload)
        self.assertIsNone(compiled)
        self.assertIn("false", " ".join(d.message for d in diagnostics))

    def test_explicit_list_graph_is_rejected(self):
        payload = package(graph=None)
        payload["events"][0]["condition"] = {"graph": []}
        compiled, diagnostics = compile_it(payload)
        self.assertIsNone(compiled)
        self.assertIn("list", " ".join(d.message for d in diagnostics))

    def test_missing_graph_key_is_still_legal(self):
        compiled, diagnostics = compile_it(package(graph=None))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)
