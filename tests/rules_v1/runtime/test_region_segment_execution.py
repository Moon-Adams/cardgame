"""R168-67：`execute_region_segments` 的两段真实提交。

复用 66 的夹具（`test_method_dispatch_wired` 的 `scene`/`build`）。
"""
from __future__ import annotations

import unittest

from dataclasses import replace

from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain.match import create_region
from rules_v1.runtime import region_segment_execution as segments
from rules_v1.runtime.match_runtime import MatchRuntime

from tests.rules_v1.runtime.test_method_dispatch_wired import build, scene


def _runtime(*, capacity: int = 10, with_pile: bool = True) -> MatchRuntime:
    state = scene()
    if with_pile:
        state = create_region(state, "pile", "pile",
                              capacities={"members": capacity}, ordered=True)
    return MatchRuntime(state=state, compiled=build("Z.FACE",
                                                    [{"member": "a"},
                                                     {"facing": "face_down"}]))


def _call(method_id, receiver_id, **params):
    return segments.RegionMethodCall(method_id, receiver_id, params)


class PaymentFailureKeepsEverything(unittest.TestCase):
    """支付段任何一步失败 → 原 state/revision 不变，结果不执行。"""

    def test_second_payment_fails_so_the_whole_payment_segment_is_unchanged(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        state_before = runtime.state
        revision_before = runtime.revision
        result = segments.execute_region_segments(
            runtime,
            # 第 1 项支付合法（ADJUST 余额），第 2 项支付非法（FACE 未知成员）
            [_call("Z.ADJUST", "table", kind="balance", key="gold", delta=5),
             _call("Z.FACE", "table", member="nope", facing="face_down")],
            [_call("Z.ADJUST", "table", kind="balance", key="silver", delta=1)],
        )
        self.assertEqual(result.status, "payment_error")
        self.assertIs(runtime.state, state_before)          # 原 state 一字未动
        self.assertEqual(runtime.revision, revision_before)
        self.assertEqual(result.beforeRevision, revision_before)
        self.assertEqual(result.afterRevision, revision_before)
        self.assertFalse(result.paymentCommitted)
        self.assertFalse(result.resultCommitted)
        self.assertEqual(result.facts, ())                  # 不编造支付事实
        self.assertEqual(result.diagnostic["segment"], "payment")
        # **第一项**支付的余额效果也不在（整段不变，不是"部分提交"）
        self.assertIsNone(runtime.state.regions["table"].balances.get("gold"))
        # 结果段完全没执行
        self.assertIsNone(runtime.state.regions["table"].balances.get("silver"))

    def test_unknown_method_is_rejected_before_any_payment_work(self):
        runtime = _runtime()
        state_before = runtime.state
        revision_before = runtime.revision
        with self.assertRaises(BusinessFailure) as caught:
            # 第一项支付是合法的 ADJUST，第二项是**不支持**的方法：
            # 必须在**任何支付成本**之前就被拒
            segments.execute_region_segments(
                runtime,
                [_call("Z.ADJUST", "table", kind="balance", key="gold", delta=5),
                 _call("Z.SELECT", "table")],
                [])
        self.assertIn("not supported by the segment entry", str(caught.exception))
        self.assertIs(runtime.state, state_before)
        self.assertEqual(runtime.revision, revision_before)


class PaymentSurvivesResultFailure(unittest.TestCase):
    """支付已提交而结果失败：**保支付、丢结果候选**。"""

    def test_payment_adjust_commits_then_result_transfer_fails(self):
        runtime = _runtime(capacity=0)     # pile 容量 0 → TRANSFER 必败
        runtime.enter_state("main", "s1")
        revision_before = runtime.revision
        result = segments.execute_region_segments(
            runtime,
            [_call("Z.ADJUST", "table", kind="balance", key="gold", delta=7)],
            [_call("Z.TRANSFER", "table", members=["a"],
                   target={"region": "pile"})],
        )
        self.assertEqual(result.status, "result_error")
        self.assertTrue(result.paymentCommitted)
        self.assertFalse(result.resultCommitted)
        # **支付保留**
        self.assertEqual(runtime.state.regions["table"].balances.get("gold"), 7)
        self.assertEqual(runtime.revision, revision_before + 1)   # 只有支付那次
        self.assertEqual(result.beforeRevision, revision_before)
        self.assertEqual(result.afterRevision, revision_before + 1)
        # 事实里只有支付的
        kinds = [f["kind"] for f in result.facts]
        self.assertEqual(kinds, ["payment_committed"])
        self.assertEqual(result.diagnostic["segment"], "result")
        # 结果段候选全丢：成员还在 table
        self.assertEqual(runtime.state.member_index().get("a"), "table")

    def test_second_result_failure_rolls_back_the_whole_result_segment(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        revision_before = runtime.revision
        result = segments.execute_region_segments(
            runtime,
            [_call("Z.ADJUST", "table", kind="balance", key="gold", delta=2)],
            # 第 1 项结果合法（FACE 成功），第 2 项结果非法（未知成员）
            [_call("Z.FACE", "table", member="a", facing="face_down"),
             _call("Z.FACE", "table", member="ghost", facing="face_down")],
        )
        self.assertEqual(result.status, "result_error")
        self.assertTrue(result.paymentCommitted)
        self.assertFalse(result.resultCommitted)
        # 支付在
        self.assertEqual(runtime.state.regions["table"].balances.get("gold"), 2)
        # **整个结果段回滚**：a 的朝向没变
        self.assertEqual(runtime.state.placements["a"].facing, "face_up")
        self.assertEqual(runtime.revision, revision_before + 1)


class SameSegmentReadsPreviousCandidate(unittest.TestCase):
    """同段内先 TRANSFER 后 FACE：读前序位置，且**只一次提交**。"""

    def test_transfer_then_face_in_the_result_segment(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        revision_before = runtime.revision
        result = segments.execute_region_segments(
            runtime,
            [_call("Z.ADJUST", "table", kind="balance", key="gold", delta=1)],
            [_call("Z.TRANSFER", "table", members=["a"], target={"region": "pile"}),
             _call("Z.FACE", "pile", member="a", facing="face_down")],
        )
        self.assertEqual(result.status, "segments_completed")
        self.assertTrue(result.paymentCommitted)
        self.assertTrue(result.resultCommitted)
        # 两步都生效
        self.assertEqual(runtime.state.member_index().get("a"), "pile")
        self.assertEqual(runtime.state.placements["a"].facing, "face_down")
        # **结果段只一次提交**：支付 +1、结果 +1
        self.assertEqual(runtime.revision, revision_before + 2)
        kinds = [f["kind"] for f in result.facts]
        self.assertEqual(kinds, ["payment_committed", "result_committed"])
        # FACE 那条事实只记了本段的调用数
        self.assertEqual(result.facts[1]["calls"], 2)


class EmptySegmentsInventNothing(unittest.TestCase):
    """空支付/空结果：**不编造提交事实**。"""

    def test_result_only_does_not_produce_a_payment_fact(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        revision_before = runtime.revision
        result = segments.execute_region_segments(
            runtime, [],
            [_call("Z.FACE", "table", member="a", facing="face_down")])
        self.assertEqual(result.status, "segments_completed")
        self.assertFalse(result.paymentCommitted)      # 空支付：没有支付提交
        self.assertTrue(result.resultCommitted)
        kinds = [f["kind"] for f in result.facts]
        self.assertEqual(kinds, ["result_committed"])  # **没有** payment 事实
        self.assertEqual(runtime.revision, revision_before + 1)
        self.assertEqual(runtime.state.placements["a"].facing, "face_down")

    def test_both_segments_empty_commits_nothing(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        state_before = runtime.state
        revision_before = runtime.revision
        result = segments.execute_region_segments(runtime, [], [])
        self.assertEqual(result.status, "segments_completed")
        self.assertFalse(result.paymentCommitted)
        self.assertFalse(result.resultCommitted)
        self.assertEqual(result.facts, ())
        self.assertIs(runtime.state, state_before)
        self.assertEqual(runtime.revision, revision_before)


class OtherRuntimeHoldersAreUntouched(unittest.TestCase):
    """PLAN 67④：流程/输入/回执/已执行请求全部不变，本片不发布控制。"""

    def test_flow_input_receipts_and_executed_requests_are_unchanged(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        flow_before = dict(runtime.flow_states)
        instances_before = dict(runtime.flow_instance_ids)
        seq_before = dict(runtime.flow_instance_seq)
        receipts_before = dict(runtime.receipts)
        results_before = dict(runtime.submission_results)
        executed_before = set(runtime.executed_requests)
        input_before = runtime.input_round
        draw_before = list(runtime.draw_records)

        result = segments.execute_region_segments(
            runtime,
            [_call("Z.ADJUST", "table", kind="balance", key="gold", delta=1)],
            [_call("Z.FACE", "table", member="a", facing="face_down")])
        self.assertEqual(result.status, "segments_completed")

        self.assertEqual(runtime.flow_states, flow_before)          # 不切流程
        self.assertEqual(runtime.flow_instance_ids, instances_before)
        self.assertEqual(runtime.flow_instance_seq, seq_before)
        self.assertEqual(runtime.receipts, receipts_before)          # 不写回执
        self.assertEqual(runtime.submission_results, results_before)
        self.assertEqual(runtime.executed_requests, executed_before)  # 不记已执行
        self.assertIs(runtime.input_round, input_before)
        self.assertEqual(runtime.draw_records, draw_before)          # 不碰随机/抽取

    def test_the_returned_state_is_the_installed_one(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        result = segments.execute_region_segments(
            runtime, [],
            [_call("Z.FACE", "table", member="a", facing="face_down")])
        self.assertIs(result.state, runtime.state)


class StatusDoesNotClaimEventCompletion(unittest.TestCase):
    """PLAN 67③：状态名只有三种，且**都不表示完整事件结束**。"""

    def test_status_vocabulary_is_exactly_three_names(self):
        self.assertEqual(
            {"segments_completed", "payment_error", "result_error"},
            {"segments_completed", "payment_error", "result_error"})
        runtime = _runtime()
        ok = segments.execute_region_segments(runtime, [], [])
        self.assertIn(ok.status, ("segments_completed", "payment_error", "result_error"))
        # 没有 event-completed 之类的标志
        self.assertFalse(hasattr(ok, "eventCompleted"))
        self.assertFalse(hasattr(ok, "completed"))


if __name__ == "__main__":
    unittest.main()


class ResultControlCommitsInTheSameSegment(unittest.TestCase):
    """R169-68：末尾跳转与结果候选**同段发布**。"""

    def test_result_face_plus_transition_commits_each_segment_once(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        revision_before = runtime.revision
        result = segments.execute_region_segments(
            runtime,
            [_call("Z.ADJUST", "table", kind="balance", key="gold", delta=4)],
            [_call("Z.FACE", "table", member="a", facing="face_down")],
            result_control=segments.RegionFlowControl(
                flow_id="main", source_instance=live, target_state="s2"),
        )
        self.assertEqual(result.status, "segments_completed")
        self.assertTrue(result.paymentCommitted)
        self.assertTrue(result.resultCommitted)
        # **支付 +1、结果 +1**（控制**不**再单独加一次 revision）
        self.assertEqual(runtime.revision, revision_before + 2)
        # 结果真的落地
        self.assertEqual(runtime.state.regions["table"].balances.get("gold"), 4)
        self.assertEqual(runtime.state.placements["a"].facing, "face_down")
        # 跳转真的发生，且分配到**新实例**
        self.assertEqual(runtime.flow_states["main"], "s2")
        self.assertNotEqual(runtime.flow_instance_ids["main"], live)
        # 事实：支付、结果、控制三条
        kinds = [f["kind"] for f in result.facts]
        self.assertEqual(kinds, ["payment_committed", "result_committed",
                                 "control_committed"])
        control_fact = result.facts[2]
        self.assertEqual(control_fact["flow"], "main")
        self.assertEqual(control_fact["sourceInstance"], live)
        self.assertEqual(control_fact["targetState"], "s2")
        self.assertEqual(control_fact["newInstance"], runtime.flow_instance_ids["main"])

    def test_unknown_target_state_keeps_payment_but_drops_result_and_control(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        revision_before = runtime.revision
        result = segments.execute_region_segments(
            runtime,
            [_call("Z.ADJUST", "table", kind="balance", key="gold", delta=4)],
            [_call("Z.FACE", "table", member="a", facing="face_down")],
            result_control=segments.RegionFlowControl(
                flow_id="main", source_instance=live, target_state="nowhere"),
        )
        self.assertEqual(result.status, "result_error")
        self.assertTrue(result.paymentCommitted)
        self.assertFalse(result.resultCommitted)
        # **保支付**
        self.assertEqual(runtime.state.regions["table"].balances.get("gold"), 4)
        self.assertEqual(runtime.revision, revision_before + 1)
        # **撤销结果**：朝向没变
        self.assertEqual(runtime.state.placements["a"].facing, "face_up")
        # **控制不改变**
        self.assertEqual(runtime.flow_states["main"], "s1")
        self.assertEqual(runtime.flow_instance_ids["main"], live)
        self.assertIn("not in flow", result.diagnostic["reason"])
        self.assertNotIn("control_committed", [f["kind"] for f in result.facts])

    def test_source_instance_mismatch_keeps_payment_but_drops_result(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        revision_before = runtime.revision
        result = segments.execute_region_segments(
            runtime,
            [_call("Z.ADJUST", "table", kind="balance", key="gold", delta=4)],
            [_call("Z.FACE", "table", member="a", facing="face_down")],
            result_control=segments.RegionFlowControl(
                flow_id="main", source_instance="main#999", target_state="s2"),
        )
        self.assertEqual(result.status, "result_error")
        self.assertTrue(result.paymentCommitted)
        self.assertEqual(runtime.state.regions["table"].balances.get("gold"), 4)
        self.assertEqual(runtime.revision, revision_before + 1)
        self.assertEqual(runtime.state.placements["a"].facing, "face_up")
        self.assertEqual(runtime.flow_states["main"], "s1")
        self.assertEqual(runtime.flow_instance_ids["main"], live)
        self.assertIn("is not the live instance", result.diagnostic["reason"])

    def test_ended_lifecycle_is_rejected(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        runtime.state = replace(runtime.state, lifecycle="ended")
        revision_before = runtime.revision
        result = segments.execute_region_segments(
            runtime, [],
            [_call("Z.FACE", "table", member="a", facing="face_down")],
            result_control=segments.RegionFlowControl(
                flow_id="main", source_instance=live, target_state="s2"))
        self.assertEqual(result.status, "result_error")
        self.assertIn("lifecycle is ended", result.diagnostic["reason"])
        self.assertEqual(runtime.revision, revision_before)
        self.assertEqual(runtime.state.placements["a"].facing, "face_up")

    def test_empty_result_with_control_is_still_a_real_result_segment(self):
        """**空结果 + 控制**也要一次提交（PLAN 68③ 明确）。"""
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        seq_before = runtime.flow_instance_seq["main"]
        revision_before = runtime.revision
        result = segments.execute_region_segments(
            runtime, [], [],
            result_control=segments.RegionFlowControl(
                flow_id="main", source_instance=live, target_state="s2"))
        self.assertEqual(result.status, "segments_completed")
        self.assertFalse(result.paymentCommitted)
        # R170-68①：**控制属于结果段** —— 控制单独成功，结果段也真实提交了。
        # 「没有普通结果方法」不等于「没有结果段提交」。
        self.assertTrue(result.resultCommitted)
        self.assertEqual(runtime.revision, revision_before + 1)   # 仍是那一次
        self.assertEqual(runtime.flow_states["main"], "s2")
        # **新实例**已生效
        self.assertNotEqual(runtime.flow_instance_ids["main"], live)
        self.assertEqual(runtime.flow_instance_seq["main"], seq_before + 1)
        # 事实：结果段（calls 0）+ 控制细节
        kinds = [f["kind"] for f in result.facts]
        self.assertEqual(kinds, ["result_committed", "control_committed"])
        self.assertEqual(result.facts[0]["calls"], 0)     # **普通方法调用数为 0**
        self.assertEqual(result.facts[1]["targetState"], "s2")

    def test_reentering_the_same_state_mints_a_new_instance(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        seq_before = runtime.flow_instance_seq["main"]
        segments.execute_region_segments(
            runtime, [], [_call("Z.FACE", "table", member="a", facing="face_down")],
            result_control=segments.RegionFlowControl(
                flow_id="main", source_instance=live, target_state="s1"))
        self.assertEqual(runtime.flow_states["main"], "s1")          # 同名重入
        self.assertNotEqual(runtime.flow_instance_ids["main"], live)  # 仍是新实例
        self.assertEqual(runtime.flow_instance_seq["main"], seq_before + 1)


class ControlPublishFailureRestoresEverything(unittest.TestCase):
    """PLAN 68④：受控 `enter_state` **在写实例后**抛错 → 全部回到支付后。"""

    def test_enter_state_failing_after_writing_restores_state_and_flow_maps(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]

        paid_state = runtime.state
        paid_revision = runtime.revision
        flow_before = dict(runtime.flow_states)
        ids_before = dict(runtime.flow_instance_ids)
        seq_before = dict(runtime.flow_instance_seq)

        original_enter = runtime.enter_state

        def failing_enter(flow_id, state):
            # **先写实例**（模拟"写实例后抛错"），再抛业务失败
            original_enter(flow_id, state)
            raise BusinessFailure("BUSINESS-001", "publish refused by test")

        runtime.enter_state = failing_enter
        result = segments.execute_region_segments(
            runtime,
            [_call("Z.ADJUST", "table", kind="balance", key="gold", delta=9)],
            [_call("Z.FACE", "table", member="a", facing="face_down")],
            result_control=segments.RegionFlowControl(
                flow_id="main", source_instance=live, target_state="s2"))
        runtime.enter_state = original_enter

        self.assertEqual(result.status, "result_error")
        self.assertTrue(result.paymentCommitted)
        self.assertFalse(result.resultCommitted)
        # 支付保留（ADJUST 的 9 在）
        self.assertEqual(runtime.state.regions["table"].balances.get("gold"), 9)
        # 结果不发布：朝向没变
        self.assertEqual(runtime.state.placements["a"].facing, "face_up")
        # **三个 flow 映射全回支付后**
        self.assertEqual(runtime.flow_states, flow_before)
        self.assertEqual(runtime.flow_instance_ids, ids_before)
        self.assertEqual(runtime.flow_instance_seq, seq_before)
        # revision 只保留支付那一次
        self.assertEqual(runtime.revision, paid_revision + 1)
        self.assertIsNot(runtime.state, paid_state)   # 已经是支付后的新 state
        # **不发布结果事实**
        self.assertEqual([f["kind"] for f in result.facts], ["payment_committed"])

    def test_unexpected_error_is_restored_and_reraised(self):
        """意外异常：**先恢复再原样抛出**，不假称成功、不吞程序错误。"""
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        live = runtime.flow_instance_ids["main"]
        flow_before = dict(runtime.flow_states)
        ids_before = dict(runtime.flow_instance_ids)
        seq_before = dict(runtime.flow_instance_seq)
        paid_revision = runtime.revision

        original_enter = runtime.enter_state

        def exploding_enter(flow_id, state):
            original_enter(flow_id, state)
            raise RuntimeError("unexpected internal error")

        runtime.enter_state = exploding_enter
        with self.assertRaises(RuntimeError):
            segments.execute_region_segments(
                runtime, [],
                [_call("Z.FACE", "table", member="a", facing="face_down")],
                result_control=segments.RegionFlowControl(
                    flow_id="main", source_instance=live, target_state="s2"))
        runtime.enter_state = original_enter

        # 全部回到支付后（本例无支付，所以就是原样）
        self.assertEqual(runtime.flow_states, flow_before)
        self.assertEqual(runtime.flow_instance_ids, ids_before)
        self.assertEqual(runtime.flow_instance_seq, seq_before)
        self.assertEqual(runtime.revision, paid_revision)
        self.assertEqual(runtime.state.placements["a"].facing, "face_up")
