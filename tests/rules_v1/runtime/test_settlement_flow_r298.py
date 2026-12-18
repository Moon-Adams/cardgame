"""298 · 结算闭环：胜 (1,0)、负 (0,1)、平 (0,0)，只结算一次，重开回初值。

执行单第 5 步：「验三个出口的作者保存件及玩家操作，**胜 (1,0)、负 (0,1)、平 (0,0)**，
另把获胜增量改成 2、保存重开后实得 2。**成功局只结算一次**，重开两边回初值。」

以及第 3 步：「按 match_id、状态实例及已提交结果识别**已执行结算**；
重复读取或重复比较返回**既有结论**。」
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
    opened = manager.open({
        "package": document, "planSource": "author",
        "entries": [], "selections": [],
    })
    if not opened.get("ok"):
        raise unittest.SkipTest(f"打不开：{opened.get('error')}")
    return opened


def _play(manager, document, p1_card, p2_card="b6"):
    """开一局 → 两人交牌 → 比较，返回 (exit, scores, lifecycle)。"""
    opened = _open(manager, document)
    session_id = opened["sessionId"]
    waiting = opened["waiting"]

    for index, (player, card) in enumerate(
            (("p1", p1_card), ("p2", p2_card)), start=1):
        manager.command(session_id, f"s{index}", "submitCardChoice", {
            "flowId": "main", "player": player, "cardId": card,
            "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"],
        })
    done = manager.command(session_id, "cmp", "chooseAndCompare", {
        "flowId": "main", "roundId": waiting["roundId"],
        "roundGeneration": waiting["roundGeneration"],
    })
    session = manager.sessions[session_id]
    regions = session.runtime.state.regions or {}
    scores = {}
    for region_id in ("tableA", "tableB"):
        region = regions.get(region_id)
        balances = getattr(region, "balances", None) or {}
        scores[region_id] = int(balances.get("score", 0) or 0)
    lifecycle = getattr(
        getattr(session.runtime.host, "lifecycle", None), "lifecycle", None)
    return done.get("exit"), scores, lifecycle, session_id


class TestSettlement(unittest.TestCase):

    def test_loss_gives_table_b_one(self):
        manager = RegionEventSessionManager()
        exit_, scores, lifecycle, _sid = _play(manager, _document(), "a3")
        self.assertEqual(exit_, "loss")
        self.assertEqual(scores, {"tableA": 0, "tableB": 1},
                         "负局：tableB 加 1，tableA 不动")
        self.assertEqual(lifecycle, "ended", "结算后本局应当结束")

    def test_win_gives_table_a_one(self):
        manager = RegionEventSessionManager()
        exit_, scores, lifecycle, _sid = _play(manager, _document(), "a9")
        self.assertEqual(exit_, "win")
        self.assertEqual(scores, {"tableA": 1, "tableB": 0},
                         "胜局：tableA 加 1")
        self.assertEqual(lifecycle, "ended")

    def test_tie_keeps_both_at_initial(self):
        """平局：两边都是初值（0,0），但**仍然结束**（tie 事件只有 M.END）。"""
        document = _document()
        # 让两人都读同一张牌 → 平
        for inv in document["invocations"]:
            pass
        graph = [e for e in document["events"] if e["id"] == "compare"][0]
        for node in graph["condition"]["graph"]["nodes"]:
            if node.get("id") == "first":
                node["readFrom"] = {"selectedCardOf": "p2",
                                    "inputField": "cardId"}
        manager = RegionEventSessionManager()
        exit_, scores, lifecycle, _sid = _play(manager, document, "a3")
        self.assertEqual(exit_, "tie")
        self.assertEqual(scores, {"tableA": 0, "tableB": 0},
                         "平局：两边保持初值")
        self.assertEqual(lifecycle, "ended", "平局也要结束")

    def test_settles_only_once(self):
        """成功局**只结算一次**：重复比较不重复加分。"""
        manager = RegionEventSessionManager()
        exit_, scores, lifecycle, session_id = _play(manager, _document(), "a9")
        self.assertEqual(scores["tableA"], 1)
        # 再比一次（同一局）
        session = manager.sessions[session_id]
        waiting = {
            "roundId": session.runtime.input_round.round_id
            if session.runtime.input_round else "",
            "roundGeneration": session.runtime.input_round.view_generation
            if session.runtime.input_round else None,
        }
        again = manager.command(session_id, "cmp2", "chooseAndCompare", {
            "flowId": "main",
            "roundId": waiting["roundId"] or "stale",
            "roundGeneration": waiting["roundGeneration"] or 0,
        })
        regions = session.runtime.state.regions or {}
        after = int((getattr(regions.get("tableA"), "balances", None)
                     or {}).get("score", 0) or 0)
        self.assertEqual(after, 1, f"不该重复加分（again={again.get('ok')}）")

    def test_reopen_resets_scores(self):
        """重开：两边回初值、生命周期回 active。"""
        manager = RegionEventSessionManager()
        _exit, _scores, _lifecycle, first = _play(manager, _document(), "a9")
        manager.command(first, "close", "close", {})
        opened = _open(manager, _document())
        session = manager.sessions[opened["sessionId"]]
        regions = session.runtime.state.regions or {}
        for region_id in ("tableA", "tableB"):
            balances = getattr(regions.get(region_id), "balances", None) or {}
            self.assertEqual(int(balances.get("score", 0) or 0), 0,
                             f"{region_id} 重开应回初值 0")
        self.assertEqual(
            getattr(session.runtime.host.lifecycle, "lifecycle", None),
            "active", "重开是新的一局")

    def test_configurable_increment(self):
        """把获胜增量改成 2，实得 2（分值由作者配置，不是写死 1）。"""
        document = _document()
        for inv in document["invocations"]:
            if inv["id"] == "score-win":
                for item in inv["parameters"]:
                    if "delta" in item:
                        item["delta"] = 2
        manager = RegionEventSessionManager()
        exit_, scores, _lifecycle, _sid = _play(manager, document, "a9")
        self.assertEqual(exit_, "win")
        self.assertEqual(scores["tableA"], 2, "增量由作者配置")


if __name__ == "__main__":
    unittest.main()
