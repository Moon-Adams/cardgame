"""86 第 3 步（会话层）：用 C277 的真实样例冻结候选并裁决。

样例 `default-author.json`（C 提供）：

- `table` 区域，成员 `a`/`b`/`c`；
- 作者初始事项 `ev1`：支付段 `pay1`（`Z.ADJUST` +5 **提交**）、
  结果段 `badFace`（`Z.FACE` 翻**不存在的** `ghost` → **被拒**），
  于是**源实例保留**；
- `ev2` 订阅 `ev1` 的 payment 段，额度 `{max: 1}`（**只有 max**，period 省略）。

于是：单步 `ev1` → 支付 +5 提交、结果被拒 → 冻结得**恰一个**候选 `ev2`。
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from region_event_session import RegionEventSessionManager  # noqa: E402

SAMPLE = pathlib.Path(
    "reports/codex/TASK-00-15/20261130-round277/default-author.json")


def _package() -> dict:
    doc = json.loads(SAMPLE.read_text(encoding="utf-8"))
    # **R277-3**：	able 的成员 a/b/c 用**摆放**进区（initialize_match
    # 读 definitions + initialSetup.cards + initialSetup.placements，
    # 不读 initialSetup.regions）。
    doc["initialSetup"] = {
        "cards": [],
        "players": ["p1"],
        "regions": [],
        "placements": [
            {"member": "a", "region": "table"},
            {"member": "b", "region": "table"},
            {"member": "c", "region": "table"},
        ],
    }
    return doc


def _open(manager: RegionEventSessionManager) -> dict:
    return manager.open({
        "package": _package(),
        "planSource": "author",
        "entries": [{"eventId": "ev1", "payment": [], "result": []}],
        "selections": [],
    })


class TestFreezeRealCandidate(unittest.TestCase):
    def test_step_then_freeze_yields_exactly_one_candidate(self):
        """单步 `ev1` 后冻结：**恰一个**候选（`ev2`），且明细对得上。"""
        manager = RegionEventSessionManager()
        opened = _open(manager)
        self.assertTrue(opened.get("ok"), opened)
        session_id = opened["sessionId"]

        stepped = manager.command(session_id, "s1", "step", {})
        self.assertTrue(stepped.get("ok"), stepped)
        # 支付提交、结果被拒 → 事项终态 failed，但支付留下记录
        records = stepped.get("regionCommitRecords") or []
        self.assertTrue(records, "支付段应留下提交记录")
        self.assertIn("payment", [one.get("segment") for one in records])

        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        self.assertEqual(frozen.get("status"), "frozen", frozen)
        candidates = frozen["checkpoint"].get("candidates") or []
        self.assertEqual(len(candidates), 1,
                         f"应恰有一个候选，实际 {len(candidates)}")
        self.assertEqual(candidates[0]["key"]["eventId"], "ev2")
        # 原实例保留（结果段被拒，不转移）
        self.assertEqual(candidates[0]["sourceInstance"], "main#1")

    def test_arbitrate_default_max_one(self):
        """默认 `{max: 1}` 能裁决：获选、入队一项、扣额 1。"""
        manager = RegionEventSessionManager()
        opened = _open(manager)
        self.assertTrue(opened.get("ok"), opened)
        session_id = opened["sessionId"]
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        self.assertEqual(frozen.get("status"), "frozen", frozen)
        checkpoint_id = frozen["checkpoint"]["checkpointId"]

        arb = manager.arbitrate_region_checkpoint(session_id, "a1", checkpoint_id)
        self.assertTrue(arb.get("ok"), arb)
        self.assertEqual(len(arb.get("queued") or []), 1,
                         f"应入队一项，实际 {arb.get('queued')}")
        consumed = arb.get("consumed") or []
        self.assertEqual(len(consumed), 1, consumed)
        self.assertEqual(consumed[0]["amount"], 1)
        # 端口状态与 pending 一致
        queue = arb.get("queue") or {}
        self.assertEqual(len(queue.get("pending") or []), 1)
        self.assertNotEqual(queue.get("status"), "completed",
                            "pending 非空时不能报 completed")

    def test_retry_records_quota_once(self):
        """同命令与同冻结点两种重试：额度**只记一次**。"""
        manager = RegionEventSessionManager()
        opened = _open(manager)
        self.assertTrue(opened.get("ok"), opened)
        session_id = opened["sessionId"]
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        checkpoint_id = frozen["checkpoint"]["checkpointId"]

        first = manager.arbitrate_region_checkpoint(session_id, "a1", checkpoint_id)
        used_after_first = dict(manager.sessions[session_id].quota_used)
        self.assertEqual(sum(used_after_first.values()), 1)

        # 同命令重试
        again = manager.arbitrate_region_checkpoint(session_id, "a1", checkpoint_id)
        self.assertEqual(again.get("queued"), first.get("queued"))
        # 同冻结点换命令
        replay = manager.arbitrate_region_checkpoint(session_id, "a2", checkpoint_id)
        self.assertTrue(replay.get("replayed"))
        # 额度仍是 1
        self.assertEqual(dict(manager.sessions[session_id].quota_used),
                         used_after_first)
        self.assertEqual(sum(manager.sessions[session_id].quota_used.values()), 1)



class TestStaleCheckpointR278(unittest.TestCase):
    """C278：冻结后运行时又推进过 → 该冻结点过期，不能入队也不能扣额。"""

    def _frozen(self):
        manager = RegionEventSessionManager()
        opened = _open(manager)
        if not opened.get("ok"):
            return None, None, None, None
        session_id = opened["sessionId"]
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        if frozen.get("status") != "frozen":
            return None, None, None, None
        return manager, session_id, frozen, frozen["checkpoint"]["checkpointId"]

    def test_stale_revision_is_rejected_without_side_effects(self):
        manager, session_id, frozen, checkpoint_id = self._frozen()
        if manager is None:
            self.skipTest("样例没冻出检查点")
        session = manager.sessions[session_id]
        pending_before = list(session.port.queue.pending)
        used_before = dict(session.quota_used)
        rng_before = session.runtime.rng.getstate()

        # 把 revision 调高一版（模拟冻结后运行时又推进）
        session.runtime.revision = int(session.runtime.revision) + 1

        reply = manager.arbitrate_region_checkpoint(
            session_id, "a1", checkpoint_id)
        self.assertFalse(reply.get("ok"), reply)
        self.assertEqual(reply.get("queued"), [])
        stage = (reply.get("error") or {}).get("stage")
        self.assertEqual(stage, "revision", reply.get("error"))

        # **队列、账、随机都没动**
        self.assertEqual(list(session.port.queue.pending), pending_before)
        self.assertEqual(dict(session.quota_used), used_before)
        self.assertEqual(session.runtime.rng.getstate(), rng_before)

    def test_stale_checkpoint_does_not_poison_later_valid_one(self):
        """过期被拒**不留回执**：同一个 commandId 之后仍可用于有效裁决。"""
        manager, session_id, frozen, checkpoint_id = self._frozen()
        if manager is None:
            self.skipTest("样例没冻出检查点")
        session = manager.sessions[session_id]
        original = int(session.runtime.revision)
        session.runtime.revision = original + 1
        stale = manager.arbitrate_region_checkpoint(
            session_id, "a1", checkpoint_id)
        self.assertFalse(stale.get("ok"), stale)
        # 恢复 revision 后同一个 commandId 应该能成功（过期没写回执）
        session.runtime.revision = original
        fresh = manager.arbitrate_region_checkpoint(
            session_id, "a1", checkpoint_id)
        self.assertTrue(fresh.get("ok"), fresh)
        self.assertEqual(len(fresh.get("queued") or []), 1)



EXPLICIT_SAMPLE = pathlib.Path(
    "reports/codex/TASK-00-15/20261130-round277/explicit-author.json")


def _explicit_package() -> dict:
    doc = json.loads(EXPLICIT_SAMPLE.read_text(encoding="utf-8"))
    doc["initialSetup"] = {
        "cards": [],
        "players": ["p1"],
        "regions": [],
        "placements": [
            {"member": "a", "region": "table"},
            {"member": "b", "region": "table"},
            {"member": "c", "region": "table"},
        ],
    }
    return doc


class TestExplicitStateR278(unittest.TestCase):
    """显式 `period: "state"` 的账要用**实例**（main#1），不是状态名 `s1`。"""

    def _arbitrated(self, package):
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": package, "planSource": "author",
            "entries": [{"eventId": "ev1", "payment": [], "result": []}],
            "selections": []})
        if not opened.get("ok"):
            return None, None, None
        session_id = opened["sessionId"]
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        if frozen.get("status") != "frozen":
            return None, None, None
        reply = manager.arbitrate_region_checkpoint(
            session_id, "a1", frozen["checkpoint"]["checkpointId"])
        return manager, session_id, reply

    def test_explicit_state_uses_instance_not_state_name(self):
        manager, session_id, reply = self._arbitrated(_explicit_package())
        if manager is None:
            self.skipTest("显式样例没冻出检查点")
        self.assertTrue(reply.get("ok"), reply)
        # 账里的 periodInstance 必须是**实例**，不是状态名 s1
        consumed = reply.get("consumed") or []
        self.assertEqual(len(consumed), 1, consumed)
        key = consumed[0]["key"]
        # key = [eventId, periodKind, periodInstance, ownerId]
        self.assertEqual(key[1], "state")
        self.assertNotEqual(key[2], "s1", "不能用状态名当实状态身份")
        self.assertTrue(str(key[2]).startswith("main#"),
                        f"期实例应是流程实例，实际 {key[2]}")

    def test_default_and_explicit_agree_on_instance(self):
        """默认 `{max:1}` 与显式 `period:"state"` 得到**同一个**期实例语义。"""
        _m1, _s1, default_reply = self._arbitrated(_package())
        _m2, _s2, explicit_reply = self._arbitrated(_explicit_package())
        if default_reply is None or explicit_reply is None:
            self.skipTest("样例没冻出检查点")
        self.assertTrue(default_reply.get("ok"), default_reply)
        self.assertTrue(explicit_reply.get("ok"), explicit_reply)
        d_key = (default_reply.get("consumed") or [{}])[0]["key"]
        e_key = (explicit_reply.get("consumed") or [{}])[0]["key"]
        self.assertEqual(d_key[1], "state")
        self.assertEqual(e_key[1], "state")
        self.assertTrue(str(d_key[2]).startswith("main#"))
        self.assertTrue(str(e_key[2]).startswith("main#"))



