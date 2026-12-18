"""Exercise the local dice trial with Qt and real configured die templates."""

from copy import deepcopy
from random import Random
import re
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from native_author import material_document as md
from native_author.dice_trial import DiceTrial
from native_author.material_families import edit_family
from native_author.material_profile import PROFILE_KEY
from rules_v1.domain.errors import BusinessFailure


def _package(version=md.MATERIAL_PACKAGE_VERSION, templates=()):
    package = md.empty_material_package("dice-trial")
    package["formatVersion"] = version
    for material_id, kind, points in templates:
        fields = {PROFILE_KEY: {"faceValues": points}} if points is not None else None
        result = edit_family(package, material_id, kind, fields, operation="create")
        if not result.ok:
            raise AssertionError(result.diagnostics)
        package = result.package
    return package


class DiceTrialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _open(self, package, selected_id=None, width=720, height=440):
        trial = DiceTrial(package, selected_id)
        self.addCleanup(trial.close)
        trial.resize(width, height)
        trial.show()
        self.app.processEvents()
        return trial

    def _roll(self, trial, seed="", count=1):
        trial.seed_edit.setText(seed)
        trial.count_box.setValue(count)
        QTest.mouseClick(trial.roll_button, Qt.MouseButton.LeftButton)

    def _rows(self, trial):
        return [trial.current.item(row).text() for row in range(trial.current.count())]

    def test_both_package_versions_filter_and_restore_template_results(self):
        for version in (md.MATERIAL_PACKAGE_VERSION, md.NEW_FORMAT_VERSION):
            with self.subTest(version=version):
                package = _package(version, (
                    ("resource", "resource", None), ("first", "die", [1, 1]),
                    ("second", "die", [-4, -4]),
                ))
                original = deepcopy(package)
                trial = self._open(package, "second")
                self.assertEqual(
                    [trial.die_picker.itemData(index) for index in range(trial.die_picker.count())],
                    ["first", "second"],
                )
                self.assertEqual(trial.die_picker.currentData(), "second")
                self._roll(trial, "repeat", count=2)
                rows = self._rows(trial)
                trial.die_picker.setCurrentIndex(0)
                self.assertEqual(self._rows(trial), [])
                self._roll(trial, "repeat")
                self.assertEqual(trial.total.text(), "当前合计 1 点")
                trial.die_picker.setCurrentIndex(1)
                self.assertEqual(self._rows(trial), rows)
                self.assertEqual(trial.total.text(), "当前合计 -8 点")
                self.assertEqual(package, original)

    def test_empty_invalid_and_one_face_templates_explain_disabled_state(self):
        empty = self._open(_package())
        self.assertFalse(empty.die_picker.isEnabled())
        self.assertIn("创建骰子模板", empty.face_info.text())
        self.assertFalse(empty.roll_button.isEnabled())
        self.assertFalse(empty.reroll_button.isEnabled())

        trial = self._open(_package(templates=(
            ("missing", "die", None), ("single", "die", [-1]), ("invalid", "die", [1, True]),
        )), "absent")
        for index, reason in enumerate(("尚未配置", "只有一个骰面", "骰面点数无效")):
            with self.subTest(reason=reason):
                trial.die_picker.setCurrentIndex(index)
                self.assertIn(reason, trial.face_info.text())
                self.assertFalse(trial.roll_button.isEnabled())
                self.assertFalse(trial.reroll_button.isEnabled())

        wrong_version = _package(templates=(("die", "die", [1, 2]),))
        wrong_version["formatVersion"] = "2.0.0"
        self.assertFalse(self._open(wrong_version).roll_button.isEnabled())

    def test_seeded_roll_and_targeted_reroll_keep_original_record_and_other_dice(self):
        points = (-4, 9, -4)
        trial = self._open(_package(templates=(("odd", "die", list(points)),)), width=350)
        emitted = []
        trial.rolled.connect(emitted.append)
        seed = "aliases"
        rng = Random(seed)
        first = [rng.randint(1, len(points)) for _ in range(6)]
        self.assertTrue({1, 3}.issubset(first))
        next_face = rng.randint(1, len(points))
        self._roll(trial, seed, count=6)
        self.assertEqual(
            self._rows(trial),
            [f"骰子 {die} · 第 {face} 面 · {points[face - 1]} 点"
             for die, face in enumerate(first, start=1)],
        )
        original_rows = self._rows(trial)
        original_history = trial.history.toPlainText()
        self.assertFalse(trial.reroll_button.isEnabled())

        target = next(row for row, face in enumerate(first) if face != next_face)
        trial.current.setFocus()
        QTest.keyClick(trial.current, Qt.Key.Key_Home)
        for _ in range(target):
            QTest.keyClick(trial.current, Qt.Key.Key_Down)
        self.assertEqual(trial.current.currentRow(), target)
        QTest.mouseClick(trial.reroll_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self._rows(trial)[target],
                         f"骰子 {target + 1} · 第 {next_face} 面 · {points[next_face - 1]} 点")
        other_rows = [row for row in range(len(first)) if row != target]
        self.assertEqual([self._rows(trial)[row] for row in other_rows],
                         [original_rows[row] for row in other_rows])
        self.assertTrue(trial.history.toPlainText().startswith(original_history + "\n"))
        self.assertIn(f"重掷骰子 {target + 1}（初投记录 1）", trial.history.toPlainText())

        total = sum(points[face - 1] for face in first)
        self.assertEqual(emitted, [total, total - points[first[target] - 1] + points[next_face - 1]])
        self.assertEqual(trial.width(), 350)

    def test_blank_seed_is_recorded_and_replays_the_complete_sequence(self):
        package = _package(templates=(("die", "die", [1, 2, 3, 4, 5, 6]),))
        first = self._open(package)
        second = self._open(package)
        self._roll(first, count=3)
        seed = re.search(r"编号 ([0-9]+)", first.history.toPlainText()).group(1)
        self._roll(second, seed, count=3)
        for trial in (first, second):
            trial.current.setCurrentRow(1)
            QTest.mouseClick(trial.reroll_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self._rows(first), self._rows(second))
        self.assertEqual(first.history.toPlainText(), second.history.toPlainText())

    def test_failure_preserves_history_and_rng_then_recovers(self):
        package = _package(templates=(("die", "die", [-1, 2, 7, 8]),))
        trial = self._open(package)
        control = self._open(package)
        emitted = []
        trial.rolled.connect(emitted.append)
        for widget in (trial, control):
            self._roll(widget, "keep", count=3)
            widget.current.setCurrentRow(0)
        original_rows = self._rows(trial)
        original_history = trial.history.toPlainText()

        def fail_after_draw(rng, **options):
            rng.randint(1, options["faces"])
            raise BusinessFailure("BUSINESS-001", "模拟错误")

        with patch("native_author.dice_trial.roll_many", side_effect=fail_after_draw):
            QTest.mouseClick(trial.roll_button, Qt.MouseButton.LeftButton)
            self.assertIn("投掷失败", trial.error.text())
            QTest.mouseClick(trial.reroll_button, Qt.MouseButton.LeftButton)
            self.assertIn("重掷失败", trial.error.text())
        self.assertEqual(self._rows(trial), original_rows)
        self.assertEqual(trial.history.toPlainText(), original_history)
        self.assertEqual(len(emitted), 1)

        for widget in (trial, control):
            QTest.mouseClick(widget.reroll_button, Qt.MouseButton.LeftButton)
        self.assertEqual(trial.history.toPlainText(), control.history.toPlainText())
        self.assertFalse(trial.error.isVisible())
        self.assertEqual(len(emitted), 2)

    def test_signal_preserves_totals_beyond_32_bits(self):
        max_point = md.SAFE_INTEGER
        trial = self._open(_package(templates=(("large", "die", [max_point, max_point]),)))
        emitted = []
        trial.rolled.connect(emitted.append)
        self._roll(trial, "large", count=20)
        self.assertEqual(emitted, [20 * max_point])
        self.assertIs(type(emitted[0]), int)


if __name__ == "__main__":
    unittest.main()
