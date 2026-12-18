"""Exercise the real host using a clean welcome screen and a disposable file."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog
from python.native_author import material_window
from python.native_author.material_trial import MaterialTrial


class TrialIntegrationTests(unittest.TestCase):
    def test_open_return_then_copy(self):
        app = QApplication.instance() or QApplication([])
        example = Path(material_window.__file__).parent / "examples" / "island-trial.json"
        original = example.read_bytes()
        w = material_window.MaterialWindow()
        w.show()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        self.assertTrue(w.trial_action.isVisible())
        received = []

        def exercise():
            d = app.activeModalWidget()
            if not isinstance(d, MaterialTrial):
                if d:
                    d.reject()
                return
            d.dice.seed_edit.setText("618")
            d.dice.count_box.setValue(2)
            d.dice.roll_button.click()
            d.dice.current.setCurrentRow(1)
            d.dice.reroll_button.click()
            d.walk.click()
            d.board._finish.click()
            received.append((d.total, d.board._run.moved, d.tabs.currentIndex()))
            d.board._pawn.setCurrentIndex(1)
            d.walk.click()
            received.append((d.board._steps.value(), d.board._run.moved, d.tabs.currentIndex()))
            if len(received) == 2:
                d.reject()
            else:
                d.copy_button.click()

        for attempt in (1, 2):
            QTimer.singleShot(10, exercise)
            w.trial_action.trigger()
            self.assertEqual(received, [(5, 5, 1), (5, 0, 1)] * attempt)
            if attempt == 1:
                self.assertIsNone(w.applied)
                self.assertFalse(w._unsaved_changes)
        self.assertEqual(w.current_material_id, "行进骰")
        self.assertIsNone(w.path)
        self.assertTrue(w._unsaved_changes)
        with TemporaryDirectory() as temp:
            copy = Path(temp) / "copy.json"
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(copy), "")):
                w.save_button.click()
            self.assertTrue(copy.is_file())
            reopened = material_window.MaterialWindow(str(copy))
            self.addCleanup(reopened.deleteLater)
            self.assertEqual(reopened.applied, w.applied)
            self.assertEqual(original, example.read_bytes())
            self.assertEqual(reopened.applied["materials"], w.applied["materials"])
