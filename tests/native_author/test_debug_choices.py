"""M039 组 11 / card-cycle/1：真实 Qt 控件与真实作者调试会话。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from native_author.debug_adapter import compile_and_start
from native_author.debug_choices import ChoiceDialog
from native_author.debug_session import DebugSession
from native_author.rules_assembly import assemble_project
from native_author.rules_document import empty_rules_project
from python.author_agent.creation import method_catalog
from region_event_session import RegionEventSessionManager

CYCLE = ROOT / "reports/codex/initial-demo/test-cycle.json"
LEGACY = ROOT / "reports/codex/TASK-00-15/20261201-round306/saved.json"


class ChoiceDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def open_dialog(self, path, *, discard_capacity=None) -> ChoiceDialog:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
        project = document if path == CYCLE else empty_rules_project(document)
        if discard_capacity is not None:
            discard = next(
                item for item in project["document"]["definitions"] if item["id"] == "trash")
            discard["body"]["capacities"]["members"] = discard_capacity
        assembly = assemble_project(project, include_dependencies=True)
        self.assertTrue(assembly.ok, assembly.diagnostics)
        manager = RegionEventSessionManager()
        flow = project["document"]["flows"][0]["id"]
        opened = compile_and_start(
            assembly.document, manager=manager, flow_id=flow, plan_source="author",
            entries=[], method_catalog=method_catalog(project))
        self.assertTrue(opened.ok, opened.diagnostics)
        session = DebugSession(manager, opened.session["sessionId"], identity=opened.identity)
        self.addCleanup(lambda: not session.closed and session.close())
        dialog = ChoiceDialog(session)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.submit_button.isVisible())
        return dialog

    def submit(self, dialog, player, card) -> None:
        dialog.seat.setCurrentIndex(dialog.seat.findData(player))
        self.assertEqual(dialog.seat.currentData(), player)
        dialog.card.setCurrentIndex(dialog.card.findData(card))
        self.assertEqual(dialog.card.currentData(), card)
        self.assertTrue(dialog.submit_button.isEnabled())
        dialog.submit_button.click()
        self.assertIn("已提交", dialog.notice.text())

    def test_saved_match_p2_first_manual_compare_and_close(self) -> None:
        dialog = self.open_dialog(LEGACY)
        self.assertFalse(dialog.submit_button.isEnabled())
        self.assertFalse(dialog.compare_button.isEnabled())
        self.submit(dialog, "p2", "b6")
        self.assertIn("p2（b6）", dialog.state.text())
        self.assertEqual(dialog.seat.currentData(), "p1")
        self.assertFalse(dialog.compare_button.isEnabled())
        self.submit(dialog, "p1", "a3")
        self.assertTrue(dialog.compare_button.isEnabled())
        self.assertEqual(dialog.results.toPlainText(), "")
        self.assertIsNone(dialog.session.status().value("result"))

        dialog.compare_button.click()
        self.assertIn("对局已结束", dialog.state.text())
        report = dialog.results.toPlainText()
        for line in ("p1：a3（rank 3）", "p2：b6（rank 6）", "出口：loss", "tableB 1"):
            self.assertIn(line, report)
        self.assertFalse(dialog.submit_button.isEnabled())
        self.assertFalse(dialog.compare_button.isEnabled())
        result = dialog.session.status().value("result")
        self.assertEqual(result["scores"], {"tableA": 0, "tableB": 1})
        self.assertEqual(result["lifecycle"], "ended")
        dialog.end_button.click()
        self.assertTrue(dialog.session.closed)
        self.assertNotIn(dialog.session_id, dialog.session.manager.sessions)
        self.assertFalse(dialog.end_button.isEnabled())
        self.assertIn("调试局已关闭", dialog.state.text())

    def test_card_cycle_refreshes_candidates_and_stops_at_target(self) -> None:
        dialog = self.open_dialog(CYCLE)
        expected = [
            ("points_gt", {"red": 1, "blue": 0}),
            ("points_lt", {"red": 1, "blue": 1}),
            ("points_eq", {"red": 1, "blue": 1}),
            ("points_gt", {"red": 2, "blue": 1}),
            ("points_gt", {"red": 3, "blue": 1}),
        ]
        rounds = set()
        for index, (exit_id, scores) in enumerate(expected):
            rounds.add(dialog.waiting["roundId"])
            north, south = f"number_{index * 2 + 1}", f"number_{index * 2 + 2}"
            self.assertEqual(dialog.choices, {"north": [north], "south": [south]})
            self.assertFalse(dialog.compare_button.isEnabled())
            self.submit(dialog, "south", south)
            self.submit(dialog, "north", north)
            self.assertTrue(dialog.compare_button.isEnabled())
            dialog.compare_button.click()
            result = dialog.session.status().value("result")
            self.assertEqual(result["exit"], exit_id)
            self.assertEqual(result["scores"], scores)
            self.assertEqual(result["lifecycle"], "ended" if index == 4 else "active")
            self.assertIn(f"出口：{exit_id}", dialog.results.toPlainText())
        self.assertEqual(len(rounds), 5)
        self.assertIn("对局已结束", dialog.state.text())
        self.assertFalse(dialog.compare_button.isEnabled())
        self.assertEqual(dialog.results.toPlainText().count("本轮输入"), 5)

    def test_stale_round_is_rejected_and_control_can_resubmit(self) -> None:
        dialog = self.open_dialog(LEGACY)
        session = dialog.session
        dialog.waiting = dict(dialog.waiting, roundGeneration=999)
        dialog.card.setCurrentIndex(dialog.card.findData("a9"))
        dialog.submit_button.click()
        self.assertIn("提交未受理", dialog.notice.text())
        self.assertEqual(session.status().value("waiting")["submitted"], [])
        self.assertNotEqual(dialog.waiting["roundGeneration"], 999)
        self.submit(dialog, "p1", "a9")
        self.submit(dialog, "p2", "b6")
        dialog.waiting = dict(dialog.waiting, roundGeneration=999)
        dialog.compare_button.click()
        self.assertIn("比较未执行", dialog.notice.text())
        self.assertTrue(session.status().value("waiting")["complete"])
        self.assertIsNone(session.status().value("result"))
        self.assertTrue(dialog.compare_button.isEnabled())
        dialog.compare_button.click()
        self.assertIn("出口：win", dialog.results.toPlainText())

    def test_settlement_failure_preserves_previous_result(self) -> None:
        dialog = self.open_dialog(CYCLE, discard_capacity=2)
        self.submit(dialog, "north", "number_1")
        self.submit(dialog, "south", "number_2")
        dialog.compare_button.click()
        original = dialog.results.toPlainText()
        self.assertIn("red 1", original)

        self.submit(dialog, "north", "number_3")
        self.submit(dialog, "south", "number_4")
        dialog.compare_button.click()
        self.assertIn("本轮未完成", dialog.notice.text())
        self.assertIn("capacity exceeded", dialog.notice.text())
        self.assertEqual(dialog.results.toPlainText(), original)
        self.assertFalse(dialog.compare_button.isEnabled())
        self.assertFalse(dialog.session.closed)
        self.assertEqual(dialog.session.status().value("result")["scores"], {"red": 1, "blue": 0})
