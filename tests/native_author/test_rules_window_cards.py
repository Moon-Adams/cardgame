"""M017 卡实例/覆盖的**规则窗页**回归。

行内验收：**同模板登记两牌，一张改值不影响另一张**；
**继承、显式空集合及适用的 null 往返可区分**；取消或非法输入保原值。

模型语义在 `test_rules_cards.py`；本文件只测窗口行为。
"""
from __future__ import annotations

import json
import re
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
from PySide6.QtWidgets import QListWidget, QPushButton  # noqa: E402
from native_author import material_document as md  # noqa: E402
from native_author import rules_assembly as ra  # noqa: E402
from native_author import rules_cards as rc  # noqa: E402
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
        self._get_item = QInputDialog.getItem
        self._question = QMessageBox.question
        self.texts: list[str] = []
        self.items: list[str] = []
        self.clicks: list[str] = []
        self.select_id = None
        self.dialogs = []
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Discard)
        QInputDialog.getText = staticmethod(
            lambda *a, **k: ((self.texts.pop(0), True) if self.texts
                             else ("", False)))
        # getItem 返回 (选中项, 是否确定)
        QInputDialog.getItem = staticmethod(
            lambda *a, **k: ((self.items.pop(0), True) if self.items
                             else ("", False)))

        def run(dialog):
            self.dialogs.append(dialog)
            if self.select_id is not None:
                lists = dialog.findChildren(QListWidget)
                if lists:
                    for row in range(lists[0].count()):
                        item = lists[0].item(row)
                        if item.data(Qt.ItemDataRole.UserRole) == self.select_id:
                            lists[0].setCurrentRow(row)
                            break
            for label in self.clicks:
                for button in dialog.findChildren(QPushButton):
                    if button.text() == label:
                        button.click()
                        break
            return 1

        QDialog.exec = run
        self.directory = Path(tempfile.mkdtemp(prefix="m017ui_"))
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
        QInputDialog.getItem = self._get_item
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
        self.assertIn("开局卡牌…", texts, "必须是真实可见按钮")
        self.assertIsNotNone(window.card_instances_button.parent())
        self.assertTrue(window.card_instances_button.isVisible())

    def test_no_project_refused(self) -> None:
        window = self.open_window()
        self.assertFalse(window.open_card_editor())
        self.assertIn("先新建或打开", window.status_label.text())


class AppendTests(_QtCase):
    def test_append_second_instance_from_ui(self) -> None:
        window = self.window_with_project()
        before = len(rc.read_cards(window.applied))
        self.items = ["black"]
        self.texts = ["extra"]
        self.clicks = ["登记实例…"]
        self.assertTrue(window.open_card_editor(), window.status_label.text())
        cards = rc.read_cards(window.applied)
        self.assertEqual(len(cards), before + 1)
        extra = next(one for one in cards if one["cardId"] == "extra")
        self.assertEqual(extra["overrides"], {}, "新实例全部继承")
        self.assertTrue(window._unsaved_changes)

    def test_append_multiple_ids_at_once(self) -> None:
        window = self.window_with_project()
        before = len(rc.read_cards(window.applied))
        self.items = ["black"]
        self.texts = ["a1, a2"]
        self.clicks = ["登记实例…"]
        self.assertTrue(window.open_card_editor(), window.status_label.text())
        self.assertEqual(len(rc.read_cards(window.applied)), before + 2)

    def test_append_blank_id_refused_and_keeps_project(self) -> None:
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.items = ["black"]
        self.texts = ["  "]
        self.clicks = ["登记实例…"]
        self.assertFalse(window.open_card_editor())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertIn("未做改动", window.status_label.text())

    def test_append_keeps_middle_blank_so_model_can_reject(self) -> None:
        """C369 `QA-M017-ID01`：`newcard,,third` 必须整批拒（v1 静默略过空项）。"""
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.items = ["black"]
        self.texts = ["newcard,,third"]
        self.clicks = ["登记实例…"]
        self.assertFalse(window.open_card_editor(), "空项整批必须被拒")
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        status = window.status_label.text()
        self.assertIn("instanceIds", status)

    def test_register_duplicate_across_batch_refused(self) -> None:
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.items = ["black"]
        self.texts = ["newcard,newcard"]
        self.clicks = ["登记实例…"]
        self.assertFalse(window.open_card_editor())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertIn("重复", window.status_label.text())

    def test_trailing_separator_refused(self) -> None:
        """C377 尾项：`newcard,` 的尾部空项必须保留到模型，整批拒绝。

        v1 用 `splitlines()`，`"newcard,"` → `["newcard"]`，尾部空项被吃掉，
        于是悄悄登记了一张。
        """
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.items = ["black"]
        self.texts = ["newcard,"]
        self.clicks = ["登记实例…"]
        self.assertFalse(window.open_card_editor(), "尾随逗号必须整批拒")
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_legal_two_with_separator_registered_and_reopen(self) -> None:
        window = self.window_with_project()
        self.items = ["black"]
        self.texts = ["newcard,third"]
        self.clicks = ["登记实例…"]
        self.assertTrue(window.open_card_editor(), window.status_label.text())
        ids = [one["cardId"] for one in rc.read_cards(window.applied)]
        self.assertIn("newcard", ids)
        self.assertIn("third", ids)

    def test_template_candidates_exclude_non_card_definitions(self) -> None:
        """C377 第 1 项：候选来自 `card_template_ids` —— black 可选、route 排除。"""
        window = self.window_with_project()
        candidates = rc.card_template_ids(window.applied)
        self.assertIn("black", candidates, "卡模板必须在候选里")
        self.assertNotIn("route", candidates, "地图定义不在候选")
        self.assertNotIn("token", candidates)

    def test_register_with_no_card_template_says_so(self) -> None:
        """工程里没有卡模板时，窗口要给出具名原因而不是让作者手打。"""
        window = self.window_with_project()
        empty_like = md._deep_copy(window.applied)
        for definition in empty_like["document"]["definitions"]:
            body = definition.get("body")
            if isinstance(body, dict):
                body.pop("cardAttributes", None)
        for snapshot in empty_like.get("materialImports") or []:
            for one in snapshot.get("materials") or []:
                body = one.get("body") if isinstance(one, dict) else None
                if isinstance(body, dict):
                    body.pop("cardAttributes", None)
        window.applied = empty_like
        self.clicks = ["登记实例…"]
        self.assertFalse(window.open_card_editor())
        self.assertIn("没有可当卡模板", window.status_label.text())


