"""R176-74③：编译期事件形状与引用（**无调用也要核**）。"""
from __future__ import annotations

import copy
import unittest

from compile_run_driver import build_package
from rules_v1.compiler import compile_package
from rules_v1.model.loader import load_method_catalog


def pkg(events, version="0.2.2", flows=None):
    return {
        "schemaVersion": version, "semanticVersion": version,
        "packageId": "ev-check", "revision": 1,
        "definitions": [
            {"kind": "region", "id": "table",
             "fields": ["members", "balances", "stocks"]},
            {"kind": "region", "id": "pile",
             "fields": ["members", "balances", "stocks"]},
            {"kind": "material", "id": "a"},
        ],
        "flows": flows if flows is not None else [
            {"id": "main", "states": ["s1", "s2"]}],
        "events": events,
        "invocations": [],
    }


def compile_it(payload):
    return compile_package(build_package(copy.deepcopy(payload)),
                           load_method_catalog(), {})


def proper(event_id="ev1", **over):
    event = {"id": event_id, "priority": 1, "flowId": "main",
             "binding": {"state": "s1"}, "control": {"transition": "s2"}}
    event.update(over)
    return event


class EventShapeWithoutInvocations(unittest.TestCase):
    """**不能因还没配 invocation 就绕过**。"""

    def test_proper_event_without_invocations_compiles(self):
        compiled, diagnostics = compile_it(pkg([proper()]))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)

    def test_missing_id_is_reported(self):
        event = proper()
        del event["id"]
        compiled, diagnostics = compile_it(pkg([event]))
        self.assertIsNone(compiled)
        self.assertEqual(diagnostics[0].code, "COMPILE-004")
        self.assertIn("非空 id", diagnostics[0].message)

    def test_empty_id_is_reported(self):
        compiled, diagnostics = compile_it(pkg([proper(id="")]))
        self.assertIsNone(compiled)
        self.assertIn("非空 id", diagnostics[0].message)

    def test_duplicate_id_names_the_event(self):
        compiled, diagnostics = compile_it(pkg([proper(), proper()]))
        self.assertIsNone(compiled)
        self.assertEqual(diagnostics[0].source.definitionId, "ev1")
        self.assertIn("重复 2 次", diagnostics[0].message)

    def test_missing_flow_is_reported(self):
        event = proper()
        del event["flowId"]
        compiled, diagnostics = compile_it(pkg([event]))
        self.assertIsNone(compiled)
        self.assertIn("缺少 flowId", diagnostics[0].message)

    def test_unknown_flow_is_reported(self):
        compiled, diagnostics = compile_it(pkg([proper(flowId="nope")]))
        self.assertIsNone(compiled)
        self.assertIn("流程 nope 在文档里不存在", diagnostics[0].message)

    def test_source_state_must_be_in_the_flow(self):
        compiled, diagnostics = compile_it(
            pkg([proper(binding={"state": "nowhere"})]))
        self.assertIsNone(compiled)
        diagnostic = diagnostics[0]
        self.assertEqual(diagnostic.source.fieldPath, "binding.state")
        self.assertIn("不在流程 main 的状态里", diagnostic.message)

    def test_missing_source_state_is_reported(self):
        compiled, diagnostics = compile_it(pkg([proper(binding={})]))
        self.assertIsNone(compiled)
        self.assertEqual(diagnostics[0].source.fieldPath, "binding.state")
        self.assertIn("缺少源状态", diagnostics[0].message)

    def test_target_state_must_be_in_the_flow(self):
        compiled, diagnostics = compile_it(
            pkg([proper(control={"transition": "nowhere"})]))
        self.assertIsNone(compiled)
        diagnostic = diagnostics[0]
        self.assertEqual(diagnostic.source.fieldPath, "control.transition")
        self.assertIn("目标状态 nowhere 不在流程 main 的状态里", diagnostic.message)

    def test_missing_target_is_reported(self):
        compiled, diagnostics = compile_it(pkg([proper(control={})]))
        self.assertIsNone(compiled)
        self.assertIn("缺少末尾目标", diagnostics[0].message)

    def test_priority_zero_is_legal(self):
        compiled, diagnostics = compile_it(pkg([proper(priority=0)]))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)
        self.assertEqual(compiled.eventIndex["ev1"]["priority"], 0)

    def test_priority_must_be_a_number(self):
        for bad in ("3", True, [1]):
            compiled, diagnostics = compile_it(pkg([proper(priority=bad)]))
            self.assertIsNone(compiled, f"priority={bad!r} 应该被拒")
            self.assertEqual(diagnostics[0].source.fieldPath, "priority")

    def test_priority_nan_is_rejected(self):
        compiled, diagnostics = compile_it(
            pkg([proper(priority=float("nan"))]))
        self.assertIsNone(compiled)
        self.assertIn("有限数值", diagnostics[0].message)


