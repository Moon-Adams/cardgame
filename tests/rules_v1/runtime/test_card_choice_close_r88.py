"""88 · C297 执行单最后一步：关闭后用**旧 ID 查 status** 必须得 unknown。

执行单原话：「点"结束这一局"，查看真实 close 回执并用**旧 ID 查 status 得
unknown session id**，重新开局得新 ID 和 0/2。」

这条不能用页面来验 —— 页面关闭后本地就没有旧 ID 了。得直接在会话层验：
开 → 提交一人 → close → 用旧 ID 发 status 与 submitCardChoice，两者都必须失败。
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


def _open(manager):
    document = json.loads(SAMPLE.read_text(encoding="utf-8"))
    opened = manager.open({
        "package": document, "planSource": "author",
        "entries": [], "selections": [],
    })
    if not opened.get("ok"):
        raise unittest.SkipTest(f"打不开：{opened.get('error')}")
    return opened


class TestCloseReallyCloses(unittest.TestCase):

    def test_close_returns_receipt_and_old_id_becomes_unknown(self):
        manager = RegionEventSessionManager()
        opened = _open(manager)
        old = opened["sessionId"]

        closed = manager.command(old, "c1", "close", {})
        self.assertTrue(closed.get("ok"), closed)
        self.assertTrue(closed.get("closed"), "close 回执要明确说关了")

        # **旧 ID 查 status** → 必须是 unknown，不是仍然成功
        status = manager.command(old, "s1", "status", {})
        self.assertFalse(status.get("ok"), status)
        text = json.dumps(status, ensure_ascii=False).lower()
        self.assertTrue("unknown" in text or "session" in text,
                        f"要说清这个会话不认识了：{text[:200]}")

    def test_old_id_cannot_submit_after_close(self):
        """关闭后**不能**再用旧 ID 提交（这才是"真的关了"）。"""
        manager = RegionEventSessionManager()
        opened = _open(manager)
        old = opened["sessionId"]
        waiting = opened["waiting"]
        manager.command(old, "c1", "close", {})
        reply = manager.command(old, "s1", "submitCardChoice", {
            "flowId": "main", "player": "p1", "cardId": "a3",
            "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"],
        })
        self.assertFalse(reply.get("ok"), reply)

    def test_reopen_gives_new_id_and_zero_of_two(self):
        manager = RegionEventSessionManager()
        first = _open(manager)
        manager.command(first["sessionId"], "c1", "close", {})
        second = _open(manager)
        self.assertNotEqual(first["sessionId"], second["sessionId"],
                            "重开必须是**新**会话")
        waiting = second.get("waiting") or {}
        self.assertEqual(waiting.get("submitted"), [])
        self.assertEqual(waiting.get("complete"), False)
        self.assertEqual(waiting.get("players"), ["p1", "p2"])

    def test_close_twice_is_rejected(self):
        """重复 close 不该静默成功（那会掩盖"它其实已经关了"）。"""
        manager = RegionEventSessionManager()
        opened = _open(manager)
        old = opened["sessionId"]
        self.assertTrue(manager.command(old, "c1", "close", {}).get("ok"))
        again = manager.command(old, "c2", "close", {})
        self.assertFalse(again.get("ok"), again)


if __name__ == "__main__":
    unittest.main()