class OverrideTests(_QtCase):
    def test_set_on_one_card_does_not_touch_the_other(self) -> None:
        window = self.window_with_project()
        self.select_id = "left"
        self.texts = ["cost", "9"]
        self.items = ["显式值"]
        self.clicks = ["改覆盖…"]
        self.assertTrue(window.open_card_editor(), window.status_label.text())
        self.assertEqual(rc.read_override(window.applied, "left", "cost"),
                         {"mode": "set", "value": 9})
        self.assertEqual(
            rc.read_override(window.applied, "right", "cost")["mode"], "inherit",
            "另一张牌不许被动到")
        self.assertEqual(
            rc.read_override(window.applied, "right", "home")["mode"], "null",
            "原有的显式 null 不许丢")

    def test_inherit_mode(self) -> None:
        window = self.window_with_project()
        self.select_id = "right"
        self.texts = ["home"]
        self.items = ["继承（回模板默认）"]
        self.clicks = ["改覆盖…"]
        self.assertTrue(window.open_card_editor(), window.status_label.text())
        self.assertEqual(rc.read_override(window.applied, "right", "home"),
                         {"mode": "inherit", "value": None})

    def test_null_mode_is_distinct_from_inherit(self) -> None:
        window = self.window_with_project()
        self.select_id = "left"
        self.texts = ["berth"]
        self.items = ["显式 null"]
        self.clicks = ["改覆盖…"]
        self.assertTrue(window.open_card_editor(), window.status_label.text())
        self.assertEqual(rc.read_override(window.applied, "left", "berth"),
                         {"mode": "null", "value": None},
                         "显式 null 与继承必须分得开")

    def test_empty_list_is_explicit_value(self) -> None:
        window = self.window_with_project()
        self.select_id = "left"
        self.texts = ["berth", "[]"]
        self.items = ["显式值"]
        self.clicks = ["改覆盖…"]
        self.assertTrue(window.open_card_editor(), window.status_label.text())
        self.assertEqual(rc.read_override(window.applied, "left", "berth"),
                         {"mode": "set", "value": []},
                         "空集合是显式值，不是继承")

    def test_non_json_value_refused(self) -> None:
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.select_id = "left"
        self.texts = ["cost", "not json"]
        self.items = ["显式值"]
        self.clicks = ["改覆盖…"]
        self.assertFalse(window.open_card_editor())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "非法输入必须保原值")

    def test_duplicate_json_key_refused(self) -> None:
        """C369 `QA-M017-JSON01`：重复键必须在采用前被拒（v1 静默取末值）。"""
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.select_id = "left"
        self.texts = ["home",
                      '{"mapId":"boardA","mapId":"boardB","locationId":"port"}']
        self.items = ["显式值"]
        self.clicks = ["改覆盖…"]
        self.assertFalse(window.open_card_editor(), "重复键必须拒")
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)
        self.assertIn("duplicate", window.status_label.text().lower())

    def test_integral_decimal_refused(self) -> None:
        """`19.0` 是小数：规则工程重读会拒，采用前就要拦住。"""
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.select_id = "left"
        self.texts = ["cost", "19.0"]
        self.items = ["显式值"]
        self.clicks = ["改覆盖…"]
        self.assertFalse(window.open_card_editor(), "19.0 必须拒")
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_single_key_location_and_integer_still_work(self) -> None:
        window = self.window_with_project()
        self.select_id = "left"
        self.texts = ["home", '{"mapId":"boardB","locationId":"camp"}']
        self.items = ["显式值"]
        self.clicks = ["改覆盖…"]
        self.assertTrue(window.open_card_editor(), window.status_label.text())
        override = rc.read_override(window.applied, "left", "home")
        self.assertEqual(override["mode"], "set")
        self.assertEqual(override["value"],
                         {"mapId": "boardB", "locationId": "camp"})

    def test_cancel_changes_nothing(self) -> None:
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.clicks = []
        self.assertFalse(window.open_card_editor())
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)


