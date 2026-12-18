"""AA06 candidate edits and native author validation boundaries."""

from copy import deepcopy
import unittest

from python.author_agent.creation import SPECS, edit
from python.native_author.rules_assembly import load_sample_project


class CreationTests(unittest.TestCase):
    def setUp(self):
        self.project = edit({}, "new_project", {"package_id": "edit-example"})

    def test_blank_candidate_leaves_open_project_unchanged(self):
        original = load_sample_project()
        baseline = deepcopy(original)
        candidate = edit(original, "new_project", {"package_id": "fresh", "name": "空白"})
        self.assertEqual(original, baseline)
        self.assertEqual(candidate, {
            "format": "cardgame-rules-project", "formatVersion": "1.0.0",
            "document": {"schemaVersion": "0.2.9", "semanticVersion": "0.2.9",
                         "packageId": "fresh", "revision": 0,
                         "definitions": [], "metadata": {"name": "空白"}},
            "materialImports": [],
        })

    def test_snapshot_update_preserves_import_identity_and_existing_body(self):
        project = edit(self.project, "create_material", {
            "material_id": "card", "kind": "card", "package_id": "sample-materials"})
        base_snapshot = project["materialImports"][0]
        ranked = edit(project, "edit_attribute", {
            "material_id": "card", "operation": "add", "name": "rank",
            "type": "integer", "value": 4})
        current = ranked["materialImports"][0]
        self.assertEqual(current["importId"], base_snapshot["importId"])
        self.assertEqual(current["packageId"], "sample-materials")
        self.assertEqual(current["revision"], base_snapshot["revision"] + 1)
        self.assertNotEqual(current["contentDigest"], base_snapshot["contentDigest"])
        self.assertEqual(current["materials"][0]["body"]["cardAttributes"], {
            "rank": {"type": "integer", "default": 4}})
        self.assertEqual(base_snapshot["materials"][0]["body"]["cardAttributes"], {})
        self.assertEqual(ranked["document"], self.project["document"])
        previous = deepcopy(ranked)
        with self.assertRaisesRegex(ValueError, "整数"):
            edit(ranked, "edit_attribute", {"material_id": "card", "operation": "set",
                                           "name": "rank", "type": "integer", "value": True})
        self.assertEqual(ranked, previous)

    def test_material_edit_keeps_unselected_templates(self):
        project = load_sample_project()
        snapshot = deepcopy(project["materialImports"][0])
        before = deepcopy(project)
        updated = edit(project, "create_material", {
            "material_id": "dice", "kind": "die", "import_id": snapshot["importId"]})
        next_snapshot = updated["materialImports"][0]
        self.assertEqual(next_snapshot["materials"][:-1], snapshot["materials"])
        for key in ("assets", "files", "dependencies", "importId", "packageId"):
            self.assertEqual(next_snapshot[key], snapshot[key])
        self.assertEqual(updated["document"], before["document"])
        self.assertEqual(project, before)

    def test_event_segments_and_condition(self):
        p = edit(self.project, "edit_flow", {"flow_id": "story", "operation": "create",
                                              "states": ["begin", "done"]})
        p = edit(p, "edit_event", {"event_id": "run", "operation": "create",
                                  "trigger": {"flowId": "story", "binding": {"state": "begin"},
                                              "control": {"transition": "done"}, "priority": 1}})
        p = edit(p, "edit_query", {"query_id": "choose", "operation": "create"})
        p = edit(p, "edit_query", {"query_id": "choose", "operation": "add_exit",
                                  "draft": {"exit": {"id": "option", "flow": "story",
                                                      "state": "begin", "target": "done",
                                                      "condition": "allow"}}})
        p = edit(p, "edit_condition", {"event_id": "run", "operation": "copy",
                                      "query_id": "choose", "exit_id": "option"})
        event = p["document"]["events"][0]
        self.assertEqual(event["condition"]["graph"]["exits"][0]["id"], "option")
        cleared = edit(p, "edit_condition", {"event_id": "run", "operation": "clear"})
        self.assertNotIn("condition", cleared["document"]["events"][0])
        self.assertEqual(cleared["document"]["events"][0]["control"], {"transition": "done"})
        with self.assertRaisesRegex(ValueError, "不存在或重复"):
            edit(p, "edit_event", {"event_id": "run", "operation": "update_segments",
                                   "payment": ["unknown"]})

    def test_invalid_slot_and_out_of_range_parameters(self):
        with self.assertRaisesRegex(ValueError, "import_id"):
            edit(self.project, "create_material", {"kind": "card", "material_id": "card",
                                                   "import_id": "missing"})
        with self.assertRaisesRegex(ValueError, "Additional properties"):
            edit(self.project, "edit_flow", {"flow_id": "f", "operation": "create",
                                             "states": ["one"], "unknown": True})
        with self.assertRaisesRegex(ValueError, "缺少参数"):
            p = edit(self.project, "edit_flow", {"flow_id": "f", "operation": "create",
                                                 "states": ["one"]})
            p = edit(p, "edit_event", {"event_id": "e", "operation": "create",
                                      "trigger": {"flowId": "f", "binding": {"state": "one"}, "control": {"transition": "one"}, "priority": 0}})
            edit(p, "create_invocation", {"invocation_id": "turn", "method_id": "Z.FACE",
                                          "receiver_id": "table", "bindings": {},
                                          "event_id": "e", "segment": "result"})
        self.assertNotIn("invocations", self.project["document"])
        self.assertNotIn("Z.DRAW",
                         SPECS["create_invocation"][1]["properties"]["method_id"]["enum"])


    def test_input_round_rejects_undeclared_player(self):
        project = edit({}, "new_project", {"package_id": "input-test", "schema_version": "0.2.11"})
        project = edit(project, "edit_flow", {"flow_id": "match", "operation": "create",
                                               "states": ["choose"]})
        before = deepcopy(project)
        with self.assertRaisesRegex(ValueError, r"participants\[0\].*missing"):
            edit(project, "edit_input_round", {
                "flow_id": "match",
                "declaration": {"id": "pick", "stateId": "choose", "participants": ["missing"]},
            })
        self.assertEqual(project, before)

    def test_input_graph_rejects_pick_from_another_seat(self):
        project = edit({}, "new_project", {"package_id": "input-graph", "schema_version": "0.2.11"})
        actions = [
            ("edit_definition", {"kind": "player", "definition_id": "player", "operation": "create"}),
            ("edit_definition", {"kind": "region", "definition_id": "hand", "operation": "create",
                                 "draft": {"capacity": 2}}),
            ("edit_flow", {"flow_id": "match", "operation": "create", "states": ["choose", "done"]}),
            ("edit_input_round", {
                "flow_id": "match", "declaration": {"id": "pick", "stateId": "choose",
                    "participants": ["player"], "cardChoice": {"inputField": "cardId",
                                                               "regionByPlayer": {"player": "hand"}}},
            }),
            ("edit_event", {"event_id": "compare", "operation": "create", "trigger": {
                "flowId": "match", "binding": {"state": "choose"}, "priority": 1}}),
        ]
        for action, args in actions:
            project = edit(project, action, args)
        with self.assertRaisesRegex(ValueError, r"nodes\[0\].readFrom"):
            edit(project, "edit_condition", {
                "event_id": "compare", "operation": "set_input_graph",
                "graph": {"basis": "locked_input", "nodes": [{
                    "id": "other", "kind": "read", "type": {"type": "bool"},
                    "readFrom": {"selectedCardOf": "unknown", "inputField": "cardId"},
                    "readField": "rank",
                }], "exits": [{"id": "go", "flow": "match", "state": "choose",
                               "target": "done", "condition": "other"}]},
            })
        self.assertNotIn("condition", project["document"]["events"][0])


if __name__ == "__main__":
    unittest.main()


