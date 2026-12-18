"""Regression coverage for M039 condition and declaration authoring."""
from copy import deepcopy
import os
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from native_author import rules_assembly, rules_document, rules_event, rules_query
from region_event_session import RegionEventSessionManager


def graph(test, project, collection="queries"):
    return checked(test, rules_query.edit_query(project, "eligible", "create", {
        "exits": [{"id": "go", "flow": "main", "state": "tie",
                   "target": "tie", "condition": "allow"}],
    }, collection=collection))


def checked(test, result):
    test.assertTrue(result.ok, result.diagnostics)
    return result.package


def reopen(test, candidate):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "条件编辑.json"
        saved = rules_document.save_rules_project(candidate, path)
        test.assertTrue(saved.ok, saved.diagnostics)
        return checked(test, rules_document.read_rules_project(path.read_text(encoding="utf8")))


class EditMigrationModelTests(unittest.TestCase):
    def test_pattern_node_rename_and_exit_update_are_local(self):
        project = graph(self, graph(self, rules_assembly.load_sample_project()), "patterns")
        updated = checked(self, rules_query.edit_query(
            project, "eligible", "update_node",
            {"nodeId": "allow", "node": {
                "id": "deny", "kind": "constant", "type": {"type": "bool"},
                "literal": {"type": "bool", "value": False}}},
            collection="patterns",
        ))
        self.assertEqual(rules_query.read_query(updated, "eligible", "patterns")
                         ["exits"][0]["condition"], "deny")
        self.assertEqual(rules_query.read_query(updated, "eligible")["nodes"][0]["id"], "allow")
        invalid = rules_query.edit_query(
            updated, "eligible", "update_exit", {"exitId": "go", "exit": {"target": "missing"}},
            collection="patterns",
        )
        self.assertFalse(invalid.ok)

    def test_read_source_and_tool_order_update_keep_reference_identity(self):
        project = graph(self, rules_assembly.load_sample_project())
        read = {"id": "card", "kind": "read", "type": {"type": "integer"},
                "readFrom": "right", "readField": "cost"}
        threshold = {"id": "limit", "kind": "constant", "type": {"type": "integer"},
                     "literal": {"type": "integer", "value": 4}}
        tool = {"id": "compare", "kind": "tool", "tool": "ge", "type": {"type": "bool"},
                "args": [{"param": "a", "from": "card"}, {"param": "b", "from": "limit"}]}
        for node in (read, threshold, tool):
            project = checked(self, rules_query.edit_query(
                project, "eligible", "add_node", {"node": node}))
        changed = checked(self, rules_query.edit_query(
            project, "eligible", "update_node", {
                "nodeId": "card", "node": {**read, "id": "picked", "readFrom": "left"}}))
        nodes = rules_query.read_query(changed, "eligible")["nodes"]
        self.assertEqual(nodes[1]["readFrom"], "left")
        self.assertEqual(nodes[3]["args"][0], {"param": "a", "from": "picked"})
        ordered = {**nodes[3], "args": [{"param": "a", "from": "limit"},
                                       {"param": "b", "from": "picked"}]}
        changed = checked(self, rules_query.edit_query(
            changed, "eligible", "update_node", {"nodeId": "compare", "node": ordered}))
        self.assertEqual(rules_query.read_query(changed, "eligible")["nodes"][3], ordered)

    def test_conditions_and_priority_are_independent(self):
        project = graph(self, rules_assembly.load_sample_project())
        project["document"]["flows"][0]["states"].append("elsewhere")
        conditioned = checked(self, rules_event.edit_event(
            project, "qaFace", "copy_condition", {"queryId": "eligible", "exitId": "go"}))
        spec = {"flowId": "main", "binding": {"state": "tie"},
                "control": {"transition": "tie"}, "priority": 0}
        updated = checked(self, rules_event.edit_event(
            conditioned, "qaFace", "update_definition", spec))
        invalid = rules_event.edit_event(
            updated, "qaFace", "update_definition",
            {**spec, "control": {"transition": "elsewhere"}})
        self.assertFalse(invalid.ok)
        self.assertIn("condition.graph.exits[0].target", invalid.diagnostics[0]["path"])
        original = conditioned["document"]["events"][0]
        self.assertEqual(updated["document"]["events"][0], {**original, "priority": 0})
        before = deepcopy(updated)
        edited = checked(self, rules_event.edit_event(
            updated, "qaFace", "update_condition_node", {"nodeId": "allow", "node": {
                "id": "deny", "kind": "constant", "type": {"type": "bool"},
                "literal": {"type": "bool", "value": False},
            }}))
        self.assertEqual(updated, before)
        self.assertEqual(rules_query.read_query(edited, "eligible")["exits"][0]["condition"], "allow")
        for candidate, expected in ((updated, "candidate"), (edited, "hold")):
            assembled = rules_assembly.assemble_project(candidate)
            self.assertTrue(assembled.ok, assembled.diagnostics)
            preview = RegionEventSessionManager().preview_condition(
                {"package": assembled.document, "eventId": "qaFace", "values": {}})
            self.assertTrue(preview["ok"], preview)
            self.assertEqual(preview["outcome"]["kind"], expected, preview)


class EditMigrationQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_copy_pattern_when_query_shares_id_and_exit(self):
        from native_author.rules_event_dialog import RulesEventDialog
        from PySide6.QtWidgets import QInputDialog
        project = graph(self, graph(self, rules_assembly.load_sample_project()), "patterns")
        project["document"]["patterns"][0]["expression"]["nodes"][0]["literal"]["value"] = False
        for kind, expected in (("查询", True), ("牌型", False)):
            dialog = RulesEventDialog(project)
            self.assertTrue(dialog.select_event("qaFace"))
            def choose(parent, title, prompt, items, *args):
                self.assertEqual(len(set(items)), 2)
                return next(item for item in items if kind in item), True
            with patch.object(QInputDialog, "getItem", side_effect=choose):
                self.assertTrue(dialog.copy_condition())
            dialog.accept()
            self.assertTrue(dialog.apply())
            event = reopen(self, dialog.project)["document"]["events"][0]
            self.assertIs(event["condition"]["graph"]["nodes"][0]["literal"]["value"], expected)

    def submit_form(self, button, fields, *, reject_first=None):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QComboBox, QDialogButtonBox, QLineEdit, QLabel

        outcome = []

        def interact():
            form = self.app.activeModalWidget()
            try:
                controls = form.findChild(QDialogButtonBox)
                ok = controls.button(QDialogButtonBox.StandardButton.Ok)

                def fill(key, value):
                    choice = form.findChild(QComboBox, key)
                    if choice is not None:
                        index = choice.findData(value)
                        self.assertGreaterEqual(index, 0, key)
                        choice.setCurrentIndex(index)
                        return choice.currentData
                    edit = form.findChild(QLineEdit, key)
                    edit.setText(value)
                    return edit.text

                if reject_first:
                    getters = {key: fill(key, value) for key, value in reject_first.items()}
                    ok.click()
                    self.assertTrue(form.isVisible())
                    self.assertTrue(any("请" in label.text() or "被拒" in label.text()
                                        for label in form.findChildren(QLabel)))
                    for key, value in reject_first.items():
                        self.assertEqual(getters[key](), value)
                for key, value in fields.items():
                    fill(key, value)
                ok.click()
                outcome.append("accepted" if not form.isVisible() else "rejected")
            except BaseException as error:
                outcome.append(error)
            finally:
                if form is not None and form.isVisible():
                    form.reject()

        QTimer.singleShot(0, interact)
        button.click()
        self.assertEqual(outcome, ["accepted"])

    def test_patterns_from_flow_and_query_widgets_save_reopen(self):
        from PySide6.QtWidgets import QInputDialog
        from native_author.rules_flow_dialog import FlowDialog
        from native_author.rules_query_dialog import QueryDialog

        flow = FlowDialog(rules_assembly.load_sample_project())
        flow.flow_list.setCurrentRow(0)
        flow.state_list.setCurrentRow(0)
        flow.query_collection_box.setCurrentIndex(1)
        answers = [("tie", True), ("true", True)]
        with (patch.object(QInputDialog, "getItem", side_effect=answers),
              patch.object(QInputDialog, "getText", return_value=("eligibility", True))):
            flow.build_query_button.click()
        flow.accept()
        self.assertTrue(flow.apply(), flow.hint.text())
        self.assertFalse(flow.project["document"].get("queries"))
        editor = QueryDialog(flow.project)
        editor.collection_box.setCurrentIndex(1)
        editor.query_list.setCurrentRow(0)
        editor.node_list.setCurrentRow(0)
        self.submit_form(editor.edit_node_button, {"nodeId": "enabled", "value": True},
                         reject_first={"nodeId": ""})
        editor.exit_list.setCurrentRow(0)
        self.submit_form(editor.edit_exit_button, {"condition": "enabled", "target": "tie"},
                         reject_first={"target": None})
        editor.accept()
        restored = reopen(self, editor.project)
        expression = rules_query.read_query(restored, "eligibility", "patterns")
        self.assertEqual(expression["exits"][0]["condition"], "enabled")
        assembled = rules_assembly.assemble_project(restored)
        self.assertTrue(assembled.ok, assembled.diagnostics)

    def test_event_widgets_preview_exact_event_and_save_reopen(self):
        from native_author.rules_event_dialog import RulesEventDialog

        project = graph(self, rules_assembly.load_sample_project())
        project = checked(self, rules_event.edit_event(
            project, "qaFace", "copy_condition", {"queryId": "eligible", "exitId": "go"}))
        dialog = RulesEventDialog(project)
        self.assertTrue(dialog.select_event("qaFace"))
        self.submit_form(dialog.edit_definition_button, {"priority": "0"})
        self.submit_form(dialog.preview_condition_button, {"values": "{}"})
        self.assertIn("candidate", dialog.condition_preview.text())
        self.submit_form(dialog.edit_condition_button, {"nodeId": "deny", "value": False})
        self.assertFalse(dialog.condition_preview.text())
        self.submit_form(dialog.preview_condition_button, {"values": "{}"})
        self.assertIn("hold", dialog.condition_preview.text())
        dialog.clear_preview_button.click()
        self.assertFalse(dialog.condition_preview.text())
        self.assertEqual(dialog.project, project)
        dialog.accept()
        event = rules_event.read_events(reopen(self, dialog.project))[0]
        self.assertEqual(event["priority"], 0)
        self.assertEqual(event["condition"]["exits"][0]["condition"], "deny")
        self.assertEqual(event["result"], ["qaFaceOp"])
