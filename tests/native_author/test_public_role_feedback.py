"""Public role results in the live multiplayer input window."""
import unittest

from PySide6.QtWidgets import QApplication

from native_author.debug_session import DebugSession
from native_author.input_dialog import InputInspectorDialog
from native_author.rules_window import RulesWindow
from tests.rules_v1.runtime import test_defer_role as deferred
from tests.rules_v1.runtime import test_role_outcomes as outcomes
from tests.rules_v1.runtime.test_role_rules import SEATS


class PublicRoleFeedbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def inspector(self, manager, live):
        window = RulesWindow()
        self.addCleanup(window.deleteLater)
        control = DebugSession(manager, live.session_id, generation=window._debug_generation())
        window._debug_session = control
        dialog = InputInspectorDialog(window, control)
        self.addCleanup(dialog.close)
        dialog.resize(440, 390)
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_latest_public_ballot_updates_from_runoff_to_elimination_and_win(self):
        match = outcomes.RoleOutcomesTests()
        match.setUp()
        doc = outcomes.project(vote_only=True)
        profile = doc["initialSetup"]["roleRules"]
        profile["factions"][2]["win"] = "parity"
        profile["revealOnDeath"] = True
        match.start(doc, "day")
        dialog = self.inspector(match.manager, match.session)
        self.assertEqual(dialog.current_step.text(), "game / day")
        self.assertEqual(dialog.public_feedback.text(), "")

        hunter, shade = match.roles["hunter"][0], match.roles["shade"][0]
        match.bind()
        for voter, target in match.tied_votes(hunter, shade).items():
            match.submit(voter, target)
        match.settle("eliminate", "day")
        dialog.refresh()
        self.assertIn(f"{hunter} 2 票", dialog.public_feedback.text())
        self.assertIn(f"{shade} 2 票", dialog.public_feedback.text())
        tied = "、".join(seat for seat in SEATS if seat in (hunter, shade))
        self.assertIn(f"本轮仅可投给并列最高票的席位：{tied}", dialog.public_feedback.text())
        self.assertNotIn("已出局", dialog.public_feedback.text())

        match.bind()
        for seat in SEATS:
            match.submit(seat, shade if seat == hunter else hunter)
        match.settle("eliminate", "day")
        dialog.refresh()
        text = dialog.public_feedback.text()
        self.assertIn(f"{hunter} 3 票", text)
        self.assertIn(f"{shade} 1 票", text)
        self.assertIn(f"已出局：{hunter}", text)
        self.assertIn("获胜：shade", text)
        self.assertNotIn("本轮仅可投给", text)
        self.assertNotIn("hunter", text)
        self.assertNotIn("watch", text)

    def test_pending_death_and_private_inspection_are_absent_from_feedback(self):
        match = deferred.DeferredRoleTests()
        match.setUp()
        match.open_game(deferred.project())
        dialog = self.inspector(match.manager, match.session)
        seer = match.roles["seer"][0]
        shade = match.roles["shade"][0]
        match.nominate([seer] * len(match.roles["shade"]))
        dialog.refresh()
        self.assertEqual(dialog.current_step.text(), "game / lookout")
        self.assertEqual(dialog.public_feedback.text(), "")

        match.inspect(shade)
        dialog.refresh()
        self.assertEqual(dialog.current_step.text(), "game / guard")
        self.assertEqual(dialog.public_feedback.text(), "")
        match.bind()
        match.submit(match.roles["hunter"][0], None)
        match.run_event("protect", "night")
        dialog.refresh()
        self.assertEqual(dialog.public_feedback.text(), f"已出局：{seer}")