class TestSamePriorityDrawR280(unittest.TestCase):
    """两个同优先级候选 → 抽签，恰好一个获选、只扣一次额。"""

    def _package_with_twin(self) -> dict:
        """把 ev2 复制成同优先级 ev3（都订阅 ev1 的 payment）。"""
        doc = _package()
        twins = [one for one in doc["events"] if one.get("id") == "ev2"]
        self.assertEqual(len(twins), 1, "样例里应有 ev2")
        twin = json.loads(json.dumps(twins[0]))
        twin["id"] = "ev3"
        # 同优先级 —— 这样才会进抽签
        doc["events"].append(twin)
        return doc

    def test_draw_works_with_two_same_priority_candidates(self):
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": self._package_with_twin(),
            "planSource": "author",
            "entries": [{"eventId": "ev1", "payment": [], "result": []}],
            "selections": [],
        })
        self.assertTrue(opened.get("ok"), opened)
        session_id = opened["sessionId"]
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        self.assertEqual(frozen.get("status"), "frozen", frozen)
        candidates = frozen["checkpoint"].get("candidates") or []
        self.assertEqual(len(candidates), 2,
                         f"应有 2 个候选，实际 {[c['key']['eventId'] for c in candidates]}")

        reply = manager.arbitrate_region_checkpoint(
            session_id, "a1", frozen["checkpoint"]["checkpointId"])
        # **不能**因为随机源缺 randbelow 而失败
        self.assertTrue(reply.get("ok"), reply)
        items = (reply.get("arbitration") or {}).get("items") or []
        picked = [one for one in items if one.get("status") == "picked"]
        self.assertEqual(len(picked), 1,
                         f"同优先级应恰一个获选，实际 {[(i.get('status')) for i in items]}")
        # 只入队一项、只扣一次额
        self.assertEqual(len(reply.get("queued") or []), 1)
        self.assertEqual(sum(manager.sessions[session_id].quota_used.values()), 1)
        # 参与抽签的候选被标记
        drew = [one for one in items if one.get("drew") is True]
        self.assertGreaterEqual(len(drew), 1, "同优先级候选应参与抽签")

    def test_loser_is_not_picked(self):
        """落选的那个不能入队，也不能扣额。"""
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": self._package_with_twin(),
            "planSource": "author",
            "entries": [{"eventId": "ev1", "payment": [], "result": []}],
            "selections": [],
        })
        if not opened.get("ok"):
            self.skipTest("会话建不起来")
        session_id = opened["sessionId"]
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        if frozen.get("status") != "frozen":
            self.skipTest("没冻出检查点")
        reply = manager.arbitrate_region_checkpoint(
            session_id, "a1", frozen["checkpoint"]["checkpointId"])
        items = (reply.get("arbitration") or {}).get("items") or []
        others = [one for one in items if one.get("status") != "picked"]
        self.assertTrue(others, "应有一个落选")
        for one in others:
            self.assertIn(str(one.get("status")),
                          ("outranked", "over_quota", "rejected"))



