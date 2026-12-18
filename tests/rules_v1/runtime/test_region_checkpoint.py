"""PLAN 85 第 1 步：`region_checkpoint.py` 的**纯准备**测试。

用**真实编译对象**（`_fixture_r202_batch.json`：ev1/ev2 都订阅 ev1 的 payment 段、
两条条件都是 `count(table.members) > 2`），不造 shape。

覆盖 PLAN 点名的正反例：
- 正向：两个候选、`order` 从 0 递增（记录序 → 定义序）；
- 反例：**先合法后 error → 零登记**；旧实例已登记**不重判**；
  条件目标与控制目标**不一致**即拒绝；队列未结清拒绝；replay 已登记 key 后
  条件变化**不重新判定**。
"""

from __future__ import annotations

import json
import pathlib
import sys
import unittest
from dataclasses import dataclass

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from compile_run_driver import build_package  # noqa: E402
from rules_v1.compiler import compile_package  # noqa: E402
from rules_v1.model.loader import load_method_catalog  # noqa: E402
from rules_v1.runtime import region_checkpoint as ckpt  # noqa: E402

FIXTURE = pathlib.Path("reports/deepseek/_fixture_r202_batch.json")
KIND = "region_segment_committed"


def compiled():
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    out, diagnostics = compile_package(
        build_package(doc), load_method_catalog(), {})
    assert out, f"夹具编译失败：{diagnostics[:2]}"
    return out


@dataclass
class FakeRegion:
    """区域运行值。`region_condition_values` 按**属性**读（`getattr`），不是 dict 键。"""

    members: list
    balances: dict
    stocks: dict


@dataclass
class FakeState:
    match_id: str = "m1"
    lifecycle: str = "active"
    regions: dict | None = None

    def __post_init__(self):
        if self.regions is None:
            self.regions = {"table": FakeRegion(members=["a", "b", "c"],
                                                balances={}, stocks={})}


@dataclass
class FakeRecord:
    """**记录**的形状：`kind` 必填、`eventId` 是**来源事件**（不是订阅者）。"""

    id: str
    kind: str
    matchId: str
    authorDigest: str
    eventId: str
    segment: str
    flowId: str
    deliveryInstances: tuple[str, ...]


@dataclass
class FakeRuntime:
    compiled: object
    state: FakeState
    region_records: tuple
    flow_states: dict
    flow_instance_ids: dict
    revision: int = 2


@dataclass
class FakeQueue:
    """真实端口把 active/pending 放在 `port.queue` 下（R207-QUEUE01）。"""

    active: object = None
    pending: tuple = ()


@dataclass
class FakePort:
    runtime: object
    queue: object = None
    status: str = "idle"

    def __post_init__(self):
        if self.queue is None:
            self.queue = FakeQueue()


def runtime_for(events=("ev1",), members=("a", "b", "c"),
                instance="main#1", records=1):
    """构造一份 runtime。

    `records` 是**来源记录**条数；每条记录的 `eventId` 都是 `ev1`（来源事件），
    而夹具里 ev1/ev2 的 `trigger.eventId` 都指向 `ev1` —— 于是**同一条记录命中两个事件**。
    """
    comp = compiled()
    # 记录必须带**编译产物的真实摘要**（83 匹配要求非空）
    digest = str(getattr(comp, "authorDigest", "") or "")
    made = []
    for index in range(1, records + 1):
        made.append(FakeRecord(
            id=f"rm-1#rec{index}", kind=KIND, matchId="m1",
            authorDigest=digest, eventId="ev1", segment="payment",
            flowId="main", deliveryInstances=("main#1",),
        ))
    state = FakeState(match_id="m1", lifecycle="active",
                      regions={"table": FakeRegion(members=list(members),
                                                   balances={}, stocks={})})
    return FakeRuntime(
        compiled=comp, state=state, region_records=tuple(made),
        flow_states={"main": "s1"}, flow_instance_ids={"main": instance},
        revision=2)


def prepare(rt, *, keys=(), plan_source="author", session_closed=False,
            port=None):
    port = port or FakePort(runtime=rt)
    return ckpt.prepare_region_checkpoint(
        rt, port, keys, session_id="rs-1", plan_source=plan_source,
        session_closed=session_closed)


