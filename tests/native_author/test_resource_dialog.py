"""E06a resource rules through the Qt author controls and real event execution."""
import os
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from native_author import rules_document as rd
from native_author.material_rules import RemoveResourceAction, apply_resource_rules
from native_author.resource_dialog import ResourceEditor, ResourceInspector
from region_event_session import RegionEventSessionManager
from tests.rules_v1.runtime.test_registration import _setup


def project_seed():
    doc = _setup([], [])
    doc.update(schemaVersion="0.2.12", semanticVersion="0.2.12")
    doc["definitions"].extend([
        {"kind": "region", "id": "bank"},
        {"kind": "material", "id": "coin", "body": {"materialKind": "resource"}},
    ])
    doc["initialSetup"].update(
        materials=[{"id": "old-pawn", "definitionId": "pawn-type"}],
        placements=[{"member": "old-pawn", "region": "bank", "facing": "face_down"}],
    )
    return rd.empty_rules_project(doc)


def choose(combo, key):
    index = combo.findData(key)
    assert index >= 0, key
    combo.setCurrentIndex(index)


class ResourceDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.original = project_seed()
        self.dialog = ResourceEditor(self.original)
        self.dialog.show()
        self.addCleanup(self.dialog.close)

    def save_store(self, kind, template, region, *, unit, initial, minimum, maximum, precision=0):
        view = self.dialog
        choose(view.store_type, kind)
        choose(view.store_template, template)
        choose(view.store_region, region)
        view.unit.setText(unit)
        view.precision.setValue(precision)
        view.initial.setText(str(initial))
        view.lower.setText(str(minimum))
        view.upper.setText(str(maximum))
        QTest.mouseClick(view.store_button, Qt.MouseButton.LeftButton)
        self.assertFalse(view.status.property("tone") == "error", view.status.text())

    def add_call(self, operation, name, *, kind=None, template=None, source=None, target=None, amount=None):
        view = self.dialog
        view.tabs.setCurrentIndex(1)
        choose(view.event, "ev")
        choose(view.segment, "result")
        choose(view.operation, operation)
        if kind:
            choose(view.kind, kind)
        if template:
            choose(view.template, template)
        if source:
            choose(view.source, source)
        if target:
            choose(view.target, target)
        if operation == "recycle":
            choose(view.member, "old-pawn")
        view.name.setText(name)
        view.amount.setText("" if amount is None else str(amount))
        self.assertTrue(view.action_button.isEnabled())
        QTest.mouseClick(view.action_button, Qt.MouseButton.LeftButton)

    def test_saved_event_transfer_convert_and_recycle_with_inspection(self):
        view = self.dialog
        self.save_store("balance", "coin", "R", unit="元", precision=2, initial=300, minimum=100, maximum=300)
        self.save_store("balance", "coin", "bank", unit="元", precision=2, initial=0, minimum=0, maximum=200)
        self.save_store("stock", "pawn-type", "R", unit="颗", initial=2, minimum=0, maximum=5)
        self.add_call("transfer", "pay-coins", kind="balance", template="coin", source="R", target="bank", amount=200)
        self.add_call("convert", "new-pawns", template="pawn-type", source="R", target="R", amount=2)
        self.add_call("recycle", "old-pawn-back", target="R")
        view.accept()
        self.assertTrue(view.changed)
        self.assertNotIn("resourceRules", self.original["document"]["initialSetup"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "resources.rules-project.json"
            saved = rd.save_rules_project(view.project, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            reopened = rd.read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(reopened.ok, reopened.diagnostics)
        document = reopened.package["document"]
        self.assertEqual(document["events"][0]["segments"]["resultInvocationIds"],
                         ["pay-coins", "new-pawns", "new-pawns.create.1", "new-pawns.create.2", "old-pawn-back"])
        manager = RegionEventSessionManager()
        opened = manager.open({"package": document, "planSource": "author", "entries": [{"eventId": "ev"}]})
        self.assertTrue(opened["ok"], opened)
        session = manager.sessions[opened["sessionId"]]
        trace = session.port.step()
        self.assertFalse(trace.diagnostic, trace.diagnostic)
        state = session.runtime.state
        self.assertEqual(state.region("R").balances["coin"], 100)
        self.assertEqual(state.region("bank").balances["coin"], 200)
        self.assertEqual(state.region("R").stocks["pawn-type"], 0)
        self.assertEqual(len(state.region("R").members), 3)
        self.assertEqual(state.placements["old-pawn"].facing, "face_down")
        inspector = ResourceInspector(session)
        self.addCleanup(inspector.close)
        choose(inspector.region, "R")
        self.assertIn("1.00 元", inspector.contents.toPlainText())
        self.assertIn("实例数量  0 → 3", inspector.log.toPlainText())
        self.assertIn("库存  pawn-type  2 颗 → 0 颗", inspector.log.toPlainText())

    def test_duplicate_quota_and_conversion_dependency_preserve_draft(self):
        view = self.dialog
        self.save_store("stock", "pawn-type", "R", unit="颗", initial=2, minimum=0, maximum=3)
        self.add_call("convert", "replace-stock", template="pawn-type", source="R", target="R", amount=2)
        reference = deepcopy(view.project)
        self.add_call("convert", "replace-stock", template="pawn-type", source="R", target="R", amount=1)
        self.assertIn("重复", view.status.text())
        self.assertEqual(view.project, reference)
        self.add_call("convert", "over-limit", template="pawn-type", source="R", target="R", amount=4)
        self.assertIn("额度", view.status.text())
        self.assertEqual(view.project, reference)
        view.remove_store.click()
        self.assertIn("已配置的库存", view.status.text())
        self.assertEqual(view.project, reference)
        result = apply_resource_rules(view.project, RemoveResourceAction("replace-stock", "ev", "result"))
        self.assertTrue(result.ok, result.diagnostics)
        self.assertEqual(result.package["document"]["invocations"], [])
        view.undo_button.click()
        self.assertFalse(view.project["document"]["invocations"])
        view.undo_button.click()
        self.assertEqual(view.project, self.original)



    def test_stock_transfer_and_adjust_through_narrow_window(self):
        view = self.dialog
        view.resize(420, 430)
        self.assertLessEqual(view.width(), 420)
        self.save_store("stock", "pawn-type", "R", unit="颗", initial=2, minimum=0, maximum=4)
        self.save_store("stock", "pawn-type", "bank", unit="颗", initial=0, minimum=0, maximum=4)
        self.add_call("transfer", "send-stock", kind="stock", template="pawn-type", source="R", target="bank", amount=2)
        self.add_call("adjust", "use-stock", kind="stock", template="pawn-type", source="bank", amount=-1)
        view.amount.setFocus()
        QTest.keyClicks(view.amount, "1")
        view.accept()
        self.assertEqual(view.result(), 0)
        self.assertIn("未应用", view.status.text())
        view.reset_action.click()
        view.accept()
        self.assertEqual(view.result(), 1)
        manager = RegionEventSessionManager()
        opened = manager.open({"package": view.project["document"], "planSource": "author",
                               "entries": [{"eventId": "ev"}]})
        self.assertTrue(opened["ok"], opened)
        session = manager.sessions[opened["sessionId"]]
        trace = session.port.step()
        self.assertFalse(trace.diagnostic, trace.diagnostic)
        self.assertEqual(session.runtime.state.region("R").stocks["pawn-type"], 0)
        self.assertEqual(session.runtime.state.region("bank").stocks["pawn-type"], 1)

