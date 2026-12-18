"""PLAN 85 第 2 步：会话级 `freeze_region_checkpoint` / `view_region_checkpoint`。

关键纪律（PLAN 原文）：
- 幂等按 **`commandId` + 规范 operation/args** 查**完整会话期缓存**
  （不是只用 `last_command`）；
- **成功才安装**：一次性写 `registered_keys`/`checkpoints`/回执并推进 `checkpoint_seq`；
  失败**不增加** seq/keys/checkpoint；
- `no_new_matches` 可缓存回执但**不造检查点**；
- **不改 `runtime.revision`**；旧显式 command 缓存语义不变；
- **身份隔离**：拿旧 id 到新会话查不到。
"""

from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")

from region_event_session import (  # noqa: E402
    RegionEventDebugPort,
    RegionEventSessionManager,
)
from rules_v1.runtime.match_runtime import MatchRuntime  # noqa: E402

FIXTURE = pathlib.Path("reports/deepseek/_fixture_r202_batch.json")


def open_author_session(manager, plan_source="author"):
    """用真实夹具建会话。

    **author 模式只接 `eventId`**：两段来自保存的规则，客户端不能覆盖
    （带 `paymentInvocationIds` 会被拒）。
    """
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    entry = {"eventId": "ev1"}
    if plan_source == "experiment":
        # **experiment 模式必须自己给两段**；author 模式反过来不许给
        entry["paymentInvocationIds"] = ["pay1"]
        entry["resultInvocationIds"] = []
    return manager.open({
        "package": doc,
        # `regions` 是**列表**：[{"id":..., "members":[...]}]
        "setup": {"regions": [{"id": "table", "members": ["a", "b", "c"]}]},
        "entries": [entry],
        "planSource": plan_source,
    })


def step_once(manager, session_id, command_id="step-1"):
    """走一步真实命令，产生支付记录。"""
    return manager.command(session_id, command_id, "step", {})


class FreezeTest(unittest.TestCase):
    def setUp(self):
        self.manager = RegionEventSessionManager()

    def _open_with_records(self):
        opened = open_author_session(self.manager)
        self.assertTrue(opened.get("ok"), opened)
        session_id = opened["sessionId"]
        stepped = step_once(self.manager, session_id)
        self.assertTrue(stepped.get("ok"), stepped)
        return session_id

    def test_freeze_creates_checkpoint_and_entries(self):
        session_id = self._open_with_records()
        out = self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["status"], "frozen")
        checkpoint = out["checkpoint"]
        self.assertEqual(checkpoint["protocolVersion"], "region-checkpoint/1")
        self.assertEqual(checkpoint["seq"], 1)
        self.assertGreater(len(checkpoint["entries"]), 0)
        # **真实链的实际行为**：事件提交后流程跳到 s2、记录的 main#1 已关闭，
        # 所以这里登记的是 delivery_closed（**关闭是原身份终态**），不产生候选。
        # 候选产生需要"记录在实例仍活时"（如支付成功、结果失败），
        # 那条路径由第 1 步单测（fake runtime）与 84 的证据覆盖。
        self.assertEqual({one["status"] for one in checkpoint["entries"]},
                         {"delivery_closed"})
        for one in checkpoint["entries"]:
            # 关闭项保**原送达身份**
            self.assertEqual(one["key"]["targetInstance"], "main#1")

    def test_does_not_advance_runtime_revision(self):
        session_id = self._open_with_records()
        session = self.manager.sessions[session_id]
        before = session.runtime.revision
        self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        self.assertEqual(session.runtime.revision, before)

    def test_same_command_id_returns_original_deep_copy(self):
        """**隔一次其他命令后重试**仍返回同一检查点（PLAN 第 5 步）。"""
        session_id = self._open_with_records()
        first = self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        # 中间插一条别的命令
        self.manager.command(session_id, "status-1", "status", {})
        again = self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        self.assertEqual(first["checkpoint"]["checkpointId"],
                         again["checkpoint"]["checkpointId"])
        self.assertEqual(first["checkpoint"]["seq"], again["checkpoint"]["seq"])
        # **深复制**：改返回值不反写
        again["checkpoint"]["checkpointId"] = "hacked"
        third = self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        self.assertNotEqual(third["checkpoint"]["checkpointId"], "hacked")

    def test_second_freeze_with_new_id_is_no_new_matches(self):
        """已登记 key 不再重判 → 换 commandId 再冻结得到 `no_new_matches`。"""
        session_id = self._open_with_records()
        first = self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        self.assertEqual(first["status"], "frozen")
        second = self.manager.freeze_region_checkpoint(session_id, "freeze-2")
        self.assertEqual(second["status"], "no_new_matches")
        # **不造检查点、不推进 seq**
        session = self.manager.sessions[session_id]
        self.assertEqual(session.checkpoint_seq, 1)
        self.assertEqual(len(session.checkpoints), 1)

    def test_no_new_matches_receipt_is_cached(self):
        session_id = self._open_with_records()
        self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        first = self.manager.freeze_region_checkpoint(session_id, "freeze-2")
        again = self.manager.freeze_region_checkpoint(session_id, "freeze-2")
        self.assertEqual(first["status"], again["status"])
        self.assertIsNone(again["checkpoint"])

    def test_freeze_right_after_open_is_queue_not_drained(self):
        """**open 之后队列本来就没结清**（还有待处理项）→ 必须拒绝。

        R207-QUEUE01 之前这条门读错了地方（读 `port.pending`），于是"没 step 就冻结"
        被放行并返回 `no_new_matches` —— 那是**误放行**。真实行为应是拒绝：
        `queue.pending` 里有 `open` 排进去的事项。
        """
        opened = open_author_session(self.manager)
        session_id = opened["sessionId"]
        port = self.manager.sessions[session_id].port
        # 前提：open 后队列确实**没**结清
        self.assertTrue(port.queue.pending, "open 后应还有待处理项")
        out = self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        self.assertFalse(out["ok"], out)
        self.assertEqual(out["error"]["stage"], "queue_not_drained")
        session = self.manager.sessions[session_id]
        self.assertEqual(session.checkpoint_seq, 0)
        self.assertEqual(len(session.checkpoints), 0)
        self.assertEqual(len(session.registered_keys), 0)

    def test_no_new_matches_when_queue_drained_but_nothing_registrable(self):
        """队列结清后、**已登记全部 key** → `no_new_matches`（不造检查点）。"""
        session_id = self._open_with_records()
        first = self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        self.assertEqual(first["status"], "frozen")
        second = self.manager.freeze_region_checkpoint(session_id, "freeze-2")
        self.assertTrue(second["ok"], second)
        self.assertEqual(second["status"], "no_new_matches")
        self.assertIsNone(second["checkpoint"])
        session = self.manager.sessions[session_id]
        self.assertEqual(session.checkpoint_seq, 1)
        self.assertEqual(len(session.checkpoints), 1)

    def test_experiment_session_is_rejected(self):
        """非 author 会话拒绝（PLAN：只在 author 会话开放）。"""
        opened = open_author_session(self.manager, plan_source="experiment")
        self.assertTrue(opened.get("ok"), opened)
        session_id = opened["sessionId"]
        out = self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["stage"], "author_mode_required")
        session = self.manager.sessions[session_id]
        self.assertEqual(session.checkpoint_seq, 0)
        self.assertEqual(len(session.registered_keys), 0)

    def test_queue_not_drained_is_rejected(self):
        session_id = self._open_with_records()
        session = self.manager.sessions[session_id]
        # **R207-QUEUE01**：真实队列在 port.queue 下，不是端口顶层
        session.port.queue.pending = ({"itemId": "pending-1"},)
        out = self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["stage"], "queue_not_drained")

    def test_unknown_session_and_shape(self):
        out = self.manager.freeze_region_checkpoint("rs-nope", "freeze-1")
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["stage"], "session")
        for bad in ("", None, 5):
            out = self.manager.freeze_region_checkpoint(bad, "freeze-1")
            self.assertEqual(out["error"]["stage"], "request")
        session_id = self._open_with_records()
        out = self.manager.freeze_region_checkpoint(session_id, "")
        self.assertEqual(out["error"]["stage"], "request")

    def test_closed_session_is_rejected(self):
        session_id = self._open_with_records()
        self.manager.sessions[session_id].closed = True
        out = self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["stage"], "session")

    def test_old_explicit_command_cache_is_untouched(self):
        """freeze 用**独立命名空间**：不覆盖 `last_command`/`last_reply`。"""
        session_id = self._open_with_records()
        session = self.manager.sessions[session_id]
        before = (session.last_command, session.last_reply)
        self.manager.freeze_region_checkpoint(session_id, "freeze-1")
        self.assertEqual(session.last_command, before[0])
        self.assertEqual(session.last_reply, before[1])
        # 反过来：旧 command 的幂等也照旧
        reply = self.manager.command(session_id, "status-2", "status", {})
        self.assertTrue(reply.get("ok"), reply)