class OldVersionsAreNotForcedToBeComplete(unittest.TestCase):
    """**旧版历史事件不擅自要求补全**。"""

    def test_021_event_without_binding_still_compiles(self):
        legacy = {"id": "ev1", "priority": 1, "flowId": "main",
                  "control": {"transition": "s2"}}    # 没有 binding
        compiled, diagnostics = compile_it(pkg([legacy], version="0.2.1"))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)

    def test_021_event_without_flow_still_compiles(self):
        legacy = {"id": "ev1", "priority": 1,
                  "binding": {"state": "s1"}}
        compiled, diagnostics = compile_it(pkg([legacy], version="0.2.1"))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)

    def test_021_still_requires_priority_when_jumping(self):
        legacy = {"id": "ev1", "flowId": "main",
                  "binding": {"state": "s1"}, "control": {"transition": "s2"}}
        compiled, diagnostics = compile_it(pkg([legacy], version="0.2.1"))
        self.assertIsNone(compiled)
        self.assertIn("未填优先级", diagnostics[0].message)


if __name__ == "__main__":
    unittest.main()


class OldVersionExplicitReferencesMustStillBeValid(unittest.TestCase):
    """R178-BINDING01：**旧版不要求补缺字段，但已给字段仍须合法**。"""

    def test_old_version_explicit_unknown_flow_is_rejected(self):
        legacy = {"id": "ev1", "priority": 1, "flowId": "nope",
                  "binding": {"state": "s1"}, "control": {"transition": "s2"}}
        compiled, diagnostics = compile_it(pkg([legacy], version="0.2.1"))
        self.assertIsNone(compiled)
        self.assertEqual(diagnostics[0].code, "COMPILE-004")
        self.assertIn("流程 nope 在文档里不存在", diagnostics[0].message)
        self.assertEqual(diagnostics[0].source.definitionId, "ev1")
        self.assertEqual(diagnostics[0].source.fieldPath, "flowId")

    def test_old_version_duplicate_flow_is_rejected(self):
        legacy = {"id": "ev1", "priority": 1, "flowId": "main",
                  "binding": {"state": "s1"}, "control": {"transition": "s2"}}
        flows = [{"id": "main", "states": ["s1", "s2"]},
                 {"id": "main", "states": ["s9"]}]
        compiled, diagnostics = compile_it(pkg([legacy], version="0.2.1", flows=flows))
        self.assertIsNone(compiled)
        self.assertIn("重复 2 次", diagnostics[0].message)
        # **不挑第一个同名流程**
        self.assertEqual(diagnostics[0].source.fieldPath, "flowId")

    def test_old_version_explicit_bad_source_state_is_rejected(self):
        legacy = {"id": "ev1", "priority": 1, "flowId": "main",
                  "binding": {"state": "nowhere"},
                  "control": {"transition": "s2"}}
        compiled, diagnostics = compile_it(pkg([legacy], version="0.2.1"))
        self.assertIsNone(compiled)
        self.assertEqual(diagnostics[0].source.fieldPath, "binding.state")
        self.assertIn("不在流程 main 的状态里", diagnostics[0].message)

    def test_old_version_explicit_bad_target_is_rejected(self):
        legacy = {"id": "ev1", "priority": 1, "flowId": "main",
                  "binding": {"state": "s1"},
                  "control": {"transition": "nowhere"}}
        compiled, diagnostics = compile_it(pkg([legacy], version="0.2.1"))
        self.assertIsNone(compiled)
        self.assertEqual(diagnostics[0].source.fieldPath, "control.transition")

    def test_old_version_non_object_binding_is_rejected(self):
        legacy = {"id": "ev1", "priority": 1, "flowId": "main",
                  "binding": "s1", "control": {"transition": "s2"}}
        compiled, diagnostics = compile_it(pkg([legacy], version="0.2.1"))
        self.assertIsNone(compiled)
        self.assertEqual(diagnostics[0].source.fieldPath, "binding")

    def test_old_version_without_flow_context_is_still_supported(self):
        """**没有 flow 上下文的既有历史事件保持原支持**。"""
        legacy = {"id": "ev1", "priority": 1,
                  "binding": {"state": "s1"}, "control": {"transition": "s2"}}
        compiled, diagnostics = compile_it(pkg([legacy], version="0.2.1"))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)


