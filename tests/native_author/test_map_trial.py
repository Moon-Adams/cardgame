"""Focused offscreen checks for the author-only map trial."""

from __future__ import annotations

from copy import deepcopy
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton, QSpinBox, QTabWidget

from native_author import material_document as md
from native_author import material_maps, material_pawns
from native_author import map_trial
from native_author.material_profile import PROFILE_KEY
from rules_v1.domain.errors import BusinessFailure


def _package(route_type="loop", version=md.MATERIAL_PACKAGE_VERSION, locations=None):
    package = md.empty_material_package("trial-test")
    package["formatVersion"] = version
    if locations is None:
        locations = ["A", "B", "C"]
    added = material_maps.edit_map(package, "board", locations, "create")
    assert added.ok, added.diagnostics
    package = added.package
    if route_type is not None:
        md.find_material(package, "board")["body"][PROFILE_KEY] = {"routeType": route_type}
    for pawn, steps in (("red", 4), ("blue", 1)):
        added = material_pawns.edit_pawn(package, pawn, operation="create")
        assert added.ok, added.diagnostics
        package = added.package
        md.find_material(package, pawn)["body"][PROFILE_KEY] = {"moveSteps": steps}
    return package


class MapTrialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _open(self, package, selected_id=None):
        tabs = QTabWidget()
        self.addCleanup(tabs.close)
        widget = map_trial.MapTrial(package, selected_id, parent=tabs)
        tabs.addTab(widget, "地图试走")
        tabs.resize(720, 440)
        tabs.show()
        self.app.processEvents()
        return widget

    def _get(self, widget, kind, suffix):
        child = widget.findChild(kind, f"trial{suffix}")
        self.assertIsNotNone(child)
        return child

    def _label(self, widget, suffix):
        return self._get(widget, QLabel, suffix).text()

    def _click(self, widget, suffix):
        QTest.mouseClick(self._get(widget, QPushButton, suffix), Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def _select(self, widget, suffix, data):
        combo = self._get(widget, QComboBox, suffix)
        index = combo.findData(data)
        self.assertGreaterEqual(index, 0)
        combo.setCurrentIndex(index)

    def test_ring_wrap_and_repeat_visit_using_real_kernel_for_each_step(self):
        for version in (md.MATERIAL_PACKAGE_VERSION, md.NEW_FORMAT_VERSION):
            with self.subTest(version=version):
                package = _package(version=version)
                original = deepcopy(package)
                widget = self._open(package, "red")
                self.assertEqual(self._get(widget, QComboBox, "Pawn").currentData(), "red")
                self.assertEqual(self._get(widget, QSpinBox, "Steps").value(), 4)
                self._select(widget, "Start", "C")
                with (patch.object(map_trial, "begin_move", wraps=map_trial.begin_move) as begin,
                      patch.object(map_trial, "advance", wraps=map_trial.advance) as advance,
                      patch.object(map_trial, "is_complete", wraps=map_trial.is_complete) as sealed):
                    self._click(widget, "Step")
                    self.assertIn("当前位置  A", self._label(widget, "Progress"))
                    self.assertIn("剩余  3 步", self._label(widget, "Progress"))
                    self.assertFalse(self._get(widget, QSpinBox, "Steps").isEnabled())
                    self._click(widget, "Finish")
                self.assertEqual([call.args[3] for call in begin.call_args_list], ["A", "B", "C", "A"])
                self.assertEqual(advance.call_count, 4)
                self.assertEqual(len({call.args[6] for call in begin.call_args_list}), 4)
                self.assertEqual(sealed.call_count, 4)
                self.assertTrue(all(call.args[1].sealed for call in sealed.call_args_list))
                self.assertIn("当前位置  A", self._label(widget, "Progress"))
                self.assertIn("已走  4 步   剩余  0 步", self._label(widget, "Progress"))
                self.assertIn("A → B → C → A", self._label(widget, "History"))
                self.assertEqual(package, original)

    def test_line_boundary_rejects_the_entire_route_then_allows_retry(self):
        widget = self._open(_package(route_type=None))
        self._select(widget, "Start", "B")
        with patch.object(map_trial, "advance", wraps=map_trial.advance) as advance:
            self._click(widget, "Step")
        advance.assert_not_called()
        self.assertIn("当前位置  B", self._label(widget, "Progress"))
        self.assertIn("已走  0 步", self._label(widget, "Progress"))
        self.assertIn("剩余地点不足", self._label(widget, "Message"))
        self._get(widget, QSpinBox, "Steps").setValue(1)
        self._select(widget, "Direction", "prev")
        step = self._get(widget, QPushButton, "Step")
        step.setFocus()
        QTest.keyClick(step, Qt.Key.Key_Space)
        self.assertIn("当前位置  A", self._label(widget, "Progress"))
        self._click(widget, "Reset")
        self.assertIn("当前位置  B", self._label(widget, "Progress"))
        self.assertEqual(self._label(widget, "History"), "")

    def test_pawn_switch_retains_position_and_unfinished_progress(self):
        widget = self._open(_package(), "blue")
        self.assertEqual(self._get(widget, QComboBox, "Pawn").currentData(), "blue")
        self._select(widget, "Pawn", "red")
        self._click(widget, "Step")
        self._select(widget, "Pawn", "blue")
        self.assertIn("当前位置  A", self._label(widget, "Progress"))
        self._select(widget, "Start", "C")
        self._select(widget, "Direction", "prev")
        self._click(widget, "Finish")
        self.assertIn("当前位置  B", self._label(widget, "Progress"))
        self._select(widget, "Pawn", "red")
        self.assertIn("当前位置  B", self._label(widget, "Progress"))
        self.assertIn("已走  1 步   剩余  3 步", self._label(widget, "Progress"))
        self._click(widget, "Reset")
        self.assertIn("当前位置  A", self._label(widget, "Progress"))
        self._select(widget, "Pawn", "blue")
        self.assertIn("当前位置  B", self._label(widget, "Progress"))
        self.assertIn("已走  1 步   剩余  0 步", self._label(widget, "Progress"))

    def test_roll_is_optional_input_and_leaves_location_unchanged(self):
        widget = self._open(_package())
        steps = self._get(widget, QSpinBox, "Steps")
        widget.set_roll(0)
        self.assertIn("正整数", self._label(widget, "Message"))
        widget.set_roll(map_trial.MAX_STEPS + 1)
        self.assertIn("上限", self._label(widget, "Message"))
        self.assertEqual(steps.value(), 4)
        widget.set_roll(6)
        self.assertEqual(steps.value(), 6)
        self.assertIn("当前位置  A", self._label(widget, "Progress"))
        self._click(widget, "Step")
        widget.set_roll(2)
        self.assertEqual(steps.value(), 6)
        self.assertIn("剩余  5 步", self._label(widget, "Progress"))
        self.assertIn("先复位", self._label(widget, "Message"))

    def test_oversized_template_default_requires_manual_input(self):
        package = _package()
        md.find_material(package, "red")["body"][PROFILE_KEY]["moveSteps"] = map_trial.MAX_STEPS + 1
        widget = self._open(package)
        self.assertEqual(self._get(widget, QSpinBox, "Steps").value(), 0)
        self.assertFalse(self._get(widget, QPushButton, "Step").isEnabled())
        self.assertIn("默认步数超出试走范围", self._label(widget, "Message"))
        widget.set_roll(3)
        self._click(widget, "Finish")
        self.assertIn("已走  3 步", self._label(widget, "Progress"))
        widget.set_roll(3)
        self.assertIn("已走  0 步   剩余  3 步", self._label(widget, "Progress"))
        self.assertIn("当前位置  A", self._label(widget, "Progress"))

    def test_failed_kernel_step_does_not_publish_partially_finished_batch(self):
        widget = self._open(_package())
        real_advance = map_trial.advance

        def fail_second_step(state, progress, work):
            if progress.route == ("B", "C"):
                raise BusinessFailure("BUSINESS-001", "test failure")
            return real_advance(state, progress, work)

        with patch.object(map_trial, "advance", side_effect=fail_second_step):
            self._click(widget, "Finish")
        self.assertIn("位置和进度已保留", self._label(widget, "Message"))
        self.assertIn("当前位置  A", self._label(widget, "Progress"))
        self.assertIn("已走  0 步", self._label(widget, "Progress"))
        self._click(widget, "Finish")
        self.assertIn("已走  4 步", self._label(widget, "Progress"))

    def test_missing_or_single_location_leaves_controls_disabled(self):
        empty = md.empty_material_package("empty")
        one = _package(locations=["A"])
        no_pawn = deepcopy(one)
        no_pawn["materials"] = no_pawn["materials"][:1]
        invalid = deepcopy(one)
        md.find_material(invalid, "board")["body"]["map"]["locations"] = ["A", "A"]
        for package, expected in (
            (empty, "新建地图"), (no_pawn, "新建棋子"),
            (one, "再试走"), (invalid, "不重复"),
        ):
            with self.subTest(expected=expected):
                widget = self._open(package)
                self.assertFalse(self._get(widget, QPushButton, "Step").isEnabled())
                self.assertFalse(self._get(widget, QPushButton, "Finish").isEnabled())
                self.assertIn(expected, self._label(widget, "Message"))


if __name__ == "__main__":
    unittest.main()