class RemoveTests(_QtCase):
    def test_remove_instance_keeps_others(self) -> None:
        window = self.window_with_project()
        self.select_id = "right"
        self.clicks = ["移除实例"]
        self.assertTrue(window.open_card_editor(), window.status_label.text())
        ids = [one["cardId"] for one in rc.read_cards(window.applied)]
        self.assertEqual(ids, ["left"])


class SaveReopenTests(_QtCase):
    def test_states_survive_save_and_reopen(self) -> None:
        window = self.window_with_project()
        self.select_id = "left"
        self.texts = ["cost", "9"]
        self.items = ["显式值"]
        self.clicks = ["改覆盖…"]
        self.assertTrue(window.open_card_editor(), window.status_label.text())
        target = self.directory / "卡实例 工程.json"
        saved = rd.save_rules_project(window.applied, target)
        self.assertTrue(saved.ok, saved.diagnostics)
        back = rd.read_rules_project(target.read_text(encoding="utf-8"))
        self.assertTrue(back.ok, back.diagnostics)
        self.assertEqual(rc.read_override(back.package, "left", "cost"),
                         {"mode": "set", "value": 9})
        self.assertEqual(rc.read_override(back.package, "right", "home"),
                         {"mode": "null", "value": None})


class TemplatePickerTests(_QtCase):
    """C377 第 1 项：模板来自 `card_template_ids`，显示完整 ID，地图不在列表里。"""

    def test_picker_offers_card_template_only(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        seen: list[tuple] = []
        original = QInputDialog.getItem
        try:
            def capture(*args, **kwargs):
                seen.append(args)
                return ("black", True)
            QInputDialog.getItem = staticmethod(capture)
            window = self.window_with_project()
            self.texts = ["extra"]
            self.clicks = ["登记实例…"]
            self.assertTrue(window.open_card_editor(),
                            window.status_label.text())
        finally:
            QInputDialog.getItem = original
        self.assertTrue(seen, "必须用选择器而不是自由文本")
        options = list(seen[0][3]) if len(seen[0]) > 3 else []
        self.assertIn("black", options, "内置样例的 card 模板要可选")
        self.assertNotIn("hand", options, "区域不是卡模板")

    def test_route_map_not_offered(self) -> None:
        """含地图（route）的工程里，地图**不在**模板列表。"""
        project = ra.load_sample_project()
        project["document"]["definitions"].append({
            "kind": "material", "id": "route",
            "body": {"materialKind": "map",
                     "map": {"locations": ["start"]}}})
        self.assertEqual(rc.card_template_ids(project), ["black"],
                         "模型层口径：地图不进卡模板列表")

    def test_no_card_template_refused(self) -> None:
        """工程里没有卡模板时给出明确说明而不是空列表硬登记。"""
        window = self.open_window()
        window.applied = md.empty_material_package("empty")
        window._refresh_all()
        self.assertFalse(window.open_card_editor())


class CommaBatchTests(_QtCase):
    """C377 第 2 项：逗号分隔的空项要**整批拒绝**，合法项登记两张。"""

    def _run(self, ids_text: str):
        window = self.window_with_project()
        before = json.dumps(window.applied, sort_keys=True)
        self.items = ["black"]
        self.texts = [ids_text]
        self.clicks = ["登记实例…"]
        adopted = window.open_card_editor()
        return window, before, adopted

    def test_trailing_comma_rejected(self) -> None:
        window, before, adopted = self._run("newcard,")
        self.assertFalse(adopted, "`newcard,` 必须被拒")
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before,
                         "整批保旧")

    def test_double_comma_rejected(self) -> None:
        window, before, adopted = self._run("newcard,,third")
        self.assertFalse(adopted, "`newcard,,third` 必须被拒")
        self.assertEqual(json.dumps(window.applied, sort_keys=True), before)

    def test_two_valid_ids_registered(self) -> None:
        window, _before, adopted = self._run("newcard,third")
        self.assertTrue(adopted, window.status_label.text())
        ids = [one["cardId"] for one in rc.read_cards(window.applied)]
        self.assertIn("newcard", ids)
        self.assertIn("third", ids)

    def test_two_ids_survive_save_and_reopen(self) -> None:
        import shutil
        import tempfile
        from pathlib import Path as _Path
        from native_author import rules_document as rd
        window, _before, adopted = self._run("newcard,third")
        self.assertTrue(adopted, window.status_label.text())
        directory = _Path(tempfile.mkdtemp(prefix="c377_"))
        try:
            target = directory / "批量 工程.json"
            saved = rd.save_rules_project(window.applied, target)
            self.assertTrue(saved.ok, saved.diagnostics)
            back = rd.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(back.ok, back.diagnostics)
            ids = [one["cardId"] for one in rc.read_cards(back.package)]
            self.assertIn("newcard", ids, "保存重开后能看到两张")
            self.assertIn("third", ids)
        finally:
            shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
