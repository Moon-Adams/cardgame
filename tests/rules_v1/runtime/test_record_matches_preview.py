"""R196-83 第4步：`previewRecordMatches` 的服务与 worker 门。

两类真实夹具对应 PLAN 第 5 步的两个例子：
- **结果失败**（支付成功、结果失败）→ 源实例仍活 → `matched`；
- **两段都成功 + 跳转** → 原送达实例关闭 → `deliveryClosed`。
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(".").resolve()
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "python"))

from region_event_session import RegionEventSessionManager  # noqa: E402

FAIL_BASE = json.loads(
    (ROOT / "reports/deepseek/_fixture_r195_pay_ok_result_fail.json")
    .read_text(encoding="utf-8"))
TRANSITION_BASE = json.loads(
    (ROOT / "reports/deepseek/_fixture_r196_pay_and_face.json")
    .read_text(encoding="utf-8"))
TRIG = {"kind": "region_segment_committed", "eventId": "ev1", "segment": "payment"}


def payload(version="0.2.3", with_trigger=True, base=None):
    doc = json.loads(json.dumps(FAIL_BASE if base is None else base))
    doc["schemaVersion"] = version
    doc["semanticVersion"] = version
    if with_trigger:
        doc["events"][0]["trigger"] = dict(TRIG)
    return {
        "planSource": "author",
        "package": doc,
        "setup": {"regions": [
            {"id": "table", "members": ["a", "b", "c"]},
            {"id": "pile", "members": []},
        ]},
        "entries": [{"eventId": "ev1"}],
        "breakpoints": [],
    }


def _env():
    return {"PYTHONPATH": "python;tools;.", "PYTHONIOENCODING": "utf-8",
            "PATH": os.environ["PATH"]}


class _Worker:
    def __init__(self):
        self.proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-B",
             str(ROOT / "tools" / "region_event_worker.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", env=_env(), cwd=str(ROOT))

    def ask(self, message):
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()
        return json.loads(self.proc.stdout.readline())

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()


class PreviewRecordMatches(unittest.TestCase):
    def test_result_failure_keeps_source_alive_and_matches(self):
        """PLAN 第5步第一例：支付成功、结果失败 → 源实例仍活 → matched。"""
        worker = _Worker()
        try:
            opened = worker.ask({"requestId": "r1", "operation": "open",
                                 "payload": payload()})
            self.assertTrue(opened["ok"], opened)
            session = opened["sessionId"]
            stepped = worker.ask({"requestId": "r2", "operation": "step",
                                  "sessionId": session, "commandId": "c1"})
            self.assertTrue(stepped["ok"], stepped)
            # 结果失败：只有支付那段留下记录
            self.assertEqual(len(stepped["regionCommitRecords"]), 1)
            revision_after = stepped["revision"]

            reply = worker.ask({"requestId": "r3", "operation": "previewRecordMatches",
                                "sessionId": session, "args": {}})
            self.assertTrue(reply["ok"], reply)
            self.assertEqual(reply["stage"], "session_record_matches")
            self.assertEqual(reply["sessionId"], session)
            self.assertEqual(reply["matchId"], opened["matchId"])
            self.assertEqual(reply["revision"], revision_after)
            report = reply["report"]
            self.assertTrue(report["ok"], report)
            hits = [hit for one in report["events"] for hit in one["hits"]]
            self.assertTrue(hits, report)
            self.assertTrue(any(hit["matched"] for hit in hits), hits)

            # **只读**：revision 与记录都没变
            status = worker.ask({"requestId": "r4", "operation": "status",
                                 "sessionId": session, "commandId": "c2"})
            self.assertEqual(status["revision"], revision_after)
            self.assertEqual(len(status["regionCommitRecords"]), 1)
        finally:
            worker.close()

    def test_successful_transition_closes_the_old_delivery(self):
        """PLAN 第5步第二例：两段都成功 + 跳转 → 原送达实例关闭。"""
        worker = _Worker()
        try:
            opened = worker.ask({"requestId": "r1", "operation": "open",
                                 "payload": payload(base=TRANSITION_BASE)})
            self.assertTrue(opened["ok"], opened)
            session = opened["sessionId"]
            stepped = worker.ask({"requestId": "r2", "operation": "step",
                                  "sessionId": session, "commandId": "c1"})
            self.assertTrue(stepped["ok"], stepped)
            reply = worker.ask({"requestId": "r3", "operation": "previewRecordMatches",
                                "sessionId": session, "args": {}})
            self.assertTrue(reply["ok"], reply)
            hits = [hit for one in reply["report"]["events"] for hit in one["hits"]]
            self.assertTrue(hits, reply["report"])
            self.assertFalse(any(hit["matched"] for hit in hits), hits)
            self.assertTrue(all(hit["deliveryClosed"] for hit in hits), hits)
        finally:
            worker.close()

    def test_unknown_session_is_rejected(self):
        worker = _Worker()
        try:
            reply = worker.ask({"requestId": "r1",
                                "operation": "previewRecordMatches",
                                "sessionId": "no-such-session", "args": {}})
            self.assertFalse(reply["ok"])
            self.assertEqual(reply["stage"], "session_record_matches")
            self.assertEqual(reply["error"]["stage"], "session")
        finally:
            worker.close()

    def test_closed_session_is_rejected(self):
        worker = _Worker()
        try:
            opened = worker.ask({"requestId": "r1", "operation": "open",
                                 "payload": payload()})
            session = opened["sessionId"]
            worker.ask({"requestId": "r2", "operation": "close",
                        "sessionId": session, "commandId": "c1"})
            reply = worker.ask({"requestId": "r3",
                                "operation": "previewRecordMatches",
                                "sessionId": session, "args": {}})
            self.assertFalse(reply["ok"])
            self.assertEqual(reply["error"]["stage"], "session")
            self.assertTrue("closed" in reply["error"]["message"]
                            or "unknown session" in reply["error"]["message"])
        finally:
            worker.close()

    def test_client_cannot_supply_records(self):
        worker = _Worker()
        try:
            opened = worker.ask({"requestId": "r1", "operation": "open",
                                 "payload": payload()})
            session = opened["sessionId"]
            for bad in ({"records": []}, {"values": {}}, {"package": {}}):
                reply = worker.ask({"requestId": "r2",
                                    "operation": "previewRecordMatches",
                                    "sessionId": session, "args": bad})
                self.assertFalse(reply["ok"], bad)
                self.assertEqual(reply["stage"], "request")
            reply = worker.ask({"requestId": "r3",
                                "operation": "previewRecordMatches",
                                "sessionId": session, "args": {}, "records": []})
            self.assertFalse(reply["ok"])
        finally:
            worker.close()

    def test_empty_args_required(self):
        worker = _Worker()
        try:
            opened = worker.ask({"requestId": "r1", "operation": "open",
                                 "payload": payload()})
            session = opened["sessionId"]
            missing = worker.ask({"requestId": "r2",
                                  "operation": "previewRecordMatches",
                                  "sessionId": session})
            self.assertFalse(missing["ok"])
            self.assertIn("args", missing["error"])
        finally:
            worker.close()

    def test_unconfigured_events_are_counted_not_matched(self):
        worker = _Worker()
        try:
            opened = worker.ask({"requestId": "r1", "operation": "open",
                                 "payload": payload(with_trigger=False)})
            session = opened["sessionId"]
            worker.ask({"requestId": "r2", "operation": "step",
                        "sessionId": session, "commandId": "c1"})
            reply = worker.ask({"requestId": "r3",
                                "operation": "previewRecordMatches",
                                "sessionId": session, "args": {}})
            self.assertTrue(reply["ok"], reply)
            report = reply["report"]
            self.assertEqual(report["unconfiguredEventCount"], 1)
            self.assertEqual(report["events"], [])
        finally:
            worker.close()

    def test_manager_preview_does_not_touch_the_command_cache(self):
        manager = RegionEventSessionManager()
        opened = manager.open(payload())
        self.assertTrue(opened["ok"], opened)
        session = opened["sessionId"]
        manager.command(session, "c1", "step", {})
        before = manager.command(session, "c2", "status", {})
        reply = manager.preview_record_matches(session)
        self.assertTrue(reply["ok"], reply)
        after = manager.command(session, "c3", "status", {})
        self.assertEqual(before["revision"], after["revision"])
        self.assertEqual(reply["revision"], after["revision"])


if __name__ == "__main__":
    unittest.main()
