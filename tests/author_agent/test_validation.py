import tempfile
from pathlib import Path
import unittest
from .test_tools import sample, flip, call_tool, AuthorSession, load_sample_project
from python.native_author.rules_document import read_rules_project, save_rules_project
from python.author_agent.validation import playtest

SETUP = dict(regions=[dict(id="table", members=["token"], ordered=False)])
GOAL = dict(eventId="qaFace", member="token", facing="face_up", region="table")


class Execution(unittest.TestCase):
    def test_roundtrip(self):
        s = AuthorSession(sample(), "a")
        self.assertTrue(playtest(s.original, SETUP, dict(GOAL, facing="face_down"))["ok"])
        self.assertTrue(call_tool(s, flip(s))["ok"])
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder)/"翻面.json"
            self.assertTrue(save_rules_project(s.candidate, file).ok)
            q = read_rules_project(file.read_text(encoding="utf8")).package
            ran = playtest(q, SETUP, GOAL)
            self.assertTrue(ran["ok"], ran)
            self.assertEqual(ran["actual"]["facing"], "face_up")

    def test_command_is_not_result(self):
        bad = playtest(sample(), {}, GOAL)
        self.assertTrue(bad["commandOk"])
        self.assertEqual(bad["stage"], "result_error")
        refused = playtest(load_sample_project(), dict(regions=[
            dict(id="table", members=["pawnA"], ordered=False)]), dict(GOAL, member="pawnA"))
        self.assertFalse(refused["ok"])
        self.assertIn("pawnA", str(refused["diagnostics"]))

    def test_event_only_and_false_settlement(self):
        s = AuthorSession(sample(), "x")
        check = lambda **goal: call_tool(s, s.request(
            "playtest", setup=SETUP, expected=dict(eventId="qaFace", **goal)))
        self.assertTrue(check()["ok"])
        self.assertFalse(check(scores={"p1": 3})["ok"])
        self.assertFalse(check(facing="face_down")["ok"])

    def test_retired_source_cannot_satisfy_sequence(self):
        from copy import deepcopy
        q = sample()
        doc = q["document"]
        step = deepcopy(doc["events"][0])
        op = deepcopy(doc["invocations"][0])
        step.update(id="second", priority=2, segments=dict(
            resultInvocationIds=["another"], paymentInvocationIds=[]))
        op.update(id="another", eventId="second")
        op["parameters"][1]["facing"] = "face_up"
        doc["events"].append(step)
        doc["invocations"].append(op)
        result = playtest(q, SETUP, dict(GOAL, eventId="second", preceding=["qaFace"]))
        self.assertFalse(result["ok"])
        self.assertEqual(result["stage"], "expected")
        self.assertEqual([e["eventId"] for e in result["executed"]], ["qaFace"])

    def test_public_round(self):
        from .test_high_card import _round_project
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder)/"比较.json"
            self.assertTrue(save_rules_project(_round_project(9, 4), file).ok)
            s = AuthorSession(read_rules_project(file.read_text(encoding="utf8")).package, "r")
            args = dict(flow_id="round", choices={"north": "left", "south": "right"},
                        expected=dict(exit="win", scores={"northTable": 1, "southTable": 0},
                                      lifecycle="ended"))
            result = call_tool(s, s.request("play_choices", **args))
            self.assertTrue(result["ok"], result)
            args["expected"]["exit"] = "tie"
            self.assertFalse(call_tool(s, s.request("play_choices", **args))["ok"])
            args["choices"] = {"north": "right", "south": "left"}
            bad = call_tool(s, s.request("play_choices", **args))
            self.assertEqual(bad["diagnostics"][0]["fieldPath"], "$.choices.north")
