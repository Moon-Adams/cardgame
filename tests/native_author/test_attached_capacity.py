"""E02a 开局附着、最终计容和原生应用边界。"""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rules_v1.domain import match, region
from rules_v1.domain.attached_capacity import VERSION, check_attached_capacity, count_capacity_members
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState, RegionPolicy

_HOSTS = {"buff": "pawnA", "stack": "buff"}
_REGIONS = ["tray", "tight"]


def _document_values():
    definitions = [
        {"kind": "region", "id": identifier, "fields": ["members"],
         "body": {"capacities": {"members": capacity}}}
        for identifier, capacity in (("table", 1), ("tray", 3), ("tight", 2))
    ]
    definitions.extend([
        {"kind": "material", "id": "Pawn", "body": {"materialKind": "pawn"}},
        {"kind": "material", "id": "Mark", "body": {"materialKind": "marker"}},
    ])
    setup = {}
    setup["materials"] = [{"id": identifier, "definitionId": definition} for identifier, definition
                          in (("pawnA", "Pawn"), ("pawnB", "Pawn"), ("buff", "Mark"),
                              ("stack", "Mark"))]
    setup["placements"] = [{"member": "pawnA", "region": "table"},
                           {"member": "pawnB", "region": "tray"}]
    return definitions, setup


def _project():
    from python.author_agent.creation import edit

    project = edit({}, "new_project", {"package_id": "attachments", "name": "Attachments",
                                     "schema_version": "0.2.11"})
    definitions, setup = _document_values()
    document = project["document"]
    document["definitions"].extend(definitions)
    document.setdefault("initialSetup", {}).update(setup)
    document["flows"] = [{"id": "main", "states": ["start", "done"], "entry": "start"}]
    document["events"] = [{
        "id": "move", "flowId": "main", "priority": 0, "binding": {"state": "start"},
        "control": {"transition": "done"},
        "segments": {"paymentInvocationIds": [], "resultInvocationIds": ["transfer"]},
    }]
    document["invocations"] = [{
        "id": "transfer", "flowId": "main", "eventId": "move",
        "receiverBinding": {"kind": "region", "instanceId": "table"},
        "methodBinding": {"methodId": "Z.TRANSFER"},
        "parameters": {"members": ["pawnA"], "target": {"region": "tight"}},
    }]
    return project


class AttachedCapacityDomainTests(unittest.TestCase):
    def test_reference_cycle_direct_placement_and_limits(self):
        definitions, setup = _document_values()
        setup["attachedCapacity"] = {"version": VERSION, "hosts": _HOSTS, "includeIn": _REGIONS}
        self.assertEqual(check_attached_capacity("0.2.11", setup, definitions), [])
        self.assertEqual(count_capacity_members(["pawnA", "buff", "pawnA"], _HOSTS), 3)
        self.assertEqual(count_capacity_members(["pawnA"]), 1)

        def check(config, path, expected, *, directly_place=False):
            candidate = deepcopy(setup)
            candidate["attachedCapacity"].update(config)
            if directly_place:
                candidate["placements"].append({"member": "buff", "region": "tight"})
            issues = check_attached_capacity("0.2.11", candidate, definitions)
            self.assertTrue(any(issue.endswith(path) and expected in reason for issue, reason in issues),
                            issues)

        check({"hosts": {"buff": "stack", "stack": "buff"}}, ".hosts.stack", "形成环")
        check({"hosts": {"buff": "Pawn"}}, ".hosts.buff", "宿主必须引用")
        check({"hosts": {"pawnA": "pawnB"}}, ".hosts.pawnA", "非卡标记实例")
        check({"includeIn": ["table"]}, ".includeIn[0]", "超过成员容量")
        check({"includeIn": ["tray", "tray"]}, ".includeIn[1]", "不能重复")
        check({"includeIn": ["tray", "missing"]}, ".includeIn[1]", "已声明的区域")
        check({}, ".hosts.buff", "已直接摆放", directly_place=True)
        self.assertTrue(check_attached_capacity("0.2.11", setup, definitions,
                                               semantic_version="0.2.10"))

        candidate = deepcopy(setup)
        candidate["placements"][0]["region"] = "tray"
        candidate["placements"][1]["region"] = "tight"
        candidate["matchOptions"] = {"regions": {
            "tray": {"combinedCapacity": {"limit": 5, "members": 2}},
        }}
        issues = check_attached_capacity("0.2.11", candidate, definitions)
        self.assertEqual(len(issues), 1)
        self.assertIn("共同容量", issues[0][1])

    def test_final_exchange_and_weighted_quantity(self):
        state = MatchState("match", "test", "0.2.11", attachments=_HOSTS)
        state = match.create_region(state, "table", "table", {"members": 1})
        state = match.create_region(state, "tray", "tray", {"members": 3}, policy=RegionPolicy(
            combined_limit=4, member_weight=1, balance_weights={"gold": 2},
            stock_weights={"stored": 1}))
        state = match.create_region(state, "tight", "tight", {"members": 2})
        for identifier in _REGIONS:
            state = state.with_region(replace(state.region(identifier), include_attached_capacity=True))
        state = match.insert_unplaced(state, "pawnA", "table")
        state = match.insert_unplaced(state, "pawnB", "tray")
        with self.assertRaisesRegex(BusinessFailure, "capacity exceeded"):
            match.transfer_members(state, "table", "tray", ["pawnA"])
        with self.assertRaisesRegex(BusinessFailure, "不能直接摆放"):
            match.insert_unplaced(state, "buff", "tight")
        swapped = match.exchange(state, "table", "tray", ["pawnA"], ["pawnB"])
        self.assertEqual(swapped.member_index(), {"pawnA": "tray", "pawnB": "table"})
        self.assertEqual(swapped.region("tray").members, ("pawnA",))
        self.assertIsNone(swapped.position_stamp("stack").region_id)
        with self.assertRaisesRegex(BusinessFailure, "capacity exceeded"):
            match.transfer_members(swapped, "tray", "tight", ["pawnA"])

        tray = swapped.region("tray")
        with self.assertRaisesRegex(BusinessFailure, "共同容量"):
            region.adjust_quantity(tray, "balance", "gold", 1, attachments=swapped.attachments)
        stocked = region.adjust_quantity(tray, "stock", "stored", 1, attachments=swapped.attachments)
        self.assertEqual(stocked.stocks, {"stored": 1})

        stash = region.adjust_quantity(swapped.region("table"), "balance", "gold", 1)
        swapped = swapped.with_region(stash)
        with self.assertRaisesRegex(BusinessFailure, "共同容量"):
            region.transfer_quantity(swapped, stash, tray, "balance", "gold", 1)
        self.assertEqual(swapped.region("table").balances, {"gold": 1})
        self.assertEqual(swapped.region("tray").balances, {})


class AttachedCapacityQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _dialog(self, project):
        from native_author.attached_capacity_dialog import AttachedCapacityDialog

        dialog = AttachedCapacityDialog(project)
        dialog.show()
        self.addCleanup(dialog.close)
        return dialog

    def test_apply_guard_and_save_reopen_real_initial_state(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from native_author import rules_assembly as ra, rules_document as rd
        from region_event_session import RegionEventSessionManager

        project = _project()
        dialog = self._dialog(project)
        self.assertEqual(dialog.markers.currentItem().text(), "buff")
        dialog.host.setCurrentIndex(dialog.host.findData("pawnA"))
        dialog.markers.setCurrentRow(1)
        self.assertEqual(dialog.markers.currentItem().text(), "stack")
        dialog.host.setCurrentIndex(dialog.host.findData("buff"))
        regions = {dialog.regions.item(row).text(): dialog.regions.item(row)
                   for row in range(dialog.regions.count())}
        regions["table"].setCheckState(Qt.CheckState.Checked)
        QTest.mouseClick(dialog.submit_button, Qt.MouseButton.LeftButton)
        self.assertIsNone(dialog.candidate)
        self.assertIn("超过成员容量", dialog.status.text())
        self.assertTrue(dialog.isVisible())
        self.assertNotIn("attachedCapacity", project["document"]["initialSetup"])
        regions["table"].setCheckState(Qt.CheckState.Unchecked)
        for name in _REGIONS:
            regions[name].setCheckState(Qt.CheckState.Checked)
        QTest.mouseClick(dialog.submit_button, Qt.MouseButton.LeftButton)
        self.assertIsNotNone(dialog.candidate, dialog.status.text())

        with TemporaryDirectory() as directory:
            path = Path(directory) / "attachment.rules-project.json"
            saved = rd.save_rules_project(dialog.candidate, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            read = rd.read_rules_project(path.read_text(encoding="utf-8"))
        self.assertTrue(read.ok, read.diagnostics)
        config = read.package["document"]["initialSetup"]["attachedCapacity"]
        self.assertEqual(config["hosts"], _HOSTS)
        self.assertEqual(set(config["includeIn"]), set(_REGIONS))
        restored = self._dialog(read.package)
        self.assertEqual(restored.host.currentData(), "pawnA")
        restored.markers.setCurrentRow(1)
        self.assertEqual(restored.host.currentData(), "buff")
        def play(candidate):
            compiled = ra.compile_project(candidate)
            self.assertTrue(compiled.ok, compiled.diagnostics)
            manager = RegionEventSessionManager()
            opened = manager.open({
                "package": compiled.document, "planSource": "author", "entries": [{"eventId": "move"}],
            })
            self.assertTrue(opened["ok"], opened)
            session = manager.sessions[opened["sessionId"]]
            self.assertEqual(session.runtime.state.attachments, _HOSTS)
            result = manager.command(opened["sessionId"], "step-1", "step", {})
            self.assertTrue(result["ok"], result)
            return result["trace"][0], session.runtime.state

        trace, state = play(read.package)
        self.assertEqual(trace["segmentStatus"], "result_error", trace)
        self.assertIn("capacity exceeded for tight", str(trace))
        self.assertEqual(state.member_index(), {"pawnA": "table", "pawnB": "tray"})

        tight = restored.regions.findItems("tight", Qt.MatchFlag.MatchExactly)[0]
        tight.setCheckState(Qt.CheckState.Unchecked)
        QTest.mouseClick(restored.submit_button, Qt.MouseButton.LeftButton)
        self.assertIsNotNone(restored.candidate, restored.status.text())
        trace, state = play(restored.candidate)
        self.assertEqual(trace["phase"], "completed", trace)
        self.assertIn({"kind": "result_committed", "calls": 1}, trace["facts"])
        self.assertEqual(state.member_index(), {"pawnA": "tight", "pawnB": "tray"})


if __name__ == "__main__":
    unittest.main()
