"""Declared-field presence for public regions and locked player values."""
from copy import deepcopy
import unittest

from rules_v1.model.expression import from_dict, load_tools
from rules_v1.model.representations import Definition
from rules_v1.query.field_presence import allowed_presence_fields, check_presence, evaluate_presence
from rules_v1.query.predicates import EvalError, evaluate
from rules_v1.runtime.exit_eval import Snapshot, evaluate_exits


def graph_config(kind="region", instance="table", field="balances", basis="committed_state"):
    return {
        "basis": basis,
        "nodes": [{
            "id": "hasField", "kind": "tool", "type": {"type": "bool"}, "tool": "present",
            "args": [
                {"param": "ref", "literal": {"type": "ref", "value": {
                    "matchId": "self", "kind": kind, "instanceId": instance,
                }}},
                {"param": "field", "literal": {"type": "text", "value": field}},
            ],
        }],
        "exits": [{"id": "found", "flow": "main", "state": "start",
                   "condition": "hasField", "target": "end"}],
    }


class FieldPresenceTests(unittest.TestCase):
    def test_catalog_is_versioned_and_needs_snapshot(self):
        self.assertEqual(load_tools("0.2.9")["present"]["status"], "declared")
        self.assertEqual(load_tools("0.2.11")["present"]["status"], "implemented")
        self.assertIsInstance(evaluate("present", ({}, "x")), EvalError)

    def test_regions_require_public_and_declared_real_snapshot_fields(self):
        definitions = (
            Definition("region", "table", fields=("members", "balances", "stocks", "unrelated")),
            {"kind": "region", "id": "private", "fields": ["members", "balances"]},
            {"kind": "region", "id": "noAmounts", "fields": ["members", "balances", "stocks"]},
            {"kind": "player", "id": "p1", "fields": ["balances"]},
            {"kind": "region", "id": "noDeclaration"},
        )
        setup = {"matchOptions": {"regions": {
            "table": {"visibility": {"identity": "owner", "order": "hidden"}},
            "private": {"visibility": {"existence": "hidden"}},
            "noAmounts": {"visibility": {"count": "controllers"}},
        }}}
        self.assertEqual(allowed_presence_fields(definitions, setup, "committed_state"), {
            ("region", "table"): {"balances", "stocks"},
            ("region", "noAmounts"): {"members"},
        })
        self.assertEqual(allowed_presence_fields(definitions, setup, "history"), {})

    def test_compile_check_rejects_undeclared_field_or_wrong_reference(self):
        allowed = {("region", "table"): {"balances"}}
        for raw, error in (
                (graph_config(field="secret"), "secret"),
                (graph_config(kind="card", instance="table"), "card"),
                (graph_config(instance="unknown"), "unknown")):
            graph = from_dict(raw)
            self.assertIn(error, check_presence(graph, graph.nodes[0], allowed)[0])

        foreign = graph_config()
        foreign["nodes"][0]["args"][0]["literal"]["value"]["matchId"] = "another-match"
        graph = from_dict(foreign)
        self.assertIn("当前对局", check_presence(graph, graph.nodes[0], allowed)[0])

        mismatch = graph_config()
        tool = mismatch["nodes"][0]
        ref = tool["args"][0]["literal"]
        mismatch["nodes"].insert(0, {
            "id": "tableRef", "kind": "constant", "type": {"type": "ref", "refKind": "player"},
            "literal": ref,
        })
        tool["args"][0] = {"param": "ref", "from": "tableRef"}
        graph = from_dict(mismatch)
        self.assertIn("种类", check_presence(graph, graph.nodes[1], allowed)[0])
        expected = deepcopy(mismatch)
        expected["nodes"][0]["type"]["refKind"] = "region"
        graph = from_dict(expected)
        self.assertEqual(check_presence(graph, graph.nodes[1], allowed), [])
        self.assertTrue(evaluate_presence(graph, graph.nodes[1], Snapshot({"table": {"balances": 0}})))

    def test_present_means_key_exists_even_for_explicit_null_false_zero(self):
        graph = from_dict(graph_config())
        node = graph.nodes[0]
        for payload in (None, False, 0, {}, []):
            with self.subTest(payload=payload):
                self.assertTrue(evaluate_presence(graph, node, Snapshot({"table": {"balances": payload}})))
        self.assertFalse(evaluate_presence(graph, node, Snapshot({"table": {}})))
        with self.assertRaises(KeyError):
            evaluate_presence(graph, node, Snapshot())
        self.assertEqual(evaluate_exits(graph, Snapshot()).kind, "error")
        self.assertEqual(evaluate_exits(graph, Snapshot({"table": {}})).kind, "hold")

    def test_locked_values_do_not_read_committed_data(self):
        graph = from_dict(graph_config("player", "p1", "choice", "locked_input"))
        node = graph.nodes[0]
        self.assertEqual(allowed_presence_fields([], None, "locked_input"), {})
        allowed = allowed_presence_fields([], None, "locked_input", locked_fields={"p1": {"choice"}})
        self.assertEqual(check_presence(graph, node, allowed), [])
        with self.assertRaises(KeyError):
            evaluate_presence(graph, node, Snapshot({"p1": {"choice": False}}))
        self.assertTrue(evaluate_presence(graph, node, Snapshot(locked_values={"p1": {"choice": False}})))
        self.assertFalse(evaluate_presence(graph, node, Snapshot(locked_values={"p1": {}})))

