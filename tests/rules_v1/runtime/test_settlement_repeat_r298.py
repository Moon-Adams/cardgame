"""298 · 已结算的局再点比较：`exit` 要一致，消息不能说「还没收齐」。

这轮自己发现的缺陷（不是 C 报的）：

```
第1次 chooseAndCompare: exit=win
第2次 chooseAndCompare: exit=null  message="还没收齐，继续等待"   ← **误导**
                        但 result={exit:win, scores:{...}, lifecycle:ended} 是对的
```

三个后果：
1. 页面「收齐后比较」按钮可以点第二次，于是作者看到「还没收齐」——
   而这一局**已经结束了**；
2. 同一个响应里 `exit` 为 null、`result.exit` 为 "win"，**两个字段互相矛盾**；
3. 页面读 `reply.exit`，所以出口一栏变空。

根因：结果锁定后轮次不再"收齐"，第二次比较走进**提前 return 的等待分支**，
那个分支只知道"没收到齐"。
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

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/TASK-00-15/20261201-round298"
          / "settlement-example.json")


def _document() -> dict:
    return copy.deepcopy(json.loads(SAMPLE.read_text(encoding="utf-8")))


def _settle_once(manager):
    opened = manager.open({"package": _document(), "planSource": "author",
                           "entries": [], "selections": []})
    session_id = opened["sessionId"]
    waiting = opened["waiting"]
    for index, (player, card) in enumerate(
            (("p1", "a9"), ("p2", "b6")), start=1):
        manager.command(session_id, f"s{index}", "submitCardChoice", {
            "flowId": "main", "player": player, "cardId": card,
            "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"]})
    args = {"flowId": "main", "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"]}
    return session_id, args


class TestRepeatCompare(unittest.TestCase):

    def test_repeat_compare_keeps_exit_and_says_settled(self):
        """第二次比较：`exit` 与第一次**一致**，消息说「已结束」而不是「还没收齐」。"""
        manager = RegionEventSessionManager()
        session_id, args = _settle_once(manager)
        first = manager.command(session_id, "cmp", "chooseAndCompare", args)
        second = manager.command(session_id, "cmp2", "chooseAndCompare", args)

        self.assertEqual(first.get("exit"), "win")
        self.assertEqual(second.get("exit"), first.get("exit"),
                         f"两次 exit 必须一致：{first.get('exit')} vs {second.get('exit')}")
        text = str(second.get("message") or "")
        self.assertNotIn("还没收齐", text,
                         f"已结算的局不能说「还没收齐」：{text}")
        self.assertIn("已结束", text, f"要说清本局已结束：{text}")

    def test_repeat_compare_does_not_rescore(self):
        manager = RegionEventSessionManager()
        session_id, args = _settle_once(manager)
        first = manager.command(session_id, "cmp", "chooseAndCompare", args)
        second = manager.command(session_id, "cmp2", "chooseAndCompare", args)
        self.assertEqual((first.get("result") or {}).get("scores"),
                         (second.get("result") or {}).get("scores"))

    def test_exit_consistent_with_result(self):
        """同一个响应里 `exit` 与 `result.exit` **不许矛盾**。"""
        manager = RegionEventSessionManager()
        session_id, args = _settle_once(manager)
        for index in range(3):
            reply = manager.command(session_id, f"cmp{index}",
                                    "chooseAndCompare", args)
            result = reply.get("result") or {}
            self.assertEqual(reply.get("exit"), result.get("exit"),
                             f"第 {index + 1} 次：exit={reply.get('exit')!r} "
                             f"但 result.exit={result.get('exit')!r}")

    def test_status_after_settlement_reports_ended(self):
        manager = RegionEventSessionManager()
        session_id, args = _settle_once(manager)
        manager.command(session_id, "cmp", "chooseAndCompare", args)
        status = manager.command(session_id, "st", "status", {})
        self.assertEqual((status.get("result") or {}).get("lifecycle"), "ended")


if __name__ == "__main__":
    unittest.main()
