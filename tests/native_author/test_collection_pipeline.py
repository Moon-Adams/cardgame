"""E03b Qt collection authoring against the signed 0.2.12 contract."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QFileDialog, QLineEdit, QPushButton

from native_author.action_groups import preview_upgrade
from native_author.collection_pipeline import PipelineEdit, apply_pipeline, pipeline_issues, pipeline_rows, read_pipeline
from native_author.query_pipeline_dialog import (
    PipelineEditorDialog, PipelineForm, _active_shape, _at, _variants, show_pipeline_editor,
)
from native_author.rules_document import read_rules_project, save_rules_project
from native_author.rules_window import RulesWindow
from python.author_agent.creation import edit


EXAMPLES = json.loads((ROOT / "reports/codex/initial-demo/lg1/pipeline/examples.json").read_bytes())


def blank(version="0.2.12"):
    project = edit({}, "new_project", {"package_id": "collection", "schema_version": "0.2.11"})
    if version == "0.2.11":
        return project
    upgraded = preview_upgrade(project)
    if not upgraded.ok:
        raise AssertionError(upgraded.diagnostics)
    return upgraded.package


class TransactionTests(unittest.TestCase):
    def test_edits_keep_identity_and_legacy_rows_and_use_independent_candidates(self):
        before = blank()
        ordinary = {"id": "original"}
        before["document"]["queries"] = [ordinary]
        saved = deepcopy(before)
        row = EXAMPLES["hint"]["query"]
        result = apply_pipeline(before, PipelineEdit(row["id"], row, create=True))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(before, saved)
        self.assertEqual(result.package["document"]["queries"], [ordinary, row])
        self.assertIsNot(result.package["document"]["queries"][1], row)
        different = deepcopy(row)
        different["limits"]["operations"] += 1
        changed = apply_pipeline(result.package, PipelineEdit(row["id"], different))
        self.assertTrue(changed.ok, changed.diagnostics)
        self.assertEqual(changed.package["document"]["queries"], [ordinary, different])
        removed = apply_pipeline(changed.package, PipelineEdit(row["id"], None))
        self.assertTrue(removed.ok, removed.diagnostics)
        self.assertEqual(removed.package, saved)
        duplicate = dict(row, id=ordinary["id"])
        self.assertFalse(apply_pipeline(before, PipelineEdit(ordinary["id"], duplicate, create=True)).ok)
        self.assertFalse(apply_pipeline(before, PipelineEdit(ordinary["id"], None)).ok)
        self.assertFalse(apply_pipeline(blank("0.2.11"), PipelineEdit(row["id"], row, create=True)).ok)

    def test_shape_errors_report_subgraph_and_batch_field(self):
        row = deepcopy(EXAMPLES["pudding"]["query"])
        row["nodes"][1]["subgraph"]["nodes"][0]["limit"] = 0
        row["batches"][0]["receiver"]["field"] = ""
        row["batches"][0]["outputs"]["bad key"] = row["batches"][0]["outputs"]["target"]
        paths = dict(pipeline_issues(row))
        self.assertIn(("nodes", 1, "subgraph", "nodes", 0, "limit"), paths)
        self.assertIn(("batches", 0, "receiver", "field"), paths)
        self.assertIn(("batches", 0, "outputs", "bad key"), paths)
        before = blank()
        saved = deepcopy(before)
        result = apply_pipeline(before, PipelineEdit(row["id"], row, create=True))
        self.assertFalse(result.ok)
        self.assertEqual(before, saved)
        self.assertEqual(result.detail["paths"], list(paths))

    def test_single_config_decode_rejects_project_and_duplicate_keys(self):
        with self.assertRaises(ValueError):
            read_pipeline(json.dumps(EXAMPLES))
        with self.assertRaises(ValueError):
            read_pipeline('{"id":"a","id":"b"}')
        with self.assertRaises(ValueError):
            read_pipeline('{"kind":"collectionPipeline","version":"collection-pipeline/1","id":NaN}')
        self.assertEqual(read_pipeline(json.dumps(EXAMPLES["hint"]["query"])), EXAMPLES["hint"]["query"])


class QtPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _controls(self, form, widget_type):
        return [widget for index in range(form.form.count())
                if isinstance(widget := form.form.itemAt(index).widget(), widget_type)]

    def _button(self, form, name):
        return next(button for button in self._controls(form, QPushButton) if button.text() == name)

    def _control(self, form, widget_type, label):
        for index in range(form.form.count()):
            widget = form.form.itemAt(index).widget()
            if isinstance(widget, widget_type):
                caption = form.form.labelForField(widget)
                if caption and caption.text() == label:
                    return widget
        self.fail(f"{form.path}: no control for {label}")

    def _activate(self, combo, index):
        self.assertGreaterEqual(index, 0)
        combo.setCurrentIndex(index)
        combo.activated.emit(index)

    def _fill(self, form, path, target):
        form._show_path(path)
        declared = form.shapes[path]
        variants = _variants(declared, form.definitions)
        selected = _active_shape(declared, target, form.definitions)
        existing = _at(form.draft, path)
        if len(variants) > 1:
            combo = self._control(form, QComboBox, "配置类型")
            wanted = variants.index(selected)
            if wanted != combo.currentIndex():
                self._activate(combo, wanted)
                existing = _at(form.draft, path)
        if "const" in selected:
            self.assertEqual(existing, target)
        elif isinstance(target, dict):
            for key, value in target.items():
                if key not in existing:
                    form._show_path(path)
                    if key in selected.get("properties", {}):
                        choice = self._control(form, QComboBox, "可添加字段")
                        choice.setCurrentIndex(choice.findData(key))
                        self._button(form, "添加字段").click()
                    else:
                        self.assertIsInstance(selected.get("additionalProperties"), dict,
                                              (path, key, selected, target, existing))
                        names = [widget for widget in self._controls(form, QComboBox)
                                 if widget.accessibleName() == "新项名称"]
                        name = names[0].lineEdit() if names else self._control(form, QLineEdit, "新项名称")
                        name.setText(key)
                        self._button(form, "添加具名项").click()
                self._fill(form, path + (key,), value)
        elif isinstance(target, list):
            for index, value in enumerate(target):
                current = _at(form.draft, path)
                if index == len(current):
                    form._show_path(path)
                    item = selected["items"]
                    choices = _variants(item, form.definitions)
                    if len(choices) > 1:
                        combo = self._control(form, QComboBox, "新增项类型")
                        combo.setCurrentIndex(choices.index(_active_shape(item, value, form.definitions)))
                    self._button(form, "添加节点" if path[-1] == "nodes" else "添加一项").click()
                self._fill(form, path + (index,), value)
        elif type(existing) is not type(target) or existing != target:
            combos = [widget for widget in self._controls(form, QComboBox)
                      if widget.accessibleName() == "当前值"]
            if combos and combos[0].isEditable():
                combos[0].setEditText(target)
            elif combos:
                self._activate(combos[0], combos[0].findData(target))
            else:
                self._control(form, QLineEdit, "当前值").setText(str(target))

    def test_build_hint_and_pudding_wire_configs_from_blank_widgets(self):
        project = blank()
        for key in ("hint", "pudding"):
            with self.subTest(key=key):
                target = EXAMPLES[key]["query"]
                form = PipelineForm(project)
                self.assertEqual(form.draft["nodes"], [])
                self._fill(form, (), target)
                self.assertEqual(form.draft, target)
                form.accept()
                self.assertIsNotNone(form.result, form.status.text())
                project = form.result.package
                form.deleteLater()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "dual-0.2.12.json"
            saved = save_rules_project(project, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            loaded = read_rules_project(path.read_text(encoding="utf-8-sig"))
            self.assertTrue(loaded.ok, loaded.diagnostics)
            self.assertEqual(pipeline_rows(loaded.package),
                             (EXAMPLES["hint"]["query"], EXAMPLES["pudding"]["query"]))

    def test_integer_blank_keeps_draft_and_locates_error(self):
        project = blank()
        form = PipelineForm(project, EXAMPLES["hint"]["query"], create=True)
        path = ("limits", "sourceRows")
        form._show_path(path)
        self._control(form, QLineEdit, "当前值").clear()
        form._show_path(("id",))
        form.accept()
        self.assertIsNone(form.result)
        self.assertEqual(form.path, path)
        self.assertEqual(self._control(form, QLineEdit, "当前值").text(), "")
        self.assertIn("整数", form.status.text())
        self._control(form, QLineEdit, "当前值").setText("0")
        form.check()
        self.assertIn("sourceRows", form.status.text())
        self._control(form, QLineEdit, "当前值").setText("5")
        form.accept()
        self.assertTrue(form.result.ok)
        self.assertEqual(pipeline_rows(project), ())
        form.deleteLater()

    def test_single_config_files_and_project_undo_redo(self):
        before = blank()
        target = EXAMPLES["hint"]["query"]
        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        window._adopt_agent(before)
        errors = []
        with TemporaryDirectory() as directory:
            source = Path(directory) / "source.pipeline.json"
            exported = Path(directory) / "exported.pipeline.json"
            source.write_text(json.dumps(target), encoding="utf-8")

            def configure():
                dialog = self.app.activeModalWidget()
                try:
                    self.assertIsInstance(dialog, PipelineEditorDialog)
                    self.assertFalse(dialog.edit_button.isEnabled())
                    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(source), "")), \
                            patch.object(PipelineForm, "exec", accept_form):
                        dialog._import()
                    self.assertTrue(dialog.edit_button.isEnabled())
                    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(exported), "")):
                        dialog._export()
                    self.assertEqual(read_pipeline(exported.read_text(encoding="utf-8")), target)
                    dialog.accept()
                except Exception as error:
                    errors.append(error)
                    dialog.done(QDialog.DialogCode.Rejected)

            def accept_form(form):
                form.accept()
                return form.result and QDialog.DialogCode.Accepted

            QTimer.singleShot(0, configure)
            adopted = show_pipeline_editor(window)
            if errors:
                raise errors[0]
            self.assertTrue(adopted)
            self.assertEqual(pipeline_rows(window.applied), (target,))
            window.undo_button.click()
            self.assertEqual(window.applied, before)
            window.redo_button.click()
            self.assertEqual(pipeline_rows(window.applied), (target,))

    def test_upgrade_copy_failure_keeps_draft_then_adopts_new_file(self):
        before = blank("0.2.11")
        row = EXAMPLES["pudding"]["query"]
        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        errors = []
        with TemporaryDirectory() as directory:
            source = Path(directory) / "legacy.json"
            target = Path(directory) / "upgraded.json"
            saved = save_rules_project(before, source)
            self.assertTrue(saved.ok, saved.diagnostics)
            original_bytes = source.read_bytes()
            window.path = source
            window._adopt_agent(before)
            window._mark_clean()

            def configure():
                dialog = self.app.activeModalWidget()
                try:
                    self.assertIsInstance(dialog, PipelineEditorDialog)
                    self.assertIsNotNone(dialog.upgrade)
                    self.assertEqual(dialog.project["document"]["schemaVersion"], "0.2.12")
                    staged = apply_pipeline(dialog.project, PipelineEdit(row["id"], row, create=True))
                    self.assertTrue(staged.ok, staged.diagnostics)
                    dialog.project = staged.package
                    with patch.object(QFileDialog, "getSaveFileName",
                                      side_effect=[("", ""), (str(source), ""), (str(target), "")]):
                        dialog.accept()
                        self.assertTrue(dialog.isVisible())
                        self.assertIn("仍保留", dialog.status.text())
                        dialog.accept()
                        self.assertTrue(dialog.isVisible())
                        self.assertEqual(window.applied, before)
                        self.assertEqual(pipeline_rows(dialog.project), (row,))
                        dialog.accept()
                except Exception as error:
                    errors.append(error)
                    dialog.done(QDialog.DialogCode.Rejected)

            QTimer.singleShot(0, configure)
            adopted = show_pipeline_editor(window)
            if errors:
                raise errors[0]
            self.assertTrue(adopted)
            self.assertEqual(source.read_bytes(), original_bytes)
            self.assertEqual(window.path, target)
            self.assertEqual(pipeline_rows(window.applied), (row,))
            self.assertFalse(window._unsaved_changes)

