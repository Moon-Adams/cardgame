import unittest
from python.native_author.rules_assembly import load_sample_project
from python.author_agent.session import AuthorSession
from python.author_agent.tools import call_tool


def sample():
    q = load_sample_project()
    q["document"]["invocations"][0]["parameters"][0]["member"] = "token"
    return q


def flip(s, facing="face_up", op="qaFaceOp"):
    return s.request("edit_invocation", invocation_id=op, bindings={"facing": facing})


class Tools(unittest.TestCase):
    def test_transaction(self):
        original = sample()
        s = AuthorSession(original, "demo-1")
        req = flip(s)
        got = call_tool(s, req)
        self.assertTrue(got["ok"], got)
        self.assertEqual(got["changes"], [dict(path="$.document.invocations[0].parameters[1].facing",
                                              old="face_down", new="face_up")])
        for bad in (req, flip(s, "unknown"), flip(s, op="missing"), s.request("shell")):
            self.assertFalse(call_tool(s, bad)["ok"])
        self.assertEqual(s.revision, 1)
        self.assertEqual(original, sample())
        self.assertEqual(call_tool(s, s.request("list_objects", id="pawnA"))["data"][0]["definitionId"], "token")
        s.cancel()
        self.assertFalse(call_tool(s, flip(s, "face_down"))["ok"])

    def test_from_scratch_and_invalidation(self):
        s = AuthorSession(sample(), "new")
        for name, args in [("new_project", dict(package_id="trial")),
                           ("create_material", dict(kind="card", material_id="red")),
                           ("edit_attribute", dict(operation="add", material_id="red",
                                                   name="rank", type="integer", value=7))]:
            result = call_tool(s, s.request(name, **args))
            self.assertTrue(result["ok"], result)
            self.assertIsNone(s.validation)
            self.assertIsNone(s.preview)
            for check in ("validate", "preview_changes"):
                self.assertTrue(call_tool(s, s.request(check))["ok"])
        self.assertTrue(s.new_document)
        self.assertEqual(s.apply(sample(), "new")["document"]["packageId"], "trial")
        self.assertNotIn("'files':", str(s.changes()))
