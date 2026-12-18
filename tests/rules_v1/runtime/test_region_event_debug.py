"""R171-70：`RegionEventDebugPort` 逐项步进与断点暂停。"""
from __future__ import annotations

import unittest

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime import region_event_debug as debug
from rules_v1.runtime import region_event_plan
from rules_v1.runtime.match_runtime import MatchRuntime

from tests.rules_v1.runtime.test_region_event_plan import (
    adjust, compiled_event, face, scene, transfer)


def two_event_compiled():
    """两个事件：ev1（s1→s2）、ev2（s1→s2，独立调用）。"""
    return compiled_event(
        [
            adjust("pay1"),
            transfer("move1"),
            face("face1"),
            # ev2 的两个调用
            {"id": "pay2", "flowId": "main", "eventId": "ev2",
             "receiverBinding": {"instanceId": "table", "kind": "region"},
             "methodBinding": {"methodId": "Z.ADJUST"},
             "parameters": [{"kind": "balance"}, {"key": "silver"}, {"delta": 5}]},
            {"id": "face2", "flowId": "main", "eventId": "ev2",
             "receiverBinding": {"instanceId": "table", "kind": "region"},
             "methodBinding": {"methodId": "Z.FACE"},
             "parameters": [{"member": "b"}, {"facing": "face_down"}]},
        ],
        events=[
            {"id": "ev1", "priority": 1, "flowId": "main",
             "binding": {"state": "s1"}, "control": {"transition": "s2"}},
            {"id": "ev2", "priority": 1, "flowId": "main",
             "binding": {"state": "s2"}, "control": {"transition": "s1"}},
        ],
    )


def two_flow_compiled():
    """两个事件各在**自己的 flow** 里 → 两项互不失效（PLAN 说「不同 flow」）。"""
    return compiled_event(
        [
            {"id": "payA", "flowId": "main", "eventId": "evA",
             "receiverBinding": {"instanceId": "table", "kind": "region"},
             "methodBinding": {"methodId": "Z.ADJUST"},
             "parameters": [{"kind": "balance"}, {"key": "gold"}, {"delta": 3}]},
            {"id": "payB", "flowId": "second", "eventId": "evB",
             "receiverBinding": {"instanceId": "pile", "kind": "region"},
             "methodBinding": {"methodId": "Z.ADJUST"},
             "parameters": [{"kind": "balance"}, {"key": "silver"}, {"delta": 5}]},
        ],
        events=[
            {"id": "evA", "priority": 1, "flowId": "main",
             "binding": {"state": "s1"}, "control": {"transition": "s2"}},
            {"id": "evB", "priority": 1, "flowId": "second",
             "binding": {"state": "s1"}, "control": {"transition": "s2"}},
        ],
        flow_states=("s1", "s2"),
        extra_flows=("second",),
    )


def item(compiled, instance_id, event_id, source_instance, pay, res):
    plan = region_event_plan.build_region_event_plan(compiled, event_id, pay, res)
    return debug.RegionEventItem(
        instance_id=instance_id, match_id="m",
        source_instance=source_instance, plan=plan)


def port_for(compiled, items):
    runtime = MatchRuntime(state=scene(), compiled=compiled)
    runtime.enter_state("main", "s1")
    return runtime, debug.RegionEventDebugPort.attach(runtime, items)


