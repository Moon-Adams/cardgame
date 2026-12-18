"""M039 组 10：旧配置真实运行与作者调试回执定位。"""
import json
import os
from pathlib import Path
from unittest import TestCase, main
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from native_author import debug_adapter, rules_assembly
from native_author.debug_session import DebugSession
from native_author.legacy_samples import load_sample
from native_author.previous_run import build_request
from native_author.receipt_source import ReceiptSourceDialog, build_receipts
from region_event_session import RegionEventSessionManager


def run_sample(sample, mode, **options):
    document = load_sample(sample)["document"]
    request = build_request(document, rules_assembly._load_catalog(), "main", mode, **options)
    run = subprocess.run(
        [sys.executable, "-B", str(ROOT / "tools" / "compile_run_driver.py")],
        input=json.dumps(request), text=True, encoding="utf-8", check=True,
        capture_output=True, timeout=15,
        env={**os.environ, "PYTHONPATH": str(ROOT / "python"), "PYTHONIOENCODING": "utf-8"},
    )
    result = json.loads(run.stdout)
    if not result["ok"]:
        raise AssertionError(result)
    return document, result


class ReceiptSourceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_flow_steps_use_run_state_and_frozen_document(self):
        document, result = run_sample("demo-query-multi", "condition", pc="3,5")
        dialog = ReceiptSourceDialog(document, result)
        self.addCleanup(dialog.close)
        document["queries"].clear()
        result["run"]["turns"].clear()
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.record_path.text(), "run.turns[0].steps[0]")
        self.assertEqual(dialog.source_paths.currentText(), "queries[0].expression.exits[0]")
        self.assertEqual(json.loads(dialog.source_value.toPlainText())["target"], "s2")
        row = dialog.records.findText("流程步骤 · run.turns[1].steps[0]")
        self.assertGreaterEqual(row, 0)
        dialog.records.setCurrentIndex(row)
        self.assertEqual(dialog.source_paths.currentText(), "queries[1].expression.exits[0]")
        self.assertEqual(json.loads(dialog.source_value.toPlainText())["target"], "s3")
        self.assertTrue(dialog.record_value.isReadOnly())
        self.assertTrue(dialog.source_value.isReadOnly())

    def test_actual_method_receipt_and_dynamic_placement_delta(self):
        document, result = run_sample(
            "demo-method", "method", invocation_id="flipB", region="table", members="a,b,c",
        )
        receipt, delta = build_receipts(document, result)
        self.assertEqual(receipt.path, "run.invocations[0]")
        self.assertEqual(receipt.value["status"], "accepted")
        self.assertEqual([x.path for x in receipt.sources], ["invocations[0]", "events[0]"])
        self.assertEqual([side["facing"] for side in delta.value.values()], ["face_up", "face_down"])
        self.assertEqual(delta.sources, ())
        document, rejected = run_sample(
            "demo-method", "method", invocation_id="flipB", region="table", members="a,c",
        )
        self.assertNotEqual(build_receipts(document, rejected)[0].value["status"], "accepted")
        self.assertEqual(len(build_receipts(document, rejected)), 1)

    def test_input_round_is_anchored_when_response_allows_it(self):
        document, result = run_sample(
            "demo-input", "input", answers={"p1": ("answer", "1"), "p2": ("answer", "2")},
        )
        self.assertTrue(result["run"]["sealed"])
        replies = [x for x in build_receipts(document, result) if x.path.startswith("run.inputReplies[")]
        self.assertEqual([r.value["player"] for r in replies], ["p1", "p2"])
        self.assertEqual([r.sources[0].path for r in replies], ["flows[0].inputRounds[0]"] * 2)
        document["flows"][0]["inputRounds"].append({"stateId": "s2", "participantRefs": ["p1"]})
        replies = [x for x in build_receipts(document, result) if x.path.startswith("run.inputReplies[")]
        self.assertTrue(all(not reply.sources for reply in replies))

    def test_real_debug_trace_and_committed_region_sources(self):
        assembly = rules_assembly.assemble_project(
            rules_assembly.load_sample_project(), include_dependencies=True,
        )
        self.assertTrue(assembly.ok, assembly.diagnostics)
        document = assembly.document
        document["invocations"][0]["parameters"][1]["facing"] = "face_up"
        manager = RegionEventSessionManager()
        opened = debug_adapter.compile_and_start(
            {"document": document}, manager=manager, plan_source="author",
            flow_id="main", entries=[{"eventId": "qaFace"}],
            method_catalog=rules_assembly._load_catalog(),
        )
        self.assertTrue(opened.ok, opened.diagnostics)
        session = DebugSession(manager, opened.session["sessionId"])
        self.addCleanup(session.close)
        reply = session.run()
        self.assertTrue(reply.ok, reply.error)
        rows = build_receipts(document, reply.snapshot)
        self.assertTrue(any(row.path.startswith("traceAll[") and row.sources[-1].path == "events[0]"
                            for row in rows))
        delta = next(row for row in rows if ".regions[" in row.path)
        self.assertEqual(delta.value["regionId"], "table")
        self.assertEqual(delta.sources[0].path, "events[0].segments.resultInvocationIds")
        self.assertEqual(delta.sources[-1].value["id"], "table")

    def test_missing_and_duplicate_sources_preserve_record(self):
        document, result = run_sample("demo-query-multi", "condition", pc="3")
        document["queries"].append(document["queries"][0])
        rows = build_receipts(document, result)
        self.assertEqual(rows[0].value, result["run"]["path"][0])
        self.assertEqual(rows[0].sources, ())
        self.assertEqual(build_receipts(document, {"ok": False, "stage": "compile"}), [])


if __name__ == "__main__":
    main()
