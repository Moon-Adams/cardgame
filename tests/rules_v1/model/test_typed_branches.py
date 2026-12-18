"""Compatibility and lazy execution for typed conditional branches."""
from copy import deepcopy
import unittest

from rules_v1.model import expression
from rules_v1.runtime.exit_eval import Snapshot, evaluate_exits


def constant(node_id, decl, value):
    literal = {"type": decl["type"], "value": value}
    if "scale" in decl:
        literal["scale"] = decl["scale"]
    return {"id": node_id, "kind": "constant", "type": decl, "literal": literal}


def tool(node_id, name, result, sources):
    return {"id": node_id, "kind": "tool", "tool": name, "type": result,
            "args": [{"param": param, "from": source} for param, source in sources]}


def branch_graph(then_type, then_value, else_type, else_value, result_type=None):
    return {
        "basis": "committed_state",
        "nodes": [
            constant("guard", {"type": "bool"}, True),
            constant("yes", then_type, then_value),
            constant("no", else_type, else_value),
            tool("choice", "if", result_type or then_type,
                 (("cond", "guard"), ("then", "yes"), ("else", "no"))),
        ],
    }


class TypedBranchesTests(unittest.TestCase):
    def validate(self, graph):
        return expression.validate(expression.from_dict(graph), tools=expression.load_tools("0.2.11"))

    def test_if_metadata_and_same_type_branches(self):
        self.assertEqual(expression.load_tools("0.2.11")["if"]["resultFrom"], "then")
        self.assertNotEqual(expression.load_tools("0.2.9")["if"]["status"], "implemented")
        for decl, value_a, value_b in (
                ({"type": "integer", "unit": "points"}, 2, 0),
                ({"type": "fixed", "scale": 2, "unit": "coins"}, 108, 4),
                ({"type": "text"}, "first", ""),
                ({"type": "enum", "enumValues": ["B", "A"]}, "B", "A"),
                ({"type": "ref", "refKind": "player"},
                 {"matchId": "m", "kind": "player", "instanceId": "p1"},
                 {"matchId": "m", "kind": "player", "instanceId": "p2"}),
                ({"type": "bounded_set", "itemType": "integer"}, [1, 1, 2], [])):
            with self.subTest(decl=decl):
                raw = branch_graph(decl, value_a, decl, value_b)
                self.assertEqual(self.validate(raw), [])

    def test_rejects_branches_with_different_type_domain_or_reference_kind(self):
        scenarios = (
            ({"type": "integer"}, 1, {"type": "bool"}, True),
            ({"type": "integer", "unit": "points"}, 1,
             {"type": "integer", "unit": "coins"}, 1),
            ({"type": "fixed", "scale": 1}, 1, {"type": "fixed", "scale": 2}, 1),
            ({"type": "enum", "enumValues": ["B", "A"]}, "A",
             {"type": "enum", "enumValues": ["A", "B"]}, "A"),
            ({"type": "bounded_set", "itemType": "integer"}, [1],
             {"type": "bounded_set", "itemType": "bool"}, [True]),
            ({"type": "ref", "refKind": "player"},
             {"matchId": "m", "kind": "player", "instanceId": "p"},
             {"type": "ref", "refKind": "card"},
             {"matchId": "m", "kind": "card", "instanceId": "c"}),
        )
        for a, av, b, bv in scenarios:
            with self.subTest(first=a, second=b):
                graph = branch_graph(a, av, b, bv)
                self.assertTrue(any("choice" in problem for problem in self.validate(graph)))

    def test_rejects_result_type_that_differs_from_agreed_branches(self):
        operand = {"type": "enum", "enumValues": ["B", "A"]}
        graph = branch_graph(operand, "B", operand, "A",
                             {"type": "enum", "enumValues": ["A", "B"]})
        self.assertTrue(any("choice" in problem for problem in self.validate(graph)))

    def test_lazy_reference_branch_uses_snapshot_only_when_selected(self):
        decl = {"type": "ref", "refKind": "player"}
        target = {"matchId": "m", "kind": "player", "instanceId": "p"}
        raw = branch_graph(decl, target, decl, target)
        raw["nodes"][2] = {"id": "no", "kind": "read", "type": decl,
                           "readFrom": "game", "readField": "receiver"}
        raw["nodes"].append(tool("same", "eq", {"type": "bool"},
                                 (("a", "choice"), ("b", "yes"))))
        raw["exits"] = [{"id": "go", "flow": "main", "state": "start",
                         "condition": "same", "target": "end"}]
        self.assertEqual(self.validate(raw), [])
        self.assertEqual(evaluate_exits(expression.from_dict(raw), Snapshot()).kind, "candidate")

        other = deepcopy(raw)
        other["nodes"][0]["literal"]["value"] = False
        graph = expression.from_dict(other)
        missing = evaluate_exits(graph, Snapshot())
        self.assertEqual(missing.kind, "error")
        self.assertIn("game.receiver", " ".join(missing.diagnostics))
        self.assertEqual(evaluate_exits(graph, Snapshot({"game": {"receiver": target}})).kind,
                         "candidate")

