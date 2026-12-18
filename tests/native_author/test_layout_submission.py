"""Action layout visibility intersects with, and never extends, the current seat's authority."""
from unittest import TestCase
from PySide6.QtWidgets import QApplication, QPushButton
from native_author.play_action_dialog import PlayActionDialog
from region_event_session import RegionEventSessionManager
from tests.native_author.test_play_action_dialog import e02c_document


class LayoutSubmissionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_same_point_roundtrip(self):
        doc = e02c_document(2)
        doc["presentation"] = {
            "canvas": {"width": 640, "height": 360},
            "elements": [dict(id=key, x=52, y=40, width=112, height=42, zIndex=i,
                              binding=dict(invocationSpecId="play"), kind="button", style=dict(text=label))
                         for i, (key, label) in enumerate([("a", "出牌"), ("b", "接手")])],
            "actorVisibility": [dict(elementId="a", actors=["p1"]), dict(elementId="b", actors=["p2"])]
        }
        manager = RegionEventSessionManager()
        opened = manager.open(dict(package=doc, planSource="author", entries=[dict(eventId="move")]))
        self.assertTrue(opened["ok"], opened)
        d = PlayActionDialog(manager.sessions[opened["sessionId"]])
        self.addCleanup(d.close)
        d.show()
        self.app.processEvents()
        old, = d.board.widget().findChildren(QPushButton)
        self.assertEqual(old.geometry().getRect(), (52, 40, 112, 42))
        d.players.setCurrentText("p2")
        self.assertTrue(d.board.isHidden())
        old.click()
        self.assertIsNone(d.last_receipt)
        d.players.setCurrentText("p1")
        b, = d.board.widget().findChildren(QPushButton)
        self.assertEqual(b.text(), "出牌")
        b.click()
        self.assertEqual(d.last_receipt.status, "accepted")
        self.assertEqual(d.rt.state.placements["C9"].region_id, "D")
        self.assertTrue(d.board.isHidden())
        d.replay.click()
        self.assertEqual(d.last_receipt.status, "accepted")
        self.assertEqual(d.rt.revision, 2)
