"""88 · `submitCardChoice` 必须用**调用方持有的**轮 id/代次（PLAN）。

C294 报的：「Manager 把带旧 roundId/代次的提交记为 accepted」。

原来这里恒用服务器当前值（`round_object.round_id` / `view_generation`），
于是"拿旧代次提交"被悄悄改成当前值 —— **过期这件事消失了**，
`submit_input` 的验旧形同虚设。页面据此会以为自己交进去了。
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


def _session():
    document = json.loads(SAMPLE.read_text(encoding="utf-8"))
    manager = RegionEventSessionManager()
    opened = manager.open({
        "package": document, "planSource": "author",
        "entries": [], "selections": [],
    })
    if not opened.get("ok"):
        raise unittest.SkipTest(f"打不开：{opened.get('error')}")
    return manager, opened["sessionId"], opened["waiting"]


class TestHeldRoundIdentity(unittest.TestCase):

    def test_current_generation_is_accepted(self):
        manager, session_id, waiting = _session()
        reply = manager.command(session_id, "s1", "submitCardChoice", {
            "player": "p1", "cardId": "a3",
            "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"],
        })
        receipt = reply.get("inputReceipt") or {}
        self.assertEqual(receipt.get("status"), "accepted", receipt)

    def test_stale_generation_is_rejected_not_accepted(self):
        """**C294 的那一条**：旧代次不许记成 accepted。"""
        manager, session_id, waiting = _session()
        manager.command(session_id, "s1", "submitCardChoice", {
            "player": "p1", "cardId": "a3",
            "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"],
        })
        reply = manager.command(session_id, "s2", "submitCardChoice", {
            "player": "p2", "cardId": "b6",
            "roundId": waiting["roundId"],
            "roundGeneration": int(waiting["roundGeneration"]) + 98,
        })
        receipt = reply.get("inputReceipt") or {}
        self.assertEqual(receipt.get("status"), "rejected", receipt)
        self.assertIn("stale", str(receipt.get("reason")),
                      f"原因要说清是过期代次：{receipt.get('reason')}")

    def test_stale_round_id_is_rejected(self):
        manager, session_id, waiting = _session()
        reply = manager.command(session_id, "s1", "submitCardChoice", {
            "player": "p1", "cardId": "a3",
            "roundId": "no-such-round#9",
            "roundGeneration": waiting["roundGeneration"],
        })
        receipt = reply.get("inputReceipt") or {}
        self.assertEqual(receipt.get("status"), "rejected", receipt)

    def test_omitting_identity_is_rejected_not_filled(self):
        """**C295**：缺少轮身份的提交**不许代填成当前轮再接受**。

        我 R337 写的原版断言的是代填并接受——那是我的假设，不是契约。
        PLAN 说「不要用服务器当前值替换」，代填会让在旧轮上点提交变成
        当前轮提交，页面显示的成功与它实际点的东西不是一回事。
        """
        manager, session_id, _waiting = _session()
        reply = manager.command(session_id, "s1", "submitCardChoice", {
            "player": "p1", "cardId": "a3",
        })
        self.assertFalse(reply.get("ok"), reply)
        message = str(reply.get("error") or "")
        self.assertTrue("轮身份" in message or "roundId" in message,
                        f"要具名说清缺轮身份：{message}")


if __name__ == "__main__":
    unittest.main()
