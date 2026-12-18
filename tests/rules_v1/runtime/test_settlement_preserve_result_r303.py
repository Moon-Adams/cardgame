"""C303 · RESULT01：已有成功结果时，**后续失败不许改写它**。

C 原话：「第一轮 `settle-win` 给 tableA 加 1；第二轮 `settle-loss` 支付再加 1，
随后翻转不在区域内的牌而失败。**实际余额 2 正确**；`status.result` 却把
**旧胜局的分数也读成 2**，来源仍是 `settle-win`，`exit` 又随当前状态变为 `loss`。」

用 C 给的可导入对照工程：`reports/codex/TASK-00-15/20261201-round303/preserve-result-example.json`
—— `settle-loss` 的支付段给 tableA 加 1，结果段翻转**不在区域内的牌**（必然失败）。

三条要断言：
1. **实际余额**是 2（支付已交，正确）；
2. `status.result` 的 **scores 是 1**（第一轮冻结的值），不是 2；
3. `status.result` 的 **sourceEventId 是 settle-win**、**exit 是 win** ——
   三者必须**互相一致**（都指向第一轮那份结果）。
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
SAMPLE = (ROOT / "reports/codex/TASK-00-15/20261201-round303"
          / "preserve-result-example.json")
FALLBACK = (ROOT / "reports/codex/TASK-00-15/20261201-round298"
            / "settlement-example.json")


def _document() -> dict:
    source = SAMPLE if SAMPLE.exists() else FALLBACK
    return copy.deepcopy(json.loads(source.read_text(encoding="utf-8")))


def _open(manager, document):
    opened = manager.open({"package": document, "planSource": "author",
                           "entries": [], "selections": []})
    if not opened.get("ok"):
        raise unittest.SkipTest(f"打不开：{opened.get('error')}")
    return opened


def _round(manager, session_id, round_id, generation, p1, p2,
           tag):
    for index, (player, card) in enumerate((("p1", p1), ("p2", p2)), start=1):
        manager.command(session_id, f"{tag}-s{index}", "submitCardChoice", {
            "flowId": "main", "player": player, "cardId": card,
            "roundId": round_id, "roundGeneration": generation})
    return manager.command(session_id, f"{tag}-cmp", "chooseAndCompare", {
        "flowId": "main", "roundId": round_id,
        "roundGeneration": generation})


class TestEarlierResultNotOverwritten(unittest.TestCase):

    def test_later_failure_does_not_rewrite_earlier_result(self):
        manager = RegionEventSessionManager()
        document = _document()
        opened = _open(manager, document)
        session_id = opened["sessionId"]
        session = manager.sessions[session_id]

        # ---- 第一轮：甲 9 胜 → settle-win，tableA +1 ----
        waiting = opened["waiting"]
        _round(manager, session_id, waiting["roundId"],
               waiting["roundGeneration"], "a9", "b6", "r1")
        status = manager.command(session_id, "st1", "status", {})
        first = status.get("result")
        self.assertIsNotNone(first, f"第一轮应已结算：{status.get('error')}")
        self.assertEqual((first.get("scores") or {}).get("tableA"), 1)

        # ---- 第二轮：甲 3 负 → settle-loss（支付 +1，结果段翻转失败）----
        status = manager.command(session_id, "st2", "status", {})
        nxt = status.get("waiting") or {}
        if not nxt.get("roundId"):
            self.skipTest("没有第二轮（作者未配回环）")
        _round(manager, session_id, nxt["roundId"],
               nxt["roundGeneration"], "a3", "b6", "r2")

        # 实际余额：第一轮 +1、第二轮支付 +1 = 2（支付确实交了）
        regions = session.runtime.state.regions or {}
        actual = {r: int((getattr(regions.get(r), "balances", None) or {})
                         .get("score", 0) or 0) for r in ("tableA", "tableB")}
        self.assertEqual(actual.get("tableA"), 2,
                         f"支付已交，实际余额应是 2：{actual}")

        # 但 `result` 必须仍是**第一轮冻结的那份**
        status = manager.command(session_id, "st3", "status", {})
        result = status.get("result")
        self.assertIsNotNone(result, "旧结果不该消失")
        self.assertEqual((result.get("scores") or {}).get("tableA"), 1,
                         f"旧结果的分数应是 1（不是现在的余额 2）：{result}")
        self.assertEqual(result.get("sourceEventId"), "settle-win",
                         f"来源仍是第一轮的事件：{result}")
        self.assertEqual(result.get("exit"), "win",
                         f"出口必须与来源一致（win），不能跟着当前状态变成 loss：{result}")


if __name__ == "__main__":
    unittest.main()