class PreparedTest(unittest.TestCase):
    def test_two_candidates_with_stable_order(self):
        out = prepare(runtime_for())
        self.assertEqual(out.status, ckpt.PREPARED)
        self.assertEqual(len(out.candidates), 2)
        # order 从 0 递增，按**记录序 → 定义序**
        self.assertEqual([c.order for c in out.candidates], [0, 1])
        self.assertEqual([c.key[1] for c in out.candidates], ["ev1", "ev2"])
        # source_instance 只用 83 给的原送达实例
        for one in out.candidates:
            self.assertEqual(one.source_instance, "main#1")
            self.assertEqual(one.source_instance, one.key[2])
            self.assertEqual(one.priority, 1 if one.key[1] == "ev1" else 2)
            self.assertEqual(one.flow_id, "main")
            self.assertEqual(one.source_state, "s1")

    def test_candidate_is_not_selected(self):
        out = prepare(runtime_for())
        # 只有"等待裁决"语义 —— 没有任何获选/额度字段
        payload = ckpt.prepared_to_json(out)
        self.assertEqual(payload["status"], "prepared")
        for one in payload["candidates"]:
            self.assertNotIn("selected", one)
            self.assertNotIn("granted", one)
        # 两个候选都是 candidate 状态
        self.assertEqual({e["status"] for e in payload["entries"]},
                         {"candidate"})

    def test_public_json_has_no_full_plan(self):
        out = prepare(runtime_for())
        payload = ckpt.prepared_to_json(out)
        for one in payload["candidates"]:
            # 公开只给计划来源与两段调用 ID，不给完整方法计划
            self.assertNotIn("plan", one)
            self.assertIn("paymentInvocationIds", one)
            self.assertIn("resultInvocationIds", one)
        # key 用对象，不是拼接字符串
        self.assertIsInstance(payload["candidates"][0]["key"], dict)

    def test_registered_keys_are_skipped_not_rejudged(self):
        """已登记的 key **不重判**：第二次准备返回 no_new_matches。"""
        rt = runtime_for()
        first = prepare(rt)
        self.assertEqual(first.status, ckpt.PREPARED)
        second = prepare(rt, keys=first.keys)
        self.assertEqual(second.status, ckpt.NO_NEW_MATCHES)
        self.assertEqual(second.candidates, ())
        self.assertEqual(second.entries, ())

    def test_members_change_does_not_rejudge_registered(self):
        """已登记后成员从 3→2（条件翻成 hold）**不重判**旧候选。"""
        rt3 = runtime_for()
        first = prepare(rt3)
        self.assertEqual(first.status, ckpt.PREPARED)
        # 同一 runtime 下把成员改成 2（条件不再成立）
        rt3.state.regions["table"].members = ["a", "b"]
        again = prepare(rt3, keys=first.keys)
        self.assertEqual(again.status, ckpt.NO_NEW_MATCHES)
        self.assertEqual(again.candidates, ())

    def test_hold_entries_are_registered_without_candidate(self):
        """条件不成立（成员 2 个）→ 登记 hold，不生成候选。"""
        out = prepare(runtime_for(members=("a", "b")))
        self.assertEqual(out.status, ckpt.PREPARED)
        self.assertEqual(out.candidates, ())
        self.assertEqual({e.status for e in out.entries}, {"hold"})

    def test_empty_matches_is_no_new_matches(self):
        """**没有记录 = 没有新匹配**（不是顺序缺失）；不建空检查点。"""
        rt = runtime_for(records=0)
        out = prepare(rt)
        self.assertEqual(out.status, ckpt.NO_NEW_MATCHES)
        self.assertEqual(out.candidates, ())
        self.assertEqual(out.entries, ())


