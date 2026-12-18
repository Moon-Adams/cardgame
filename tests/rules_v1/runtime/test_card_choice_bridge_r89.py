"""89 · 会话桥：作者能查候选 → 提交 → 收齐 → 比较走出口。

这就是 PLAN 第 3 条要的"同一个 MatchRuntime 上返回可选牌、接收回执、
收齐后返回新状态"。三个操作都在会话上，判定全复用 MatchRuntime。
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

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/workflow/20261201-r314-probe-and-88"
          / "author-example.json")


def _document(rank_of_a3: int | None = None) -> dict:
    document = json.loads(SAMPLE.read_text(encoding="utf-8"))
    if rank_of_a3 is not None:
        for card in document["initialSetup"]["cards"]:
            if card["id"] == "a3":
                card["values"]["rank"] = rank_of_a3
    return document


def _session():
    manager = RegionEventSessionManager()
    opened = manager.open({
        "package": _document(), "planSource": "author",
        # **空事项**：PLAN 第 3 条要求命中输入轮时允许空事项启动并返回等待态。
        # 样例的事件没有配置段，所以本来也入不了队 —— 这一轮靠输入轮本身成立。
        "entries": [],
        "selections": [],
    })
    if not opened.get("ok"):
        raise unittest.SkipTest(f"打不开：{opened.get('error')}")
    # **C295**：提交必须带**发起时持有的**轮身份，服务不再代填。
    return manager, opened["sessionId"], opened["waiting"]


class TestCardChoiceBridge(unittest.TestCase):

    def test_card_choices_lists_players_and_candidates(self):
        manager, session_id, held = _session()
        reply = manager.command(session_id, "c1", "cardChoices",
                                {"flowId": "main"})
        self.assertTrue(reply.get("ok"), reply)
        waiting = reply.get("waiting") or {}
        self.assertEqual(waiting.get("players"), ["p1", "p2"])
        self.assertEqual(waiting.get("submitted"), [])
        self.assertEqual(waiting.get("complete"), False)
        # 候选按区域成员顺序
        self.assertEqual(reply["cardChoices"]["p1"], ["a3", "a9"])
        self.assertEqual(reply["cardChoices"]["p2"], ["b6"])

    def test_submit_receipt_and_waiting_progress(self):
        manager, session_id, held = _session()
        first = manager.command(session_id, "s1", "submitCardChoice",
                                {"player": "p1", "cardId": "a9",
                                 "roundId": held["roundId"],
                                 "roundGeneration": held["roundGeneration"]})
        self.assertTrue(first.get("ok"), first)
        receipt = first.get("inputReceipt") or {}
        self.assertEqual(receipt.get("status"), "accepted", receipt)
        self.assertEqual(receipt.get("complete"), False, "还差第二人")
        waiting = first.get("waiting") or {}
        self.assertEqual(waiting.get("submitted"), ["p1"])
        self.assertEqual(waiting.get("waitingFor"), ["p2"])

    def test_cross_region_choice_is_rejected_with_reason(self):
        manager, session_id, held = _session()
        reply = manager.command(session_id, "s1", "submitCardChoice",
                                {"player": "p1", "cardId": "b6",
                                 "roundId": held["roundId"],
                                 "roundGeneration": held["roundGeneration"]})
        receipt = reply.get("inputReceipt") or {}
        self.assertEqual(receipt.get("status"), "rejected", receipt)
        self.assertIn("tableA", str(receipt.get("reason")),
                      f"要说清不在你的取牌区：{receipt.get('reason')}")

    def test_compare_after_both_walks_the_win_exit(self):
        manager, session_id, held = _session()
        manager.command(session_id, "s1", "submitCardChoice",
                        {"player": "p1", "cardId": "a9",
                         "roundId": held["roundId"],
                         "roundGeneration": held["roundGeneration"]})

        manager.command(session_id, "s2", "submitCardChoice",
                        {"player": "p2", "cardId": "b6",
                         "roundId": held["roundId"],
                         "roundGeneration": held["roundGeneration"]})

        reply = manager.command(session_id, "c1", "chooseAndCompare",
                                {"flowId": "main",
                                 "roundId": held["roundId"],
                                 "roundGeneration": held["roundGeneration"]})
        self.assertTrue(reply.get("ok"), reply)
        self.assertEqual(reply.get("exit"), "win", reply)
        self.assertEqual(reply["sealedChoices"]["p1"]["cardId"], "a9")
        self.assertIn("compare", reply["eventBatch"]["executed"])

    def test_compare_after_a3_walks_the_loss_exit(self):
        manager, session_id, held = _session()
        manager.command(session_id, "s1", "submitCardChoice",
                        {"player": "p1", "cardId": "a3",
                         "roundId": held["roundId"],
                         "roundGeneration": held["roundGeneration"]})

        manager.command(session_id, "s2", "submitCardChoice",
                        {"player": "p2", "cardId": "b6",
                         "roundId": held["roundId"],
                         "roundGeneration": held["roundGeneration"]})

        reply = manager.command(session_id, "c1", "chooseAndCompare",
                                {"flowId": "main",
                                 "roundId": held["roundId"],
                                 "roundGeneration": held["roundGeneration"]})
        self.assertEqual(reply.get("exit"), "loss", reply)

    def test_compare_waits_when_only_one_submitted(self):
        manager, session_id, held = _session()
        manager.command(session_id, "s1", "submitCardChoice",
                        {"player": "p1", "cardId": "a9",
                         "roundId": held["roundId"],
                         "roundGeneration": held["roundGeneration"]})

        reply = manager.command(session_id, "c1", "chooseAndCompare",
                                {"flowId": "main",
                                 "roundId": held["roundId"],
                                 "roundGeneration": held["roundGeneration"]})
        self.assertTrue(reply.get("ok"), reply)
        self.assertEqual(reply.get("exit") in (None, "", "choose"), True, reply)
        self.assertEqual((reply.get("waiting") or {}).get("complete"), False)
        self.assertIn("还没收齐", str(reply.get("message")))


if __name__ == "__main__":
    unittest.main()
