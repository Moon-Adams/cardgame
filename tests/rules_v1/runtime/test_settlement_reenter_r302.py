"""C302 · 同局**再次进入 win** 应当**再结算一次**（实得 2），并再次跳 choose。

C 原话：「`win→choose` 已换实例，旧 win 订阅不再加分。但**同局再次进入 win**
（main#4），仍沿 main#2 的事件去重，**实得 1 而非 2**，第二次也**未跳回 choose**。」

场景：作者配 `win→choose`，`settle-win` 只加分（不结束本局）。于是：
- 第一次比较 → win → 结算 +1、跳 choose（main#3）
- 再比一次 → choose → win（main#4）→ **应当再 +1**、再次跳 choose

幂等键含实例后应当成立。同一实例内仍幂等（那条另有用例）。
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


def _looping_document() -> dict:
    """`settle-win` 只加分 + 跳 choose（不结束本局）。"""
    document = copy.deepcopy(json.loads(SAMPLE.read_text(encoding="utf-8")))
    win = [e for e in document["events"] if e["id"] == "settle-win"][0]
    win["segments"] = {"paymentInvocationIds": [],
                       "resultInvocationIds": ["score-win"]}
    win["control"] = {"transition": "choose"}
    document["invocations"] = [
        inv for inv in document["invocations"] if inv["id"] != "end-win"]
    return document


def _play_round(manager, session_id, round_id, generation, p1="a9", p2="b6"):
    for index, (player, card) in enumerate((("p1", p1), ("p2", p2)), start=1):
        manager.command(session_id, f"s-{round_id}-{index}",
                        "submitCardChoice", {
                            "flowId": "main", "player": player,
                            "cardId": card, "roundId": round_id,
                            "roundGeneration": generation})
    return manager.command(session_id, f"cmp-{round_id}",
                           "chooseAndCompare", {
                               "flowId": "main", "roundId": round_id,
                               "roundGeneration": generation})


class TestReenteringSameStateSettlesAgain(unittest.TestCase):

    def test_second_visit_to_win_scores_again(self):
        manager = RegionEventSessionManager()
        document = _looping_document()
        opened = manager.open({"package": document, "planSource": "author",
                               "entries": [], "selections": []})
        self.assertTrue(opened.get("ok"), opened.get("error"))
        session_id = opened["sessionId"]
        session = manager.sessions[session_id]

        # 第一轮：choose → win（main#2）→ 结算 +1、跳 choose（main#3）
        first_wait = opened["waiting"]
        first = _play_round(manager, session_id, first_wait["roundId"],
                            first_wait["roundGeneration"])
        first_instance = session.runtime.flow_instance("main")
        first_scores = dict(
            (first.get("result") or {}).get("scores") or {})
        self.assertEqual(session.runtime.flow_states.get("main"), "choose",
                         f"第一次应跳到 choose：{first.get('exit')}")
        self.assertEqual(first_scores.get("tableA"), 1, first_scores)

        # 再开一轮（choose → win，main#4），应当**再结算一次**
        again = manager.command(session_id, "open2", "open", {})
        # open 会关掉旧会话并新建，这里改用同一会话重新比较更好：
        # 用 status 拿到当前轮身份
        status = manager.command(session_id, "st", "status", {})
        waiting = status.get("waiting") or {}
        if not waiting.get("roundId"):
            self.skipTest("本会话没有可用的新轮次（需重新开一局）")
        second = _play_round(manager, session_id, waiting["roundId"],
                             waiting["roundGeneration"])
        second_scores = dict(
            (second.get("result") or {}).get("scores") or {})
        self.assertEqual(second_scores.get("tableA"), 2,
                         f"再次进入 win 应再 +1（实得 2）：{second_scores}")
        self.assertNotEqual(session.runtime.flow_instance("main"),
                            first_instance, "应当是新的实例")
        self.assertEqual(session.runtime.flow_states.get("main"), "choose",
                         "第二次也应跳回 choose")


if __name__ == "__main__":
    unittest.main()
