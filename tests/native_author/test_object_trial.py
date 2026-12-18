"""Local operation checks with the real domain state and the author widgets."""
import copy
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from python.native_author.object_trial import ObjectTrial
from python.native_author.trial_state import TrialState
from .test_material_library import mixed


class TrialOperationTests(unittest.TestCase):
    def test_facility_levels_and_flag_positions(self):
        s = TrialState()
        s.site("port", "Inn", "facility", "建造", 3)
        self.assertEqual(s.count("port", "Inn", "facility"), 3)
        s.site("port", "Inn", "facility", "升级")
        self.assertEqual(s.count("port", "Inn", "facility"), 4)
        s.site("port", "Inn", "facility", "回收")
        self.assertEqual(s.count("port", "Inn", "facility"), 0)
        s.site("port", "A", "flag", "放置")
        s.site("port", "A:B", "flag", "放置")
        s.site("camp", "A", "flag", "放置")
        s.site("port", "A", "flag", "收回")
        self.assertEqual(s.count("camp", "A", "flag"), 1)
        self.assertEqual(s.count("port", "A:B", "flag"), 1)
        before = s.state
        with self.assertRaises(ValueError):
            s.site("port", "A", "flag", "收回")
        self.assertIs(s.state, before)

    def test_amount_and_insufficient_funds(self):
        for mode in ("balance", "inventory", "token"):
            s = TrialState()
            s.quantity("p1", "coin", mode, 3)
            s.quantity("p1", "coin", mode, -2)
            self.assertEqual(s.count("p1", "coin", mode), 1)
            before = s.state
            with self.assertRaises(ValueError):
                s.quantity("p1", "coin", mode, -2)
            self.assertIs(s.state, before)
            self.assertEqual(s.count("p2", "coin", mode), 0)

    def test_marks_do_not_cross_players(self):
        s = TrialState()
        for player in ("p1", "p2"):
            s.mark(player, "shield", "授予", 2)
        s.mark("p1", "shield", "使用一次")
        with self.assertRaises(ValueError):
            s.mark("p1", "shield", "授予", 4)
        self.assertEqual(s.uses["p1", "shield"], 1)
        s.mark("p1", "shield", "使用一次")
        self.assertFalse(s.marks.has("p1", "shield"))
        self.assertEqual(s.uses["p2", "shield"], 2)
        with self.assertRaises(ValueError):
            s.mark("p1", "shield", "使用一次")
        s.mark("p2", "shield", "移除")
        self.assertFalse(s.marks.has("p2", "shield"))

    def test_user_actions(self):
        app = QApplication.instance() or QApplication([])
        package = mixed()
        for material in package["materials"]:
            material["body"]["x-author-profile"] = {
                "营地旗": {"sitePurpose": "flag"},
                "保护": {"attachmentKinds": ["pawn", "player"], "defaultUses": 2},
            }.get(material["id"], {})
        before = copy.deepcopy(package)
        panel = ObjectTrial(package, "保护")
        self.addCleanup(panel.deleteLater)
        panel.show()
        app.processEvents()
        self.assertEqual(panel.target.count(), 3)
        for i in (0, 1, 1):
            panel.buttons[i].click()
        self.assertEqual(panel.status.text(), "未授予")
        panel.item.setCurrentIndex(panel.item.findData("营地旗"))
        self.assertEqual(panel.target.count(), 3)
        panel.buttons[0].click()
        self.assertIn("1 件", panel.status.text())
        panel.item.setCurrentIndex(panel.item.findData("金币"))
        panel.amount.setValue(7)
        panel.buttons[0].click()
        self.assertIn("7", panel.status.text())
        self.assertEqual(panel.log.count(), 5)
        self.assertEqual(package, before)
        panel.close()
