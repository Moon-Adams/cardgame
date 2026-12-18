"""M039: eight legacy documents enter native authoring without conversion."""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from native_author import legacy_samples as samples, rules_assembly as ra, rules_document as rd


EXPECTED = (
    ("demo-method", "0.2.0", "q1", "always", ("main", "s1", "s2")),
    ("demo-input", "0.2.0", "q1", "less", ("main", "s1", "s2")),
    ("demo-capacity-multi", "0.2.0", "q1", "always", ("main", "s1", "s2")),
    ("demo-query-multi", "0.2.0", "qB", "cmp", ("main", "s2", "s3")),
    ("demo-flow-multi", "0.2.0", "qB", "cmp", ("flowB", "b1", "b2")),
    ("demo-collection", "0.2.0", "q1", "equal", ("main", "s1", "s2")),
    ("demo-collection-aggregate", "0.2.0", "q1", "cmp", ("main", "s1", "s2")),
    ("demo-consecutive-numeric", "0.2.1", "q1", "seq", ("main", "s1", "s2")),
)


class LegacySampleTests(unittest.TestCase):
    def test_author_structure_and_real_assembly(self):
        self.assertEqual(tuple(item.package_id for item in samples.SAMPLES),
                         tuple(row[0] for row in EXPECTED))
        for package_id, version, query_id, condition, expected_exit in EXPECTED:
            with self.subTest(sample=package_id):
                project = samples.load_sample(package_id)
                document = project["document"]
                self.assertEqual(project["formatVersion"], "1.0.0")
                self.assertEqual(project["materialImports"], [])
                self.assertEqual(document["packageId"], package_id)
                self.assertEqual(document["schemaVersion"], version)
                self.assertEqual(document["semanticVersion"], version)
                self.assertEqual(document["revision"], 1)
                graph = next(query["expression"] for query in document["queries"]
                             if query["id"] == query_id)
                exit_rule = graph["exits"][0]
                self.assertEqual(exit_rule["condition"], condition)
                self.assertEqual(tuple(exit_rule[key] for key in ("flow", "state", "target")),
                                 expected_exit)
                assembled = ra.assemble_project(project, include_dependencies=True)
                self.assertTrue(assembled.ok, assembled.diagnostics)

    def test_save_and_reopen_create_independent_copies(self):
        with TemporaryDirectory() as directory:
            for package_id, *_ in EXPECTED:
                with self.subTest(sample=package_id):
                    original = samples.load_sample(package_id)
                    modified = samples.load_sample(package_id)
                    modified["document"]["packageId"] = "copy-" + package_id
                    target = Path(directory) / f"{package_id} 副本.json"
                    saved = rd.save_rules_project(modified, target)
                    self.assertTrue(saved.ok, saved.diagnostics)
                    reopened = rd.read_rules_project(target.read_text(encoding="utf-8"))
                    self.assertTrue(reopened.ok, reopened.diagnostics)
                    self.assertEqual(reopened.package, modified)
                    self.assertEqual(samples.load_sample(package_id), original)

    def test_rejects_unknown_missing_corrupt_and_swapped_samples(self):
        with self.assertRaisesRegex(ValueError, "没有旧网页示例"):
            samples.load_sample("../demo-method")
        swapped = samples.load_sample("demo-input")
        with TemporaryDirectory() as directory:
            fixture_dir = Path(directory)
            path = fixture_dir / "demo-method.json"
            with patch.object(samples, "_SAMPLE_DIR", fixture_dir):
                with self.assertRaisesRegex(ValueError, "方法示例.*无法读取"):
                    samples.load_sample("demo-method")
                path.write_text("{broken", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "方法示例.*未通过工程校验"):
                    samples.load_sample("demo-method")
                path.write_text(json.dumps(swapped), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "工程身份或规则版本"):
                    samples.load_sample("demo-method")


class LegacySampleDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def choose(self, row, *, accept):
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QComboBox, QDialogButtonBox, QLabel, QWidget

        parent = QWidget()
        parent.show()
        self.addCleanup(parent.close)
        seen = []

        def author_action():
            dialog = self.application.activeModalWidget()
            try:
                picker = dialog.findChild(QComboBox)
                picker.setCurrentIndex(row)
                descriptions = tuple(label.text() for label in dialog.findChildren(QLabel))
                seen.append((picker.count(), picker.currentText(), descriptions))
                if accept:
                    buttons = dialog.findChild(QDialogButtonBox)
                    buttons.button(QDialogButtonBox.StandardButton.Ok).click()
                else:
                    QTest.keyClick(dialog, Qt.Key.Key_Escape)
            except Exception as error:
                seen.append(error)
                if dialog is not None:
                    dialog.reject()

        QTimer.singleShot(0, author_action)
        candidate = samples.choose_sample(parent)
        if seen and isinstance(seen[0], Exception):
            raise seen[0]
        self.assertEqual(len(seen), 1)
        count, label, descriptions = seen[0]
        self.assertEqual(count, 8)
        self.assertEqual(label, samples.SAMPLES[row].label)
        self.assertIn(samples.SAMPLES[row].run_note, " ".join(descriptions))
        return candidate

    def test_real_dialog_selects_numeric_sample(self):
        selected = self.choose(7, accept=True)
        self.assertEqual(selected, samples.load_sample("demo-consecutive-numeric"))

    def test_escape_and_read_failure_do_not_return_candidates(self):
        from PySide6.QtWidgets import QMessageBox
        self.assertIsNone(self.choose(0, accept=False))
        with patch.object(samples, "load_sample", side_effect=ValueError("校验失败")):
            with patch.object(QMessageBox, "warning") as warning:
                self.assertIsNone(self.choose(0, accept=True))
        self.assertEqual(warning.call_args.args[1:], ("示例无法载入", "校验失败"))

