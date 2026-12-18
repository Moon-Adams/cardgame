"""E05c marker rules from Qt editing to real event commits."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from region_event_session import RegionEventSessionManager
from rules_v1.runtime.instance_markers import active_markers

from native_author.debug_session import DebugSession
from native_author.marker_dialog import MarkerCallForm, MarkerEditor, MarkerInspector, MarkerRuleForm, show_marker_editor
from native_author.marker_rules import MarkerEdit, apply_marker_rule
from native_author.rules_document import empty_rules_project, read_rules_project, save_rules_project
from native_author.rules_window import RulesWindow
from tests.rules_v1.runtime.test_registration import _setup


def ref(kind, identifier):
    return {"matchId": "$match", "kind": kind, "instanceId": identifier}


def project_without_rules():
    damage = {
        "id": "damage", "flowId": "main", "eventId": "ev",
        "receiverBinding": {"kind": "material", "instanceId": "health"},
        "methodBinding": {"methodId": "H.WRITE"},
        "parameters": {"fieldPath": "rank", "operation": "set", "value": 2},
    }
    document = _setup([], [damage], opt_in=False)
    document.update(schemaVersion="0.2.12", semanticVersion="0.2.12")
    document["definitions"].extend([
        {"kind": "player", "id": "bob"},
        {"kind": "material", "id": "protect", "body": {
            "name": "护盾", "materialKind": "marker", "attachmentKinds": ["player", "card"], "defaultUses": 1,
        }},
    ])
    card = next(row for row in document["definitions"] if row["id"] == "card-type")
    card["body"]["cardAttributes"]["rank"]["writes"] = {"H.WRITE": ["set"]}
    document["initialSetup"].update(
        cards=[{"id": "health", "definitionId": "card-type"}],
        materials=[{"id": player, "definitionId": "pawn-type"} for player in ("guardA", "guardB")],
    )
    return empty_rules_project(document)


class MarkerQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show(self, dialog):
        dialog.resize(420, 390)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        return dialog

    def click(self, button):
        self.assertTrue(button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def choose(self, combo, value):
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, value)
        combo.setCurrentIndex(index)

    def interact(self, editor, form_class, collection, configure, *, existing=False):
        def execute(form):
            self.show(form)
            configure(form)
            self.click(form.confirm)
            self.assertEqual(form.result(), QDialog.DialogCode.Accepted, form.status.text())
            return form.result()

        editor.tabs.setCurrentIndex(list(editor.lists).index(collection))
        with patch.object(form_class, "exec", new=execute):
            self.click(editor.actions[collection][1 if existing else 0])

    def configure_rule(self, form):
        self.choose(form.definition, "protect")
        self.assertIn("初始次数 1", form.profile.text())
        self.assertIn("玩家", form.profile.text())
        form.defaults.setText('{"shield": 1}')
        form.exhaustion.setChecked(True)
        form.has_timer.setChecked(True)
        form.duration.setText("4")

    def configure_call(self, form, identifier, method, *, source=None, grant=None, target=None, host=None,
                       position=None, otherwise=None):
        form.identifier.setText(identifier)
        self.choose(form.event, "ev")
        self.choose(form.method, method)
        if method == "H.GRANT":
            self.choose(form.definition, "protect")
            self.choose(form.source_object, {"kind": "material", "instanceId": source})
        if grant:
            self.choose(form.grant, grant)
        if target:
            self.choose(form.target, ref("player", target))
        if host:
            self.choose(form.filter_host, ref("player", host))
        if position is not None:
            self.choose(form.position, position)
        if otherwise:
            self.choose(form.otherwise, otherwise)

    def test_qt_adopts_reopens_and_runs_source_bound_commit(self):
        project = project_without_rules()
        editor = self.show(MarkerEditor(project))
        self.assertFalse(editor.actions["calls"][0].isEnabled())
        self.interact(editor, MarkerRuleForm, "rules", self.configure_rule)
        for position, (identifier, source) in enumerate((("first", "guardA"), ("second", "guardB"))):
            self.interact(editor, MarkerCallForm, "calls", lambda form, identifier=identifier, source=source,
                          position=position: self.configure_call(
                              form, identifier, "H.GRANT", source=source, target="alice", position=position))
        self.interact(editor, MarkerCallForm, "calls", lambda form: self.configure_call(
            form, "move", "T.REATTACH", grant="second", host="alice", target="bob", position=2))
        self.interact(editor, MarkerCallForm, "calls", lambda form: self.configure_call(
            form, "take", "T.MARKER_COUNT", grant="second", host="bob", position=3, otherwise="damage"))
        self.interact(editor, MarkerCallForm, "calls", lambda form: self.configure_call(
            form, "remove", "T.MARKER_REMOVE", grant="first", host="alice"))
        self.assertIs(editor.project, project)
        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        window._adopt_agent(project)
        window._mark_clean()

        def adopt(dialog):
            self.click(dialog.confirm)
            self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())
            return dialog.result()

        with patch("native_author.marker_dialog.MarkerEditor", return_value=editor):
            with patch.object(MarkerEditor, "exec", new=adopt):
                self.assertTrue(show_marker_editor(window))
        adopted = window.applied
        window.undo_button.click()
        self.assertEqual(window.applied, project)
        window.redo_button.click()
        self.assertEqual(window.applied, adopted)

        with TemporaryDirectory() as folder:
            path = Path(folder) / "标记.json"
            saved = save_rules_project(adopted, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            restored = read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(restored.ok, restored.diagnostics)
        document = restored.package["document"]
        self.assertEqual(document["initialSetup"]["markerSelectors"], [
            {"invocationId": "move", "grantInvocationId": "second", "host": ref("player", "alice")},
            {"invocationId": "take", "grantInvocationId": "second", "host": ref("player", "bob"), "otherwise": "damage"},
            {"invocationId": "remove", "grantInvocationId": "first", "host": ref("player", "alice")},
        ])
        self.assertEqual(document["events"][0]["segments"]["resultInvocationIds"],
                         ["first", "second", "move", "take", "damage", "remove"])
        take = next(row for row in document["invocations"] if row["id"] == "take")
        self.assertEqual(take["methodBinding"], {"methodId": "T.MARKER_COUNT"})
        self.assertEqual(take["parameters"]["markerRef"], ref("marker", "$selected"))

        manager, session = self.run_event(document)
        state = session.runtime.state
        self.assertEqual(active_markers(state), [])
        self.assertEqual(state.cardValues["health"]["rank"], 3)
        changes = [record["change"] for record in state.marker_data["changes"]]
        self.assertEqual([row["operation"] for row in changes], ["grant", "grant", "reattach", "consume", "end"])
        self.assertEqual(changes[2]["current"]["grantedBy"]["sourceRef"]["instanceId"], "guardB")
        self.assertEqual(changes[3]["end"]["reason"], "depleted")
        self.assertEqual(changes[4]["previous"]["grantedBy"]["sourceRef"]["instanceId"], "guardA")

        control = DebugSession(manager, session.session_id, generation=window._debug_generation())
        window._debug_session = control
        inspector = self.show(MarkerInspector(window, control))
        self.assertIn("暂无有效标记", inspector.current.toPlainText())
        self.assertIn("次数 1 → 0", inspector.history.toPlainText())
        self.assertIn("结束原因 移除", inspector.history.toPlainText())
        self.assertIn("提交段", inspector.receipts.toPlainText())
        control.generation = "stale"
        inspector.refresh()
        self.assertIn("工程已修改", inspector.status.text())
        self.assertNotIn("guardB", inspector.history.toPlainText())

        revised = self.show(MarkerEditor(restored.package))
        calls = revised.lists["calls"]
        for index in range(calls.count()):
            if calls.item(index).data(Qt.ItemDataRole.UserRole) == "take":
                calls.setCurrentRow(index)
                break

        def filter_moved_marker(form):
            self.assertEqual(form.otherwise.currentData(), "damage")
            self.choose(form.filter_host, ref("player", "alice"))

        self.interact(revised, MarkerCallForm, "calls", filter_moved_marker, existing=True)
        self.click(revised.confirm)
        self.assertEqual(revised.result(), QDialog.DialogCode.Accepted, revised.status.text())
        _, new_session = self.run_event(revised.project["document"])
        state = new_session.runtime.state
        self.assertEqual(state.cardValues["health"]["rank"], 2)
        remaining = active_markers(state)
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["host"]["instanceId"], "bob")
        self.assertEqual(remaining[0]["remaining"], 1)

    def run_event(self, document):
        manager = RegionEventSessionManager()
        reply = manager.open({"package": document, "planSource": "author", "entries": [{"eventId": "ev"}]})
        self.assertTrue(reply["ok"], reply)
        session = manager.sessions[reply["sessionId"]]
        trace = session.port.step()
        self.assertFalse(trace.diagnostic, trace.diagnostic)
        return manager, session

    def test_invalid_rule_keeps_draft_and_escape_preserves_project(self):
        project = project_without_rules()
        untouched = deepcopy(project)
        editor = self.show(MarkerEditor(project))
        self.interact(editor, MarkerRuleForm, "rules", self.configure_rule)
        rule = deepcopy(editor._draft["document"]["initialSetup"]["markerRules"]["rules"][0])
        # A well-formed declaration can fail against the material's initial uses.
        self.assertTrue(editor.stage(MarkerEdit("rules", "protect", dict(rule, maxUses=1))))
        staged = apply_marker_rule(project, editor.edits)
        self.assertTrue(staged.ok, staged.diagnostics)
        bad = dict(rule, definitionId="pawn-type")
        self.assertTrue(editor.stage(MarkerEdit("rules", "pawn-type", bad, create=True)))
        self.click(editor.confirm)
        self.assertTrue(editor.isVisible())
        self.assertIn("请选择标记物料定义", editor.status.text())
        QTest.keyClick(editor, Qt.Key.Key_Escape)
        self.assertEqual(editor.result(), QDialog.DialogCode.Rejected)
        self.assertIs(editor.project, project)
        self.assertEqual(project, untouched)


if __name__ == "__main__":
    unittest.main()
