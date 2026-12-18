"""E04a: native F.INPUT, actual card candidates, F.LOCK, and player submission."""
import json
from pathlib import Path
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from native_author.live_flow_dialog import LiveFlowDialog
from native_author.play_action_dialog import PlayActionDialog
from region_event_session import RegionEventSessionManager


_FIXTURE = (Path(__file__).resolve().parents[2]
            / "reports/codex/initial-demo/lg1/c/l0/甲出牌-导出.json")
_PLAYER = "甲"


def _document(*, include_choice=True):
    doc = json.loads(_FIXTURE.read_bytes())
    doc.update(schemaVersion="0.2.12", semanticVersion="0.2.12")
    field = "pickCard" if include_choice else "chosen"
    doc["definitions"][0]["fields"] = [field]
    row = {"id": "pick", "stateId": "S_wait", "mode": "all", "participantRefs": [_PLAYER]}
    if include_choice:
        row["cardChoice"] = {"inputField": field, "regionByPlayer": {_PLAYER: "H"}}
        doc["initialSetup"]["cards"].append({"id": "outside", "definitionId": "nine"})
        doc["initialSetup"]["placements"].append({
            "member": "outside", "region": "D", "facing": "face_up",
        })
        call = doc["invocations"][0]
        call["methodBinding"]["methodId"] = "Z.FACE"
        call["parameters"] = {"facing": "face_down", "member": {"$source": {
            "source": "lockedInput", "roundId": "pick", "field": field,
        }}}
    doc["flows"][0]["inputRounds"] = [row]
    return doc


class LockedMemberDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def session(self, *, include_choice=True):
        manager = RegionEventSessionManager()
        opened = manager.open({"package": _document(include_choice=include_choice),
                               "planSource": "author", "entries": [{"eventId": "play"}]})
        self.assertTrue(opened["ok"], opened)
        return manager.sessions[opened["sessionId"]]

    def show(self, dialog):
        dialog.show()
        self.app.processEvents()
        self.addCleanup(dialog.close)
        return dialog

    def click(self, button):
        self.assertTrue(button.isEnabled())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def test_real_locked_input_uses_declared_key_and_flips_only_selected_card(self):
        session = self.session()
        rt = session.runtime
        dialog = self.show(LiveFlowDialog(session))
        self.assertFalse(dialog.play.isEnabled())
        self.click(dialog.begin)
        self.assertEqual(rt.input_binding["invocationSpecId"], "playCard")
        self.assertEqual(dialog.players.currentText(), _PLAYER)
        self.assertTrue(dialog.card.isVisible())
        self.assertFalse(dialog.answer.isVisible())
        self.assertEqual([dialog.card.itemData(i) for i in range(dialog.card.count())],
                         [None, "C9"])
        self.assertFalse(dialog.submit.isEnabled())

        dialog.card.addItem("无效的旧候选", "outside")
        dialog.card.setCurrentIndex(dialog.card.findData("outside"))
        self.click(dialog.submit)
        self.assertIn("已失效", dialog.notice.text())
        self.assertEqual(len(rt.input_round.responses), 0)
        self.assertEqual(dialog.card.findData("outside"), -1)
        dialog.card.setCurrentIndex(dialog.card.findData("C9"))
        self.click(dialog.submit)
        self.assertEqual(rt.input_round.responses[_PLAYER], {"pickCard": "C9"})
        self.assertFalse(rt.input_sealed)
        self.assertFalse(dialog.play.isEnabled())
        self.assertEqual(rt.state.placements["C9"].facing, "face_up")

        self.click(dialog.lock)
        self.assertEqual(rt.locked_snapshot("S"), {_PLAYER: {"pickCard": "C9"}})
        self.assertIn("代玩家操作", dialog.input_hint.text())
        self.assertFalse(dialog.play.isEnabled())
        self.assertEqual(rt.state.placements["C9"].facing, "face_up")
        dialog.close()

        player = self.show(PlayActionDialog(session))
        self.assertEqual(player.actions.currentData()["invocationSpecId"], "playCard")
        self.click(player.submit)
        self.assertEqual(player.last_receipt.status, "accepted", player.receipt.toPlainText())
        self.assertEqual(rt.state.placements["C9"].facing, "face_down")
        self.assertEqual(rt.state.placements["outside"].facing, "face_up")
        self.assertEqual(rt.flow_states, {"S": "S_done"})

    def test_ordinary_response_remains_a_chosen_text(self):
        session = self.session(include_choice=False)
        dialog = self.show(LiveFlowDialog(session))
        self.click(dialog.begin)
        self.assertTrue(dialog.answer.isVisible())
        self.assertFalse(dialog.card.isVisible())
        QTest.keyClicks(dialog.answer, "east")
        self.click(dialog.submit)
        self.assertEqual(session.runtime.input_round.responses[_PLAYER], {"chosen": "east"})
        self.click(dialog.lock)
        self.assertTrue(session.runtime.input_sealed)
        self.assertTrue(dialog.play.isEnabled())


if __name__ == "__main__":
    unittest.main()