class GateTest(unittest.TestCase):
    def test_reject_order_and_codes(self):
        rt = runtime_for()
        cases = [
            ({"session_closed": True}, ckpt.REJECT_SESSION_CLOSED),
            ({"plan_source": "experiment"}, ckpt.REJECT_AUTHOR_MODE_REQUIRED),
        ]
        for kwargs, code in cases:
            out = prepare(rt, **kwargs)
            self.assertEqual(out.status, ckpt.REJECTED, kwargs)
            self.assertEqual(out.diagnostics[0]["code"], code)

    def test_match_ended(self):
        rt = runtime_for()
        rt.state.lifecycle = "ended"
        out = prepare(rt)
        self.assertEqual(out.diagnostics[0]["code"], ckpt.REJECT_MATCH_ENDED)

    def test_port_runtime_mismatch(self):
        rt = runtime_for()
        other = runtime_for()
        out = prepare(rt, port=FakePort(runtime=other))
        self.assertEqual(out.diagnostics[0]["code"], ckpt.REJECT_PORT_MISMATCH)

    def test_queue_not_drained(self):
        """**R207-QUEUE01**：读真实 `port.queue.active` / `port.queue.pending`。"""
        rt = runtime_for()
        for port in (FakePort(runtime=rt, queue=FakeQueue(active="item-1")),
                     FakePort(runtime=rt, queue=FakeQueue(pending=({"itemId": "x"},)))):
            out = prepare(rt, port=port)
            self.assertEqual(out.diagnostics[0]["code"],
                             ckpt.REJECT_QUEUE_NOT_DRAINED)

    def test_missing_queue_is_port_error(self):
        """**缺队列对象**本身是拒绝理由，不能当成"空队列"放行。"""
        rt = runtime_for()

        @dataclass
        class NoQueuePort:
            runtime: object
            status: str = "idle"

        out = prepare(rt, port=NoQueuePort(runtime=rt))
        self.assertEqual(out.diagnostics[0]["code"], ckpt.REJECT_PORT_ERROR)

    def test_top_level_queue_attrs_are_not_read(self):
        """旧实现误读 `port.active`/`port.pending`（顶层）—— 现在不许再看它们。"""
        rt = runtime_for()

        @dataclass
        class DecoyPort:
            runtime: object
            active: object = "decoy-active"     # 顶层诱饵：**不该被读**
            pending: tuple = (("decoy",),)
            queue: object = None
            status: str = "idle"

            def __post_init__(self):
                self.queue = FakeQueue()        # 真实队列是空的

        out = prepare(rt, port=DecoyPort(runtime=rt))
        # 顶层有 active/pending，但真实 queue 是空的 → **应当放行准备**
        self.assertEqual(out.status, ckpt.PREPARED)

    def test_port_error(self):
        rt = runtime_for()
        out = prepare(rt, port=FakePort(runtime=rt, status="error"))
        self.assertEqual(out.diagnostics[0]["code"], ckpt.REJECT_PORT_ERROR)

    def test_no_records_is_not_a_rejection(self):
        """空记录应按 PLAN 返回 no_new_matches，而不是具名拒绝。"""
        rt = runtime_for()
        rt.region_records = ()
        out = prepare(rt)
        self.assertEqual(out.status, ckpt.NO_NEW_MATCHES)


