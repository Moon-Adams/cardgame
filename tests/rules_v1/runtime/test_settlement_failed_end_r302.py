"""C302 · RESULT01 两条：只认**结果段提交**；「已结束」看**宿主**。

C 原话：「无支付的失败已能隐藏结果；**已交支付而末尾失败**时 `paid=1`、
`score` 未写、`resultCommitted=false`，**status 仍公布失败事件**。
**中间计分已提交但 `lifecycle=active`** 时**重复比较也说"本局已结束"**。」
"""
from __future__ import annotations

import copy
import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from region_event_session import RegionEventSessionManager  # noqa: E402
from rules_v1.runtime.host_runtime import HostLifecycle, HostState  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/TASK-00-15/20261201-round298"
          / "settlement-example.json")


def _document() -> dict:
    return copy.deepcopy(json.loads(SAMPLE.read_text(encoding="utf-8")))


def _play(manager, document, p1="a9", p2="b6"):
    opened = manager.open({"package": document, "planSource": "author",
                           "entries": [], "selections": []})
    if not opened.get("ok"):
        raise AssertionError(f"打不开：{opened.get('error')}")
    session_id = opened["sessionId"]
    waiting = opened["waiting"]
    for index, (player, card) in enumerate((("p1", p1), ("p2", p2)), start=1):
        manager.command(session_id, f"s{index}", "submitCardChoice", {
            "flowId": "main", "player": player, "cardId": card,
            "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"]})
    done = manager.command(session_id, "cmp", "chooseAndCompare", {
        "flowId": "main", "roundId": waiting["roundId"],
        "roundGeneration": waiting["roundGeneration"]})
    return session_id, waiting, done


class TestFailedEndNotPublished(unittest.TestCase):

    def test_paid_but_end_failed_is_not_published(self):
        """**支付已交 + 末尾结束失败** → 不公布 result（只在结果段提交时公布）。"""
        document = _document()
        # 计分挪到**支付段**，结果段只剩 M.END
        win = [e for e in document["events"] if e["id"] == "settle-win"][0]
        win["segments"] = {"paymentInvocationIds": ["score-win"],
                           "resultInvocationIds": ["end-win"]}
        manager = RegionEventSessionManager()
        opened = manager.open({"package": document, "planSource": "author",
                               "entries": [], "selections": []})
        self.assertTrue(opened.get("ok"), opened.get("error"))
        session_id = opened["sessionId"]
        session = manager.sessions[session_id]
        # 换成异局宿主 → 结束必然失败
        session.runtime.host = HostState(
            lifecycle=HostLifecycle("another-match"))
        waiting = opened["waiting"]
        for index, (player, card) in enumerate(
                (("p1", "a9"), ("p2", "b6")), start=1):
            manager.command(session_id, f"s{index}", "submitCardChoice", {
                "flowId": "main", "player": player, "cardId": card,
                "roundId": waiting["roundId"],
                "roundGeneration": waiting["roundGeneration"]})
        manager.command(session_id, "cmp", "chooseAndCompare", {
            "flowId": "main", "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"]})

        status = manager.command(session_id, "st", "status", {})
        # 支付提交了、但结果段没提交 → **不许**公布
        self.assertIsNone(status.get("result"),
                          f"失败结束不该公布 result：{status.get('result')}")


class TestEndedMessageRequiresHostEnded(unittest.TestCase):

    def test_active_host_is_not_reported_as_ended(self):
        """`lifecycle=active` 时重复比较**不许**说「本局已结束」。"""
        document = _document()
        win = [e for e in document["events"] if e["id"] == "settle-win"][0]
        win["segments"] = {"paymentInvocationIds": [],
                           "resultInvocationIds": ["score-win"]}
        win["control"] = {"transition": "choose"}
        document["invocations"] = [
            inv for inv in document["invocations"] if inv["id"] != "end-win"]
        manager = RegionEventSessionManager()
        session_id, waiting, _done = _play(manager, document)
        # 重复比较一次
        again = manager.command(session_id, "cmp2", "chooseAndCompare", {
            "flowId": "main", "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"]})
        message = str(again.get("message") or "")
        # 宿主仍 active（没结束本局）→ 不许说"已结束"
        self.assertNotIn("本局已结束", message,
                         f"宿主仍 active 时不能说已结束：{message}")


if __name__ == "__main__":
    unittest.main()
