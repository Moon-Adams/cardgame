"""298 · `step` 是**显式事项入口**，不判订阅资格（把这条语义钉住）。

我一度在这里加 trigger 校验（理由"四条入口要一致"）——**那是错的**：

- `step` 执行的是 `attach` 时**明确给出**的事项；`attach` 已经校验过
  match / authorDigest / 实例身份 / 计划归属；
- **订阅资格**是"系统自己挑候选"时的规则，归 `run_event_batch` 与
  `_settle_after_compare` 管。

强加的代价实测过：检查点 7 条用例 ERROR、调度器 5 条红
（`quiescent` 而非 `budget_pause`），因为真实夹具 `_fixture_r202_batch.json`
用**自引用触发**（`trigger.eventId == 自己`）表达"本段提交后可再触发"。

这条用例把分工钉住：**显式事项照样执行**，资格判定不在这里。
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


class TestStepIsExplicitEntry(unittest.TestCase):

    def test_self_referencing_trigger_does_not_block_step(self):
        """**自引用触发**（订阅自己的段）不阻塞执行 —— 这是"提交后可再触发"。"""
        fixture = ROOT / "reports/deepseek/_fixture_r202_batch.json"
        document = json.loads(fixture.read_text(encoding="utf-8"))
        events = [e for e in document.get("events", [])
                  if isinstance(e, dict) and isinstance(e.get("trigger"), dict)]
        self.assertTrue(events, "夹具里应有带 trigger 的事件")
        # 夹具里**两种都有**：`ev1` 自引用（订阅自己的 payment），
        # `ev2` 订阅 `ev1`。自引用那条正是"首次执行不该等自己"的例子。
        self_ref = [e for e in events
                    if e["trigger"].get("eventId") == e.get("id")]
        self.assertTrue(self_ref, "夹具里应有**自引用**触发的事件")
        for event in events:
            self.assertEqual(event["trigger"].get("kind"),
                             "region_segment_committed")

        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": document, "planSource": "author",
            "entries": [{"eventId": "ev1"}], "selections": [],
        })
        self.assertTrue(opened.get("ok"), opened.get("error"))
        stepped = manager.command(opened["sessionId"], "s1", "step", {})
        self.assertTrue(stepped.get("ok"), stepped.get("error"))

    def test_settlement_eligibility_is_enforced_where_candidates_are_chosen(self):
        """资格判定在**挑候选**的地方生效（`_settle_after_compare`），不在 `step`。

        这条只是把分工写清：`step` 不判，`_settle_after_compare` 判。
        """
        source = (ROOT / "python/rules_v1/runtime/region_event_debug.py").read_text(
            encoding="utf-8")
        self.assertNotIn("_trigger_not_satisfied", source,
                         "step 不该有订阅资格判定（显式入口）")
        session_source = (ROOT / "tools/region_event_session.py").read_text(
            encoding="utf-8")
        self.assertIn("_settle_eligible_events", session_source,
                      "资格判定应在挑候选的那一处")


if __name__ == "__main__":
    unittest.main()
