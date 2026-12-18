import unittest

from python.author_agent.provider import drive, MAX_TOOL_CALLS
from python.author_agent.session import AuthorSession
from .test_provider import ScriptedProvider, edit, invoke
from .test_tools import sample
from .test_validation import GOAL, SETUP


class RepairTests(unittest.TestCase):
    def test_bad_invocation_id_repaired_then_playtest_passes(self):
        session = AuthorSession(sample(), "repair")
        provider = ScriptedProvider(
            [edit("missing")], [edit()], [invoke("playtest", setup=SETUP, expected=GOAL)], [],
        )
        result = drive(session, provider, "把桌上 token 翻到正面")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["outcome"], "repaired")
        self.assertEqual(result["verification"], "playtest_passed")
        failure = provider.requests[1]["feedback"][0]["diagnostics"][0]
        self.assertEqual(failure["objectId"], "missing")
        self.assertEqual(failure["fieldPath"], "$.document.invocations")
        event = result["records"][2]["data"]
        self.assertEqual(event["stage"], "completed")
        self.assertEqual(event["actual"]["facing"], "face_up")
        self.assertEqual(result["revision"], 1)
        self.assertEqual(session.original, sample())

    def test_failed_event_cannot_be_cleared_by_compile_or_read(self):
        session = AuthorSession(sample(), "event-failure")
        provider = ScriptedProvider(
            [edit()], [invoke("playtest", setup={}, expected=GOAL)],
            [invoke("compile"), invoke("get_project")], [],
        )
        result = drive(session, provider, "把桌上 token 翻到正面")
        self.assertFalse(result["ok"])
        self.assertEqual(result["outcome"], "manual")
        self.assertEqual(result["diagnostics"][0]["stage"], "result_error")
        self.assertTrue(result["records"][1]["data"]["commandOk"])
        self.assertEqual(result["records"][1]["data"]["stage"], "result_error")
        self.assertEqual(result["changes"][0]["new"], "face_up")
        self.assertEqual(session.original, sample())

    def test_result_error_repaired_by_repeating_playtest_with_setup(self):
        session = AuthorSession(sample(), "retry-test")
        provider = ScriptedProvider(
            [edit()], [invoke("playtest", setup={}, expected=GOAL)],
            [invoke("playtest", setup=SETUP, expected=GOAL)], [],
        )
        result = drive(session, provider, "把桌上 token 翻到正面")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["outcome"], "repaired")
        self.assertEqual(result["verification"], "playtest_passed")
        previous = provider.requests[2]["feedback"][-1]
        self.assertFalse(previous["ok"])
        self.assertEqual(previous["data"]["stage"], "result_error")
        self.assertIn("unknown member reference", previous["diagnostics"][0]["message"])
        self.assertEqual(previous["data"]["expected"]["facing"], "face_up")

    def test_repeated_calls_hand_back_control(self):
        session = AuthorSession(sample(), "repeat")
        provider = ScriptedProvider([edit("missing")], [edit("missing")])
        result = drive(session, provider, "把桌上 token 翻到正面")
        self.assertEqual(result["outcome"], "manual")
        self.assertEqual(result["tool_calls"], 2)
        self.assertEqual(result["diagnostics"][0]["stage"], "no_progress")
        self.assertEqual(session.revision, 0)

    def test_twelve_attempts_then_no_more_dispatch(self):
        session = AuthorSession(sample(), "budget")
        provider = ScriptedProvider(
            *([invoke("list_objects", id=f"reader{index}")] for index in range(MAX_TOOL_CALLS)),
            [edit()],
        )
        result = drive(session, provider, "把桌上 token 翻到正面")
        self.assertEqual(result["outcome"], "manual")
        self.assertEqual(result["tool_calls"], MAX_TOOL_CALLS)
        self.assertEqual(result["diagnostics"][0]["stage"], "tool_budget")
        self.assertEqual(session.revision, 0)

    def test_only_two_repair_responses(self):
        session = AuthorSession(sample(), "repair-limit")
        provider = ScriptedProvider([edit("first")], [edit("second")], [edit("third")], [edit()])
        result = drive(session, provider, "把桌上 token 翻到正面")
        self.assertEqual(result["outcome"], "manual")
        self.assertEqual(result["repair_attempts"], 2)
        self.assertEqual(result["tool_calls"], 3)
        self.assertEqual(result["diagnostics"][0]["stage"], "repair_limit")
        self.assertEqual(session.revision, 0)

    def test_different_successful_goal_keeps_failed_goal_pending(self):
        session = AuthorSession(sample(), "goal")
        provider = ScriptedProvider(
            [edit()], [invoke("playtest", setup=SETUP, expected=dict(GOAL, region="discard"))],
            [invoke("playtest", setup=SETUP, expected=GOAL)], [],
        )
        result = drive(session, provider, "把桌上 token 翻到正面")
        self.assertFalse(result["ok"])
        self.assertEqual(result["verification"], "unverified")
        self.assertEqual(result["diagnostics"][0]["stage"], "expected")
        self.assertTrue(result["records"][2]["ok"])
