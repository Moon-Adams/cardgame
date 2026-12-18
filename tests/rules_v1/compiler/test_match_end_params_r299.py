"""QA-SETTLE-COMPILE01：`M.END` 参数的两种写法要**同一判定**，且无效值要被拒。

C299 原话：「相同的外事件 source 写成**对象数组会被拒**，写成**参数对象却编译通过**；
**null 来源**、**空原因**、**脱离所属结果段的结束调用**也被接受。」

所以每条错都要**两种写法各验一次** —— 只验一种就等于没验（这正是原来的漏洞）。
参数写法：
- 对象数组（历史写法）：`[{"reason":"normal"},{"source":"settle-win"}]`
- 参数对象（已发布样例写法）：`{"reason":"normal","source":"settle-win"}`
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

#: 两种参数写法 —— 每条错都要各跑一次
FORMS = ("array", "object")


def _compile(document: dict):
    return compile_package(
        build_package(document),
        json.loads(CATALOG.read_text(encoding="utf-8")), {})


def _document() -> dict:
    return copy.deepcopy(json.loads(SAMPLE.read_text(encoding="utf-8")))


def _end_invocation(document: dict, inv_id: str = "end-win") -> dict:
    return [i for i in document["invocations"] if i["id"] == inv_id][0]


def _as_object(inv: dict) -> None:
    """把对象数组写法改成参数对象写法（合并成一份）。"""
    merged: dict = {}
    for entry in inv.get("parameters") or []:
        if isinstance(entry, dict):
            merged.update(entry)
    inv["parameters"] = merged


def _messages(diagnostics) -> str:
    return " / ".join(str(getattr(d, "message", "")) for d in diagnostics)


class TestMatchEndParameterForms(unittest.TestCase):

    def test_legal_data_passes_in_both_forms(self):
        """同一份合法数据，两种写法都必须编译通过。"""
        for form in FORMS:
            with self.subTest(form=form):
                document = _document()
                if form == "object":
                    _as_object(_end_invocation(document))
                compiled, diagnostics = _compile(document)
                self.assertIsNotNone(
                    compiled,
                    f"{form} 写法应当通过：{_messages(diagnostics)}")

    def test_wrong_source_fails_in_both_forms(self):
        """外事件 source：两种写法都必须被拒（原来对象写法放过了）。"""
        for form in FORMS:
            with self.subTest(form=form):
                document = _document()
                inv = _end_invocation(document)
                if form == "object":
                    _as_object(inv)
                    inv["parameters"]["source"] = "settle-loss"
                else:
                    for item in inv["parameters"]:
                        if "source" in item:
                            item["source"] = "settle-loss"
                compiled, diagnostics = _compile(document)
                self.assertIsNone(compiled, f"{form} 写法应当被拒")
                self.assertIn("不一致", _messages(diagnostics))

    def test_null_source_fails_in_both_forms(self):
        """null 来源：两种写法都必须被拒。"""
        for form in FORMS:
            with self.subTest(form=form):
                document = _document()
                inv = _end_invocation(document)
                if form == "object":
                    _as_object(inv)
                    inv["parameters"]["source"] = None
                else:
                    for item in inv["parameters"]:
                        if "source" in item:
                            item["source"] = None
                compiled, diagnostics = _compile(document)
                self.assertIsNone(compiled, f"{form} 写法应当被拒")
                self.assertIn("不是有效来源", _messages(diagnostics))

    def test_empty_reason_fails_in_both_forms(self):
        """空原因：两种写法都必须被拒。"""
        for form in FORMS:
            with self.subTest(form=form):
                document = _document()
                inv = _end_invocation(document)
                if form == "object":
                    _as_object(inv)
                    inv["parameters"]["reason"] = "   "
                else:
                    for item in inv["parameters"]:
                        if "reason" in item:
                            item["reason"] = "   "
                compiled, diagnostics = _compile(document)
                self.assertIsNone(compiled, f"{form} 写法应当被拒")
                self.assertIn("不是有效原因", _messages(diagnostics))

    def test_missing_reason_fails(self):
        """连 reason 键都没有 → 也要拒（不是"没写就默认"）。"""
        document = _document()
        inv = _end_invocation(document)
        inv["parameters"] = {"source": "settle-win"}
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertIn("不是有效原因", _messages(diagnostics))

    def test_detached_end_is_rejected(self):
        """脱离所属结果段的结束调用 → 拒（原来能编译通过）。"""
        document = _document()
        event = [e for e in document["events"] if e["id"] == "settle-win"][0]
        event["segments"]["resultInvocationIds"] = ["score-win"]   # 去掉了 end-win
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertIn("没有引用它", _messages(diagnostics))

    def test_end_without_owner_is_rejected(self):
        """没声明所属事件的结束调用 → 拒。"""
        document = _document()
        inv = _end_invocation(document)
        inv.pop("eventId", None)
        compiled, diagnostics = _compile(document)
        self.assertIsNone(compiled)
        self.assertIn("没有声明所属事件", _messages(diagnostics))

    def test_old_package_without_end_still_compiles(self):
        """旧工程（无 M.END）不受影响。"""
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


if __name__ == "__main__":
    unittest.main()
