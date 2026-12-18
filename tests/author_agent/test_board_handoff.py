"""Offline assistant and Qt author handoff on the saved four-team race."""
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from python.author_agent.provider import drive
from python.author_agent.session import AuthorSession
from python.author_agent.tools import call_tool
from python.native_author.rules_document import read_rules_project
from .test_provider import ScriptedProvider, invoke


FIXTURE = (Path(__file__).resolve().parents[2] / "reports" / "codex" / "usability" /
           "20261218-dice" / "作品" / "四队冲线.json")
MAP = "主棋盘"
FIRST_SQUARE = "公共一格"
INSTRUCTION = "关闭最后一组自动排名，保留原有分组和终点。"


def _setup(project):
    return project["document"]["initialSetup"]


def _rank_provider():
    return ScriptedProvider([
        invoke("get_project"),
        invoke("edit_finish_order", map_id=MAP, rank_last=False),
        invoke("compile"),
        invoke("preview_changes"),
    ], [])


class BoardToolsHandoffTests(unittest.TestCase):
    def setUp(self):
        source = read_rules_project(FIXTURE.read_text(encoding="utf-8"))
        self.assertTrue(source.ok, source.diagnostics)
        self.project = source.package

    def test_finish_order_preview_compiles_only_the_requested_change(self):
        session = AuthorSession(self.project, "four-teams")
        premature = session.request("edit_landing", map_id=MAP, locations=[FIRST_SQUARE])
        provider = _rank_provider()
        result = drive(session, provider, INSTRUCTION)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["outcome"], "first_pass")
        original = _setup(self.project)
        data = result["records"][0]["data"]
        self.assertEqual((data["schemaVersion"], data["semanticVersion"]), ("0.2.12", "0.2.12"))
        self.assertEqual(data["finishOrders"], original["finishOrders"])
        self.assertEqual(data["landingRules"], original["landingRules"])
        context = provider.requests[0]["context"]
        for rule in ("finishOrders", "landingRules"):
            self.assertEqual(context[rule], original[rule])
        checks = {record["tool"]: record for record in result["records"]}
        self.assertTrue(checks["compile"]["data"]["ok"])
        self.assertEqual(session.validation, session.preview)
        self.assertEqual(session.changes(), [
            dict(path="$.document.initialSetup.finishOrders[0].rankLast", old=True, new=False)
        ])
        stale = call_tool(session, premature)
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["diagnostics"][0]["fieldPath"], "$.revision")
        self.assertEqual(session.revision, 1)
        self.assertEqual(session.validation, session.preview)
        candidate = session.apply(self.project, "four-teams")
        expected = deepcopy(self.project)
        _setup(expected)["finishOrders"][0]["rankLast"] = False
        self.assertEqual(candidate, expected)
        self.assertEqual(session.undo(candidate, "four-teams"), self.project)

    def test_unknown_collision_square_is_rejected_and_a_valid_square_can_be_adopted(self):
        session = AuthorSession(self.project, "safe-squares")
        bad = invoke("edit_landing", map_id=MAP, locations=["地图外地点"])

        def verify_rejected():
            self.assertEqual(session.candidate, self.project)
            self.assertEqual(session.revision, 0)
            return {"calls": [invoke("edit_landing", map_id=MAP, locations=[FIRST_SQUARE]),
                              invoke("validate"), invoke("preview_changes")]}

        provider = ScriptedProvider([bad], verify_rejected, [])
        result = drive(session, provider, "只保留公共一格为普通格，其余地点免撞。")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["outcome"], "repaired")
        rejected = result["records"][0]
        self.assertFalse(rejected["ok"])
        self.assertEqual(rejected["revision"], 0)
        problem, = rejected["diagnostics"]
        self.assertEqual(problem["objectId"], MAP)
        self.assertTrue(problem["fieldPath"].startswith("/initialSetup/landingRules/"), problem)
        self.assertTrue(provider.requests[1]["feedback"])
        expected = deepcopy(self.project)
        _setup(expected)["landingRules"][0]["locations"] = [FIRST_SQUARE]
        self.assertEqual(session.apply(self.project, "safe-squares"), expected)


class QtBoardHandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, predicate):
        from time import monotonic, sleep

        deadline = monotonic() + 15
        while monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            sleep(.01)
        self.fail("等待离线助手响应超时")

    def open_window(self, path):
        from python.native_author.rules_window import RulesWindow

        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        self.assertTrue(window.open_project(path), window.status_label.text())
        window.show()
        self.app.processEvents()
        return window

    def assistant(self, window, provider, instruction):
        from python.native_author.author_agent_dialog import AuthorDialog

        dialog = AuthorDialog(window, provider)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        dialog.show()
        dialog.instruction.setText(instruction)
        dialog.ask.click()
        return dialog

    def modal(self, action, fill):
        from PySide6.QtCore import QTimer

        seen = []

        def submit():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsNotNone(dialog)
                fill(dialog)
                seen.append(None)
            except Exception as error:
                seen.append(error)
            finally:
                if dialog and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, submit)
        action()
        self.assertEqual(seen, [None])

    def clear_first_collision_square(self, window):
        from PySide6.QtCore import Qt

        def edit_section(dialog):
            rows = dialog.lists["landing"]
            self.assertEqual(rows.count(), 1)
            rows.setCurrentRow(0)

            def edit_rule(rule):
                square = next(rule.locations.item(i) for i in range(rule.locations.count())
                              if rule.locations.item(i).text() == FIRST_SQUARE)
                self.assertEqual(square.checkState(), Qt.CheckState.Checked)
                square.setCheckState(Qt.CheckState.Unchecked)
                rule.confirm.click()
                self.assertFalse(rule.isVisible(), rule.notice.text())

            self.modal(dialog.actions["landing"][1].click, edit_rule)
            dialog.confirm.click()
            self.assertFalse(dialog.isVisible())

        self.modal(window.landing_editor_button.click, edit_section)

    def test_adopt_undo_save_then_manual_edit_wins_over_late_response(self):
        from PySide6.QtCore import QThreadPool

        original_bytes = FIXTURE.read_bytes()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "four-teams-copy.json"
            path.write_bytes(original_bytes)
            window = self.open_window(path)
            before = deepcopy(window.applied)

            first = self.assistant(window, _rank_provider(), INSTRUCTION)
            self.wait(lambda: first.pending is None)
            self.assertTrue(first.adopt.isEnabled(), first.details.toPlainText())
            self.assertEqual(window.applied, before)
            self.assertEqual(path.read_bytes(), original_bytes)
            first.adopt.click()
            self.assertFalse(_setup(window.applied)["finishOrders"][0]["rankLast"])
            self.assertEqual(path.read_bytes(), original_bytes)
            first.undo.click()
            self.assertEqual(window.applied, before)
            first.reject()

            second = self.assistant(window, _rank_provider(), INSTRUCTION)
            self.wait(lambda: second.pending is None)
            self.assertTrue(second.adopt.isEnabled(), second.details.toPlainText())
            second.adopt.click()
            adopted = deepcopy(window.applied)
            self.assertNotEqual(adopted, before)
            second.save.click()
            self.assertNotEqual(path.read_bytes(), original_bytes)
            second.reject()
            window.hide()
            reopened = self.open_window(path)
            self.assertEqual(reopened.applied, adopted)

            entered, release = Event(), Event()

            def old_reply():
                entered.set()
                if not release.wait(8):
                    raise TimeoutError()
                return {"calls": [invoke("edit_landing", map_id=MAP, locations=[FIRST_SQUARE]),
                                  invoke("compile"), invoke("preview_changes")]}

            late = self.assistant(reopened, ScriptedProvider(old_reply, []), "只保留公共一格发生碰撞。")
            try:
                self.wait(entered.is_set)
                self.clear_first_collision_square(reopened)
            finally:
                release.set()
                self.assertTrue(QThreadPool.globalInstance().waitForDone(5000))
            self.wait(lambda: late.pending is None)
            self.assertFalse(late.adopt.isEnabled(), late.details.toPlainText())
            self.assertIn("工程已替换", late.message.text())
            late.reject()

            manual = deepcopy(adopted)
            _setup(manual)["landingRules"][0]["locations"].remove(FIRST_SQUARE)
            self.assertEqual(reopened.applied, manual)
            self.assertTrue(reopened.save_project(), reopened.status_label.text())
            self.assertEqual(self.open_window(path).applied, manual)
        self.assertEqual(FIXTURE.read_bytes(), original_bytes)
