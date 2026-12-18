"""E04a author and Qt round trips for dynamic arguments on ordinary calls."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from native_author import rules_document as rd
from native_author.argument_sources_dialog import ArgumentSourcesDialog, apply_source

_SOURCE = (Path(__file__).resolve().parents[2]
           / "reports/codex/initial-demo/lg1/c/l0/甲出牌.json")
_ACTOR = {"source": "actor"}
_LOCKED = {"source": "lockedInput", "roundId": "pick", "field": "chosen"}
_QUERY = {"source": "query", "queryId": "discardMembers"}
_PRIOR = {"source": "stepResult", "stepId": "playCard", "output": "movedMembers"}


def _project(version="0.2.12"):
    project = json.loads(_SOURCE.read_bytes())
    doc = project["document"]
    doc.update(schemaVersion=version, semanticVersion=version)
    player = doc["definitions"][0]
    player["fields"] = ["chosen"]
    doc["flows"][0]["inputRounds"] = [{
        "id": "pick", "stateId": "S_wait", "eventId": "play", "mode": "all",
        "participantRefs": [player["id"]],
        "cardChoice": {"inputField": "chosen", "regionByPlayer": {player["id"]: "H"}},
    }]
    doc["initialSetup"]["relationActions"] = {"version": "relation-actions/1"}
    doc["queries"] = [{
        "id": "discardMembers",
        "expression": {
            "basis": "committed_state",
            "nodes": [{"id": "members", "kind": "read", "readFrom": "D", "readField": "members",
                       "type": {"type": "bounded_set", "itemType": "text"}}],
            "exits": [],
        },
    }]
    event = doc["events"][0]
    event["segments"]["resultInvocationIds"] = ["turn", "claim", "playCard", "moveBack", "advance"]

    def call(call_id, method, region, parameters):
        return {"id": call_id, "flowId": "S", "eventId": "play",
                "receiverBinding": {"kind": "region", "instanceId": region},
                "methodBinding": {"methodId": method}, "parameters": parameters}

    doc["invocations"].extend([
        call("turn", "Z.FACE", "H", {"member": "C9", "facing": "face_down"}),
        call("claim", "O.OWNER", "H", {"owner": player["id"],
                                      "target": {"kind": "region", "instanceId": "H"}}),
        call("moveBack", "Z.TRANSFER", "D", {"members": ["C9"], "target": {"region": "H"}}),
    ])
    return project


def _call(project, call_id):
    return next(call for call in project["document"]["invocations"] if call["id"] == call_id)


class ArgumentSourceModelTests(unittest.TestCase):
    def adopt(self, result):
        self.assertTrue(result.ok, result.diagnostics)
        return result.package

    def test_four_sources_adopt_and_restore_fixed_values(self):
        project = _project()
        original = deepcopy(project)
        edited = self.adopt(apply_source(project, "claim", "owner", _ACTOR))
        edited = self.adopt(apply_source(edited, "turn", "member", _LOCKED))
        edited = self.adopt(apply_source(edited, "moveBack", "members", _QUERY))
        self.assertEqual(_call(edited, "moveBack")["parameters"]["members"], {"$source": _QUERY})
        edited = self.adopt(apply_source(edited, "moveBack", "members", _PRIOR))
        self.assertEqual(_call(edited, "claim")["parameters"], {
            "owner": {"$source": _ACTOR}, "target": {"kind": "region", "instanceId": "H"},
        })
        self.assertEqual(_call(edited, "turn")["parameters"], {
            "member": {"$source": _LOCKED}, "facing": "face_down",
        })
        self.assertEqual(_call(edited, "moveBack")["parameters"], {
            "members": {"$source": _PRIOR}, "target": {"region": "H"},
        })
        fixed = self.adopt(apply_source(edited, "moveBack", "members",
                                       {"source": "literal", "value": ["C9"]}))
        fixed = self.adopt(apply_source(fixed, "claim", "owner", {"source": "literal", "value": None}))
        self.assertEqual(_call(fixed, "moveBack"), _call(project, "moveBack"))
        self.assertIsNone(_call(fixed, "claim")["parameters"]["owner"])
        self.assertEqual(fixed["document"]["events"], project["document"]["events"])
        self.assertEqual(project, original)

    def test_ineligible_event_or_unsupported_source_refuses_without_changes(self):
        for block in ("payment", "trigger", "condition", "entry", "closed", "mount", "other-method", "early-control"):
            with self.subTest(block=block):
                project = _project()
                doc = project["document"]
                event = doc["events"][0]
                start = doc["initialSetup"]["flowStart"]
                if block == "payment":
                    event["segments"]["paymentInvocationIds"] = ["claim"]
                elif block == "trigger":
                    event["trigger"] = {"kind": "region_segment_committed",
                                        "eventId": "play", "segment": "result"}
                elif block == "condition":
                    event["condition"] = {}
                elif block == "entry":
                    start["states"][0]["enterEvents"] = ["play"]
                elif block == "closed":
                    start["states"][0]["input"] = "locked"
                elif block == "mount":
                    _call(project, "claim")["expansionBinding"] = {}
                elif block == "other-method":
                    _call(project, "claim")["methodBinding"]["methodId"] = "Z.SHUFFLE"
                else:
                    event["segments"]["resultInvocationIds"].insert(0, "advance")
                before = deepcopy(project)
                self.assertFalse(apply_source(project, "turn", "member", _LOCKED).ok)
                self.assertEqual(project, before)

        project = _project()
        self.assertFalse(apply_source(project, "turn", "facing", _LOCKED).ok)
        self.assertFalse(apply_source(project, "turn", "member", dict(_LOCKED, field="madeUp")).ok)
        self.assertFalse(apply_source(project, "moveBack", "members", dict(_PRIOR, stepId="advance")).ok)
        self.assertFalse(apply_source(project, "moveBack", "members", dict(_PRIOR, output="unknown")).ok)
        self.assertFalse(apply_source(project, "playCard", "members", _QUERY).ok)
        self.assertFalse(apply_source(project, "claim", "owner", dict(_ACTOR, player="forged")).ok)
        self.assertFalse(apply_source(_project("0.2.11"), "claim", "owner", _ACTOR).ok)

    def test_query_must_read_public_members_with_one_typed_node_and_no_exit(self):
        for block in ("hidden", "hidden-order", "type", "basis", "exit", "extra-node", "duplicate"):
            with self.subTest(block=block):
                project = _project()
                doc = project["document"]
                query = doc["queries"][0]
                graph = query["expression"]
                if block in ("hidden", "hidden-order"):
                    facet = "identity" if block == "hidden" else "order"
                    doc["initialSetup"]["matchOptions"] = {
                        "regions": {"D": {"visibility": {facet: "owner"}}},
                    }
                elif block == "type":
                    graph["nodes"][0]["type"]["itemType"] = "ref"
                elif block == "basis":
                    graph["basis"] = "history"
                elif block == "exit":
                    graph["exits"] = [{"id": "other"}]
                elif block == "extra-node":
                    graph["nodes"].append({"id": "other"})
                else:
                    doc["queries"].append(deepcopy(query))
                self.assertFalse(apply_source(project, "moveBack", "members", _QUERY).ok)

    def test_duplicate_prior_step_and_unrepresentable_ids_cannot_supply_sources(self):
        project = _project()
        result_ids = project["document"]["events"][0]["segments"]["resultInvocationIds"]
        result_ids.insert(result_ids.index("moveBack"), "playCard")
        self.assertFalse(apply_source(project, "moveBack", "members", _PRIOR).ok)
        self.assertTrue(apply_source(project, "moveBack", "members", _QUERY).ok)

        project = _project()
        project["document"]["queries"][0]["id"] = "编号不可写入来源"
        self.assertFalse(apply_source(project, "moveBack", "members",
                                      dict(_QUERY, queryId="编号不可写入来源")).ok)

    def test_fixed_repair_available_when_a_previous_dynamic_source_is_now_unavailable(self):
        project = self.adopt(apply_source(_project(), "turn", "member", _LOCKED))
        project["document"]["flows"][0].pop("inputRounds")
        repaired = self.adopt(apply_source(project, "turn", "member",
                                          {"source": "literal", "value": "C9"}))
        self.assertEqual(_call(repaired, "turn")["parameters"]["member"], "C9")


class ArgumentSourceDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def open(self, project):
        dialog = ArgumentSourcesDialog(project)
        dialog.resize(415, 390)
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        return dialog

    def select(self, widget, value):
        index = next((i for i in range(widget.count()) if widget.itemData(i) == value), -1)
        self.assertGreaterEqual(index, 0)
        widget.setCurrentIndex(index)

    def adopt(self, dialog):
        QTest.mouseClick(dialog.confirm, Qt.MouseButton.LeftButton)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted, dialog.status.text())

    def test_qt_adopt_reopen_and_choose_fixed_again(self):
        project = _project()
        dialog = self.open(project)
        self.select(dialog.invocation, "moveBack")
        transfer = dialog.current_page
        self.select(transfer.source, _QUERY)
        self.select(transfer.source, _PRIOR)
        self.select(dialog.invocation, "turn")
        self.select(dialog.current_page.source, _LOCKED)
        self.select(dialog.invocation, "claim")
        self.select(dialog.current_page.source, _ACTOR)
        self.assertEqual(dialog.project, project)
        self.adopt(dialog)
        self.assertTrue(dialog.changed)
        self.assertEqual(_call(dialog.project, "moveBack")["parameters"]["members"], {"$source": _PRIOR})
        self.assertEqual(_call(dialog.project, "turn")["parameters"]["member"], {"$source": _LOCKED})

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "动态参数.json"
            saved = rd.save_rules_project(dialog.project, path)
            self.assertTrue(saved.ok, saved.diagnostics)
            restored = rd.read_rules_project(path.read_text(encoding="utf-8"))
            self.assertTrue(restored.ok, restored.diagnostics)
            opened = self.open(restored.package)
            self.select(opened.invocation, "moveBack")
            page = opened.current_page
            self.assertEqual(page.source.currentData(), _PRIOR)
            self.select(page.source, {"source": "literal"})
            QTest.mouseClick(opened.confirm, Qt.MouseButton.LeftButton)
            self.assertTrue(opened.isVisible())
            self.assertIn("勾选", opened.status.text())
            for i in range(page.fixed.count()):
                item = page.fixed.item(i)
                if item.data(Qt.ItemDataRole.UserRole) == "C9":
                    item.setCheckState(Qt.CheckState.Checked)
                    break
            self.adopt(opened)
            self.assertEqual(_call(opened.project, "moveBack")["parameters"],
                             {"members": ["C9"], "target": {"region": "H"}})

    def test_cancel_and_older_version_keep_original_project(self):
        project = _project()
        dialog = self.open(project)
        self.select(dialog.invocation, "claim")
        self.select(dialog.current_page.source, _ACTOR)
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(dialog.project, project)
        old = self.open(_project("0.2.11"))
        self.assertFalse(old.confirm.isEnabled())
        self.assertIn("0.2.12", old.status.text())


if __name__ == "__main__":
    unittest.main()

