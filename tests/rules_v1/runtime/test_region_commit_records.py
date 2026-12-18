"""R193-82：区域保存段的**真实提交记录**（`region-commit-local-v1` 候选）。

覆盖（按 PLAN 82 第 2、5 步的必要正反例）：

- 支付提交留一份、结果提交留一份，**有序**、`seq` 只随成功提交推进；
- **结果失败** → 只保支付那份、真实余额保留、翻面回滚；
- **支付失败** → **零记录**；
- 空支付无记录；空结果 + 真实控制 → **一份结果记录**，且 `control.newInstance` 是真实值；
- 一次段内**多方法**只一份记录，`calls` 保序列、`revision` 仍只 +1；
- **返回副本改写不反写** runtime；
- **旧无 context 调用不产生记录**（向后兼容）；
- **缺项 context 在支付前拒绝**，state/revision/记录都不动；
- `sourceInstance` 与 `control.newInstance` **分开记**，不混。
"""
from __future__ import annotations

import unittest

from rules_v1.domain.match import create_region
from rules_v1.runtime import region_segment_execution as segments
from rules_v1.runtime.match_runtime import MatchRuntime
from rules_v1.runtime.region_occurrence import RegionRecordContext, record_to_json

from tests.rules_v1.runtime.test_method_dispatch_wired import build, scene


def _runtime(*, with_pile: bool = True) -> MatchRuntime:
    state = scene()
    if with_pile:
        state = create_region(state, "pile", "pile",
                             capacities={"members": 10}, ordered=True)
    return MatchRuntime(state=state, compiled=build("Z.FACE", [{"member": "a"},
                                                               {"facing": "face_down"}]))




def _real_context(runtime: MatchRuntime, **overrides) -> RegionRecordContext:
    """按**真实 runtime** 造 context（不再用 rm-1/sha-1/main#1 这类假身份）。"""
    flow_id = overrides.pop("flow_id", "main")
    base = dict(
        match_id=runtime.state.match_id,
        author_digest=getattr(runtime.compiled, "authorDigest", ""),
        item_id="item-1",
        event_id="ev1",
        flow_id=flow_id,
        source_instance=runtime.flow_instance_ids.get(flow_id, ""),
    )
    base.update(overrides)
    return RegionRecordContext(**base)


def _real_event_id(runtime: MatchRuntime) -> str:
    """取当前包里**真实存在**的事件 id（不硬编码）。"""
    index = getattr(runtime.compiled, "eventIndex", None) or {}
    return str(next(iter(index)))


def _context_for(runtime: MatchRuntime, **overrides) -> RegionRecordContext:
    """带真实事件 id 的 context。"""
    overrides.setdefault("event_id", _real_event_id(runtime))
    return _real_context(runtime, **overrides)