class TestSessionOverQuotaR283(unittest.TestCase):
    """C 的口径：有票 → 获选；超额 → over_quota 且不新增事项、不再扣额。

    页面级超额需要一个能**反复触发**的样例（本样例的 ev1 只触发一次），
    所以这一条走会话接口；页面上已验的是"有票"路径。
    """

    def test_over_quota_when_quota_already_used(self):
        manager = RegionEventSessionManager()
        opened = _open(manager)
        self.assertTrue(opened.get("ok"), opened)
        session_id = opened["sessionId"]
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        self.assertEqual(frozen.get("status"), "frozen", frozen)
        candidates = frozen["checkpoint"].get("candidates") or []
        self.assertEqual(len(candidates), 1, candidates)

        session = manager.sessions[session_id]
        # 先把这一格额度占满（模拟"之前已经用过一次"）
        index = getattr(session.runtime.compiled, "eventIndex", None) or {}
        from rules_v1.runtime import quota_resolution as quota
        resolutions, problems = quota.resolve_quotas(
            checkpoint=session.checkpoints[
                frozen["checkpoint"]["checkpointId"]],
            event_index=index,
            match_id=session.match_id,
        )
        self.assertEqual(problems, (), problems)
        key = resolutions[0].key
        self.assertIsNotNone(key)
        session.quota_used[(key.event_id, key.period_kind,
                            key.period_instance, key.owner_id)] = 1

        pending_before = list(session.port.queue.pending)
        reply = manager.arbitrate_region_checkpoint(
            session_id, "a1", frozen["checkpoint"]["checkpointId"])
        self.assertTrue(reply.get("ok"), reply)

        items = (reply.get("arbitration") or {}).get("items") or []
        statuses = [one.get("status") for one in items]
        self.assertEqual(statuses, ["over_quota"],
                         f"应判超额，实际 {statuses}")
        self.assertEqual(items[0].get("quotaUsedBefore"), 1)
        self.assertEqual(items[0].get("quotaMax"), 1)
        # **不新增事项、不再扣额**
        self.assertEqual(reply.get("queued"), [])
        self.assertEqual(list(session.port.queue.pending), pending_before)
        self.assertEqual(sum(session.quota_used.values()), 1)



