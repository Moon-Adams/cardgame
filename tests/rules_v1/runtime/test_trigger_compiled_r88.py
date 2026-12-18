"""88 · 订阅的 `trigger` 必须**经编译留在编译产物里**，且真实匹配入口读得到。

为什么要单测这一条：运行期的候选匹配（`region_occurrence_match`）读的是
`compiled.eventIndex[eventId]` 上的 `trigger`。如果编译把 `trigger` 丢了，
订阅就静默失效 —— 页面照常显示"已订阅"，运行起来却永远没有候选。

这里**两件事分开验**：
1. 编译产物里确实有 `trigger`（不多不少，内容一致）；
2. 用运行期**真实入口** `_trigger_of(...)` 能读出来 ——
   `eventIndex` 里放的是**原始作者字典**，不是对象，用 `getattr` 会读成 `None`。
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from compile_run_driver import build_package  # noqa: E402
from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.runtime.region_occurrence_match import (  # noqa: E402
    _trigger_of)

ROOT = pathlib.Path(__file__).resolve().parents[3]
CYCLE = ROOT / "reports/deepseek/rework-round644/r86-cycle-author.json"
CATALOG = ROOT / "packages/contracts/schema/rules-v1/0.2.11/method-catalog.json"


def _compile(version: str, trigger: dict | None):
    document = json.loads(CYCLE.read_text(encoding="utf-8"))
    document["schemaVersion"] = version
    document["semanticVersion"] = version
    document.pop("autoChainStepLimit", None)
    ev2 = next(one for one in document["events"] if one["id"] == "ev2")
    ev2.pop("trigger", None)
    if trigger is not None:
        ev2["trigger"] = dict(trigger)
    compiled, diagnostics = compile_package(
        build_package(document),
        json.loads(CATALOG.read_text(encoding="utf-8")), {})
    return compiled, diagnostics


class TestTriggerSurvivesCompilation(unittest.TestCase):

    def test_trigger_is_present_in_the_compiled_index(self):
        trigger = {"kind": "region_segment_committed",
                   "eventId": "ev1", "segment": "result"}
        compiled, diagnostics = _compile("0.2.6", trigger)
        self.assertEqual([getattr(d, "code", "") for d in diagnostics], [],
                         "带订阅的 0.2.6 不该有诊断")
        self.assertIsNotNone(compiled)
        stored = compiled.eventIndex["ev2"].get("trigger")
        self.assertEqual(stored, trigger, "编译产物里必须原样保留 trigger")

    def test_runtime_entry_reads_it(self):
        """**真实匹配入口**读得到（这是运行期真正走到的地方）。"""
        trigger = {"kind": "region_segment_committed",
                   "eventId": "ev1", "segment": "payment"}
        compiled, _ = _compile("0.2.9", trigger)
        self.assertEqual(_trigger_of(compiled.eventIndex["ev2"]), trigger,
                         "运行期入口读不到 trigger，订阅会静默失效")

    def test_getattr_on_the_index_would_be_wrong(self):
        """记录这个坑：`eventIndex` 里是**字典**，`getattr` 会读成 `None`。

        这条不是"断言产品行为"，而是**给未来的测试作者留一句警告** ——
        我自己就因为用 `getattr` 一度以为编译把 trigger 丢了。
        """
        trigger = {"kind": "region_segment_committed",
                   "eventId": "ev1", "segment": "result"}
        compiled, _ = _compile("0.2.6", trigger)
        entry = compiled.eventIndex["ev2"]
        self.assertIsInstance(entry, dict, "eventIndex 里应是原始作者字典")
        self.assertIsNone(getattr(entry, "trigger", None),
                          "getattr 读字典必然得到 None —— 别用它断言")
        self.assertEqual(entry.get("trigger"), trigger)

    def test_no_trigger_stays_absent(self):
        """没配订阅时产物里**不该**凭空有 trigger。"""
        compiled, _ = _compile("0.2.6", None)
        self.assertIsNone(compiled.eventIndex["ev2"].get("trigger"))
        self.assertIsNone(_trigger_of(compiled.eventIndex["ev2"]))

    def test_old_version_still_rejected_by_the_compiler(self):
        """0.2.2 上带 trigger 必须被编译器**具名拒绝**（不放宽旧格式）。"""
        trigger = {"kind": "region_segment_committed",
                   "eventId": "ev1", "segment": "result"}
        compiled, diagnostics = _compile("0.2.2", trigger)
        codes = [getattr(d, "code", "") for d in diagnostics]
        self.assertTrue(codes, "0.2.2 带 trigger 必须给诊断")
        # `COMPILE-007` 是**订阅**的版本门（`COMPILE-009` 是限次、
        # `COMPILE-011` 是开局卡牌 —— 循环工程同时带这两者，别认错门）。
        self.assertIn("COMPILE-007", codes,
                      f"应是 trigger 的版本门诊断，实际 {codes}")
        messages = [str(getattr(d, "message", "")) for d in diagnostics]
        self.assertTrue(
            any("触发" in one or "订阅" in one or "trigger" in one
                for one in messages),
            f"诊断要说到订阅本身：{messages}")


if __name__ == "__main__":
    unittest.main()
