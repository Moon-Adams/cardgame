"""298 · 末尾结束控制的四条编译校验（每条都要真的抓住错）。

执行单：「支付段、非末项、同事件又跳转或外事件来源给出字段诊断。」

四条都按"作者能写错"的方式造：
1. M.END 放进支付段；
2. M.END 放在结果段**中间**（不是末项）；
3. 同一事件既有 control.transition 又有 M.END；
4. M.END 的 source 写成**别的**事件。
另加：合法样例零诊断、旧工程（无 M.END）沿原路径编译。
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

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/TASK-00-15/20261201-round298"
          / "settlement-example.json")
CATALOG = ROOT / "packages/contracts/schema/rules-v1/0.2.11/method-catalog.json"


def _compile(document: dict):
    return compile_package(
        build_package(document),
        json.loads(CATALOG.read_text(encoding="utf-8")), {})


def _document() -> dict:
    return copy.deepcopy(json.loads(SAMPLE.read_text(encoding="utf-8")))


def _paths(diagnostics) -> list[str]:
    out = []
    for one in diagnostics:
        source = getattr(one, "source", None)
        field = (getattr(source, "fieldPath", None)
                 or getattr(source, "field_path", None))
        if isinstance(field, str):
            out.append(field)
    return out


def _messages(diagnostics) -> str:
    return " / ".join(str(getattr(d, "message", "")) for d in diagnostics)


class TestMatchEndPlacement(unittest.TestCase):

    def test_sample_compiles_clean(self):
        """C 给的样例必须零诊断（否则"改好了"没有依据）。"""
        compiled, diagnostics = _compile(_document())
        self.assertIsNotNone(compiled, _messages(diagnostics))
        self.assertEqual([getattr(d, "code", "") for d in diagnostics], [],
                         _messages(diagnostics))

    def test_end_in_payment_segment_is_reported(self):
        document = _document()
        event = [e for e in document["events"] if e["id"] == "settle-win"][0]
        event["segments"]["paymentInvocationIds"] = ["end-win"]
        event["segments"]["resultInvocationIds"] = ["score-win"]
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertIn("支付段", _messages(diagnostics), _messages(diagnostics))
        self.assertTrue(
            any("paymentInvocationIds" in one for one in _paths(diagnostics)),
            f"要指到支付段那一条：{_paths(diagnostics)}")

    def test_end_not_last_in_result_segment_is_reported(self):
        document = _document()
        event = [e for e in document["events"] if e["id"] == "settle-win"][0]
        # 把 end-win 挪到中间
        event["segments"]["resultInvocationIds"] = ["end-win", "score-win"]
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertIn("不是末项", _messages(diagnostics), _messages(diagnostics))

    def test_end_with_transition_is_reported(self):
        document = _document()
        event = [e for e in document["events"] if e["id"] == "settle-win"][0]
        event["control"] = {"transition": "next"}
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertIn("互斥", _messages(diagnostics), _messages(diagnostics))

    def test_end_source_from_other_event_is_reported(self):
        document = _document()
        for inv in document["invocations"]:
            if inv["id"] == "end-win":
                for item in inv["parameters"]:
                    if "source" in item:
                        item["source"] = "settle-loss"     # 别的���件
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertIn("不一致", _messages(diagnostics), _messages(diagnostics))
        self.assertTrue(any("parameters.source" in one
                            for one in _paths(diagnostics)),
                        f"要指到 parameters.source：{_paths(diagnostics)}")

    def test_old_package_without_end_still_compiles(self):
        """旧工程（没有任何 M.END）沿原路径编译，不受本轮影响。"""
        document = _document()
        for event in document["events"]:
            if isinstance(event.get("segments"), dict):
                event["segments"] = {"paymentInvocationIds": [],
                                     "resultInvocationIds": []}
        document["invocations"] = [
            inv for inv in document["invocations"]
            if (inv.get("methodBinding") or {}).get("methodId") != "M.END"]
        compiled, diagnostics = _compile(document)
        self.assertIsNotNone(compiled, _messages(diagnostics))

    def test_match_receiver_only_for_match_kind(self):
        """`$match` 当**别的 kind** 用，仍然要报未定义（豁免面越小越好）。"""
        document = _document()
        for inv in document["invocations"]:
            if inv["id"] == "end-win":
                inv["receiverBinding"] = {"kind": "region",
                                          "instanceId": "$match"}
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertIn("未定义", _messages(diagnostics), _messages(diagnostics))


if __name__ == "__main__":
    unittest.main()
