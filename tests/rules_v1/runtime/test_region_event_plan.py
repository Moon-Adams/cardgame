"""R170-69：`build_region_event_plan` 从真实编译产物构造显式计划。"""
from __future__ import annotations

from dataclasses import replace
import unittest

from rules_v1.compiler import compile_package
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.model.loader import load_method_catalog
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.runtime import region_event_plan, region_segment_execution as segments
from rules_v1.runtime.match_runtime import MatchRuntime

CATALOG = load_method_catalog()


def compiled_event(invocations, events=None, flow_states=("s1", "s2"),
                   extra_flows=()):
    """一个**真实压缩产物**：调用与事件都按给定声明编译。"""
    package = AuthorPackage(
        schemaVersion="0.2.0", semanticVersion="0.2.0",
        packageId="event-plan", revision=1,
        definitions=(
            Definition(kind="region", id="table",
                       fields=("members", "balances", "stocks")),
            # FACE 的接收者绑到 pile，所以 pile 也必须是**声明过的** region definition
            Definition(kind="region", id="pile",
                       fields=("members", "balances", "stocks")),
        ),
        flows=tuple(
            [{"id": "main", "states": list(flow_states)}]
            + [{"id": name, "states": list(flow_states)} for name in extra_flows]),
        invocations=tuple(invocations),
        events=tuple(events or ({
            "id": "ev1", "priority": 1, "flowId": "main",
            "binding": {"state": "s1"}, "control": {"transition": "s2"},
        },)),
    )
    compiled, diagnostics = compile_package(package, CATALOG, {})
    assert not diagnostics, [d.message for d in diagnostics]
    return compiled


def invocation(inv_id, method_id, parameters=(), event_id="ev1", flow_id="main",
               instance_id="table", kind="region"):
    return {
        "id": inv_id, "flowId": flow_id, "eventId": event_id,
        "receiverBinding": {"instanceId": instance_id, "kind": kind},
        "methodBinding": {"methodId": method_id},
        "parameters": list(parameters),
    }


def adjust(inv_id="pay1"):
    return invocation(inv_id, "Z.ADJUST",
                      [{"kind": "balance"}, {"key": "gold"}, {"delta": 3}])


def transfer(inv_id="move1"):
    return invocation(inv_id, "Z.TRANSFER",
                      [{"members": ["a"]}, {"target": {"region": "pile"}}])


def face(inv_id="face1", instance_id="pile"):
    """`a` 在 TRANSFER 之后位于 **pile**，所以 FACE 的接收者必须绑到 pile。

    这正是「接收者来自编译绑定」的直接体现：规划器不替调用方换接收者。
    """
    return invocation(inv_id, "Z.FACE",
                      [{"member": "a"}, {"facing": "face_down"}],
                      instance_id=instance_id)


def scene():
    from rules_v1.domain.match import create_region, insert_unplaced
    state = MatchState(match_id="m", package_ref="event-plan",
                       semantic_version="0.2.0", lifecycle="running")
    state = create_region(state, "table", "table",
                          capacities={"members": 10}, ordered=True)
    state = create_region(state, "pile", "pile",
                          capacities={"members": 10}, ordered=True)
    for member in ("a", "b"):
        state = insert_unplaced(state, member, "table", facing="face_up")
    return state


