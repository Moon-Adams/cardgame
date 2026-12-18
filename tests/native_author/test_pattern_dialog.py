"""Native E03c authoring and the live public-card inspector."""
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox

from native_author import rules_document as rd
from native_author.pattern_dialog import PatternEditorDialog, PatternInspectorDialog
from native_author.pattern_rules import DictionaryEdit, apply_dictionary
from native_author.rules_assembly import compile_project
from rules_v1.compiler.pattern_config import compile_dictionaries
from rules_v1.domain.match import flip_batch
from tests.rules_v1.query.test_pattern_session import compiled_fixture, definitions, dictionary


def _project():
    graph = {
        "id": "legacy", "expression": {"basis": "committed_state", "nodes": [], "exits": []},
    }
    project = rd.empty_rules_project({
        "schemaVersion": "0.2.12", "semanticVersion": "0.2.12",
        "packageId": "patterns", "revision": 0, "patterns": [graph],
        "flows": [{"id": "turn", "states": ["choose"]}],
    })
    material = {
        "format": "cardgame-material-package", "formatVersion": "1.0.0",
        "packageId": "cards", "revision": 0, "assets": [], "files": [],
        "dependencies": {"methods": [], "markers": [], "events": [], "definitions": []},
        "materials": [
            {"kind": definition.kind, "id": definition.id, "body": definition.body}
            for definition in definitions() if definition.kind == "material"
        ],
    }
    imported = rd.import_material_snapshot(project, json.dumps(material))
    if not imported.ok:
        raise AssertionError(imported.diagnostics)
    return imported.project


