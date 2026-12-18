"""LG1 E02b integrated Qt author session and saved control regressions."""
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "python")]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from native_author.live_flow_dialog import LiveFlowDialog
from region_event_session import RegionEventSessionManager
from tests.rules_v1.runtime.test_flow_start import opening_document


def game(method, params):
    doc = opening_document()
    doc["flows"].append({"id": "child", "states": ["turn"]})
    doc["flows"][0]["inputRounds"] = [
        {"id": "input", "stateId": "wait", "mode": "all", "participantRefs": ["p1"]}]
    doc["initialSetup"]["flowStart"]["states"][0]["input"] = "locked"
    event = next(e for e in doc["events"] if e["id"] == "move")
    event.pop("control", None)
    event["segments"]["resultInvocationIds"].append("go")
    doc["events"].append(dict(id="return", flowId="child", priority=5, binding={"state": "turn"},
                              segments={"paymentInvocationIds": [], "resultInvocationIds": ["back"]}))
    for key, flow, ev, action, args in (("back", "child", "return", "F.FINISH", {}),
                                       ("go", "game", "move", method, params)):
        doc["invocations"].append({"id": key, "eventId": ev, "flowId": flow,
                                   "receiverBinding": {"kind": "flow", "instanceId": "$flow"},
                                   "methodBinding": {"methodId": action}, "parameters": args})
    return doc


def start(manager, doc):
    return manager.open({"package": doc, "planSource": "author", "entries": [{"eventId": "move"}]})


class FlowActions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_submit_and_lock_then_enter_switch_or_finish(self):
        for action, params in (("F.ENTER", {"stateId": "done"}),
                               ("F.TRANSITION", {"targetState": "done"}),
                               ("F.FINISH", {}), ("F.START_CHILD", {"childFlow": "child", "params": {}})):
            with self.subTest(action=action):
                manager = RegionEventSessionManager()
                reply = start(manager, game(action, params))
                self.assertTrue(reply["ok"], reply)
                d = LiveFlowDialog(manager.sessions[reply["sessionId"]])
                root = d.instance
                self.assertFalse(d.play.isEnabled())
                d.begin.click()
                self.assertFalse(d.lock.isEnabled())
                self.assertEqual(d.players.currentText(), "p1")
                d.answer.setText("east")
                d.submit.click()
                for operation in ("step", "run"):
                    denied = manager.command(reply["sessionId"], "early-" + operation, operation, {})
                    self.assertFalse(denied["ok"])
                    self.assertEqual(d.rt.flow_instance("game"), root)
                    self.assertEqual(len(d.session.port.pending_events), 1)
                d.lock.click()
                self.assertTrue(d.rt.input_sealed, d.notice.text())
                d.play.click()
                self.assertEqual(d.rt.state.cardValues["tokenA"]["x"], 2, d.notice.text())
                if action == "F.START_CHILD":
                    self.assertEqual(d.flow, "child")
                    self.assertFalse(d.rt.is_active_flow("game"))
                    d.play.click()
                    self.assertEqual((d.flow, d.instance), ("game", root))
                    self.assertTrue(d.rt.input_sealed)
                elif action == "F.FINISH":
                    self.assertFalse(d.rt.flow_states)
                    self.assertFalse(d.play.isEnabled())
                else:
                    self.assertEqual(d.rt.flow_states, {"game": "done"})
                    self.assertNotEqual(root, d.instance)
                d.close()

    def test_wrong_target_or_second_control_rejected_before_payment(self):
        manager = RegionEventSessionManager()
        doc = game("F.TRANSITION", {"targetState": "absent"})
        self.assertFalse(start(manager, doc)["ok"])
        doc = game("F.FINISH", {})
        next(e for e in doc["events"] if e["id"] == "move")["control"] = {"transition": "done"}
        self.assertFalse(start(manager, doc)["ok"])
        self.assertFalse(manager.sessions)
