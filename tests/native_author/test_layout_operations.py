"""M030 空白布局、删除及作者预览缩放的工作台操作。"""
from __future__ import annotations

import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.native_author.test_layout_window import Fixture, base_project, lm

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from native_author.layout_canvas import WIDGET_SIZE_LIMIT


def click(button):
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


class LayoutOperationsTests(Fixture):
    def respond_to_remove(self, window, answer):
        responses = []

        def answer_dialog():
            dialog = self.application.activeModalWidget()
            if isinstance(dialog, QMessageBox):
                responses.append(dialog.text())
                click(dialog.button(answer))

        QTimer.singleShot(0, answer_dialog)
        click(window.remove_button)
        self.assertEqual(len(responses), 1)
        self.assertIn("fg", responses[0])

    def test_create_blank_canvas_and_save_reopen(self):
        original = base_project()
        original["document"].pop("presentation")
        window = self.make(original)
        window.show()
        self.assertEqual(window.project, original)
        self.assertTrue(window.create_canvas_button.isEnabled())
        click(window.create_canvas_button)
        expected = {"canvas": {"width": 960, "height": 640}, "elements": []}
        self.assertEqual(window.project["document"]["presentation"], expected)
        self.assertTrue(window.changed)
        self.assertFalse(window.create_canvas_button.isEnabled())
        self.assertFalse(window.create_canvas())
        self.assertEqual(window.project["document"]["presentation"], expected)
        with TemporaryDirectory() as directory:
            self.assertTrue(window.save_reopen(str(Path(directory) / "blank.json")),
                            window.hint.text())
        self.assertEqual(window.project["document"]["presentation"], expected)
        self.assertNotIn("presentation", original["document"])

    def test_remove_confirmation_cancel_and_save_reopen(self):
        original = base_project()
        presentation = original["document"]["presentation"]
        presentation["actorVisibility"] = [
            {"elementId": "fg", "actors": ["p1"]},
            {"elementId": "bg", "actors": ["p2"]},
        ]
        expected = copy.deepcopy(original)
        current = expected["document"]["presentation"]
        current["elements"] = [item for item in current["elements"] if item["id"] != "fg"]
        current["actorVisibility"].pop(0)
        window = self.make(original)
        window.show()
        self.select(window, "fg")
        window.canvas_width_box.setText("待改")
        self.respond_to_remove(window, QMessageBox.StandardButton.Cancel)
        self.assertEqual(window.project, original)
        self.assertFalse(window.changed)
        self.assertEqual(window.canvas_width_box.text(), "待改")
        window.canvas.begin_drag("fg", (10, 10))
        window.canvas.drag_to((30, 30))
        self.respond_to_remove(window, QMessageBox.StandardButton.Yes)
        self.assertIsNone(window.canvas.finish_drag())
        self.assertEqual(window.project, expected)
        self.assertTrue(window.changed)
        self.assertEqual(window.fields.element_id(), "bg")
        self.assertEqual(window.canvas_width_box.text(), "待改")
        window.reject()
        self.assertEqual(window.project, original)
        self.assertFalse(window.changed)

        window = self.make(original)
        window.show()
        self.select(window, "fg")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            click(window.remove_button)
        with TemporaryDirectory() as directory:
            self.assertTrue(window.save_reopen(str(Path(directory) / "deleted.json")),
                            window.hint.text())
        self.assertEqual(window.project, expected)

    def test_remove_last_element_and_refuse_unresolved_bindings(self):
        original = base_project()
        for key in ("objectBindings", "resultBindings"):
            with self.subTest(key=key):
                candidate = copy.deepcopy(original)
                candidate["document"]["presentation"][key] = [{}]
                result = lm.edit_element(candidate, "bg", "remove")
                self.assertFalse(result.ok)
                self.assertIn(key, result.diagnostics[0]["message"])
                self.assertEqual(result.package, candidate)

        original = lm.edit_element(original, "bg", "remove").package
        original["document"]["presentation"]["actorVisibility"] = [
            {"elementId": "fg", "actors": ["p1"]},
        ]
        window = self.make(original)
        window.show()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            click(window.remove_button)
        self.assertEqual(window.project["document"]["presentation"], {
            "canvas": original["document"]["presentation"]["canvas"], "elements": [],
        })
        self.assertFalse(window.remove_button.isEnabled())
        self.assertFalse(window.tabs.isEnabled())
        self.assertIsNone(window.canvas.selected_id())

    def test_zoom_shortcut_scroll_extent_and_upper_bound(self):
        original = base_project()
        window = self.make(original)
        window.resize(760, 540)
        window.show()
        self.application.processEvents()
        self.assertLessEqual(window.minimumSizeHint().width(), 1024)
        self.assertLessEqual(window.minimumSizeHint().height(), 576)
        size = lm.canvas_size(original)
        for index, scale in ((0, 0.5), (1, 1.0), (2, 1.5), (3, 2.0), (0, 0.5)):
            with self.subTest(scale=scale):
                window.zoom_box.setFocus()
                QTest.keyClick(window.zoom_box, Qt.Key.Key_Home)
                for _ in range(index):
                    QTest.keyClick(window.zoom_box, Qt.Key.Key_Down)
                self.application.processEvents()
                self.assertEqual(window.canvas.scale(), scale)
                self.assertEqual(window.canvas.width(), int(size["width"] * scale))
                self.assertEqual(window.canvas.height(), int(size["height"] * scale))
        self.assertEqual(window.project, original)
        self.assertFalse(window.changed)

        larger = lm.edit_canvas_size(original, WIDGET_SIZE_LIMIT // 2 + 1, 250)
        self.assertTrue(larger.ok, larger.diagnostics)
        window = self.make(larger.package)
        window.zoom_box.setCurrentIndex(window.zoom_box.findData(2.0))
        self.assertEqual(window.zoom_box.currentText(), "100%")
        self.assertEqual(window.canvas.scale(), 1.0)
        self.assertIn("被拒", window.hint.text())
        self.assertFalse(window.changed)
        self.assertEqual(window.project, larger.package)

