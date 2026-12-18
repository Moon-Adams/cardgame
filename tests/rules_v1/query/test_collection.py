"""Pure production evaluator tests for the published collection pipeline."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from rules_v1.query.collection import compile_query, evaluate, validate_query
from rules_v1.query.expr import FixedValue


EXAMPLES = json.loads(
    (Path(__file__).resolve().parents[3] / "reports/codex/initial-demo/lg1/pipeline/examples.json")
    .read_text(encoding="utf-8-sig")
)
INT = {"type": "integer"}
TEXT = {"type": "text"}
ENUM = {"type": "enum", "enumValues": ["red", "blue", "green", "yellow", "white"]}


def ref(kind, instance):
    return {"kind": kind, "matchId": "test", "instanceId": instance}


def field_type(kind, name):
    return {
        ("card", "color"): ENUM, ("card", "number"): INT,
        ("player", "puddingRegion"): {"type": "ref", "refKind": "region"},
    }.get((kind, name))


def expression(op, *args):
    return {"op": op, "args": list(args)}


def literal(value):
    return {"literal": value}


def row_source(item=INT, limit=8):
    return {"id": "source", "kind": "source", "source": {"kind": "participants"},
            "itemType": item, "limit": limit}


def graph(nodes, outputs, parameters=None, **limits):
    return {
        "id": "test", "kind": "collectionPipeline", "version": "collection-pipeline/1",
        "basis": {"kind": "committed_state"}, "parameters": parameters or {},
        "nodes": nodes, "outputs": outputs,
        "limits": {"sourceRows": 8, "intermediateRows": 8, "groups": 8, "batchRows": 8,
                   "operations": 1000, **limits},
    }


class CollectionTest(unittest.TestCase):
    def hint(self, *, hint_kind="color", color="red", count=5, query=None):
        example = EXAMPLES["hint"]
        query = query or example["query"]
        card_colors = example["inputs"]["cardColors"]
        card_numbers = example["inputs"]["cardNumbers"]
        cards = [{"cardRef": ref("card", f"c{i}"), "position": i + 1} for i in range(count)]
        params = {"hand": ref("region", "hand"), "target": ref("player", "B"),
                  "hintKind": hint_kind, "color": color, "number": 3}

        def source(spec, actual_params):
            self.assertEqual(spec["region"], params["hand"])
            self.assertEqual(spec["memberKind"], "card")
            self.assertIn("cardRef", spec["itemType"]["fields"])
            self.assertEqual(actual_params, params)
            return cards

        def read(receiver, field):
            index = int(receiver["instanceId"][1:])
            return {"color": card_colors, "number": card_numbers}[field][index]

        return evaluate(query, params, source, read, field_type=field_type)

    def pudding(self, counts, query=None):
        query = query or EXAMPLES["pudding"]["query"]
        players = [{"playerRef": ref("player", f"p{i}")} for i in range(len(counts))]
        pudding = {"kind": "material", "definitionId": "pudding"}

        def source(spec, _):
            if spec["kind"] == "participants":
                return players
            index = int(spec["region"]["instanceId"][1:])
            return [{"definitionRef": pudding} for _ in range(counts[index])]

        def read(receiver, field):
            self.assertEqual(field, "puddingRegion")
            return ref("region", "r" + receiver["instanceId"][1:])

        return evaluate(query, {"puddingDefinition": {"kind": "definition", "definitionId": "pudding"}},
                        source, read, field_type=field_type)["scores"]

    def simple(self, query, rows=None, params=None):
        return evaluate(query, params or {}, lambda *_: rows or [], lambda *_: self.fail("unexpected read"))

    def test_published_hint_endpoints_have_types_and_include_all_matches(self):
        typ = validate_query(EXAMPLES["hint"]["query"], field_type=field_type)
        self.assertEqual(typ["positions"], {"type": "list", "item": INT})
        self.assertEqual(typ["fieldPath"]["candidates"], ["knownColorTo", "knownNumberTo"])
        self.assertEqual(self.hint()["positions"], [1, 3, 5])
        self.assertEqual(self.hint(count=4)["positions"], [1, 3])
        self.assertEqual(self.hint(hint_kind="number")["positions"], [2])
        self.assertEqual(self.hint(hint_kind="number")["fieldPath"], "knownNumberTo")
        missing = self.hint(color="white")
        self.assertFalse(missing["hasMatches"])
        self.assertEqual(missing["matches"], [])

    def test_published_pudding_keeps_seat_order_and_complete_tied_groups(self):
        cases = [
            ([3, 3, 1, 0], [3, 3, 0, -6]), ([4, 3, 0, 0], [6, 0, -3, -3]),
            ([2, 2, 2, 2, 2], [0] * 5), ([3, 0], [6, 0]),
            ([2, 2, 2, 2, 0], [1, 1, 1, 1, -6]),
        ]
        for counts, expected in cases:
            with self.subTest(counts=counts):
                self.assertEqual(self.pudding(counts), [
                    {"playerRef": ref("player", f"p{i}"), "delta": n} for i, n in enumerate(expected)
                ])

    def test_source_row_and_correlated_source_limits_cover_raw_rows(self):
        with self.assertRaisesRegex(ValueError, r"hand: source limit 6 > 5"):
            self.hint(count=6)
        with self.assertRaisesRegex(ValueError, r"counts/members: totalLimit 11 > 10"):
            self.pudding([4, 4, 3])
        query = deepcopy(EXAMPLES["pudding"]["query"])
        query["limits"]["sourceRows"] = 5
        with self.assertRaisesRegex(ValueError, r"counts/members: sourceRows 6 > 5"):
            self.pudding([1, 3], query)

    def test_group_domain_keeps_empty_groups_and_rejects_bad_membership(self):
        nodes = [row_source(), {"id": "groups", "kind": "group", "input": "source",
                                "limit": 3, "key": {"row": []}, "domain": literal([2, 1, 3])}]
        query = graph(nodes, {"buckets": "groups"})
        self.assertEqual(self.simple(query, [1, 2, 1])["buckets"], [
            {"key": 2, "members": [2]}, {"key": 1, "members": [1, 1]}, {"key": 3, "members": []}
        ])
        self.assertEqual(self.simple(query)["buckets"], [
            {"key": 2, "members": []}, {"key": 1, "members": []}, {"key": 3, "members": []}
        ])
        with self.assertRaisesRegex(ValueError, r"groups.domain: row key outside"):
            self.simple(query, [4])
        query["nodes"][1]["domain"] = literal([1, 1])
        with self.assertRaisesRegex(ValueError, r"groups.domain: duplicate"):
            self.simple(query)

    def test_order_uses_enum_tuple_and_is_stable_in_both_directions(self):
        nodes = [
            row_source({"type": "record", "fields": {"id": TEXT, "color": ENUM, "n": INT}}),
            {"id": "sorted", "kind": "order", "input": "source", "limit": 8, "direction": "asc",
             "key": {"record": {"color": {"row": "color"}, "n": {"row": "n"}}}},
            {"id": "unique", "kind": "distinct", "input": "sorted", "limit": 8,
             "key": {"record": {"color": {"row": "color"}, "n": {"row": "n"}}}},
        ]
        query = graph(nodes, {"sorted": "sorted", "unique": "unique"})
        rows = [{"id": tag, "color": color, "n": n} for tag, color, n in [
            ("a", "blue", 1), ("b", "red", 8), ("c", "red", 8), ("d", "red", 2),
        ]]
        for direction, ordered, unique in (("asc", "dbca", "dba"), ("desc", "abcd", "abd")):
            nodes[1]["direction"] = direction
            result = self.simple(query, rows)
            self.assertEqual("".join(item["id"] for item in result["sorted"]), ordered)
            self.assertEqual("".join(item["id"] for item in result["unique"]), unique)

    def test_sum_empty_and_fixed_point_arithmetic(self):
        fixed = {"type": "fixed", "unit": "points", "scale": 2}
        query = graph([
            row_source(fixed),
            {"id": "total", "kind": "sum", "input": "source", "key": {"row": []}, "valueType": fixed},
            {"id": "ratio", "kind": "scalar",
             "value": expression("floor_div", {"node": "total"}, literal(200))},
        ], {"sum": "total", "ratio": "ratio"})
        self.assertEqual(self.simple(query), {"sum": FixedValue(0, 2), "ratio": FixedValue(0, 2)})
        self.assertEqual(self.simple(query, [FixedValue(-111, 2), FixedValue(20, 2)]), {
            "sum": FixedValue(-91, 2), "ratio": FixedValue(-46, 2)
        })

    def test_safe_integer_ranges_and_distinct_bool_type(self):
        bounded = {**INT, "integerMin": -2, "integerMax": 2}
        query = graph([row_source(bounded), {
            "id": "total", "kind": "sum", "input": "source", "key": {"row": []}, "valueType": bounded,
        }], {"total": "total"})
        self.assertEqual(self.simple(query, [2, -2]), {"total": 0})
        with self.assertRaisesRegex(ValueError, r"total: expected integer"):
            self.simple(query, [2, 2])
        with self.assertRaisesRegex(ValueError, r"source\[0\]: expected integer"):
            self.simple(query, [True])
        query = graph([{"id": "overflow", "kind": "scalar",
                        "value": expression("add", literal(2**53 - 1), literal(1))}],
                      {"n": "overflow"})
        with self.assertRaisesRegex(ValueError, r"overflow.value: expected integer"):
            self.simple(query)

    def test_lazy_branches_and_short_circuit_still_type_checked(self):
        nodes = [
            {"id": "yes", "kind": "scalar", "value": expression(
                "or", literal(True), expression("eq", expression("floor_div", literal(2), literal(0)),
                                               literal(1)))},
            {"id": "result", "kind": "scalar", "value": expression(
                "if", {"node": "yes"}, literal(5), expression("first", {"param": "empty"}))},
        ]
        query = graph(nodes, {"good": "result"}, {"empty": {"type": "list", "item": INT}})
        self.assertEqual(self.simple(query, params={"empty": []}), {"good": 5})
        nodes[0]["value"] = literal(False)
        with self.assertRaisesRegex(ValueError, r"result.value.args\[2\]: first of empty list"):
            self.simple(query, params={"empty": []})
        nodes[1]["value"]["args"][2] = literal(False)
        with self.assertRaisesRegex(ValueError, r"result.value: incompatible types"):
            validate_query(query)

    def test_topology_disregards_authored_node_order_and_detects_bad_links(self):
        nodes = [
            {"id": "count", "kind": "count", "input": "source"},
            row_source(),
            {"id": "a", "kind": "scalar", "value": literal(4)},
        ]
        query = graph(nodes, {"n": "count"})
        self.assertEqual(compile_query(query)["evaluationOrder"], ["a", "source", "count"])
        self.assertEqual(self.simple(query, [1, 2]), {"n": 2})
        nodes[2]["value"] = {"node": "a"}
        with self.assertRaisesRegex(ValueError, r"a: node dependency cycle"):
            validate_query(query)
        nodes[2]["value"] = {"node": "missing"}
        with self.assertRaisesRegex(ValueError, r"a: unknown node missing"):
            validate_query(query)
        nodes[2]["value"] = literal({"node": "missing"})
        self.assertEqual(self.simple(query, [1]), {"n": 1})

    def test_shared_node_types_cannot_expand_without_bound_in_compiled_output(self):
        nodes = [{"id": "n0", "kind": "scalar", "value": literal(True)}]
        for index in range(1, 19):
            previous = {"node": f"n{index - 1}"}
            nodes.append({"id": f"n{index}", "kind": "scalar",
                          "value": {"record": {"left": previous, "right": previous}}})
        query = graph(nodes, {"out": "n18"})
        with self.assertRaisesRegex(ValueError, r"n15: graph type entries \d+ > 100000"):
            compile_query(query)

    def test_wrong_units_and_unavailable_fields_rejected_without_reading(self):
        query = graph([{
            "id": "compare", "kind": "scalar",
            "value": expression("lt", {"param": "a"}, {"param": "b"}),
        }], {"c": "compare"}, {"a": {**INT, "unit": "points"}, "b": {**INT, "unit": "cards"}})
        with self.assertRaisesRegex(ValueError, r"compare.value: incompatible types"):
            validate_query(query)
        with self.assertRaisesRegex(ValueError, r"cards.value.color: unknown or unavailable field"):
            validate_query(EXAMPLES["hint"]["query"])
        with self.assertRaisesRegex(ValueError, r"counts/members.source.region: incompatible types"):
            validate_query(EXAMPLES["pudding"]["query"], field_type=lambda *_: TEXT)

    def test_source_selectors_are_resolved_and_history_maximum_is_enforced(self):
        nodes = [
            {"id": "markers", "kind": "source", "itemType": TEXT, "limit": 8,
             "source": {"kind": "attachedMarkers", "host": {"param": "host"}}},
            {"id": "history", "kind": "source", "itemType": INT, "limit": 8,
             "source": {"kind": "historyRecords", "anchor": {"param": "anchor"},
                        "direction": "before", "maximum": 2}},
        ]
        query = graph(nodes, {"marks": "markers", "records": "history"},
                      {"host": {"type": "ref", "refKind": "player"}, "anchor": TEXT})
        params = {"host": ref("player", "p"), "anchor": "r2"}

        def source(spec, _):
            if spec["kind"] == "attachedMarkers":
                self.assertEqual(spec["host"], params["host"])
                return ["m1", "m2"]
            self.assertEqual(spec["anchor"], "r2")
            self.assertEqual(spec["direction"], "before")
            return [0, 1]

        self.assertEqual(evaluate(query, params, source, None), {
            "marks": ["m1", "m2"], "records": [0, 1]
        })
        with self.assertRaisesRegex(ValueError, r"history: history maximum 3 > 2"):
            evaluate(query, params, lambda *_: [0, 1, 2], None)

    def test_budget_counts_row_visits_expression_ops_and_sort_comparisons(self):
        query = graph([
            row_source(), {"id": "ordered", "kind": "order", "input": "source", "limit": 8,
                           "key": expression("add", {"row": []}, literal(1)), "direction": "asc"},
        ], {"sorted": "ordered"}, operations=9)
        meter = {}
        self.assertEqual(evaluate(query, {}, lambda *_: [7, 6], None, meter=meter), {"sorted": [6, 7]})
        self.assertEqual(meter, {"operations": 9})
        query["limits"]["operations"] = 8
        with self.assertRaisesRegex(ValueError, r"ordered: operations 9 > 8"):
            evaluate(query, {}, lambda *_: [7, 6], None, meter=meter)
        self.assertEqual(meter, {"operations": 8})

    def test_read_and_source_callback_errors_carry_current_path(self):
        query = EXAMPLES["hint"]["query"]
        params = {"hand": ref("region", "hand"), "target": ref("player", "B"),
                  "hintKind": "color", "color": "red", "number": 1}

        def failed(*_):
            raise KeyError("stale lookup")

        with self.assertRaisesRegex(ValueError, r"hand: .*stale lookup"):
            evaluate(query, params, failed, None, field_type=field_type)
        with self.assertRaisesRegex(ValueError, r"cards.value.color: .*stale lookup"):
            evaluate(query, params, lambda *_: [{"cardRef": ref("card", "c1"), "position": 1}],
                     failed, field_type=field_type)

    def test_arithmetic_checks_declared_result_interval_after_evaluating_operands(self):
        query = graph([{"id": "limited", "kind": "scalar",
                        "value": expression("add", literal(5), literal(-4)),
                        "resultType": {**INT, "integerMin": 0, "integerMax": 1}}],
                      {"n": "limited"})
        self.assertEqual(self.simple(query), {"n": 1})

    def test_intermediate_row_group_and_node_caps_never_truncate(self):
        query = graph([row_source(), {
            "id": "mapped", "kind": "map", "input": "source", "limit": 8, "value": {"row": []},
        }], {"mapped": "mapped"}, intermediateRows=1)
        with self.assertRaisesRegex(ValueError, r"mapped: intermediateRows 2 > 1"):
            self.simple(query, [1, 2])
        query["limits"]["intermediateRows"] = 8
        query["nodes"][1]["limit"] = 1
        with self.assertRaisesRegex(ValueError, r"mapped: node limit 2 > 1"):
            self.simple(query, [1, 2])
        query["nodes"][1].update(kind="group", limit=8, key={"row": []})
        del query["nodes"][1]["value"]
        query["limits"]["groups"] = 1
        with self.assertRaisesRegex(ValueError, r"mapped: groups 2 > 1"):
            self.simple(query, [1, 2])


if __name__ == "__main__":
    unittest.main()