class AttachValidates(unittest.TestCase):
    """PLAN 70①：非空唯一事项 id、同 match_id、author_digest 一致。"""

    def test_empty_items_attach_an_empty_port(self):
        """**89 契约修订**：零事项**现在合法** —— 选牌轮没有事项可排。

        原来这条断言"零事项必须抛错"。PLAN 第 3 条要求「命中输入轮时**允许
        空事项启动**并返回等待态」，所以端口要能绑一个空队列。

        改的是**契约**，不是掩盖缺陷：非空事项的唯一性/match/digest 校验
        （下面几条）一字未动，并且零事项的端口 `step()` 要如实回 `held`。
        """
        compiled = two_event_compiled()
        runtime = MatchRuntime(state=scene(), compiled=compiled)
        port = debug.RegionEventDebugPort.attach(runtime, [])
        self.assertEqual(port.items, ())
        self.assertEqual(list(port.queue.pending), [])
        # 空队列 step 不崩：如实回一条 held 轨迹
        trace = port.step()
        self.assertEqual(trace.phase, "held")
        self.assertEqual(trace.event_id, "")

    def test_duplicate_instance_ids_are_rejected(self):
        compiled = two_event_compiled()
        live = "main#1"
        items = [item(compiled, "a1", "ev1", live, ["pay1"], []),
                 item(compiled, "a1", "ev2", live, ["pay2"], [])]
        runtime = MatchRuntime(state=scene(), compiled=compiled)
        with self.assertRaises(BusinessFailure) as caught:
            debug.RegionEventDebugPort.attach(runtime, items)
        self.assertIn("duplicate event instance id", str(caught.exception))

    def test_other_match_id_is_rejected(self):
        compiled = two_event_compiled()
        plan = region_event_plan.build_region_event_plan(compiled, "ev1", ["pay1"], [])
        wrong = debug.RegionEventItem(instance_id="a1", match_id="other",
                                      source_instance="main#1", plan=plan)
        runtime = MatchRuntime(state=scene(), compiled=compiled)
        with self.assertRaises(BusinessFailure) as caught:
            debug.RegionEventDebugPort.attach(runtime, [wrong])
        self.assertIn("belongs to match other", str(caught.exception))

    def test_attach_does_not_touch_the_runtime(self):
        compiled = two_event_compiled()
        runtime = MatchRuntime(state=scene(), compiled=compiled)
        runtime.enter_state("main", "s1")
        before_state = runtime.state
        before_revision = runtime.revision
        live = runtime.flow_instance_ids["main"]
        debug.RegionEventDebugPort.attach(
            runtime, [item(compiled, "a1", "ev1", live, ["pay1"], [])])
        self.assertIs(runtime.state, before_state)
        self.assertEqual(runtime.revision, before_revision)

    def test_two_items_may_share_the_same_event_definition(self):
        """**不同事项可以引用同一 event 定义** —— 事项 id 才是身份。"""
        compiled = two_event_compiled()
        runtime = MatchRuntime(state=scene(), compiled=compiled)
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        port = debug.RegionEventDebugPort.attach(runtime, [
            item(compiled, "a1", "ev1", live, ["pay1"], []),
            item(compiled, "a2", "ev1", live, ["pay1"], []),
        ])
        self.assertEqual(port.pending_events, ("a1", "a2"))
        self.assertEqual(port.item("a1").plan.event_id, "ev1")
        self.assertEqual(port.item("a2").plan.event_id, "ev1")


class OneStepExecutesOneItem(unittest.TestCase):
    """PLAN 70⑤：**手动 step 只一项**、**两项按原序各一次、无重复成本**。"""

    def test_step_runs_exactly_one_item(self):
        """两项在**不同 flow** 里，各一次、无重复成本。"""
        compiled = two_flow_compiled()
        runtime = MatchRuntime(state=scene(), compiled=compiled)
        runtime.enter_state("main", "s1")
        runtime.enter_state("second", "s1")
        port = debug.RegionEventDebugPort.attach(runtime, [
            item(compiled, "a1", "evA",
                 runtime.flow_instance_ids["main"], ["payA"], []),
            item(compiled, "a2", "evB",
                 runtime.flow_instance_ids["second"], ["payB"], []),
        ])
        revision_before = runtime.revision
        trace = port.step()
        self.assertEqual(trace.instance_id, "a1")
        self.assertEqual(trace.phase, "completed")
        self.assertEqual(trace.segment_status, "segments_completed")
        # 第一项：支付 +1、末尾跳转 +1
        self.assertEqual(runtime.revision, revision_before + 2)
        self.assertEqual(trace.pending_after, 1)
        # **只执行了一项**：second 那边的 silver 还没有
        self.assertIsNone(runtime.state.regions["pile"].balances.get("silver"))
        self.assertEqual(len(port.trace), 1)

        # 第二项接着做，且**不重复**第一项的成本
        gold_after_first = runtime.state.regions["table"].balances.get("gold")
        trace2 = port.step()
        self.assertEqual(trace2.instance_id, "a2")
        self.assertEqual(trace2.phase, "completed")
        self.assertEqual(runtime.state.regions["table"].balances.get("gold"),
                         gold_after_first)
        self.assertEqual(runtime.state.regions["pile"].balances.get("silver"), 5)
        self.assertEqual(trace2.pending_after, 0)
        self.assertTrue(port.done)     # **只表示此显式队列处理完**


