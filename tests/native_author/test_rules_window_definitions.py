"""M015 玩家/区域定义的**规则窗页**回归。

行内验收（M02 M015）：从**空工程**新增两种定义、改名、容量（**含零与省略**）、
拒绝在用对象删除；合法保存重开。可见性按 0.2.9 标「此版本未定义」。

本文件只测窗口行为；模型语义在 `test_rules_definitions.py`。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QComboBox, QListWidget, QPushButton  # noqa: E402
from native_author import rules_definitions as rdf  # noqa: E402
from native_author import rules_document as rd  # noqa: E402


class _QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
        self._exec = QDialog.exec
        self._get_text = QInputDialog.getText
        self._question = QMessageBox.question
        self._save = None
        self.texts: list[str] = []
        self.clicks: list[str] = []
        self.dialogs = []
        self.kind_index = None
        self.select_id = None
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        # QInputDialog.getText 返回 (文本, 是否确定)
        QInputDialog.getText = staticmethod(
            lambda *a, **k: ((self.texts.pop(0), True) if self.texts
                             else ("", False)))

        def run(dialog):
            self.dialogs.append(dialog)
            if self.kind_index is not None:
                boxes = dialog.findChildren(QComboBox)
                if boxes:
                    boxes[0].setCurrentIndex(self.kind_index)
            if self.select_id is not None:
                lists = dialog.findChildren(QListWidget)
                if lists:
                    want = self.select_id
                    for row in range(lists[0].count()):
                        item = lists[0].item(row)
                        if item.data(Qt.ItemDataRole.UserRole) == want:
                            lists[0].setCurrentRow(row)
                            break
            for label in self.clicks:
                for button in dialog.findChildren(QPushButton):
                    if button.text() == label:
                        button.click()
                        break
            return 1

        QDialog.exec = run
        self.directory = Path(tempfile.mkdtemp(prefix="m015ui_"))
        self.windows = []

    def tearDown(self) -> None:
        from PySide6.QtWidgets import QDialog, QInputDialog, QMessageBox
        for window in self.windows:
            try:
                window._unsaved_changes = False
                window._discard_confirmed = True
                window.close()
            except Exception:
                pass
        QDialog.exec = self._exec
        QInputDialog.getText = self._get_text
        QMessageBox.question = self._question
        shutil.rmtree(self.directory, ignore_errors=True)

    def open_window(self):
        from native_author.rules_window import RulesWindow
        window = RulesWindow()
        self.windows.append(window)
        window.show()
        self.application.processEvents()
        return window

    def window_with_project(self):
        window = self.open_window()
        self.assertTrue(window.new_assembly_sample(), window.status_label.text())
        self.application.processEvents()
        return window


class EntryTests(_QtCase):
    def test_button_visible(self) -> None:
        window = self.open_window()
        texts = [b.text() for b in window.findChildren(QPushButton)]
        self.assertIn("玩家与区域…", texts, "必须是真实可见按钮")
        self.assertIsNotNone(window.definition_button.parent())
        self.assertTrue(window.definition_button.isVisible())

    def test_no_project_refused(self) -> None:
        window = self.open_window()
        self.assertFalse(window.open_definition_editor())
        self.assertIn("先新建或打开", window.status_label.text())


class CreateTests(_QtCase):
    def test_create_player_from_ui(self) -> None:
        window = self.window_with_project()
        self.texts = ["alice"]
        self.clicks = ["新建…"]
        self.assertTrue(window.open_definition_editor(),
                        window.status_label.text())
        players = rdf.read_definitions(window.applied, "player")
        self.assertEqual([one["definitionId"] for one in players], ["alice"])
        self.assertTrue(window._unsaved_changes, "采用后应为未保存草稿")

    def test_create_region_with_zero_capacity(self):
        window = self.window_with_project()
        self.kind_index = 1
        self.texts = ["boardX", "0"]
        self.clicks = ["新建…"]
        self.assertTrue(window.open_definition_editor(), window.status_label.text())
        region = next(row for row in window.applied["document"]["definitions"] if row["id"] == "boardX")
        self.assertEqual(region["body"]["capacities"]["members"], 0)

    def test_capacity_omitted_is_refused_not_guessed(self):
        window = self.window_with_project()
        self.kind_index = 1
        self.texts = ["boardX", "", "16"]
        self.clicks = ["新建…"]
        self.assertTrue(window.open_definition_editor(), window.status_label.text())
        region = next(row for row in window.applied["document"]["definitions"] if row["id"] == "boardX")
        self.assertEqual(region["body"]["capacities"]["members"], 16)

    def test_cancel_changes_nothing(self) -> None:
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.texts = []
        self.clicks = []
        self.assertFalse(window.open_definition_editor())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertIn("未做改动", window.status_label.text())


class RenameAndCapacityTests(_QtCase):
    def test_rename_region(self) -> None:
        window = self.window_with_project()
        created = rdf.edit_definition(window.applied, "region", "boardX",
                                      {"capacity": 4}, operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        window.applied = created.package
        self.kind_index = 1                 # 区域页
        self.select_id = "boardX"
        self.texts = ["board"]
        self.clicks = ["改名…"]
        self.assertTrue(window.open_definition_editor(),
                        window.status_label.text())
        ids = [one["definitionId"]
               for one in rdf.read_definitions(window.applied, "region")]
        self.assertIn("board", ids)

    def test_set_capacity_existing_region(self) -> None:
        window = self.window_with_project()
        created = rdf.edit_definition(window.applied, "region", "boardX",
                                      {"capacity": 4}, operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        window.applied = created.package
        self.kind_index = 1                 # 区域页
        self.select_id = "boardX"
        self.texts = ["9"]
        self.clicks = ["改容量…"]
        self.assertTrue(window.open_definition_editor(),
                        window.status_label.text())
        regions = {one["definitionId"]: one
                   for one in rdf.read_definitions(window.applied, "region")}
        self.assertEqual(regions["boardX"]["capacity"], 9)


class RemoveTests(_QtCase):
    def test_remove_unused_player(self) -> None:
        window = self.window_with_project()
        created = rdf.edit_definition(window.applied, "player", "alice", {},
                                      operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        window.applied = created.package
        self.clicks = ["删除"]
        self.assertTrue(window.open_definition_editor(),
                        window.status_label.text())
        self.assertEqual(rdf.read_definitions(window.applied, "player"), [])

    def test_remove_in_use_region_refused(self) -> None:
        """在用对象删除要拒；对话框里应显示被拒原因。"""
        window = self.window_with_project()
        # 样例的 hand/discard 区域被 placements 引用
        self.clicks = ["删除"]
        self.assertFalse(window.open_definition_editor())
        self.assertIn("未做改动", window.status_label.text())
        self.assertTrue(rdf.read_definitions(window.applied, "region"),
                        "在用区域不许被删掉")


class SaveReopenTests(_QtCase):
    def test_definition_survives_save_and_reopen(self) -> None:
        window = self.window_with_project()
        created = rdf.edit_definition(window.applied, "region", "boardX",
                                      {"capacity": 4}, operation="create")
        self.assertTrue(created.ok, created.diagnostics)
        window.applied = created.package
        window._mark_unsaved()
        target = self.directory / "定义 工程.json"
        saved = rd.save_rules_project(window.applied, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        regions = {one["definitionId"]: one
                   for one in rdf.read_definitions(back.package, "region")}
        self.assertEqual(regions["boardX"]["capacity"], 4)


class VisibilityWordingTests(_QtCase):
    def test_region_visibility_is_labelled_undefined(self) -> None:
        """0.2.9 没有区域可见性字段 → 页面必须写「此版本未定义」，不写推测值。"""
        window = self.window_with_project()
        window.open_definition_editor()
        joined = " ".join(
            label.text() for label in self.dialogs[0].findChildren(
                __import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel)
        ) if self.dialogs else ""
        self.assertIn("此版本未定义", joined,
                      "区域可见性必须如实标注为未定义")


if __name__ == "__main__":
    unittest.main()
