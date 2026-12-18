"""QA-SETTLE-ELIG01：结算资格 —— 订阅没提交就不许执行、流程不对也不许。

C300 原话：「本应**等待 `settle-loss` 支付提交**的订阅事件，在**只有 win 状态、
没有该提交记录**时也被执行，甲加 1 且宿主结束。`_settle_after_compare` 把
**状态名相同**的所有带段事件都列入执行，**遗漏流程、触发、条件与竞争**。」

三个反例都要成立：
1. **订阅未提交**：一个绑定在 win、`trigger={kind:"region_segment_committed",
   eventId:"settle-loss", segment:"payment"}` 的事件，**没有**该提交记录时**不得执行**
   （分数不动、宿主不结束）；
2. **流程不符**：`flowId` 不是拿到出口那个流程的事件**不得执行**；
3. **条件不符**：有条件且为假的事件不得执行。
另加正例：订阅**已提交**的段时**应当**执行（否则变成"全都不跑"）。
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


def _add_subscriber(document: dict, *, event_id: str, flow_id: str,
                    state: str, source_event: str, segment: str,
                    target_region: str, transition: str | None = None) -> None:
    """在 `state` 上加一个"订阅 source_event 的 segment 已提交"的事件。

    订阅事件也**需要出口**：要么 `control.transition`、要么末尾 `M.END`，
    否则计划层会正确拒绝（"no control"）—— 那是配置不完整，不是缺陷。
    """
    event = {
        "id": event_id,
        "flowId": flow_id,
        "priority": 9,
        "binding": {"state": state},
        "trigger": {"kind": "region_segment_committed",
                    "eventId": source_event, "segment": segment},
        "segments": {"paymentInvocationIds": [],
                     "resultInvocationIds": [f"score-{event_id}"]},
    }
    if transition is not None:
        event["control"] = {"transition": transition}
    document["events"].append(event)
    document["invocations"].append({
        "id": f"score-{event_id}",
        "eventId": event_id,
        "flowId": flow_id,
        "receiverBinding": {"instanceId": target_region, "kind": "region"},
        "methodBinding": {"methodId": "Z.ADJUST"},
        "parameters": [{"kind": "balance"}, {"key": "score"}, {"delta": 1}],
    })


def _play(document: dict, p1_card: str = "a9", p2_card: str = "b6"):
    manager = RegionEventSessionManager()
    opened = manager.open({"package": document, "planSource": "author",
                           "entries": [], "selections": []})
    if not opened.get("ok"):
        raise AssertionError(f"打不开：{opened.get('error')}")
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
    session = manager.sessions[session_id]
    regions = session.runtime.state.regions or {}
    scores = {region_id: int((getattr(regions.get(region_id), "balances", None)
                              or {}).get("score", 0) or 0)
              for region_id in ("tableA", "tableB")}
    lifecycle = getattr(session.runtime.host.lifecycle, "lifecycle", None)
    return done, scores, lifecycle


class TestSettlementEligibility(unittest.TestCase):

    def test_subscriber_without_commit_is_not_executed(self):
        """**C300 的那一条**：等 settle-loss.payment 提交、但从未提交 → 不执行。"""
        document = _document()
        _add_subscriber(document, event_id="bonus", flow_id="main",
                        state="win", source_event="settle-loss",
                        segment="payment", target_region="tableA",
                        transition="win")
        done, scores, lifecycle = _play(document)
        self.assertEqual(done.get("exit"), "win")
        # 正常结算：tableA 加 1
        self.assertEqual(scores["tableA"], 1,
                         f"订阅未提交不该再加分：{scores}")
        self.assertEqual(scores["tableB"], 0)
        self.assertEqual(lifecycle, "ended")
        # 结算回执要说清"在等待"
        settlement = done.get("settlement") or {}
        text = json.dumps(settlement, ensure_ascii=False)
        self.assertIn("等待", text,
                      f"要说清为什么没执行：{text[:300]}")

    def test_subscriber_with_commit_is_executed(self):
        """正例：订阅**已提交**的段 → 应当执行（否则变成"全都不跑"）。

        **注意**：不能订阅「结束本局」的事件 —— 宿主一结束就不该再打分，
        那正是 C300 反对样例要防的"死后加分"。所以这里让**先跑的那个**
        只提交结果、不结束本局，订阅它才有意义。
        """
        document = _document()
        # 让 settle-win 只提交分数、**不结束本局**（去掉 M.END），但保留跳转，
        # 否则它既不跳转也不结束，计划层会正确拒绝（"no control"）。
        win = [e for e in document["events"] if e["id"] == "settle-win"][0]
        win["segments"] = {"paymentInvocationIds": [],
                           "resultInvocationIds": ["score-win"]}
        win["control"] = {"transition": "choose"}
        document["invocations"] = [
            inv for inv in document["invocations"] if inv["id"] != "end-win"]
        # 订阅「settle-win 的结果段已提交」
        # settle-win 现在真的跳到 choose —— 订阅者要绑**跳转后的状态**，
        # 否则它按状态就不合格（那是正确行为，不是全都不跑）。
        _add_subscriber(document, event_id="bonus", flow_id="main",
                        state="choose", source_event="settle-win",
                        segment="result", target_region="tableB",
                        transition="choose")
        done, scores, lifecycle = _play(document)
        # settle-win 现在**真的跳到 choose**，所以出口是 choose（不是 win）。
        # 两轮都该跑：settle-win 先提交，bonus 等到它的 result 提交后才跑。
        settled = (done.get("settlement") or {}).get("settled") or {}
        self.assertIn("settle-win", settled, f"源事件该跑：{settled}")
        self.assertIn("bonus", settled, f"订阅事件该跑：{settled}")
        self.assertEqual(scores["tableA"], 1,
                         f"先跑的 settle-win 应加 1：{scores}")
        self.assertEqual(scores["tableB"], 1,
                         f"订阅已提交的段应当执行：{scores}")
        # settle-win 没结束本局，所以宿主仍 active
        self.assertEqual(lifecycle, "active", lifecycle)

    def test_event_from_other_flow_is_not_executed(self):
        """流程不符：不在拿到出口那个流程的事件不得执行。"""
        document = _document()
        # 造第二个流程，并把订阅事件挂到它上面
        document["flows"].append({
            "id": "side", "initialState": "start",
            "states": ["start", "win"],
        })
        _add_subscriber(document, event_id="bonus", flow_id="side",
                        state="win", source_event="settle-win",
                        segment="result", target_region="tableB",
                        transition="win")
        done, scores, _lifecycle = _play(document)
        self.assertEqual(done.get("exit"), "win")
        self.assertEqual(scores["tableB"], 0,
                         f"别的流程的事件不该跑：{scores}")

    def test_condition_false_is_not_executed(self):
        """条件为假的事件不得执行。

        **不用** `selectedCardOf` 造条件 —— 那要求该流程/状态有输入轮声明
        （没有会正确报 COMPILE-007，那是另一件事）。这里用**常量比较**恒假：
        `const 1 lt const 2` 换成 `1 gt 2`，永远为假。
        """
        document = _document()
        _add_subscriber(document, event_id="bonus", flow_id="main",
                        state="win", source_event="settle-win",
                        segment="result", target_region="tableB",
                        transition="win")
        for event in document["events"]:
            if event["id"] == "bonus":
                event["condition"] = {"graph": {
                    "basis": "committed_state",
                    "nodes": [
                        {"id": "one", "kind": "constant",
                         "type": {"type": "integer"},
                         "literal": {"type": "integer", "value": 1}},
                        {"id": "two", "kind": "constant",
                         "type": {"type": "integer"},
                         "literal": {"type": "integer", "value": 2}},
                        {"id": "bad", "kind": "tool",
                         "type": {"type": "bool"}, "tool": "gt",
                         "args": [{"from": "one"}, {"from": "two"}]},
                    ],
                    "exits": [{"id": "never", "flow": "main",
                               "state": "win", "target": "win",
                               "condition": "bad"}],
                }}
        done, scores, _lifecycle = _play(document)
        self.assertEqual(done.get("exit"), "win")
        self.assertEqual(scores["tableB"], 0,
                         f"条件为假不该执行：{scores}")


if __name__ == "__main__":
    unittest.main()
