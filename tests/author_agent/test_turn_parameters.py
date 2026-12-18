"""Offline assistant preview, human adoption and subsequent Qt editing."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from python.author_agent.provider import drive
from python.author_agent.session import AuthorSession
from python.author_agent.tools import call_tool
from python.native_author.rules_document import read_rules_project
from tests.author_agent import test_board_handoff as board
from tests.author_agent.test_provider import ScriptedProvider, invoke

EXAMPLES = Path(__file__).resolve().parents[2] / "examples/rules-v1"
COLOR = EXAMPLES / "color-discard/色路接力·全局·工程.json"


def proposal():
    return ScriptedProvider([invoke("list_turn_parameters")],
                            [invoke("edit_turn_parameter", parameter_id="targetScore", value=120),
                             invoke("compile"), invoke("preview_changes")], [])


class TurnParameters(TestCase):
    def test_invalid_then_new_candidate(self):
        doc = read_rules_project(COLOR.read_text(encoding="utf8")).package
        s = AuthorSession(doc, "demo")
        request = s.request("edit_turn_parameter", parameter_id="targetScore", value=130)
        for key, value in (("other", 1), ("reportPenalty", 9), ("targetScore", 0), ("targetScore", True)):
            got = call_tool(s, s.request("edit_turn_parameter", parameter_id=key, value=value))
            self.assertFalse(got["ok"], got)
            self.assertEqual(s.candidate, doc)
        provider = proposal()
        self.assertTrue(drive(s, provider, "获胜分数改为120分")["ok"])
        available = provider.requests[1]["feedback"][0]["data"]["parameters"]
        self.assertIn(dict(id="targetScore", name="获胜分数", value=200), available)
        self.assertEqual(len(s.changes()), 1)
        self.assertFalse(call_tool(s, request)["ok"])
        self.assertEqual(s.undo(s.apply(doc, "demo"), "demo"), doc)


class QtTurnHandoff(TestCase):
    @classmethod
    def setUpClass(cls):
        board.QtBoardHandoffTests.setUpClass()
        cls.app = board.QtBoardHandoffTests.app

    wait = board.QtBoardHandoffTests.wait
    open_window = board.QtBoardHandoffTests.open_window
    assistant = board.QtBoardHandoffTests.assistant
    modal = board.QtBoardHandoffTests.modal

    def test_preview_then_continue_manually(self):
        original = COLOR.read_bytes()
        with TemporaryDirectory() as d:
            path = Path(d) / "接牌.json"
            path.write_bytes(original)
            window = self.open_window(path)
            dialog = self.assistant(window, proposal(), "获胜分数改为120分")
            self.wait(lambda: dialog.pending is None)
            self.assertTrue(dialog.adopt.isEnabled(), dialog.message.text())
            self.assertIn("获胜分数 200 → 120", dialog.message.text())
            self.assertEqual(path.read_bytes(), original)
            dialog.adopt.click()
            dialog.save.click()
            dialog.reject()
            window.hide()
            reopened = self.open_window(path)

            def edit(form):
                control = form.editors["match-discard/1"].amounts["targetScore"][0]
                self.assertEqual(control.text(), "120")
                control.setText("180")
                form.confirm.click()
                self.assertFalse(form.isVisible())

            self.modal(reopened.turn_policy_editor_button.click, edit)
            self.assertTrue(reopened.save_project(), reopened.status_label.text())
            setup = self.open_window(path).applied["document"]["initialSetup"]
            self.assertEqual(setup["turnPolicy"]["rules"]["effects"]["targetScore"], 180)
        self.assertEqual(COLOR.read_bytes(), original)