class DuplicateFlowMustBeRejectedInEveryVersion(unittest.TestCase):
    """R179-BINDING01：**所有版本共用唯一流程解析**。

    round179 指出：原来 `flow_states` 是 dict，重名流程互相覆盖，
    `flow_states.get(flow_id)` 永远拿得到最后一个 —— 于是 **022 的重名根本不可能被发现**。
    """

    def test_022_duplicate_flow_is_rejected(self):
        # 022 是**受支持**版本：事件字段齐全，唯一缺陷是流程重名
        event = {"id": "ev1", "priority": 1, "flowId": "main",
                 "binding": {"state": "s1"}, "control": {"transition": "s2"}}
        flows = [{"id": "main", "states": ["s1", "s2"]},
                 {"id": "main", "states": ["s9"]}]
        compiled, diagnostics = compile_it(pkg([event], version="0.2.2", flows=flows))
        self.assertIsNone(compiled)
        self.assertEqual(diagnostics[0].code, "COMPILE-004")
        self.assertIn("重复 2 次", diagnostics[0].message)
        # **定位到 eventId 与 flowId**
        self.assertEqual(diagnostics[0].source.definitionId, "ev1")
        self.assertEqual(diagnostics[0].source.fieldPath, "flowId")

    def test_021_duplicate_flow_is_rejected(self):
        event = {"id": "ev1", "priority": 1, "flowId": "main",
                 "binding": {"state": "s1"}, "control": {"transition": "s2"}}
        flows = [{"id": "main", "states": ["s1", "s2"]},
                 {"id": "main", "states": ["s9"]}]
        compiled, diagnostics = compile_it(pkg([event], version="0.2.1", flows=flows))
        self.assertIsNone(compiled)
        self.assertIn("重复 2 次", diagnostics[0].message)

    def test_022_unique_flow_still_compiles(self):
        event = {"id": "ev1", "priority": 0, "flowId": "main",
                 "binding": {"state": "s1"}, "control": {"transition": "s2"}}
        compiled, diagnostics = compile_it(pkg([event], version="0.2.2"))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)

    def test_022_three_way_duplicate_is_rejected(self):
        event = {"id": "ev1", "priority": 1, "flowId": "main",
                 "binding": {"state": "s1"}, "control": {"transition": "s2"}}
        flows = [{"id": "main", "states": ["s1", "s2"]},
                 {"id": "main", "states": ["s1"]},
                 {"id": "main", "states": ["s2"]}]
        compiled, diagnostics = compile_it(pkg([event], version="0.2.2", flows=flows))
        self.assertIsNone(compiled)
        self.assertIn("重复 3 次", diagnostics[0].message)

    def test_022_duplicate_in_other_flow_does_not_poison(self):
        """别的流程重名，不该影响本事件的合法归属。"""
        event = {"id": "ev1", "priority": 1, "flowId": "main",
                 "binding": {"state": "s1"}, "control": {"transition": "s2"}}
        flows = [{"id": "main", "states": ["s1", "s2"]},
                 {"id": "side", "states": ["a", "b"]},
                 {"id": "side", "states": ["c"]}]
        compiled, diagnostics = compile_it(pkg([event], version="0.2.2", flows=flows))
        self.assertEqual([d.code for d in diagnostics], [])
        self.assertIsNotNone(compiled)