class TestDrawStateCommittedR280(unittest.TestCase):
    """C280：两候选获选一项并只扣一次，但**提交前后 RNG 相同** —— 抽签没记账。

    正确行为：有争用时安装成功**必须**推进本局随机源；重放与无争用**不动**。
    """

    def _twin_package(self):
        doc = _package()
        twins = [one for one in doc["events"] if one.get("id") == "ev2"]
        twin = json.loads(json.dumps(twins[0]))
        twin["id"] = "ev3"
        doc["events"].append(twin)
        return doc

    def _session_at_freeze(self, package):
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": package, "planSource": "author",
            "entries": [{"eventId": "ev1", "payment": [], "result": []}],
            "selections": [],
        })
        if not opened.get("ok"):
            return None, None, None
        session_id = opened["sessionId"]
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        if frozen.get("status") != "frozen":
            return None, None, None
        return manager, session_id, frozen["checkpoint"]["checkpointId"]

    def test_draw_advances_rng_and_queues_one(self):
        manager, session_id, checkpoint_id = self._session_at_freeze(
            self._twin_package())
        if manager is None:
            self.skipTest("没冻出检查点")
        session = manager.sessions[session_id]
        before = session.runtime.rng.getstate()

        reply = manager.arbitrate_region_checkpoint(
            session_id, "a1", checkpoint_id)
        self.assertTrue(reply.get("ok"), reply)
        self.assertEqual(len(reply.get("queued") or []), 1, reply.get("queued"))

        after = session.runtime.rng.getstate()
        self.assertNotEqual(after, before,
                            "有争用的抽签必须推进本局随机源（否则等于没抽）")

    def test_retry_does_not_advance_rng_again(self):
        manager, session_id, checkpoint_id = self._session_at_freeze(
            self._twin_package())
        if manager is None:
            self.skipTest("没冻出检查点")
        session = manager.sessions[session_id]
        manager.arbitrate_region_checkpoint(session_id, "a1", checkpoint_id)
        after_first = session.runtime.rng.getstate()

        # 同命令重放
        manager.arbitrate_region_checkpoint(session_id, "a1", checkpoint_id)
        self.assertEqual(session.runtime.rng.getstate(), after_first,
                         "同命令重放不能再推进随机源")
        # 同冻结点换命令（replayed）
        manager.arbitrate_region_checkpoint(session_id, "a2", checkpoint_id)
        self.assertEqual(session.runtime.rng.getstate(), after_first,
                         "同冻结点重放不能再推进随机源")

    def test_no_contention_does_not_advance_rng(self):
        """单候选无争用 → 不耗随机（C280：「单候选无争用不耗随机」）。"""
        manager = RegionEventSessionManager()
        opened = _open(manager)
        self.assertTrue(opened.get("ok"), opened)
        session_id = opened["sessionId"]
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        self.assertEqual(frozen.get("status"), "frozen", frozen)
        session = manager.sessions[session_id]
        before = session.runtime.rng.getstate()

        reply = manager.arbitrate_region_checkpoint(
            session_id, "a1", frozen["checkpoint"]["checkpointId"])
        self.assertTrue(reply.get("ok"), reply)
        self.assertEqual(session.runtime.rng.getstate(), before,
                         "没有争用时不该消耗随机数")



