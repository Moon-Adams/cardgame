"""The Qt player controls exercise the real compiled E02c submission path."""
import os
import unittest
from dataclasses import replace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from native_author.play_action_dialog import PlayActionDialog
from region_event_session import RegionEventSessionManager


def e02c_document(capacity):
    return {
        "schemaVersion": "0.2.11", "semanticVersion": "0.2.11",
        "packageId": "qt-player-action", "revision": 1,
        "definitions": [
            {"id": "p1", "kind": "player"}, {"id": "p2", "kind": "player"},
            {"id": "H", "kind": "region"},
            {"id": "D", "kind": "region", "body": {"capacities": {"members": capacity}}},
            {"id": "card", "kind": "material", "body": {"materialKind": "card",
                "cardAttributes": {"value": {"type": "integer", "default": 9}}}},
        ],
        "flows": [{"id": "game", "states": ["S_wait", "S_done"]}],
        "events": [{
            "id": "move", "flowId": "game", "priority": 5, "binding": {"state": "S_wait"},
            "segments": {"paymentInvocationIds": [], "resultInvocationIds": ["play", "advance"]},
        }],
        "invocations": [
            {"id": "play", "flowId": "game", "eventId": "move",
             "receiverBinding": {"kind": "region", "instanceId": "H"},
             "methodBinding": {"methodId": "Z.TRANSFER"},
             "parameters": {"members": ["C9"], "target": {"region": "D"}}},
            {"id": "advance", "flowId": "game", "eventId": "move",
             "receiverBinding": {"kind": "flow", "instanceId": "$flow"},
             "methodBinding": {"methodId": "F.TRANSITION"},
             "parameters": {"targetState": "S_done"}},
        ],
        "initialSetup": {
            "cards": [{"id": "C9", "definitionId": "card"}],
            "placements": [{"member": "C9", "region": "H"}],
            "flowStart": {
                "version": "flow-start/1", "flowId": "game", "entryState": "S_wait",
                "groups": [{"id": "turn", "states": ["S_wait", "S_done"]}],
                "startEvents": [],
                "states": [
                    {"id": "S_wait", "actors": ["p1"], "input": "open", "enterEvents": []},
                    {"id": "S_done", "actors": [], "input": "locked", "enterEvents": []},
                ],
            },
        },
    }


class TestPlayActionDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def open_dialog(self, capacity=2):
        manager = RegionEventSessionManager()
        opened = manager.open({
            "package": e02c_document(capacity), "planSource": "author", "entries": [{"eventId": "move"}],
        })
        self.assertTrue(opened["ok"], opened)
        dialog = PlayActionDialog(manager.sessions[opened["sessionId"]])
        self.addCleanup(dialog.close)
        return dialog

    def test_player_projection_submit_and_replay_use_the_same_match(self):
        dialog = self.open_dialog()
        runtime = dialog.rt
        dialog.players.setCurrentText("p2")
        self.assertFalse(dialog.submit.isEnabled())
        dialog.players.setCurrentText("p1")
        self.assertEqual(dialog.actions.count(), 1)
        self.assertEqual(dialog.actions.currentText(), "play")
        for part in ("C9", "来源区 H", "目标区 D"):
            self.assertIn(part, dialog.details.text())
        self.assertIn("S_wait", dialog.where.text())
        self.assertIn("H  ·  C9", dialog.projection.toPlainText())
        self.assertTrue(dialog.session.port.pending_events)
        source = runtime.flow_instance("game")

        with patch.object(runtime, "submit_invocation", wraps=runtime.submit_invocation) as real_submit:
            dialog.submit.click()
            request = dialog.last_request
            receipt = dialog.last_receipt
            committed = runtime.revision
            self.assertEqual(receipt.status, "accepted", dialog.receipt.toPlainText())
            self.assertIn("执行成功", dialog.receipt.toPlainText())
            self.assertIn(request.requestId, dialog.receipt.toPlainText())
            self.assertIn("S_done", dialog.where.text())
            self.assertIn("D  ·  C9", dialog.projection.toPlainText())
            self.assertNotEqual(runtime.flow_instance("game"), source)
            self.assertFalse(dialog.session.port.pending_events)
            self.assertFalse(dialog.submit.isEnabled())

            dialog.replay.click()
            self.assertIs(real_submit.call_args.args[0], request)
            self.assertIs(dialog.last_receipt, receipt)
            self.assertEqual(runtime.revision, committed)
            self.assertIn("原请求重放", dialog.receipt.toPlainText())

        changed = replace(request, params={"target": {"region": "H"}})
        self.assertEqual(runtime.submit_invocation(changed).status, "conflict")
        foreign = replace(request, matchId="foreign-match")
        self.assertEqual(runtime.submit_invocation(foreign).publicReason, "cross-match")
        self.assertEqual(runtime.revision, committed)

    def test_capacity_failure_keeps_waiting_view_and_failure_receipt(self):
        dialog = self.open_dialog(capacity=0)
        runtime = dialog.rt
        self.assertTrue(dialog.submit.isEnabled())
        revision = runtime.revision
        dialog.submit.click()
        request, reply = dialog.last_request, dialog.last_receipt
        self.assertEqual(runtime.receipts[request.requestId].status, "accepted")
        self.assertEqual(reply.status, "rejected")
        self.assertIn("capacity", reply.publicReason.lower())
        self.assertIn("执行失败", dialog.receipt.toPlainText())
        self.assertIn(reply.publicReason, dialog.receipt.toPlainText())
        dialog.resize(420, 445)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.width(), 420)
        scroll = dialog.receipt.verticalScrollBar()
        if scroll.maximum() > 0:
            self.assertTrue(scroll.isVisibleTo(dialog))
        for widget in (dialog.details, dialog.submit, dialog.replay, dialog.receipt, dialog.projection):
            self.assertTrue(widget.isVisibleTo(dialog))
            self.assertTrue(dialog.rect().contains(widget.geometry()), widget.geometry())
        self.assertIn("S_wait", dialog.where.text())
        self.assertIn("H  ·  C9", dialog.projection.toPlainText())
        self.assertTrue(dialog.session.port.pending_events)
        dialog.replay.click()
        self.assertIs(dialog.last_receipt, reply)
        self.assertEqual(runtime.revision, revision)


if __name__ == "__main__":
    unittest.main()
