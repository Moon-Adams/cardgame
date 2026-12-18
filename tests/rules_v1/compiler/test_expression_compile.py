"""EC-04-R1—R3 编译产物测试：表达式真正进入产物并绑定引用。

对应 round23 QA-EC04-01：产物必须返回可执行图、读取计划与来源映射，
并能从中取出图交给既有出口求值；不再使用私有全局计数。
"""
from __future__ import annotations

import unittest

from rules_v1.compiler.compile import compile_package
from rules_v1.model.expression import from_dict
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.runtime.exit_eval import Snapshot, evaluate_exits


def graph_payload(*, read_from: str = "game", target: str = "s2",
                  tool: str = "ge", with_source: bool = False) -> dict:
    source = {"document": "flow.json", "line": 12} if with_source else {}
    return {
        "basis": "committed_state",
        "nodes": [
            {"id": "counter", "kind": "read", "type": {"type": "integer"},
             "readFrom": read_from, "readField": "publicCount", "source": source},
            {"id": "threshold", "kind": "constant", "type": {"type": "integer"},
             "literal": {"type": "integer", "value": 3}, "source": source},
            {"id": "cmp", "kind": "tool", "type": {"type": "bool"}, "tool": tool,
             "args": [{"param": "a", "from": "counter"},
                      {"param": "b", "from": "threshold"}], "source": source},
        ],
        "exits": [{"id": "e1", "flow": "main", "state": "s1",
                   "condition": "cmp", "target": target}],
    }


def author(**overrides) -> AuthorPackage:
    payload = overrides.pop("expression", graph_payload())
    collection = overrides.pop("collection", "queries")
    entry = {"id": "q1", "expression": payload}
    base = dict(
        schemaVersion="0.2.0", semanticVersion="0.2.0", packageId="ec04", revision=1,
        definitions=(Definition(kind="match", id="game", fields=("publicCount",)),),
        flows=({"id": "main", "states": ["s1", "s2", "s3"]},),
        queries=(entry,) if collection == "queries" else (),
        patterns=(entry,) if collection == "patterns" else (),
    )
    base.update(overrides)
    return AuthorPackage(**base)


class TestArtifactCarriesExecutableGraph(unittest.TestCase):
    def test_artifact_returns_graph_reads_and_sources(self):
        compiled, diags = compile_package(author(expression=graph_payload(
            with_source=True)), {}, {})
        self.assertEqual([d.message for d in diags], [])
        self.assertIsNotNone(compiled)
        self.assertEqual(compiled.schemaVersion, "0.2.0")
        self.assertEqual(len(compiled.expressions), 1)
        entry = compiled.expressions[0]
        self.assertEqual(entry["collection"], "queries")
        self.assertEqual(entry["basis"], "committed_state")
        self.assertEqual([n["id"] for n in entry["graph"]["nodes"]],
                         ["counter", "threshold", "cmp"])
        self.assertEqual(len(compiled.readPlans), 1)
        self.assertEqual(compiled.readPlans[0]["definitionId"], "game")
        self.assertEqual(compiled.readPlans[0]["field"], "publicCount")
        # 来源映射按节点记录，可定位作者节点
        self.assertIn("queries.q1.counter", compiled.sourceMap)
        self.assertEqual(compiled.sourceMap["queries.q1.counter"]["line"], 12)

    def test_graph_survives_round_trip_and_can_be_evaluated(self):
        """从返回产物取图 → 保存重载 → 仍能求值（不是读取私有计数）。"""
        compiled, _ = compile_package(author(), {}, {})
        restored = from_dict(compiled.expressions[0]["graph"])
        snapshot = Snapshot(values={"game": {"publicCount": 2}})
        impact = evaluate_exits(restored, snapshot)
        self.assertEqual(impact.kind, "hold")           # 2 < 3

        bumped = Snapshot(values={"game": {"publicCount": 3}})
        self.assertEqual(evaluate_exits(restored, bumped).candidate.target, "s2")

    def test_pattern_collection_also_carries_graph(self):
        compiled, diags = compile_package(author(collection="patterns"), {}, {})
        self.assertEqual([d.message for d in diags], [])
        self.assertEqual(compiled.expressions[0]["collection"], "patterns")


class TestReferenceBinding(unittest.TestCase):
    def test_undefined_read_object_is_rejected(self):
        compiled, diags = compile_package(
            author(expression=graph_payload(read_from="undefined_object")), {}, {})
        self.assertIsNone(compiled)
        self.assertTrue(any("undefined_object" in d.message for d in diags))

    def test_undeclared_read_field_is_rejected(self):
        payload = graph_payload()
        payload["nodes"][0]["readField"] = "missingField"
        compiled, diags = compile_package(author(expression=payload), {}, {})
        self.assertIsNone(compiled)
        self.assertTrue(any("missingField" in d.message for d in diags))

    def test_exit_target_outside_flow_states_is_rejected(self):
        compiled, diags = compile_package(
            author(expression=graph_payload(target="undefined_state")), {}, {})
        self.assertIsNone(compiled)
        self.assertTrue(any("undefined_state" in d.message for d in diags))

    def test_unknown_operator_is_rejected(self):
        compiled, diags = compile_package(
            author(expression=graph_payload(tool="no_such_tool")), {}, {})
        self.assertIsNone(compiled)
        self.assertTrue(any("no_such_tool" in d.message for d in diags))


class TestOldBehaviourKept(unittest.TestCase):
    def test_package_without_expression_compiles_as_before(self):
        package = AuthorPackage(
            schemaVersion="0.1.9", semanticVersion="0.1.9",
            packageId="legacy", revision=1,
            definitions=(Definition(kind="match", id="game", fields=("publicCount",)),),
            queries=({"id": "old", "reads": []},),
        )
        compiled, diags = compile_package(package, {}, {})
        self.assertEqual([d.message for d in diags], [])
        self.assertEqual(list(compiled.expressions), [])
        self.assertEqual(list(compiled.readPlans), [])


if __name__ == "__main__":
    unittest.main()