class ViewTest(unittest.TestCase):
    def setUp(self):
        self.manager = RegionEventSessionManager()
        opened = open_author_session(self.manager)
        self.session_id = opened["sessionId"]
        step_once(self.manager, self.session_id)
        frozen = self.manager.freeze_region_checkpoint(self.session_id, "freeze-1")
        self.checkpoint_id = frozen["checkpoint"]["checkpointId"]

    def test_view_one(self):
        out = self.manager.view_region_checkpoint(self.session_id, self.checkpoint_id)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["checkpoint"]["checkpointId"], self.checkpoint_id)
        # 公开 JSON 不含完整内部方法计划
        for one in out["checkpoint"]["candidates"]:
            self.assertNotIn("plan", one)
            self.assertIn("paymentInvocationIds", one)
        # 真实链这里是 delivery_closed（同上）
        self.assertGreater(len(out["checkpoint"]["entries"]), 0)

    def test_view_list(self):
        out = self.manager.view_region_checkpoint(self.session_id)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(out["checkpoints"]), 1)
        self.assertEqual(out["checkpoints"][0]["checkpointId"], self.checkpoint_id)

    def test_view_copy_does_not_write_back(self):
        first = self.manager.view_region_checkpoint(self.session_id, self.checkpoint_id)
        first["checkpoint"]["entries"][0]["status"] = "hacked"
        first["checkpoint"]["revision"] = -1
        again = self.manager.view_region_checkpoint(self.session_id, self.checkpoint_id)
        self.assertNotEqual(again["checkpoint"]["entries"][0]["status"], "hacked")
        self.assertNotEqual(again["checkpoint"]["revision"], -1)

    def test_unknown_checkpoint(self):
        out = self.manager.view_region_checkpoint(self.session_id, "ck-nope")
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["stage"], "unknown_checkpoint")

    def test_other_session_cannot_view(self):
        """**身份隔离**：拿旧 id 到新会话查不到。"""
        other = open_author_session(self.manager)
        other_id = other["sessionId"]
        out = self.manager.view_region_checkpoint(other_id, self.checkpoint_id)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["stage"], "unknown_checkpoint")

    def test_closed_session_cannot_view(self):
        self.manager.sessions[self.session_id].closed = True
        out = self.manager.view_region_checkpoint(self.session_id, self.checkpoint_id)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error"]["stage"], "session")


if __name__ == "__main__":
    unittest.main()