class BreakpointsDoNotConsume(unittest.TestCase):
    """PLAN 70⑤：**断点不消费**。"""

    def test_run_pauses_before_the_breakpoint_event(self):
        compiled = two_event_compiled()
        runtime = MatchRuntime(state=scene(), compiled=compiled)
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        port = debug.RegionEventDebugPort.attach(runtime, [
            item(compiled, "a1", "ev1", live, ["pay1"], []),
            item(compiled, "a2", "ev2", live, ["pay2"], []),
        ])
        port.pause_at("ev2")
        executed = port.run()
        self.assertEqual([t.instance_id for t in executed], ["a1"])
        self.assertEqual(port.pending_events, ("a2",))
        self.assertEqual(port.status, "paused-at-breakpoint")
        # 第二项真的没执行
        self.assertIsNone(runtime.state.regions["table"].balances.get("silver"))

        port.clear_breakpoints()
        rest = port.run()
        self.assertEqual([t.instance_id for t in rest], ["a2"])
        self.assertTrue(port.done)


class ResultFailureKeepsPaymentAndLaterItemsWait(unittest.TestCase):
    """PLAN 70⑤：**支付成功结果失败后，trace 保支付事实、后续项尚待**。"""

    def test_failed_item_keeps_its_payment_and_does_not_skip_later_items(self):
        # face1 绑在 table，但第一项会先把 a 移到 pile → 结果段失败
        compiled = compiled_event(
            [adjust("pay1"), transfer("move1"), face("face1", instance_id="table"),
             {"id": "pay2", "flowId": "main", "eventId": "ev2",
              "receiverBinding": {"instanceId": "table", "kind": "region"},
              "methodBinding": {"methodId": "Z.ADJUST"},
              "parameters": [{"kind": "balance"}, {"key": "silver"}, {"delta": 1}]}],
            events=[
                {"id": "ev1", "priority": 1, "flowId": "main",
                 "binding": {"state": "s1"}, "control": {"transition": "s1"}},
                {"id": "ev2", "priority": 1, "flowId": "main",
                 "binding": {"state": "s1"}, "control": {"transition": "s2"}},
            ])
        runtime = MatchRuntime(state=scene(), compiled=compiled)
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        # 第一项：支付 ADJUST 成功、结果 FACE(a) 失败（a 已被移走）
        port = debug.RegionEventDebugPort.attach(runtime, [
            item(compiled, "a1", "ev1", live, ["pay1"], ["move1", "face1"]),
        ])
        revision_before = runtime.revision
        trace = port.step()
        self.assertEqual(trace.phase, "failed")
        self.assertEqual(trace.segment_status, "result_error")
        # **trace 保支付事实**
        self.assertEqual([f["kind"] for f in trace.facts], ["payment_committed"])
        self.assertTrue(trace.diagnostic["segment"] == "result")
        # 支付真的在（只有支付那一次 revision）
        self.assertEqual(runtime.revision, revision_before + 1)
        self.assertEqual(runtime.state.regions["table"].balances.get("gold"), 3)


class ModeSensitiveItemFailsWithoutPayingAgain(unittest.TestCase):
    """PLAN 70⑤：**首项跳转令另一个同源事项失效时，第二项失败且不再付费**。"""

    def test_second_item_fails_after_the_first_moved_the_flow(self):
        compiled = two_event_compiled()
        runtime = MatchRuntime(state=scene(), compiled=compiled)
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        # 两项都要求 source_instance == live、source_state == s1
        port = debug.RegionEventDebugPort.attach(runtime, [
            item(compiled, "a1", "ev1", live, ["pay1"], []),
            item(compiled, "a2", "ev2", live, ["pay2"], []),
        ])
        port.step()                       # 第一项跳到 s2 且换了新实例
        revision_after_first = runtime.revision
        trace = port.step()               # 第二项：源实例/源状态都不再匹配
        self.assertEqual(trace.phase, "failed")
        self.assertEqual(trace.segment_status, "invalid")
        self.assertEqual(trace.facts, ())                       # **无段事实**
        self.assertIn("is not the live instance", trace.diagnostic["reason"])
        # **不再付费**
        self.assertEqual(runtime.revision, revision_after_first)
        self.assertIsNone(runtime.state.regions["table"].balances.get("silver"))