class PlanMatchesTheDeclaration(unittest.TestCase):
    def test_payment_adjust_and_result_transfer_then_face(self):
        compiled = compiled_event([adjust(), transfer(), face()])
        plan = region_event_plan.build_region_event_plan(
            compiled, "ev1", ["pay1"], ["move1", "face1"])
        self.assertEqual(plan.event_id, "ev1")
        self.assertEqual(plan.flow_id, "main")
        self.assertEqual(plan.source_state, "s1")
        self.assertEqual(plan.target_state, "s2")
        # calls 与声明一致
        self.assertEqual([c.method_id for c in plan.payment_calls], ["Z.ADJUST"])
        self.assertEqual([c.method_id for c in plan.result_calls],
                         ["Z.TRANSFER", "Z.FACE"])
        # 接收者与参数都来自编译绑定
        self.assertEqual(plan.payment_calls[0].receiver_id, "table")
        self.assertEqual(plan.payment_calls[0].params,
                         {"kind": "balance", "key": "gold", "delta": 3})
        self.assertEqual(plan.result_calls[0].params,
                         {"members": ["a"], "target": {"region": "pile"}})
        # author_digest 记录来源
        self.assertEqual(plan.author_digest, compiled.authorDigest)

    def test_empty_lists_are_legal(self):
        compiled = compiled_event([adjust()])
        plan = region_event_plan.build_region_event_plan(compiled, "ev1", [], [])
        self.assertEqual(plan.payment_calls, ())
        self.assertEqual(plan.result_calls, ())

    def test_a_repeated_id_means_two_explicit_calls(self):
        """**重复引用保持两次调用**（不擅自去重）。"""
        compiled = compiled_event([adjust()])
        plan = region_event_plan.build_region_event_plan(
            compiled, "ev1", ["pay1", "pay1"], [])
        self.assertEqual(len(plan.payment_calls), 2)
        self.assertEqual([c.method_id for c in plan.payment_calls],
                         ["Z.ADJUST", "Z.ADJUST"])


class PlanDrivesTheSegmentEntryAndOrderMatters(unittest.TestCase):
    """PLAN 69④：**交换结果列表顺序确实改变依赖结果，不被排序**。"""

    def _runtime(self):
        return MatchRuntime(state=scene(),
                            compiled=compiled_event([adjust(), transfer(), face()]))

    def test_transfer_then_face_succeeds(self):
        runtime = self._runtime()
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        plan = region_event_plan.build_region_event_plan(
            runtime.compiled, "ev1", ["pay1"], ["move1", "face1"])
        result = segments.execute_region_segments(
            runtime, plan.payment_calls, plan.result_calls,
            result_control=segments.RegionFlowControl(
                flow_id=plan.flow_id, source_instance=live,
                target_state=plan.target_state))
        self.assertEqual(result.status, "segments_completed")
        self.assertTrue(result.resultCommitted)
        self.assertEqual(runtime.state.member_index().get("a"), "pile")
        self.assertEqual(runtime.state.placements["a"].facing, "face_down")
        self.assertEqual(runtime.flow_states["main"], "s2")

    def test_face_then_transfer_fails_because_a_is_not_in_pile_yet(self):
        """**反序**：先翻面（a 还在 table）→ 结果段失败。这就是次序真的起作用。"""
        runtime = self._runtime()
        runtime.enter_state("main", "s1")
        plan = region_event_plan.build_region_event_plan(
            runtime.compiled, "ev1", ["pay1"], ["face1", "move1"])
        result = segments.execute_region_segments(
            runtime, plan.payment_calls, plan.result_calls)
        self.assertEqual(result.status, "result_error")
        self.assertIn("is not in receiver region", result.diagnostic["reason"])
        # 支付保留
        self.assertTrue(result.paymentCommitted)
        self.assertEqual(runtime.state.regions["table"].balances.get("gold"), 3)
        # 结果全丢
        self.assertEqual(runtime.state.member_index().get("a"), "table")
        self.assertEqual(runtime.state.placements["a"].facing, "face_up")


