"""MD06 原生布局行动入口的编辑、保存重开和游戏包导出。"""
from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "python"), str(ROOT / "tools")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from native_author import game_export, rules_assembly, rules_document
from native_author.layout_window import LayoutWindow


CASE = ROOT / "reports/codex/initial-demo/lg1/c/l0/甲出牌.json"


class LayoutActionBindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        loaded = rules_document.read_rules_project(CASE.read_text(encoding="utf-8"))
        self.assertTrue(loaded.ok, loaded.diagnostics)
        self.project = loaded.package
        self.presentation = {
            "canvas": {"width": 460, "height": 320},
            "elements": [
                {"id": "playLabel", "kind": "text", "x": 39, "y": 57,
                 "width": 108, "height": 45, "zIndex": 2, "style": {"text": "出牌"},
                 "binding": {"regionRef": {"id": "H"}, "note": {"keep": True}}},
                {"id": "table", "kind": "region", "x": 5, "y": 4,
                 "width": 20, "height": 20, "zIndex": 3},
            ],
            "actorVisibility": [{"elementId": "playLabel", "actors": ["甲"]}],
        }
        self.project["document"]["presentation"] = self.presentation

    def open_page(self, project: dict):
        window = LayoutWindow(project)
        self.addCleanup(window.close)
        index = window.tabs.indexOf(window.action_binding)
        self.assertEqual(window.tabs.tabText(index), "行动入口")
        window.tabs.setCurrentIndex(index)
        window.show()
        return window, window.action_binding

    def click(self, widget) -> None:
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)

    def bind_play(self, page) -> None:
        index = page.action_box.findData("playCard")
        self.assertGreater(index, 0, page.status.text())
        page.action_box.setCurrentIndex(index)
        self.assertTrue(page.bind_button.isEnabled(), page.status.text())
        self.click(page.bind_button)

    def test_click_bind_save_reopen_and_export_actual_e02c_project(self) -> None:
        window, page = self.open_page(self.project)
        self.assertFalse(page.bind_button.isEnabled())
        self.assertEqual(page.action_box.findData("advance"), -1)
        self.bind_play(page)
        self.assertTrue(window.changed)
        self.assertEqual(page.action_box.currentData(), "playCard")
        expected = deepcopy(self.presentation)
        expected["elements"][0]["binding"]["invocationSpecId"] = "playCard"
        self.assertNotIn("invocationSpecId", self.presentation["elements"][0]["binding"])
        self.assertEqual(window.project["document"]["presentation"], expected)

        buttons = window.findChild(QDialogButtonBox)
        self.click(buttons.button(QDialogButtonBox.StandardButton.Ok))
        self.assertTrue(window.result())

        with tempfile.TemporaryDirectory(prefix="md06-action-") as directory:
            target = Path(directory) / "布局行动.json"
            result = rules_document.save_rules_project(window.project, target)
            self.assertTrue(result.ok, result.diagnostics)
            loaded = rules_document.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(loaded.ok, loaded.diagnostics)
            self.assertEqual(loaded.package["formatVersion"], "1.0.0")
            self.assertEqual(loaded.package["document"]["presentation"], expected)
            reopened_window, reopened = self.open_page(loaded.package)
            self.assertEqual(reopened.action_box.currentData(), "playCard")

            assembly = rules_assembly.assemble_project(loaded.package, include_dependencies=True)
            self.assertTrue(assembly.ok, assembly.diagnostics)
            check = game_export.CheckedExport(game_export.project_digest(loaded.package), assembly)
            export_path = Path(directory) / "可玩包.json"
            exported = game_export.export_game(loaded.package, export_path, check)
            self.assertTrue(exported.ok, exported.diagnostics)
            payload = json.loads(export_path.read_text(encoding="utf-8"))
            exported_document = payload.get("document", payload)
            self.assertEqual(exported_document["presentation"], expected)
            self.assertEqual(rules_document.validate_document(exported_document), [])

            self.click(reopened.clear_button)
            self.assertFalse(reopened.clear_button.isEnabled())
            self.assertFalse(reopened.bind_button.isEnabled())
            saved_without_binding = rules_document.save_rules_project(reopened_window.project, target)
            self.assertTrue(saved_without_binding.ok, saved_without_binding.diagnostics)
            cleared = rules_document.read_rules_project(target.read_text(encoding="utf-8"))
            self.assertTrue(cleared.ok, cleared.diagnostics)
            self.assertEqual(cleared.package["document"]["presentation"], self.presentation)

    def test_clear_stale_binding_and_cancel_preserve_the_other_element(self) -> None:
        self.presentation["elements"][0]["binding"]["invocationSpecId"] = "removed"
        window, page = self.open_page(self.project)
        self.assertIn("removed", page.status.text())
        self.assertTrue(page.clear_button.isEnabled())

        window.element_list.setCurrentRow(1)
        self.assertFalse(page.clear_button.isEnabled())
        self.bind_play(page)
        window.element_list.setCurrentRow(0)
        self.click(page.clear_button)
        expected = deepcopy(self.presentation)
        expected["elements"][0]["binding"].pop("invocationSpecId")
        expected["elements"][1]["binding"] = {"invocationSpecId": "playCard"}
        self.assertEqual(window.project["document"]["presentation"], expected)

        buttons = window.findChild(QDialogButtonBox)
        self.click(buttons.button(QDialogButtonBox.StandardButton.Cancel))
        self.assertFalse(window.changed)
        self.assertEqual(window.project, self.project)

    def test_author_choices_hide_automatic_events_and_standalone_controls(self) -> None:
        document = self.project["document"]
        event, source_call = document["events"][0], document["invocations"][0]
        for name, changes, method_id in (
            ("triggered", {"trigger": {"kind": "region_segment_committed",
                                      "eventId": "play", "segment": "result"}}, "Z.TRANSFER"),
            ("conditional", {"conditionGraph": "configured"}, "Z.TRANSFER"),
            ("onStart", {}, "Z.TRANSFER"),
            ("onEnter", {}, "Z.TRANSFER"),
            ("onEnd", {}, "Z.TRANSFER"),
            ("onReplacement", {}, "Z.TRANSFER"),
            ("control", {}, "F.TRANSITION"),
            ("end", {}, "M.END"),
            ("wrongState", {"binding": {"state": "missing"}}, "Z.TRANSFER"),
            ("legacyPayment", {}, "Z.TRANSFER"),
        ):
            call_id = name + "Call"
            payment = ["payment"] if name == "legacyPayment" else []
            document["events"].append(dict(event, id=name, **{
                "segments": {"paymentInvocationIds": payment, "resultInvocationIds": [call_id]},
                **changes,
            }))
            document["invocations"].append(dict(source_call, id=call_id, eventId=name,
                                                methodBinding={"methodId": method_id}))

        start = document["initialSetup"]["flowStart"]
        start["startEvents"] = ["onStart"]
        start["states"][0]["enterEvents"] = ["onEnter"]
        document["initialSetup"]["endRules"] = [{"steps": [
            {"eventId": "onEnd", "alternativeEventId": "onReplacement"},
        ]}]
        _, page = self.open_page(self.project)
        self.assertEqual([page.action_box.itemData(i) for i in range(page.action_box.count())],
                         [None, "playCard"])

        document["schemaVersion"] = "0.2.12"
        _, current_page = self.open_page(self.project)
        self.assertEqual([current_page.action_box.itemData(i)
                          for i in range(current_page.action_box.count())],
                         [None, "playCard", "legacyPaymentCall"])

    def test_special_action_binds_the_authored_result_root(self) -> None:
        path = CASE.parents[1] / "expanded" / "专属出牌3.json"
        loaded = rules_document.read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(loaded.ok, loaded.diagnostics)
        project = loaded.package
        project["document"]["presentation"] = self.presentation
        window, page = self.open_page(project)
        self.assertEqual([page.action_box.itemData(i) for i in range(page.action_box.count())],
                         [None, "reveal"])
        page.action_box.setCurrentIndex(page.action_box.findData("reveal"))
        self.click(page.bind_button)
        binding = window.project["document"]["presentation"]["elements"][0]["binding"]
        self.assertEqual(binding["invocationSpecId"], "reveal")

    def test_rejected_edit_reports_duplicate_layout_id_and_keeps_draft(self) -> None:
        self.presentation["elements"].append(deepcopy(self.presentation["elements"][1]))
        window, page = self.open_page(self.project)
        self.bind_play(page)
        self.assertIn("重号", page.status.text())
        self.assertFalse(window.changed)
        self.assertEqual(window.project, self.project)

    def test_no_candidates_disables_binding_controls(self) -> None:
        self.project["document"]["events"].clear()
        _, page = self.open_page(self.project)
        self.assertFalse(page.action_box.isEnabled())
        self.assertFalse(page.clear_button.isEnabled())
        self.assertIn("还没有可绑定", page.status.text())


if __name__ == "__main__":
    unittest.main()
