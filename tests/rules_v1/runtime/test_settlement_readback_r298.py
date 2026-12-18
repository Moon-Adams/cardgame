"""298 · 执行单第 3 步尾部：status 与重复比较要读**同一份**已提交记录。

执行单：「`_snapshot` 从提交结果读 `result`（exit、sourceEventId、scores、lifecycle），
由 `chooseAndCompare` 在**结算后**返回；**后续 status 或重复比较能读同一份记录**。
公开 `scores` 按样例计分区域取已提交的 `score` 余额，**0 分显式显示**。
**重开读取原作者初值**。」

三条：
1. 结算后的 `status` 返回**同一份** `result`（数值与 `chooseAndCompare` 那次一致）；
2. **重复比较**返回既有结论（不重复加分、`result` 不变）；
3. `0` 分要**显式**出现在 `scores` 里（不是缺字段）。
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


def _open(manager, document):
    opened = manager.open({"package": document, "planSource": "author",
                           "entries": [], "selections": []})
    if not opened.get("ok"):
        raise AssertionError(f"打不开：{opened.get('error')}")
    return opened


def _submit_and_compare(manager, document, p1_card="a9", p2_card="b6"):
    opened = _open(manager, document)
    session_id = opened["sessionId"]
    waiting = opened["waiting"]
    for index, (player, card) in enumerate(
            (("p1", p1_card), ("p2", p2_card)), start=1):
        manager.command(session_id, f"s{index}", "submitCardChoice", {
            "flowId": "main", "player": player, "cardId": card,
            "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"]})
    reply = manager.command(session_id, "cmp", "chooseAndCompare", {
        "flowId": "main", "roundId": waiting["roundId"],
        "roundGeneration": waiting["roundGeneration"]})
    return session_id, waiting, reply


class TestResultReadback(unittest.TestCase):

    def test_status_returns_same_result(self):
        """结算后 `status` 读**同一份** result（C 要的"后续 status 能读"）。"""
        manager = RegionEventSessionManager()
        session_id, _waiting, reply = _submit_and_compare(manager, _document())
        from_compare = reply.get("result")
        self.assertIsNotNone(from_compare, "比较那次就该带 result")

        status = manager.command(session_id, "st", "status", {})
        from_status = status.get("result")
        self.assertIsNotNone(from_status, "status 也要能读到 result")
        for key in ("exit", "sourceEventId", "scores", "lifecycle"):
            self.assertEqual(from_status.get(key), from_compare.get(key),
                             f"{key} 两次读到的必须一样")

    def test_zero_score_is_explicit(self):
        """**0 分要显式显示** —— 不能因为余额里没有这个键就省掉。"""
        manager = RegionEventSessionManager()
        _sid, _waiting, reply = _submit_and_compare(manager, _document())
        scores = (reply.get("result") or {}).get("scores") or {}
        # 胜局：tableA=1、tableB=0。两边都要**出现**
        self.assertIn("tableA", scores, f"要有 tableA：{scores}")
        self.assertEqual(scores.get("tableA"), 1)
        # tableB 是 0，也必须出现（0 分显式）
        self.assertIn("tableB", scores,
                      f"0 分也要显式出现（不是缺字段）：{scores}")

    def test_repeat_compare_reads_same_record(self):
        """重复比较返回既有结论：分数不再加、result 一致。"""
        manager = RegionEventSessionManager()
        session_id, waiting, first = _submit_and_compare(manager, _document())
        first_result = first.get("result")
        self.assertEqual((first_result or {}).get("scores", {}).get("tableA"), 1)

        again = manager.command(session_id, "cmp2", "chooseAndCompare", {
            "flowId": "main", "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"]})
        again_result = again.get("result")
        self.assertIsNotNone(again_result,
                             f"重复比较也要读到 result：{again.get('error')}")
        self.assertEqual(again_result.get("scores"),
                         (first_result or {}).get("scores"),
                         "重复比较不该重复加分")

    def test_reopen_reads_author_initial_values(self):
        """重开读**原作者初值**（不是上一局打完的值）。"""
        manager = RegionEventSessionManager()
        first_id, _waiting, reply = _submit_and_compare(manager, _document())
        self.assertEqual((reply.get("result") or {}).get("scores"),
                         {"tableA": 1, "tableB": 0})
        manager.command(first_id, "close", "close", {})

        fresh = _open(manager, _document())
        # 新局：没有 result（还没结算），分数回初值
        self.assertIsNone(fresh.get("result"),
                          "新局不该带着上一局的 result")
        session = manager.sessions[fresh["sessionId"]]
        regions = session.runtime.state.regions or {}
        for region_id in ("tableA", "tableB"):
            balances = getattr(regions.get(region_id), "balances", None) or {}
            self.assertEqual(int(balances.get("score", 0) or 0), 0,
                             f"{region_id} 重开应回原初值 0")


if __name__ == "__main__":
    unittest.main()
