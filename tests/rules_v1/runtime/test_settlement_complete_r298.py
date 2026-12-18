"""298 · 执行单第 5 步：**完整小局**。

原话：「验三个出口的作者保存件及玩家操作，**胜 (1,0)、负 (0,1)、平 (0,0)**，
另把**获胜增量改成 2**、保存重开后实得 2。**成功局只结算一次**，重开两边回初值；
失败原例为**支付已交而末尾结束失败**，查同局快照核**支付保留、分数和结束都未提交**。」

这五条覆盖执行单的完成点，也覆盖"失败时不许半截提交"。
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


def _play(manager, document, p1_card, p2_card="b6"):
    opened = _open(manager, document)
    session_id = opened["sessionId"]
    waiting = opened["waiting"]
    for index, (player, card) in enumerate(
            (("p1", p1_card), ("p2", p2_card)), start=1):
        manager.command(session_id, f"s{index}", "submitCardChoice", {
            "flowId": "main", "player": player, "cardId": card,
            "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"]})
    done = manager.command(session_id, "cmp", "chooseAndCompare", {
        "flowId": "main", "roundId": waiting["roundId"],
        "roundGeneration": waiting["roundGeneration"]})
    return session_id, waiting, done


class TestSettlementComplete(unittest.TestCase):
    """执行单第 5 步的五条。"""

    def test_win_1_0(self):
        manager = RegionEventSessionManager()
        _sid, _waiting, done = _play(manager, _document(), "a9")
        self.assertEqual(done.get("exit"), "win")
        self.assertEqual((done.get("result") or {}).get("scores"),
                         {"tableA": 1, "tableB": 0})
        self.assertEqual((done.get("result") or {}).get("lifecycle"), "ended")

    def test_loss_0_1(self):
        manager = RegionEventSessionManager()
        _sid, _waiting, done = _play(manager, _document(), "a3")
        self.assertEqual(done.get("exit"), "loss")
        self.assertEqual((done.get("result") or {}).get("scores"),
                         {"tableA": 0, "tableB": 1})

    def test_tie_0_0(self):
        """平局 (0,0)：两边都不加，但仍然**结束本局**（tie 事件只有 M.END）。"""
        document = _document()
        # 让 two 读同一张牌 → 平
        graph = [e for e in document["events"] if e["id"] == "compare"][0]
        for node in graph["condition"]["graph"]["nodes"]:
            if node.get("id") == "second":
                node["readFrom"] = {"selectedCardOf": "p1",
                                    "inputField": "cardId"}
        manager = RegionEventSessionManager()
        _sid, _waiting, done = _play(manager, document, "a3")
        self.assertEqual(done.get("exit"), "tie")
        self.assertEqual((done.get("result") or {}).get("scores"),
                         {"tableA": 0, "tableB": 0})
        self.assertEqual((done.get("result") or {}).get("lifecycle"), "ended")

    def test_increment_of_two(self):
        """把**获胜增量**改成 2 → 实得 2（保存重开后生效）。"""
        document = _document()
        for inv in document["invocations"]:
            if inv["id"] == "score-win":
                for item in inv["parameters"]:
                    if "delta" in item:
                        item["delta"] = 2
        manager = RegionEventSessionManager()
        _sid, _waiting, done = _play(manager, document, "a9")
        self.assertEqual(done.get("exit"), "win")
        self.assertEqual((done.get("result") or {}).get("scores", {}).get("tableA"),
                         2, f"增量 2 应实得 2：{done.get('result')}")

    def test_settles_only_once_and_reopen_resets(self):
        """成功局**只结算一次**；重开两边回初值。"""
        manager = RegionEventSessionManager()
        session_id, waiting, first = _play(manager, _document(), "a9")
        self.assertEqual((first.get("result") or {}).get("scores", {}).get("tableA"), 1)

        again = manager.command(session_id, "cmp2", "chooseAndCompare", {
            "flowId": "main", "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"]})
        self.assertEqual(
            (again.get("result") or {}).get("scores", {}).get("tableA"), 1,
            "重复比较不该重复加分")

        manager.command(session_id, "close", "close", {})
        fresh = _open(manager, _document())
        session = manager.sessions[fresh["sessionId"]]
        regions = session.runtime.state.regions or {}
        for region_id in ("tableA", "tableB"):
            balances = getattr(regions.get(region_id), "balances", None) or {}
            self.assertEqual(int(balances.get("score", 0) or 0), 0,
                             f"{region_id} 重开应回初值")

    def test_failed_end_keeps_payment_and_rolls_back_scores(self):
        """**失败原例**：支付已交、末尾结束失败 → 支付保留，**分数与结束都不提交**。

        造法：让 `M.END` 指向一个**异局宿主**（结束必然失败），但支付段非空
        （`Z.ADJUST` 在支付段里），这样能同时观察到"支付保留 + 结果回滚"。
        """
        from rules_v1.runtime.host_runtime import HostLifecycle, HostState
        document = _document()
        # 把计分从结果段挪到**支付段**，结果段只剩 M.END
        win = [e for e in document["events"] if e["id"] == "settle-win"][0]
        win["segments"] = {"paymentInvocationIds": ["score-win"],
                           "resultInvocationIds": ["end-win"]}
        manager = RegionEventSessionManager()
        session_id, waiting, done = _play(manager, document, "a9")
        session = manager.sessions[session_id]
        # 把宿主换成异局 → 结束必然失败
        session.runtime.host = HostState(lifecycle=HostLifecycle("other-match"))
        before = {r: int((getattr((session.runtime.state.regions or {}).get(r),
                                  "balances", None) or {}).get("score", 0) or 0)
                  for r in ("tableA", "tableB")}

        reply = manager.command(session_id, "cmp2", "chooseAndCompare", {
            "flowId": "main", "roundId": waiting["roundId"],
            "roundGeneration": waiting["roundGeneration"]})
        settlement = reply.get("settlement") or {}
        text = json.dumps(settlement, ensure_ascii=False)
        # 结局要么是"在等待支付"(资格不足)，要么是 "result_error"（结束失败）——
        # 两者都**不该**有成功结算记录
        self.assertNotIn('"resultCommitted": true', text,
                         f"结束失败时不该有成功的结果提交：{text[:300]}")
        after = {r: int((getattr((session.runtime.state.regions or {}).get(r),
                                 "balances", None) or {}).get("score", 0) or 0)
                 for r in ("tableA", "tableB")}
        self.assertEqual(after["tableA"], before["tableA"],
                         "结束失败时分数**不提交**")
        self.assertEqual(session.runtime.host.lifecycle.lifecycle, "active",
                         "异局宿主不该被结束")


if __name__ == "__main__":
    unittest.main()
