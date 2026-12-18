"""298 · 计划层区分「普通结果调用」与「末尾结束控制」（执行单第 2 步）。

执行单：「`build_region_event_plan(compiled, event_id, …)` 按保存的顺序
**区分普通结果调用与末尾结束控制**。」

这条要钉住四件事：
1. 三个结算事件都能建出计划（它们**没有 `control`** —— 出口就是结束本局）；
2. `match_end_call` 指到**末项**那一条（`end-win` / `end-loss` / `end-tie`）；
3. `result_calls` 仍按作者保存的顺序，**没有被重排**；
4. 普通事件（`compare`，有 transition、无 M.END）不受影响：`match_end_call` 是 None。

另外把两条"写错要拒"也钉上（计划层是独立入口，不能假定先编译过）。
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

from compile_run_driver import build_package  # noqa: E402
from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.domain.errors import BusinessFailure  # noqa: E402
from rules_v1.runtime.region_event_plan import build_region_event_plan  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/TASK-00-15/20261201-round298"
          / "settlement-example.json")
CATALOG = ROOT / "packages/contracts/schema/rules-v1/0.2.11/method-catalog.json"


def _compile(document: dict):
    compiled, diagnostics = compile_package(
        build_package(document),
        json.loads(CATALOG.read_text(encoding="utf-8")), {})
    if compiled is None:
        raise AssertionError([getattr(d, "message", "") for d in diagnostics])
    return compiled


def _document() -> dict:
    return copy.deepcopy(json.loads(SAMPLE.read_text(encoding="utf-8")))


def _segments(document: dict, event_id: str) -> tuple[list, list]:
    event = [e for e in document["events"] if e["id"] == event_id][0]
    seg = event.get("segments") or {}
    return (list(seg.get("paymentInvocationIds") or []),
            list(seg.get("resultInvocationIds") or []))


class TestPlanDistinguishesMatchEnd(unittest.TestCase):

    def test_three_settlement_events_build_plans(self):
        """三个出口的结算事件都能建计划，且都标出末尾结束控制。"""
        document = _document()
        compiled = _compile(document)
        expected = {"settle-win": "end-win", "settle-loss": "end-loss",
                    "settle-tie": "end-tie"}
        for event_id, end_id in expected.items():
            payment, result = _segments(document, event_id)
            plan = build_region_event_plan(compiled, event_id, payment, result)
            self.assertIsNotNone(plan.match_end_call,
                                 f"{event_id} 应识别出末尾结束控制")
            self.assertEqual(plan.match_end_call.invocation_id, end_id)
            # 结束事件没有目标状态
            self.assertEqual(plan.target_state, "")

    def test_result_calls_keep_author_order(self):
        """`result_calls` 不被重排 —— 结束控制仍在**末位**。"""
        document = _document()
        compiled = _compile(document)
        payment, result = _segments(document, "settle-win")
        plan = build_region_event_plan(compiled, "settle-win", payment, result)
        self.assertEqual([call.invocation_id for call in plan.result_calls],
                         result, "顺序必须与作者保存的一致")
        self.assertEqual(plan.result_calls[-1].invocation_id, "end-win")

    def test_plain_event_has_no_match_end(self):
        """普通事件（有 transition、无 M.END）不受影响。

        **注意**：样例里的 `compare` **不能**用来测这条 —— 它是**图跳转**事件
        （没有 `control`，由 `run_event_batch` 执行），根本不走"计划 + 段"这条路；
        拿它测会得到 "no control" 的拒绝，那是**正确**行为，不是缺陷。
        所以这里造一个**带 transition 的普通结算事件**。
        """
        document = _document()
        plain = copy.deepcopy(
            [e for e in document["events"] if e["id"] == "settle-win"][0])
        plain["id"] = "settle-plain"
        plain["control"] = {"transition": "choose"}
        plain["segments"] = {"paymentInvocationIds": [],
                             "resultInvocationIds": ["score-plain"]}
        document["events"].append(plain)
        # 调用必须**属于**这个事件（跨事件引用会被校验拒 —— 那是正确行为）
        score = copy.deepcopy(
            [i for i in document["invocations"] if i["id"] == "score-win"][0])
        score["id"] = "score-plain"
        score["eventId"] = "settle-plain"
        document["invocations"].append(score)
        compiled = _compile(document)
        plan = build_region_event_plan(compiled, "settle-plain", [],
                                       ["score-plain"])
        self.assertIsNone(plan.match_end_call)
        self.assertEqual(plan.target_state, "choose")

    def test_end_not_last_is_rejected_at_plan_layer(self):
        """计划层是独立入口：末项不是 M.END 时要拒（不靠编译先拦）。"""
        document = _document()
        compiled = _compile(document)
        with self.assertRaises(BusinessFailure) as caught:
            build_region_event_plan(
                compiled, "settle-win", [], ["end-win", "score-win"])
        self.assertIn("末项", str(caught.exception))

    def test_end_in_payment_is_rejected_at_plan_layer(self):
        document = _document()
        compiled = _compile(document)
        with self.assertRaises(BusinessFailure) as caught:
            build_region_event_plan(
                compiled, "settle-win", ["end-win"], ["score-win"])
        self.assertIn("支付段", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