class PaymentAndResultEachLeaveOneRecord(unittest.TestCase):
    def test_payment_then_result_leave_two_ordered_records(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        result = segments.execute_region_segments(
            runtime,
            [segments.RegionMethodCall("Z.ADJUST", "table",
                                       {"kind": "balance", "key": "gold", "delta": 5})],
            [segments.RegionMethodCall("Z.FACE", "table",
                                       {"member": "a", "facing": "face_down"})],
            record_context=_context_for(runtime),
        )
        self.assertEqual(result.status, "segments_completed")
        self.assertEqual(len(runtime.region_records), 2)
        self.assertEqual(runtime.region_record_seq, 2)
        first, second = (record_to_json(one) for one in runtime.region_records)
        self.assertEqual(first["segment"], "payment")
        self.assertEqual(second["segment"], "result")
        self.assertEqual(first["kind"], "region_segment_committed")
        real_match = runtime.state.match_id
        self.assertEqual(first["id"], f"{real_match}#rec1")
        self.assertEqual(second["id"], f"{real_match}#rec2")
        # revision 范围：支付 0→1，结果 1→2
        self.assertEqual((first["beforeRevision"], first["afterRevision"]), (0, 1))
        self.assertEqual((second["beforeRevision"], second["afterRevision"]), (1, 2))
        # 支付记录应真实反映余额变化
        gold = None
        for region in first["regions"]:
            if region["regionId"] == "table" and "balancesAfter" in region:
                gold = region["balancesAfter"].get("gold")
        self.assertEqual(gold, 5)

    def test_each_record_carries_real_delivery_scope_metadata(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        segments.execute_region_segments(
            runtime, [],
            [segments.RegionMethodCall("Z.FACE", "table",
                                       {"member": "a", "facing": "face_down"})],
            record_context=_context_for(runtime),
        )
        record = record_to_json(runtime.region_records[0])
        live = runtime.flow_instance_ids["main"]
        self.assertEqual(record["sourceInstance"], live)
        self.assertEqual(record["deliveryInstances"], [live])
        self.assertTrue(record["globalSubscriptionOpen"])

    def test_multiple_methods_in_one_segment_leave_a_single_record(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        segments.execute_region_segments(
            runtime,
            [],
            [segments.RegionMethodCall("Z.FACE", "table",
                                       {"member": "a", "facing": "face_down"}),
             segments.RegionMethodCall("Z.FACE", "table",
                                       {"member": "a", "facing": "face_down"})],
            record_context=_context_for(runtime),
        )
        self.assertEqual(len(runtime.region_records), 1)
        record = record_to_json(runtime.region_records[0])
        self.assertEqual(len(record["calls"]), 2)      # 序列保重复
        self.assertEqual(runtime.revision, 1)          # 段内只 +1


class FailuresLeaveOnlyRealRecords(unittest.TestCase):
    def test_result_failure_keeps_only_the_payment_record(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        result = segments.execute_region_segments(
            runtime,
            [segments.RegionMethodCall("Z.ADJUST", "table",
                                       {"kind": "balance", "key": "gold", "delta": 5})],
            [segments.RegionMethodCall("Z.FACE", "table",
                                       {"member": "nope", "facing": "face_down"})],
            record_context=_context_for(runtime),
        )
        self.assertEqual(result.status, "result_error")
        self.assertEqual(len(runtime.region_records), 1)
        self.assertEqual(record_to_json(runtime.region_records[0])["segment"], "payment")
        self.assertEqual(runtime.revision, 1)
        self.assertEqual(runtime.state.regions["table"].balances.get("gold"), 5)

    def test_payment_failure_leaves_no_record(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        result = segments.execute_region_segments(
            runtime,
            [segments.RegionMethodCall("Z.FACE", "table",
                                       {"member": "nope", "facing": "face_down"})],
            [],
            record_context=_context_for(runtime),
        )
        self.assertEqual(result.status, "payment_error")
        self.assertEqual(len(runtime.region_records), 0)
        self.assertEqual(runtime.region_record_seq, 0)
        self.assertEqual(runtime.revision, 0)

    def test_empty_payment_without_control_leaves_no_record(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        result = segments.execute_region_segments(runtime, [], [],
                                                  record_context=_context_for(runtime))
        self.assertEqual(result.status, "segments_completed")
        self.assertEqual(len(runtime.region_records), 0)
        self.assertEqual(runtime.revision, 0)


class ControlInstanceIsRecordedSeparately(unittest.TestCase):
    def test_empty_result_with_real_control_leaves_one_result_record(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        # **取真实活实例与真实目标状态**，不硬猜（PLAN 明确）
        live = runtime.flow_instance_ids["main"]
        flow_entry = (runtime.compiled.flowIndex or {}).get("main") or {}
        states = list(flow_entry.get("states") or [])
        target = next((one for one in states if one != runtime.flow_states["main"]), None)
        self.assertIsNotNone(target, f"flow main 没有第二个状态可用：{states}")
        control = segments.RegionFlowControl(flow_id="main", source_instance=live,
                                             target_state=target)
        result = segments.execute_region_segments(runtime, [], [],
                                                  result_control=control,
                                                  record_context=_context_for(runtime, 
                                                      source_instance=live))
        self.assertEqual(result.status, "segments_completed")
        self.assertEqual(len(runtime.region_records), 1)
        record = record_to_json(runtime.region_records[0])
        self.assertEqual(record["segment"], "result")
        self.assertEqual(record["calls"], [])
        self.assertIsNotNone(record["control"])
        # **来源实例与新实例分开**：sourceInstance 保原来源，control.newInstance 是真实新实例
        self.assertEqual(record["sourceInstance"], live)
        self.assertEqual(record["control"]["sourceInstance"], live)
        self.assertNotEqual(record["control"]["newInstance"], live)
        self.assertEqual(record["control"]["targetState"], target)
        # 跳转后原来源仍保在记录的 sourceInstance 里（不因跳转被改写）
        self.assertEqual(runtime.flow_instance_ids["main"],
                         record["control"]["newInstance"])


class LegacyAndGuardBehaviour(unittest.TestCase):
    def test_without_context_no_records_are_produced(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        result = segments.execute_region_segments(
            runtime,
            [segments.RegionMethodCall("Z.ADJUST", "table",
                                       {"kind": "balance", "key": "gold", "delta": 5})],
            [])
        self.assertEqual(result.status, "segments_completed")
        self.assertEqual(len(runtime.region_records), 0)
        self.assertEqual(runtime.region_record_seq, 0)
        self.assertEqual(runtime.revision, 1)          # 段提交本身照常

    def test_incomplete_context_is_refused_before_payment(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        members_before = runtime.state.regions["table"].members
        result = segments.execute_region_segments(
            runtime,
            [segments.RegionMethodCall("Z.ADJUST", "table",
                                       {"kind": "balance", "key": "gold", "delta": 5})],
            [],
            record_context=_context_for(runtime, match_id=""),
        )
        self.assertEqual(result.status, "payment_error")
        self.assertIn("match_id", result.diagnostic["reason"])
        self.assertEqual(runtime.revision, 0)
        self.assertEqual(len(runtime.region_records), 0)
        self.assertEqual(runtime.state.regions["table"].members, members_before)
        self.assertNotIn("gold", runtime.state.regions["table"].balances)


class ReturnedCopiesDoNotWriteBack(unittest.TestCase):
    def test_mutating_the_returned_json_does_not_touch_runtime(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        segments.execute_region_segments(
            runtime,
            [segments.RegionMethodCall("Z.ADJUST", "table",
                                       {"kind": "balance", "key": "gold", "delta": 5})],
            [],
            record_context=_context_for(runtime),
        )
        copy = record_to_json(runtime.region_records[0])
        copy["regions"].clear()
        copy["calls"].clear()
        again = record_to_json(runtime.region_records[0])
        self.assertTrue(again["regions"])
        self.assertTrue(again["calls"])

    def test_sequence_is_stable_across_reads(self):
        runtime = _runtime()
        runtime.enter_state("main", "s1")
        segments.execute_region_segments(runtime, [],
                                         [segments.RegionMethodCall(
                                             "Z.FACE", "table",
                                             {"member": "a", "facing": "face_down"})],
                                         record_context=_context_for(runtime))
        ids_first = [record_to_json(one)["id"] for one in runtime.region_records]
        ids_second = [record_to_json(one)["id"] for one in runtime.region_records]
        self.assertEqual(ids_first, ids_second)


if __name__ == "__main__":
    unittest.main()