class PatternModelTests(unittest.TestCase):
    def test_edit_uses_imported_material_and_preserves_legacy_rows(self):
        project = _project()
        before = deepcopy(project)
        result = apply_dictionary(project, DictionaryEdit(dictionary()))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(project, before)
        self.assertEqual(result.package["materialImports"], project["materialImports"])
        self.assertEqual(result.package["document"]["patterns"][0], project["document"]["patterns"][0])
        self.assertNotIn("definitions", result.package["document"])
        changed = apply_dictionary(result.package, DictionaryEdit(dictionary(version="2"), "trick"))
        self.assertTrue(changed.ok, changed.diagnostics)
        self.assertEqual([row["id"] for row in changed.package["document"]["patterns"]], ["legacy", "trick"])
        self.assertEqual(changed.package["document"]["patterns"][1]["version"], "2")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "patterns.json"
            saved = rd.save_rules_project(changed.package, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            reopened = rd.read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(reopened.ok, reopened.diagnostics)
        compiled = compile_project(reopened.package)
        self.assertTrue(compiled.ok, compiled.diagnostics)

    def test_failed_edit_keeps_previous_project(self):
        project = _project()
        before = deepcopy(project)
        for bad in (dict(dictionary(), id="legacy"),
                    dict(dictionary(), allowedDefinitionIds=["unknown"]),
                    dict(dictionary(), fieldOrders={"rank": ["2"], "suit": ["leaf"]})):
            with self.subTest(bad=bad):
                self.assertFalse(apply_dictionary(project, DictionaryEdit(bad)).ok)
                self.assertEqual(project, before)
        self.assertFalse(apply_dictionary(project, DictionaryEdit(dictionary(), "absent")).ok)


class QtPatternTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def show_dialog(self, dialog):
        dialog.show()
        self.addCleanup(dialog.close)
        self.app.processEvents()
        return dialog

    def click(self, button):
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def accept(self, dialog):
        self.click(dialog.buttons.button(QDialogButtonBox.Ok))

    def modal(self, button, fill):
        errors = []

        def apply():
            dialog = self.app.activeModalWidget()
            try:
                fill(dialog)
                self.accept(dialog)
                self.assertEqual(dialog.result(), QDialog.Accepted, dialog.notice.text())
            except Exception as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        QTimer.singleShot(0, apply)
        self.click(button)
        if errors:
            raise errors[0]

    def test_editor_builds_orders_group_sequence_and_edge_in_forms(self):
        project = _project()
        dialog = self.show_dialog(PatternEditorDialog(project))
        dialog.dictionary_id.setText("trick")
        dialog.budget.setValue(100)

        def rank(child):
            child.field.setCurrentIndex(0)
            child.values.setPlainText("2\n3\n4\n5\n6")

        def suit(child):
            child.field.setCurrentIndex(1)
            child.values.setPlainText("leaf\nstar")

        self.modal(dialog.orders.add, rank)
        self.modal(dialog.orders.add, suit)

        def group_pattern(child):
            child.pattern_id.setText("single")
            child.compare_fields.setPlainText("rank\nsuit")
            self.modal(child.groups.add, lambda spec: spec.spec.count.setValue(1))
            self.assertEqual(child.count.text(), "1 张")

        def sequence_pattern(child):
            child.pattern_id.setText("straight")
            child.kind.setCurrentIndex(1)
            child.sequence.field.setCurrentText("rank")
            child.sequence.count.setValue(3)
            child.sequence.allowed.setPlainText("3\n4\n5")
            self.assertEqual(child.count.text(), "3 张")

        self.modal(dialog.patterns.add, group_pattern)
        self.modal(dialog.patterns.add, sequence_pattern)

        def edge(child):
            child.winner.setCurrentText("straight")
            child.loser.setCurrentText("single")

        self.modal(dialog.edges.add, edge)
        dialog.limit_materials.setChecked(True)
        self.assertEqual(dialog.materials.item(0).text(), "playing-card")
        self.accept(dialog)
        self.assertIsNone(dialog.value)
        self.assertIn("allowedDefinitionIds", dialog.notice.text())
        dialog.materials.item(0).setCheckState(Qt.CheckState.Checked)
        self.accept(dialog)
        self.assertEqual(dialog.result(), QDialog.Accepted, dialog.notice.text())
        changed = dialog.value["document"]["patterns"][1]
        self.assertEqual(changed["fieldOrders"], {"rank": [2, 3, 4, 5, 6], "suit": ["leaf", "star"]})
        self.assertEqual(changed["definitions"], [
            {"id": "single", "groups": [{"count": 1}], "compareFields": ["rank", "suit"]},
            {"id": "straight", "sequence": {"length": 3, "allowed": [3, 4, 5]}},
        ])
        self.assertEqual(changed["suppressions"], [{"winner": "straight", "loser": "single"}])
        reopened = self.show_dialog(PatternEditorDialog(dialog.value, changed))
        self.assertEqual(reopened.patterns.list.count(), 2)
        self.accept(reopened)
        self.assertEqual(reopened.value, dialog.value)

    def _inspect(self, max_work=100):
        session = SimpleNamespace(runtime=compiled_fixture(max_work))
        return self.show_dialog(PatternInspectorDialog(session))

    def test_all_explanations_order_invariant_and_table_references_explicit(self):
        dialog = self._inspect()
        dialog.members.setPlainText("c\nb\na")
        self.click(dialog.run)
        refs = [row["ref"] for row in dialog.result["candidates"]]
        self.assertEqual(len(refs), 2)
        self.assertEqual(dialog.candidates.currentRow(), -1)
        self.assertFalse(dialog.choose.isEnabled())
        self.assertNotIn("primaryExplanationId", dialog.result)
        dialog.candidates.setCurrentRow(1)
        self.click(dialog.choose)
        self.assertEqual(dialog.chosen_ref, refs[1])
        self.click(dialog.reverse)
        self.assertIn("倒序复算一致", dialog.notice.text())
        reversed_refs = [row["ref"] for row in dialog.result["candidates"]]
        self.assertEqual([ref["explanationId"] for ref in refs],
                         [ref["explanationId"] for ref in reversed_refs])
        self.assertNotEqual(refs[0]["scopeId"], reversed_refs[0]["scopeId"])
        dialog.candidates.setCurrentRow(0)
        self.click(dialog.choose)
        self.assertEqual(dialog.chosen_ref, reversed_refs[0])
        self.click(dialog.use_table)
        reopened = self.show_dialog(PatternInspectorDialog(dialog.session))
        self.assertEqual(reopened.trial.table_choice["ref"], reversed_refs[0])
        reopened.members.setPlainText("a")
        self.click(reopened.run)
        self.assertEqual(reopened.result["status"], "matched")
        self.assertEqual(reopened.result["candidates"][0]["relation"], "incomparable")
        self.assertEqual(reopened.result["legalExplanationIds"], [])
        reopened.candidates.setCurrentRow(0)
        self.assertFalse(reopened.choose.isEnabled())

    def test_table_follow_and_invalidation_after_context_or_card_changes(self):
        dialog = self._inspect()
        dialog.members.setPlainText("b")
        self.click(dialog.run)
        dialog.candidates.setCurrentRow(0)
        self.click(dialog.choose)
        self.click(dialog.use_table)

        dialog.members.setPlainText("a")
        self.click(dialog.run)
        self.assertEqual(dialog.result["candidates"][0]["relation"], "greater")
        dialog.candidates.setCurrentRow(0)
        self.click(dialog.clear)
        self.click(dialog.choose)
        self.assertIn("PATTERN-BASIS-STALE", dialog.notice.text())
        self.assertIn("/table", dialog.notice.text())
        self.click(dialog.run)
        dialog.candidates.setCurrentRow(0)
        runtime = dialog.session.runtime
        runtime.state = flip_batch(runtime.state, "west", ("a",), "face_down")
        self.click(dialog.choose)
        self.assertIn("PATTERN-BASIS-STALE", dialog.notice.text())
        self.click(dialog.run)
        self.assertIn("PATTERN-INVALID-INPUT", dialog.notice.text())
        self.assertNotIn("candidates", dialog.result)

    def test_invalid_duplicate_unmatched_and_budget_are_distinct(self):
        dialog = self._inspect()
        dialog.members.setPlainText("a\na")
        self.click(dialog.run)
        self.assertEqual(dialog.result["code"], "PATTERN-INVALID-INPUT")
        self.assertEqual(dialog.candidates.count(), 0)
        dialog.members.setPlainText("a\nb")
        self.click(dialog.run)
        self.assertEqual(dialog.result["status"], "unmatched")
        small = self._inspect(max_work=3)
        small.members.setPlainText("a\nb\nc")
        self.click(small.run)
        self.assertEqual(small.result["code"], "PATTERN-BUDGET-EXCEEDED")
        self.assertEqual(small.candidates.count(), 0)

    def test_runtime_dictionary_change_invalidates_selected_explanation(self):
        dialog = self._inspect()
        dialog.members.setPlainText("a")
        self.click(dialog.run)
        dialog.candidates.setCurrentRow(0)
        self.click(dialog.choose)
        self.assertTrue(dialog.use_table.isEnabled())
        runtime = dialog.session.runtime
        updated = compile_dictionaries([dictionary(version="2")], [asdict(row) for row in definitions()])
        runtime.compiled = replace(runtime.compiled, readPlans=tuple(updated))
        self.click(dialog.use_table)
        self.assertIn("PATTERN-DICTIONARY-STALE", dialog.notice.text())
        self.assertIsNone(dialog.trial.table)