class BatchAllOrNothingTest(unittest.TestCase):
    """**整批要么全成要么全不成** —— 先合法后出错时零登记。"""

    def _with_compiled(self, rt, doc):
        """换成改过的文档编译产物，并**同步记录的 authorDigest**。

        83 的摘要门会挡住摘要不符的记录；不同步就测不到"求值错误"，
        只会看到 `match_failed`（那是我夹具的问题，不是产品行为）。
        """
        comp, diagnostics = compile_package(
            build_package(doc), load_method_catalog(), {})
        self.assertTrue(comp, f"改过的文档编译失败：{diagnostics[:2]}")
        rt.compiled = comp
        digest = str(getattr(comp, "authorDigest", "") or "")
        rt.region_records = tuple(
            FakeRecord(id=one.id, kind=one.kind, matchId=one.matchId,
                       authorDigest=digest, eventId=one.eventId,
                       segment=one.segment, flowId=one.flowId,
                       deliveryInstances=one.deliveryInstances)
            for one in rt.region_records)
        return rt

    def _break_second(self, rt):
        """把 ev2 的条件图改成读一个不存在的字段 → 该项求值 error。"""
        doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
        for event in doc["events"]:
            if event["id"] == "ev2":
                for node in event["condition"]["graph"]["nodes"]:
                    if node.get("id") == "mem":
                        node["readField"] = "no_such_field"
        return self._with_compiled(rt, doc)

    def _break_runtime_value(self, rt):
        """让区域**没有** `members` 字段 → 条件读不到，求值 `error`。

        R474 已证这种输入的真实返回是
        `kind=error`、`reason` 空、`diagnostics=['exit go: field not readable: table.members']`。
        我不改条件图里的坏字段：那会被**编译期**拒（`COMPILE-006`），
        根本到不了求值阶段 —— 那是产品正确行为，不能当"求值错误"的样本。
        """
        @dataclass
        class NoMembersRegion:
            balances: dict
            stocks: dict

        rt.state.regions["table"] = NoMembersRegion(balances={}, stocks={})
        return rt

    def test_error_after_legal_gives_zero_entries(self):
        """**先合法后 error → 零登记**（整批要么全成要么全不成）。

        这里**打桩** `evaluate_region_match_batch` 直接给出「第一项 candidate、
        第二项 error」的批次视图，因为走真实求值路径造不出 error：
        `region_condition_values` 会把缺失的 `members` 补成空列表，
        于是 `count(...)>2` 只是 `hold`（不是 error）。
        R474 里那个 error 是**绕过** `region_condition_values` 手工喂值得到的，
        与检查点走的路不同 —— 所以那条不能当这里的样本。
        本测试验的是**模块的拒绝行为**（整批零登记），不是"怎么造 error"。
        """
        from rules_v1.runtime import region_condition_batch as batchmod
        from rules_v1.runtime.region_condition_batch import (
            ConditionBatchItem,
            RegionConditionBatchView,
        )

        def item(kind, event_id, **kw):
            return ConditionBatchItem(
                recordId="rm-1#rec1", eventId=event_id, targetInstance="main#1",
                segment="payment", evaluated=True, conditionKind=kind,
                ok=(kind == "candidate"), reason=kw.get("reason", ""),
                exitId="go", target="s2",
                diagnostics=tuple(kw.get("diagnostics", ())),
                conflicted=tuple(kw.get("conflicted", ())))

        fake = RegionConditionBatchView(
            ok=True, sessionId="rs-1", matchId="m1", authorDigest="d",
            revision=2, flowStates=(("main", "s1"),),
            flowInstances=(("main", "main#1"),), recordCount=1,
            items=(item("candidate", "ev1"),
                   item("error", "ev2", reason="",
                        diagnostics=("exit go: field not readable: table.members",))),
            hasErrors=True)

        original = batchmod.evaluate_region_match_batch
        original_here = ckpt.evaluate_region_match_batch
        ckpt.evaluate_region_match_batch = lambda *_a, **_k: fake
        try:
            out = prepare(runtime_for())
        finally:
            ckpt.evaluate_region_match_batch = original_here
            batchmod.evaluate_region_match_batch = original

        self.assertEqual(out.status, ckpt.REJECTED)
        # **零登记**：一条都不返回（第一项本来合法也不行）
        self.assertEqual(out.keys, ())
        self.assertEqual(out.entries, ())
        self.assertEqual(out.candidates, ())
        self.assertEqual(out.diagnostics[0]["code"], ckpt.REJECT_BATCH_ERRORS)
        # **保原诊断**
        joined = " ".join(d["message"] for d in out.diagnostics)
        self.assertIn("table.members", joined)

    def test_conflict_also_gives_zero_entries(self):
        """**冲突出口也整批拒绝**，并**保冲突出口名**（85 的拒绝集合须含 conflict）。"""
        from rules_v1.runtime.region_condition_batch import (
            ConditionBatchItem,
            RegionConditionBatchView,
        )

        fake = RegionConditionBatchView(
            ok=True, sessionId="rs-1", matchId="m1", authorDigest="d",
            revision=2, flowStates=(("main", "s1"),),
            flowInstances=(("main", "main#1"),), recordCount=1,
            items=(ConditionBatchItem(
                recordId="rm-1#rec1", eventId="ev1", targetInstance="main#1",
                segment="payment", evaluated=True, conditionKind="conflict",
                ok=False, reason="两个出口同时成立", exitId="", target="",
                diagnostics=(), conflicted=("yes", "also")),),
            hasErrors=False)

        original_here = ckpt.evaluate_region_match_batch
        ckpt.evaluate_region_match_batch = lambda *_a, **_k: fake
        try:
            out = prepare(runtime_for())
        finally:
            ckpt.evaluate_region_match_batch = original_here

        self.assertEqual(out.status, ckpt.REJECTED)
        self.assertEqual(out.candidates, ())
        self.assertEqual(out.diagnostics[0]["code"], ckpt.REJECT_CONFLICT)
        joined = " ".join(d["message"] for d in out.diagnostics)
        self.assertIn("yes", joined)
        self.assertIn("also", joined)

    def test_condition_control_mismatch_is_rejected(self):
        """条件目标(s1) 与保存计划控制(s2) 不一致 → 具名拒绝，不任选其一。"""
        doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
        for event in doc["events"]:
            if event["id"] == "ev1":
                event["condition"]["graph"]["exits"][0]["target"] = "s1"
        rt = self._with_compiled(runtime_for(), doc)
        out = prepare(rt)
        self.assertEqual(out.status, ckpt.REJECTED)
        self.assertEqual(out.diagnostics[0]["code"],
                         ckpt.REJECT_CONDITION_CONTROL_MISMATCH)
        self.assertEqual(out.entries, ())
        self.assertEqual(out.candidates, ())


class SameNameTargetTest(unittest.TestCase):
    def test_exits_not_empty_for_same_state_target(self):
        """**同名目标仍使源实例退出** —— exits 不能因 source==target 变空。"""
        out = prepare(runtime_for())
        self.assertGreater(len(out.candidates), 0)
        for one in out.candidates:
            self.assertEqual(one.exits, (one.source_instance,))
            self.assertEqual(one.depends, (one.source_instance,))


if __name__ == "__main__":
    unittest.main()