class ProgramErrorsLeaveThePortBlocked(unittest.TestCase):
    """PLAN 70⑤：**端口未答的程序错误保持 active 不能推进**。"""

    def test_unexpected_error_keeps_active_and_blocks_the_next_step(self):
        compiled = two_event_compiled()
        runtime = MatchRuntime(state=scene(), compiled=compiled)
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        port = debug.RegionEventDebugPort.attach(runtime, [
            item(compiled, "a1", "ev1", live, ["pay1"], []),
            item(compiled, "a2", "ev2", live, ["pay2"], []),
        ])
        original = runtime.enter_state
        runtime.enter_state = lambda *a, **k: (_ for _ in ()).throw(
            RuntimeError("unexpected internal error"))
        with self.assertRaises(RuntimeError):
            port.step()
        runtime.enter_state = original
        # 端口标 error，且 active 仍占着 → 不能再推进
        self.assertEqual(port.status, "error")
        self.assertEqual(port.queue.active, "a1")
        with self.assertRaises(BusinessFailure) as caught:
            port.step()
        self.assertIn("not complete", str(caught.exception))


if __name__ == "__main__":
    unittest.main()


class RunRefusesWhileAnItemIsUnsettled(unittest.TestCase):
    """R172-ACTIVE01：程序异常后的未结清事项**优先于断点**，`run` 必须拒绝。"""

    def test_run_refuses_instead_of_reporting_a_breakpoint_pause(self):
        """实际 `enter_state` 完成 mint 后抛 `RuntimeError` → 给下一定义设断点 → run 拒绝。"""
        compiled = two_event_compiled()
        runtime = MatchRuntime(state=scene(), compiled=compiled)
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        port = debug.RegionEventDebugPort.attach(runtime, [
            item(compiled, "a1", "ev1", live, ["pay1"], []),
            item(compiled, "a2", "ev2", live, ["pay2"], []),
        ])

        original_enter = runtime.enter_state

        def enter_then_explode(flow_id, state):
            # **真的完成 mint**（实例与序号都写了），然后再抛
            original_enter(flow_id, state)
            raise RuntimeError("unexpected internal error")

        runtime.enter_state = enter_then_explode
        with self.assertRaises(RuntimeError):
            port.step()
        runtime.enter_state = original_enter

        # 此时 status=error、active=a1 未结清、支付已提交
        self.assertEqual(port.status, "error")
        self.assertEqual(port.queue.active, "a1")
        paid_revision = runtime.revision
        paid_gold = runtime.state.regions["table"].balances.get("gold")
        trace_before = len(port.trace)
        pending_before = port.pending_events

        # **给下一项设断点** —— 旧实现会在这里返回 [] 并改成 paused-at-breakpoint
        port.pause_at("ev2")
        with self.assertRaises(BusinessFailure) as caught:
            port.run()
        self.assertIn("RUNTIME-004", str(caught.exception.code))
        self.assertIn("active event a1 not complete", str(caught.exception))

        # **状态、trace、pending、revision、已付全部保持**
        self.assertEqual(port.status, "error")
        self.assertEqual(port.queue.active, "a1")
        self.assertEqual(len(port.trace), trace_before)
        self.assertEqual(port.pending_events, pending_before)
        self.assertEqual(runtime.revision, paid_revision)
        self.assertEqual(runtime.state.regions["table"].balances.get("gold"),
                         paid_gold)

    def test_run_refuses_when_there_is_no_pending_left(self):
        """无 pending 但 active 未结清时 `run` 仍拒绝（不能空返回当成功）。"""
        compiled = two_event_compiled()
        runtime = MatchRuntime(state=scene(), compiled=compiled)
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        port = debug.RegionEventDebugPort.attach(runtime, [
            item(compiled, "a1", "ev1", live, ["pay1"], []),
        ])
        original_enter = runtime.enter_state

        def enter_then_explode(flow_id, state):
            original_enter(flow_id, state)
            raise RuntimeError("boom")

        runtime.enter_state = enter_then_explode
        with self.assertRaises(RuntimeError):
            port.step()
        runtime.enter_state = original_enter

        self.assertEqual(port.queue.active, "a1")
        self.assertEqual(port.pending_events, ())     # 确实没有后续项
        with self.assertRaises(BusinessFailure) as caught:
            port.run()
        self.assertIn("active event a1 not complete", str(caught.exception))
        self.assertEqual(port.status, "error")