class ErrorsAreNamedBeforeAnyPayment(unittest.TestCase):
    """PLAN 69②：**所有结构/引用/能力检查先于返回**，错误在**支付前**定位。"""

    def test_unknown_event(self):
        compiled = compiled_event([adjust()])
        with self.assertRaises(BusinessFailure) as caught:
            region_event_plan.build_region_event_plan(compiled, "nope", ["pay1"], [])
        self.assertIn("unknown event: nope", str(caught.exception))

    def test_unknown_invocation(self):
        compiled = compiled_event([adjust()])
        with self.assertRaises(BusinessFailure) as caught:
            region_event_plan.build_region_event_plan(compiled, "ev1", ["ghost"], [])
        self.assertIn("unknown invocation: ghost", str(caught.exception))

    def test_invocation_from_another_event(self):
        # 把 pay1 绑到 ev2，却按 ev1 引用
        other = adjust()
        other["eventId"] = "ev2"
        compiled2 = compiled_event([other], events=[
            {"id": "ev1", "priority": 1, "flowId": "main",
             "binding": {"state": "s1"}, "control": {"transition": "s2"}},
            {"id": "ev2", "priority": 2, "flowId": "main",
             "binding": {"state": "s1"}, "control": {"transition": "s2"}},
        ])
        with self.assertRaises(BusinessFailure) as caught:
            region_event_plan.build_region_event_plan(compiled2, "ev1", ["pay1"], [])
        self.assertIn("belongs to event ev2", str(caught.exception))

    def test_unsupported_method_is_rejected_before_returning(self):
        """旧 66 用 Z.FLIP_BATCH 探测边界，现用无写段入口的 Z.SELECT。"""
        compiled = compiled_event([adjust()])
        # 编译先拒绝未接方法；这里替换产物绑定，独立核计划层的拒绝。
        valid = compiled.methodBindings[0]
        compiled = replace(compiled, methodBindings=(
            {**valid, "methodBinding": {"methodId": "Z.SELECT"}},))
        with self.assertRaises(BusinessFailure) as caught:
            region_event_plan.build_region_event_plan(
                compiled, "ev1", [], ["pay1"])
        self.assertIn("is not supported by the region segment entry",
                      str(caught.exception))

    def test_non_region_receiver_never_reaches_a_plan(self):
        """kind=material 的接收者在**编译期**就被拒，因此连计划都造不出来。"""
        with self.assertRaises(AssertionError) as caught:
            compiled_event([
                adjust(),
                invocation("mat1", "Z.FACE",
                           [{"member": "a"}, {"facing": "face_down"}],
                           kind="material"),
            ])
        # 编译诊断里就有拒因（receiver 不匹配）
        self.assertIn("receiver", str(caught.exception))

    def test_event_without_transition_is_rejected(self):
        compiled = compiled_event([adjust()], events=[
            {"id": "ev1", "priority": 1, "flowId": "main",
             "binding": {"state": "s1"}, "control": {}},
        ])
        with self.assertRaises(BusinessFailure) as caught:
            region_event_plan.build_region_event_plan(compiled, "ev1", [], [])
        self.assertIn("only an existing transition is supported",
                      str(caught.exception))

    def test_event_target_outside_flow_states_is_rejected(self):
        """构造「编译产物里 event 的目标不在 flow states」—— 编译本身会拦住大多数越界，
        所以这里直接改编译后的 eventIndex，验证 **plan 层仍然自己再核一次**。"""
        compiled = compiled_event([adjust()])
        tampered = dict(compiled.eventIndex["ev1"])
        tampered["control"] = {"transition": "nowhere"}
        compiled.eventIndex["ev1"] = tampered
        with self.assertRaises(BusinessFailure) as caught:
            region_event_plan.build_region_event_plan(compiled, "ev1", [], [])
        self.assertIn("target state nowhere is not in flow main",
                      str(caught.exception))


class TheCompiledProductIsNotMutated(unittest.TestCase):
    """PLAN 69③：**源 compiled 和调用方列表不变**。"""

    def test_compiled_bindings_and_the_input_lists_are_unchanged(self):
        compiled = compiled_event([adjust(), transfer(), face()])
        before_bindings = [dict(b) for b in compiled.methodBindings]
        before_events = {k: dict(v) for k, v in compiled.eventIndex.items()}
        pay = ["pay1"]
        res = ["move1", "face1"]
        region_event_plan.build_region_event_plan(compiled, "ev1", pay, res)
        self.assertEqual([dict(b) for b in compiled.methodBindings], before_bindings)
        self.assertEqual({k: dict(v) for k, v in compiled.eventIndex.items()},
                         before_events)
        self.assertEqual(pay, ["pay1"])
        self.assertEqual(res, ["move1", "face1"])

    def test_plan_params_are_an_independent_copy(self):
        """计划里的 `params` 是**本计划自己的副本**，不与编译产物共享可变对象。"""
        compiled = compiled_event([adjust()])
        plan = region_event_plan.build_region_event_plan(compiled, "ev1", ["pay1"], [])
        plan.payment_calls[0].params["key"] = "mutated"
        fresh = region_event_plan.build_region_event_plan(compiled, "ev1", ["pay1"], [])
        self.assertEqual(fresh.payment_calls[0].params["key"], "gold")


