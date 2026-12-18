"""M027 订阅 / 步数 / 限次模型回归（M027-MODEL-C434）。

两条具名：

1. **订阅、步数和限次保存重开与清除** —— 设值后保存重开仍在，
   清除时**删键**且不动其他项。
2. **无效来源拒绝** —— 不存在的来源事件、自订阅、非法段、非法版本、
   非法限次都拒绝且**不改输入**。

具名运行：
```powershell
./.venv/Scripts/python.exe -B -m unittest tests.native_author.test_rules_subscription
```
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]

from native_author import rules_assembly as ra        # noqa: E402
from native_author import rules_document as rd          # noqa: E402
from native_author import rules_subscription as rs        # noqa: E402


def with_two_events() -> dict:
    """样例 + 第二个事件（当订阅来源）。"""
    project = ra.load_sample_project()
    project["document"]["events"].append({
        "id": "qaDraw", "flowId": "main", "binding": {"state": "tie"},
        "control": {"transition": "tie"},
        "segments": {"paymentInvocationIds": [], "resultInvocationIds": []},
    })
    return project


def event_of(package: dict, event_id: str) -> dict:
    return next(one for one in package["document"]["events"]
                if one["id"] == event_id)


class TriggerTests(unittest.TestCase):
    """具名 ①：订阅、步数和限次保存重开与清除。"""

    def setUp(self) -> None:
        self.workspace = Path(tempfile.mkdtemp(prefix="m027_"))
        self.addCleanup(lambda: [one.unlink() for one in
                                 self.workspace.glob("*")] and None or
                        self.workspace.rmdir())

    def _reopen(self, package: dict) -> dict:
        target = self.workspace / "订阅 工程.json"
        saved = rd.save_rules_project(package, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        return back.package

    def test_set_trigger_save_reopen(self) -> None:
        project = with_two_events()
        result = rs.edit_subscription(
            project, "qaFace", "set_trigger",
            trigger={"eventId": "qaDraw", "segment": "result"})
        self.assertTrue(result.ok, result.diagnostics)
        event = event_of(result.package, "qaFace")
        self.assertEqual(event["trigger"],
                         {"kind": "region_segment_committed",
                          "eventId": "qaDraw", "segment": "result"})
        back = self._reopen(result.package)
        self.assertEqual(event_of(back, "qaFace")["trigger"],
                         event["trigger"], "重开后订阅仍在")
        # 其他字段不动
        self.assertEqual(event_of(back, "qaFace")["segments"],
                         event_of(project, "qaFace")["segments"])

    def test_clear_trigger_deletes_key(self) -> None:
        project = with_two_events()
        made = rs.edit_subscription(
            project, "qaFace", "set_trigger",
            trigger={"eventId": "qaDraw", "segment": "payment"})
        self.assertTrue(made.ok)
        cleared = rs.edit_subscription(made.package, "qaFace",
                                       "clear_trigger")
        self.assertTrue(cleared.ok, cleared.diagnostics)
        event = event_of(cleared.package, "qaFace")
        self.assertNotIn("trigger", event, "清除 = 删键，不是写空对象")
        self.assertEqual(event["segments"],
                         event_of(project, "qaFace")["segments"],
                         "清除不动其他项")

    def test_set_quota_save_reopen_and_clear(self) -> None:
        project = with_two_events()
        made = rs.edit_subscription(project, "qaFace", "set_quota",
                                    quota={"max": 3, "period": "state"})
        self.assertTrue(made.ok, made.diagnostics)
        event = event_of(made.package, "qaFace")
        self.assertEqual(event["quota"], {"max": 3, "period": "state"})
        back = self._reopen(made.package)
        self.assertEqual(event_of(back, "qaFace")["quota"],
                         {"max": 3, "period": "state"})

        cleared = rs.edit_subscription(back, "qaFace", "clear_quota")
        self.assertTrue(cleared.ok)
        event = event_of(cleared.package, "qaFace")
        self.assertNotIn("quota", event, "省略 = 不限次，删键")
        self.assertEqual(event["segments"],
                         event_of(project, "qaFace")["segments"])

    def test_step_limit_requires_0211(self) -> None:
        """步数在**文档顶层**且要 0.2.11；0.2.9 拒绝并指明要显式升级。"""
        project = with_two_events()
        self.assertEqual(project["document"]["schemaVersion"], "0.2.9")
        result = rs.edit_subscription(project, "", "set_step_limit",
                                      step_limit=200)
        self.assertFalse(result.ok, "0.2.9 不能承载步数")
        self.assertEqual(result.diagnostics[0]["code"], "SUB-010")
        self.assertIn("0.2.11", result.diagnostics[0]["message"])
        self.assertNotIn("autoChainStepLimit", result.package["document"])

    def test_step_limit_on_0211_then_clear(self) -> None:
        project = with_two_events()
        project["document"]["schemaVersion"] = "0.2.11"
        project["document"]["semanticVersion"] = "0.2.11"
        result = rs.edit_subscription(project, "", "set_step_limit",
                                      step_limit=200)
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["document"]["autoChainStepLimit"], 200)
        cleared = rs.edit_subscription(result.package, "",
                                       "clear_step_limit")
        self.assertTrue(cleared.ok)
        self.assertNotIn("autoChainStepLimit", cleared.package["document"])

    def test_clear_on_absent_key_is_noop(self) -> None:
        """本来没有的键，清除是**成功但不改**。"""
        project = with_two_events()
        result = rs.edit_subscription(project, "qaFace", "clear_trigger")
        self.assertTrue(result.ok)
        self.assertFalse(result.detail.get("changed", True),
                         "没有可清的，changed 应为假")

    def test_subscription_sources_query(self) -> None:
        project = with_two_events()
        made = rs.edit_subscription(
            project, "qaFace", "set_trigger",
            trigger={"eventId": "qaDraw", "segment": "payment"})
        sources = rs.subscription_sources(made.package)
        self.assertEqual(sources, [{"subscriber": "qaFace",
                                    "sourceEventId": "qaDraw",
                                    "segment": "payment"}])


class RefuseTests(unittest.TestCase):
    """具名 ②：无效来源拒绝。"""

    def _assert_unchanged(self, project: dict, result) -> None:
        self.assertEqual(json.dumps(result.package, sort_keys=True),
                         json.dumps(project, sort_keys=True),
                         "失败不得改输入")

    def test_missing_source_event_refused(self) -> None:
        project = with_two_events()
        result = rs.edit_subscription(
            project, "qaFace", "set_trigger",
            trigger={"eventId": "nope", "segment": "result"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "SUB-025")
        self._assert_unchanged(project, result)

    def test_self_subscription_allowed(self) -> None:
        """C437 `QA-M027-SELF01`：**允许自订阅**（旧网页 `eventTriggerForm.ts` 支持）。

        v1 一律拒绝 `source == event_id`，把这条合法配置挡掉了。
        """
        project = with_two_events()
        result = rs.edit_subscription(
            project, "qaFace", "set_trigger",
            trigger={"eventId": "qaFace", "segment": "payment"})
        self.assertTrue(result.ok, result.diagnostics)
        event = next(one for one in result.package["document"]["events"]
                     if one.get("id") == "qaFace")
        self.assertEqual(event["trigger"]["eventId"], "qaFace")
        self.assertEqual(event["trigger"]["segment"], "payment")

    def test_missing_source_still_refused(self) -> None:
        """来源不存在仍要拒（自订阅放开不等于放弃来源检查）。"""
        project = with_two_events()
        result = rs.edit_subscription(
            project, "qaFace", "set_trigger",
            trigger={"eventId": "nope", "segment": "payment"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "SUB-025")
        self._assert_unchanged(project, result)

    def test_bad_segment_refused(self) -> None:
        project = with_two_events()
        for segment in ("", "middle", None):
            result = rs.edit_subscription(
                project, "qaFace", "set_trigger",
                trigger={"eventId": "qaDraw", "segment": segment})
            self.assertFalse(result.ok, f"{segment!r} 应被拒")
            self.assertEqual(result.diagnostics[0]["code"], "SUB-026")
            self._assert_unchanged(project, result)

    def test_bad_kind_refused(self) -> None:
        project = with_two_events()
        result = rs.edit_subscription(
            project, "qaFace", "set_trigger",
            trigger={"kind": "other", "eventId": "qaDraw",
                     "segment": "result"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "SUB-022")

    def test_missing_event_refused(self) -> None:
        project = with_two_events()
        result = rs.edit_subscription(project, "nope", "clear_trigger")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "SUB-003")

    def test_old_version_trigger_refused(self) -> None:
        project = with_two_events()
        project["document"]["schemaVersion"] = "0.2.2"
        result = rs.edit_subscription(
            project, "qaFace", "set_trigger",
            trigger={"eventId": "qaDraw", "segment": "result"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "SUB-020")

    def test_quota_needs_0204(self) -> None:
        project = with_two_events()
        project["document"]["schemaVersion"] = "0.2.2"
        result = rs.edit_subscription(project, "qaFace", "set_quota",
                                      quota={"max": 1})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "SUB-030")
        self.assertIn("0.2.4", result.diagnostics[0]["message"])

    def test_quota_max_accepts_zero_and_rejects_bad(self) -> None:
        """C437 `QA-M027-ZERO01`：`max=0` 表示**零次**，要接受；负数与非整数仍拒。"""
        project = with_two_events()
        zero = rs.edit_subscription(project, "qaFace", "set_quota",
                                    quota={"max": 0})
        self.assertTrue(zero.ok, zero.diagnostics)
        event = next(one for one in zero.package["document"]["events"]
                     if one.get("id") == "qaFace")
        self.assertEqual(event["quota"]["max"], 0, "零次要真的写进 0")
        # 清除才表示不限次
        cleared = rs.edit_subscription(zero.package, "qaFace", "clear_quota")
        self.assertTrue(cleared.ok, cleared.diagnostics)
        self.assertNotIn("quota", next(
            one for one in cleared.package["document"]["events"]
            if one.get("id") == "qaFace"))
        for bad in (-1, True, 1.5, "3"):
            result = rs.edit_subscription(project, "qaFace", "set_quota",
                                          quota={"max": bad})
            self.assertFalse(result.ok, f"max={bad!r} 应被拒")
            self.assertEqual(result.diagnostics[0]["code"], "SUB-032")
            self._assert_unchanged(project, result)

    def test_safe_integer_bounds(self) -> None:
        """`max` 与 `step_limit` 都限到安全整数上限，且输入不变。"""
        project = with_two_events()
        over = 2 ** 53
        for operation, payload in (("set_quota", {"quota": {"max": over}}),
                                   ("set_step_limit",
                                    {"step_limit": over})):
            result = rs.edit_subscription(project, "qaFace", operation,
                                          **payload)
            self.assertFalse(result.ok, f"{operation} 的 {over} 应被拒")
            self._assert_unchanged(project, result)

    def test_players_expr_still_disabled(self) -> None:
        """**每玩家 QUOTA 来源仍未定**，保持禁用。"""
        project = with_two_events()
        result = rs.edit_subscription(
            project, "qaFace", "set_quota",
            quota={"max": 2, "owner": {"playersExpr": "$.players"}})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "SUB-034")
        self.assertIn("尚未定", result.diagnostics[0]["message"])

    def test_0212_limits_only_accept_the_declared_round_and_actor(self):
        project = with_two_events()
        doc = project["document"]
        doc.update(schemaVersion="0.2.12", semanticVersion="0.2.12")
        event = event_of(project, "qaFace")
        flow = next(flow for flow in doc["flows"] if flow["id"] == event["flowId"])
        flow["inputRounds"] = [{"id": "playing", "stateId": event["binding"]["state"]}]
        valid = rs.edit_subscription(project, "qaFace", "set_quota",
                                     quota={"max": 3, "owner": "actor",
                                            "period": {"roundId": "playing"}})
        self.assertTrue(valid.ok, valid.diagnostics)
        self.assertEqual(event_of(valid.package, "qaFace")["quota"]["owner"], "actor")
        for key in ("unknown", "playing-other"):
            rejected = rs.edit_subscription(
                project, "qaFace", "set_quota", quota={"max": 1, "period": {"roundId": key}})
            self.assertFalse(rejected.ok)
            self.assertEqual(rejected.diagnostics[0]["code"], "SUB-033")
        for owner in ("proposer", {"playerExpr": "n1"}, {"playersExpr": "n1"}):
            rejected = rs.edit_subscription(
                project, "qaFace", "set_quota", quota={"max": 1, "owner": owner})
            self.assertFalse(rejected.ok)
            self.assertEqual(rejected.diagnostics[0]["code"], "SUB-034")
        flow["inputRounds"].append({"id": "ambiguous", "stateId": event["binding"]["state"]})
        self.assertIsNone(rs.quota_round_id(project, "qaFace"))

    def test_match_scope_requires_both_0212_versions(self):
        project = with_two_events()
        project["document"]["schemaVersion"] = "0.2.12"
        project["document"]["semanticVersion"] = "0.2.11"
        result = rs.edit_subscription(project, "qaFace", "set_trigger",
                                      trigger={"eventId": "qaDraw", "segment": "result",
                                               "scope": "match"})
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "SUB-027")
        self._assert_unchanged(project, result)

    def test_unknown_operation_refused(self) -> None:
        project = with_two_events()
        result = rs.edit_subscription(project, "qaFace", "nope")
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0]["code"], "SUB-001")


class C437RoundTripTests(unittest.TestCase):
    """C437 要求：自订阅与零次都要**保存重开**后仍在。"""

    def _round_trip(self, package: dict) -> dict:
        import tempfile
        from pathlib import Path
        from native_author import rules_document as rd
        holder = Path(tempfile.mkdtemp(prefix="m027c437_"))
        self.addCleanup(__import__("shutil").rmtree, holder, True)
        target = holder / "订阅 工程.json"
        self.assertTrue(rd.save_rules_project(package, target).ok)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        return back.package

    def test_self_subscription_saved_and_reopened(self) -> None:
        project = with_two_events()
        made = rs.edit_subscription(
            project, "qaFace", "set_trigger",
            trigger={"eventId": "qaFace", "segment": "payment"})
        self.assertTrue(made.ok, made.diagnostics)
        back = self._round_trip(made.package)
        event = next(one for one in back["document"]["events"]
                     if one.get("id") == "qaFace")
        self.assertEqual(event["trigger"]["eventId"], "qaFace")
        self.assertEqual(event["trigger"]["segment"], "payment")

    def test_zero_quota_saved_and_cleared(self) -> None:
        project = with_two_events()
        zero = rs.edit_subscription(project, "qaFace", "set_quota",
                                    quota={"max": 0})
        self.assertTrue(zero.ok, zero.diagnostics)
        back = self._round_trip(zero.package)
        event = next(one for one in back["document"]["events"]
                     if one.get("id") == "qaFace")
        self.assertEqual(event["quota"]["max"], 0, "零次要保存得住")
        cleared = rs.edit_subscription(back, "qaFace", "clear_quota")
        self.assertTrue(cleared.ok)
        back2 = self._round_trip(cleared.package)
        self.assertNotIn("quota", next(
            one for one in back2["document"]["events"]
            if one.get("id") == "qaFace"))


if __name__ == "__main__":
    unittest.main()