class TestMaxZeroSessionR288(unittest.TestCase):
    """会话层：工程写 `max: 0` → 第一次裁决就是超额，不入队。"""

    def test_max_zero_package_never_queues(self):
        doc = _package()
        for event in doc["events"]:
            if event.get("id") == "ev2":
                event["quota"] = {"max": 0}
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": doc, "planSource": "author",
            "entries": [{"eventId": "ev1", "payment": [], "result": []}],
            "selections": [],
        })
        self.assertTrue(opened.get("ok"), opened)
        session_id = opened["sessionId"]
        manager.command(session_id, "s1", "step", {})
        frozen = manager.freeze_region_checkpoint(session_id, "f1")
        self.assertEqual(frozen.get("status"), "frozen", frozen)
        candidates = frozen["checkpoint"].get("candidates") or []
        self.assertEqual(len(candidates), 1, candidates)

        reply = manager.arbitrate_region_checkpoint(
            session_id, "a1", frozen["checkpoint"]["checkpointId"])
        self.assertTrue(reply.get("ok"), reply)
        items = (reply.get("arbitration") or {}).get("items") or []
        self.assertEqual([one.get("status") for one in items], ["over_quota"],
                         items)
        self.assertEqual(items[0].get("quotaMax"), 0)
        self.assertEqual(items[0].get("quotaUsedBefore"), 0)
        # 不入队、不扣额
        self.assertEqual(reply.get("queued"), [])
        self.assertEqual(reply.get("consumed"), [])
        self.assertEqual(sum(manager.sessions[session_id].quota_used.values()), 0)


if __name__ == "__main__":
    unittest.main()