if __name__ == "__main__":
    unittest.main()


class NestedParamsAreOwnCopies(unittest.TestCase):
    """R172-COPY01：嵌套参数必须是**本调用自己的副本**。

    原来的用例只改标量 `key`，所以"顶层独立"通过了；`members`（列表）与
    `target`（嵌套映射）仍然共用编译源 —— 这个类专门钉住嵌套层。
    """

    def test_mutating_a_built_plan_does_not_touch_the_compiled_product(self):
        compiled = compiled_event([transfer()])
        before = [dict(b) for b in compiled.methodBindings]
        before_params = compiled.methodBindings[0]["parameters"]
        before_members = list(before_params[0]["members"])
        before_target = dict(before_params[1]["target"])

        plan = region_event_plan.build_region_event_plan(
            compiled, "ev1", [], ["move1"])
        # 改**已建计划**的嵌套字段
        plan.result_calls[0].params["members"].append("ghost")
        plan.result_calls[0].params["target"]["region"] = "nowhere"

        # 编译产物**一字未变**
        self.assertEqual([dict(b) for b in compiled.methodBindings], before)
        self.assertEqual(compiled.methodBindings[0]["parameters"][0]["members"],
                         before_members)
        self.assertEqual(compiled.methodBindings[0]["parameters"][1]["target"],
                         before_target)

    def test_mutating_a_built_plan_does_not_leak_into_the_next_plan(self):
        compiled = compiled_event([transfer()])
        first = region_event_plan.build_region_event_plan(
            compiled, "ev1", [], ["move1"])
        first.result_calls[0].params["members"].append("ghost")
        first.result_calls[0].params["target"]["region"] = "nowhere"

        second = region_event_plan.build_region_event_plan(
            compiled, "ev1", [], ["move1"])
        self.assertEqual(second.result_calls[0].params["members"], ["a"])
        self.assertEqual(second.result_calls[0].params["target"], {"region": "pile"})

    def test_mutating_the_compiled_product_does_not_change_a_built_plan(self):
        """反向：改**编译产物**嵌套值 → 已建计划保持。"""
        compiled = compiled_event([transfer()])
        plan = region_event_plan.build_region_event_plan(
            compiled, "ev1", [], ["move1"])
        # 直接改编译产物里那份嵌套数据
        compiled.methodBindings[0]["parameters"][0]["members"].append("ghost")
        compiled.methodBindings[0]["parameters"][1]["target"]["region"] = "nowhere"

        self.assertEqual(plan.result_calls[0].params["members"], ["a"])
        self.assertEqual(plan.result_calls[0].params["target"], {"region": "pile"})

    def test_a_repeated_reference_gives_each_call_its_own_copy(self):
        """**重复引用的两个调用各持自己的副本**。"""
        compiled = compiled_event([transfer()])
        plan = region_event_plan.build_region_event_plan(
            compiled, "ev1", [], ["move1", "move1"])
        self.assertEqual(len(plan.result_calls), 2)
        plan.result_calls[0].params["members"].append("only-first")
        # 第二个调用不受影响
        self.assertEqual(plan.result_calls[1].params["members"], ["a"])

    def test_scalar_values_and_order_are_unchanged(self):
        """保已有标量例：值、次序、类型都不因副本而变。"""
        compiled = compiled_event([adjust()])
        plan = region_event_plan.build_region_event_plan(
            compiled, "ev1", ["pay1"], [])
        self.assertEqual(plan.payment_calls[0].params,
                         {"kind": "balance", "key": "gold", "delta": 3})
        self.assertIs(type(plan.payment_calls[0].params["delta"]), int)
