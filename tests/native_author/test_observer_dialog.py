"""E07b Qt author edits and seat simulation through the compiled I6 authority."""
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from native_author.debug_session import DebugSession
from native_author.observer_dialog import ObserverEditorDialog, ObserverInspectorDialog, ObserverRuleForm
from native_author.observer_dialog import show_observer_editor, show_observer_inspector
from native_author.observer_rules import ObserverEdit, apply_observer_rules, observer_rules
from native_author.rules_document import empty_rules_project
from native_author.rules_window import RulesWindow
from rules_v1.application.observer_service import ObserverService
from rules_v1.domain.region import reorder
from rules_v1.runtime.region_commit import transaction
from tests.rules_v1.application.test_observer_service import (
    GROUP, OWNER, PUBLIC, opened, request_from, sample_doc,
)


class ObserverAuthorTests(unittest.TestCase):
    def test_deleting_a_referenced_group_reports_the_rule_and_preserves_the_draft(self):
        source = empty_rules_project(sample_doc())
        original = deepcopy(source)
        rows = observer_rules(source["document"])
        result = apply_observer_rules(source, ObserverEdit(rows[1:]))
        self.assertFalse(result.ok)
        self.assertEqual(result.diagnostics[0].path, "/initialSetup/observerRules/0/positionAudience")
        self.assertEqual(source, original)
        result = apply_observer_rules(source, ObserverEdit([]))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(observer_rules(result.package["document"]), [])


class QtObserverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def show(self, widget):
        widget.resize(480, 420)
        widget.show()
        self.app.processEvents()
        self.addCleanup(widget.close)
        return widget

    def select(self, combo, value):
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)

    def test_final_field_picked_twice_is_one_rule(self):
        form = self.show(ObserverRuleForm(sample_doc(vote=True), [], "result", {}))
        self.select(form.identifier, "final")
        self.select(form.result_metric_picker, "total:p1")
        form.add_result_metric()
        form.add_result_metric()
        form.accept()
        self.assertEqual(form.row["id"], "final")
        self.assertEqual(list(form.row["fields"]), ["total:p1"])

    def tree_text(self, tree):
        def subtree(item):
            text = [item.text(0), item.text(1)]
            for index in range(item.childCount()):
                text.extend(subtree(item.child(index)))
            return text

        return [text for index in range(tree.topLevelItemCount())
                for text in subtree(tree.topLevelItem(index))]

    def test_author_edit_adopts_one_undoable_draft_and_survives_save_reopen(self):
        doc = sample_doc(vote=True)
        del doc["initialSetup"]["observerRules"]
        source = empty_rules_project(doc)
        window = self.show(RulesWindow())
        window._adopt_agent(source)
        window._mark_clean()
        errors = []

        def fill():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, ObserverEditorDialog)
                for kind, key in (("group", "voters"), ("region", "board"), ("invocation", "pick"),
                                  ("record", "pick"), ("result", "final")):
                    form = self.show(ObserverRuleForm(doc, dialog.rules, kind, {}))
                    if kind in ("group", "record"):
                        form.identifier.setText(key)
                    else:
                        self.select(form.identifier, key)
                    if kind == "group":
                        form.members.item(0).setSelected(True)
                        form.members.item(1).setSelected(True)
                    elif kind == "region":
                        self.select(form.facets["identityAudience"], OWNER)
                        self.select(form.facets["positionAudience"], GROUP)
                        form.add_field("rank", OWNER)
                    elif kind == "invocation":
                        self.assertTrue(form.parameter.isReadOnly())
                        self.assertEqual(form.parameter.text(), "choice")
                        form.options.setPlainText("0\n1")
                    elif kind == "record":
                        form.add_field("responseCount", PUBLIC)
                    elif kind == "result":
                        form.add_field("lifecycle", PUBLIC)
                        form.add_field("score:p1", GROUP)
                    self.click(form.confirm)
                    self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())
                    dialog.rules.append(form.row)
                dialog._refresh(0)
                self.click(dialog.confirm)
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())
            except Exception as error:
                errors.append(error)
                dialog.reject()

        QTimer.singleShot(0, fill)
        adopted = show_observer_editor(window)
        if errors:
            raise errors[0]
        self.assertTrue(adopted)
        saved = deepcopy(window.applied)
        self.assertEqual([row["kind"] for row in observer_rules(saved["document"])],
                         ["group", "region", "invocation", "record", "result"])
        window.undo_button.click()
        self.assertEqual(window.applied, source)
        window.redo_button.click()
        self.assertEqual(window.applied, saved)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "规则.json"
            self.assertTrue(window._save_to(path))
            reopened = RulesWindow(str(path))
            self.addCleanup(reopened.deleteLater)
            self.assertEqual(observer_rules(reopened.applied["document"]), observer_rules(saved["document"]))
            opened(reopened.applied["document"])

    def start(self, doc):
        manager, session, service = opened(doc)
        window = QWidget()
        window._debug_use_external = True
        window._debug_session = DebugSession(manager, session.session_id)
        window._after_debug_command = lambda: None
        self.addCleanup(window.deleteLater)
        return window, session, service

    def take(self, dialog, player):
        self.select(dialog.seats, player)
        self.click(dialog.take_button)
        self.assertIs(dialog.pages.currentWidget(), dialog.active)

    def test_handoff_removes_anonymous_handles_and_private_view_for_next_seat(self):
        shown = []
        resolved = []
        for alternate in (False, True):
            window, session, service = self.start(sample_doc(alternate=alternate))
            dialog = self.show(ObserverInspectorDialog(window, window._debug_session))
            self.take(dialog, "p2")
            self.assertTrue(dialog.view["visibleObjects"])
            owner = dialog.principal
            owner_request = request_from(dialog.view, "owner-old")
            self.click(dialog.handoff_button)
            self.assertIs(dialog.pages.currentWidget(), dialog.shield)
            self.assertIsNone(dialog.view)
            self.assertEqual(dialog.candidates, [])
            self.assertEqual(dialog.choices.count(), 0)
            self.assertEqual(dialog.receipts.count(), 0)
            self.assertTrue(all(tree.topLevelItemCount() == 0 for tree in dialog.trees.values()))
            self.assertEqual(dialog.subject.text(), "")
            self.assertEqual(dialog.invocation_label.text(), "")
            self.assertNotIn("p2", dialog.windowTitle())
            self.assertEqual(service.submit(owner, owner_request)["publicReason"], "not-available")
            self.take(dialog, "p1")
            shown.append((self.tree_text(dialog.trees["regions"]), self.tree_text(dialog.trees["objects"]),
                          [dialog.choices.itemText(i) for i in range(dialog.choices.count())]))
            self.assertFalse(dialog.view["visibleObjects"])
            self.assertNotIn("handle", str(dialog.choices.itemData(1)))
            dialog.choices.setCurrentIndex(1)
            self.click(dialog.submit_button)
            self.assertEqual(dialog.status.text(), "已接纳")
            resolved.append(session.runtime.input_round.responses["p1"]["cardId"])
            self.click(dialog.handoff_button)
            self.take(dialog, None)
            self.assertEqual(dialog.view["publicReceipts"], [])
            self.assertFalse(dialog.submit_button.isEnabled())
            self.click(dialog.handoff_button)
        self.assertEqual(shown[0], shown[1])
        self.assertNotEqual(resolved[0], resolved[1])

    def test_stale_anonymous_candidate_refreshes_and_position_lock_expires(self):
        window, session, _ = self.start(sample_doc(mode="position"))
        dialog = self.show(ObserverInspectorDialog(window, window._debug_session))
        self.take(dialog, "p1")

        def change_order():
            runtime = session.runtime
            board = runtime.state.region("board")
            runtime.state = runtime.state.with_region(reorder(board, board.members[::-1]))
            runtime.revision += 1

        dialog.choices.setCurrentIndex(1)
        change_order()
        self.click(dialog.submit_button)
        self.assertIn("视图已过期", dialog.status.text())
        self.assertEqual(session.runtime.input_round.responses, {})
        dialog.choices.setCurrentIndex(1)
        self.click(dialog.submit_button)
        self.assertEqual(dialog.status.text(), "已接纳")
        change_order()
        dialog.receipts.setCurrentIndex(1)
        self.click(dialog.lock_button)
        self.assertIn("视图已过期", dialog.status.text())
        self.assertEqual(session.runtime.input_round.responses, {})
        self.click(dialog.handoff_button)

    def test_vote_retry_and_lock_publish_only_authorized_log_fields(self):
        window, session, service = self.start(sample_doc(vote=True))
        dialog = self.show(ObserverInspectorDialog(window, window._debug_session))
        self.take(dialog, "p1")
        request_ids = []

        committed = ObserverService.submit

        def record_request(current_service, principal, payload):
            request_ids.append(payload["requestId"])
            return committed(current_service, principal, payload)

        @contextmanager
        def lose_first_reply(live):
            with transaction(live):
                yield
            if len(request_ids) == 1:
                self.assertEqual(live.runtime.input_round.responses, {"p1": {"choice": 0}})
                raise OSError("raw error containing private data")

        with TemporaryDirectory() as directory:
            window._debug_session.manager.save_match(session.session_id, Path(directory) / "vote.sqlite")
            self.assertIsNotNone(session.journal)
            dialog.choices.setCurrentIndex(1)
            with (patch.object(ObserverService, "submit", record_request),
                  patch("native_author.observer_dialog.transaction", lose_first_reply)):
                self.click(dialog.submit_button)
                self.assertIn("结果未明", dialog.status.text())
                self.assertNotIn("private", dialog.status.text())
                self.assertIsNone(dialog.view)
                self.click(dialog.retry_button)
            self.assertEqual(request_ids, [request_ids[0], request_ids[0]])
            self.assertEqual(dialog.status.text(), "已接纳")
            self.click(dialog.handoff_button)
            self.take(dialog, "p2")
            self.assertEqual(dialog.view["publicReceipts"], [])
            dialog.choices.setCurrentIndex(2)
            self.click(dialog.submit_button)
            dialog.receipts.setCurrentIndex(1)
            self.click(dialog.lock_button)
            self.assertEqual(dialog.status.text(), "已锁定")
            self.assertEqual(session.runtime.sealed_values, {"p1": {"choice": 0}, "p2": {"choice": 1}})
            self.assertIn("reason", self.tree_text(dialog.trees["records"]))
            self.click(dialog.handoff_button)
            self.take(dialog, None)
            self.assertNotIn("reason", self.tree_text(dialog.trees["records"]))
            self.assertIn("responseCount", self.tree_text(dialog.trees["records"]))
            self.assertEqual(dialog.view["publicReceipts"], [])
            self.click(dialog.handoff_button)

    def test_modal_simulation_hides_and_restores_the_author_window(self):
        window, _, _ = self.start(sample_doc())
        window.show()
        errors = []

        def inspect():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, ObserverInspectorDialog)
                self.assertFalse(window.isVisible())
                self.take(dialog, "p1")
                self.click(dialog.handoff_button)
                self.assertFalse(window.isVisible())
                self.click(dialog.leave_button)
            except Exception as error:
                errors.append(error)
                dialog.handoff()
                dialog.reject()

        QTimer.singleShot(0, inspect)
        self.assertTrue(show_observer_inspector(window))
        if errors:
            raise errors[0]
        self.assertTrue(window.isVisible())
