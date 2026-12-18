"""E04b. Run from the same compiled game on both sides of a local restart."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QFileDialog
from native_author.play_action_dialog import PlayActionDialog
from native_author.rules_window import RulesWindow
from region_event_session import RegionEventSessionManager
from rules_v1.runtime.region_commit import ResumeMatch
from tests.native_author.test_event_scope_lg1 import played, subscription_document


class JournalTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "甲的对局.sqlite"

    def read(self):
        manager = RegionEventSessionManager()
        result = manager.open({"package": subscription_document(), "planSource": "author",
                               "entries": [{"eventId": "move"}]}, resume_path=ResumeMatch(self.path))
        self.assertTrue(result["ok"], result)
        return manager, manager.sessions[result["sessionId"]]

    def test_freeze_choose_restore_and_replay(self):
        m, sid, s = played()
        rev = s.runtime.revision
        m.save_match(sid, self.path)
        self.assertTrue(m.freeze_region_checkpoint(sid, "freeze")["ok"])
        n, t = self.read()
        self.assertEqual(s.checkpoints, t.checkpoints)
        self.assertTrue(next(iter(t.checkpoints.values())).candidates[0].write_set)
        first = n.arbitrate_region_checkpoint(sid, "arb")
        self.assertTrue(first["ok"], first)
        other, restored = self.read()
        self.assertEqual(t.port.pending_events, restored.port.pending_events)
        self.assertEqual(t.quota_used, restored.quota_used)
        self.assertEqual(t.runtime.rng.getstate(), restored.runtime.rng.getstate())
        self.assertEqual(other.advance_checkpoint(sid, "late", rev - 1)["stage"], "revision")
        outcome = other.advance_checkpoint(sid, "next", rev)
        self.assertTrue(outcome["ok"], outcome)
        self.assertGreater(restored.runtime.revision, rev)
        last, again = self.read()
        self.assertEqual(again.runtime.flow_states["game"], "S_wait")
        self.assertEqual(again.runtime.receipts, s.runtime.receipts)
        pos = again.journal.position
        self.assertEqual(last.advance_checkpoint(sid, "next", rev), outcome)
        self.assertEqual(last.advance_checkpoint(sid, "next", rev + 1)["stage"], "command_conflict")
        self.assertEqual(pos, again.journal.position)

    def test_other_window_cannot_replace_newer_snapshot(self):
        m, sid, s = played()
        m.save_match(sid, self.path)
        n, t = self.read()
        self.assertTrue(m.freeze_region_checkpoint(sid, "win")["ok"])
        result = n.freeze_region_checkpoint(sid, "lose")
        self.assertEqual(result["stage"], "save")
        self.assertFalse(t.checkpoints)
        self.assertNotIn("lose", t.command_receipts)
        self.assertEqual(self.read()[1].checkpoints, s.checkpoints)

    def test_rules_window_saves_resumes_and_keeps_match_after_bad_path(self):
        app = QApplication.instance() or QApplication([])
        w = RulesWindow()
        self.addCleanup(w.close)
        w.applied = {"format": "cardgame-rules-project", "formatVersion": "1.0.0",
                     "document": subscription_document(), "materialImports": []}
        w._refresh_all()
        w.navigation["运行调试"].click()
        w.debug_event_box.setCurrentText("move")
        w.debug_button.click()
        self.assertTrue(w._debug_attempt and w._debug_attempt.ok, w.status_label.text())
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(self.path), "")):
            w.save_match_button.click()
        self.assertTrue(self.path.is_file(), w.status_label.text())
        ctrl = w._debug_session
        s = ctrl.manager.sessions[ctrl.session_id]
        dlg = PlayActionDialog(s, w)
        dlg.submit.click()
        self.assertEqual(dlg.last_receipt.status, "accepted", dlg.receipt.toPlainText())
        dlg.close()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "")):
            w.resume_match_button.click()
        current = w._debug_session
        restored = current.manager.sessions[current.session_id]
        self.assertIsNot(s, restored, w.status_label.text())
        self.assertNotEqual(ctrl.next_command_id(), current.next_command_id())
        self.assertEqual(restored.runtime.state.member_index()["C9"], "D")
        self.assertEqual(restored.runtime.receipts, s.runtime.receipts)
        previous = restored.journal.position
        retry = PlayActionDialog(restored, w)
        self.assertTrue(retry.replay.isEnabled())
        retry.replay.click()
        self.assertEqual(dlg.last_receipt, retry.last_receipt)
        self.assertEqual(previous, restored.journal.position)
        retry.players.setCurrentText("p2")
        self.assertFalse(retry.replay.isEnabled())
        self.assertFalse(retry.receipt.toPlainText())
        retry.close()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path) + ".bad", "")):
            w.resume_match_button.click()
        self.assertIs(current, w._debug_session)
        self.assertIn("恢复失败", w.status_label.text())
