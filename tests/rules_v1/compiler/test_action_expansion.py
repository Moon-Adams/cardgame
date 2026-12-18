from copy import deepcopy
import json
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from rules_v1.compiler.action_expansion import Rejected, lower
from rules_v1.compiler.compile import compile_package
from rules_v1.model.representations import AuthorPackage, Definition


ROOT = Path(__file__).resolve().parents[3]
RULES = ROOT / "packages" / "contracts" / "schema" / "rules-v1"
REPORTS = ROOT / "reports" / "codex" / "initial-demo" / "lg1"


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _literal(value):
    return {"source": "literal", "value": value}


def _ref(kind, instance_id):
    return {"kind": kind, "instanceId": instance_id}


def _step(step_id, method, receiver, **arguments):
    return {"id": step_id, "kind": "method", "methodId": method,
            "receiver": _literal(receiver),
            "arguments": {name: _literal(value) for name, value in arguments.items()}}


class ActionExpansionTests(unittest.TestCase):
    def setUp(self):
        self.doc = _json(REPORTS / "composition" / "positive.json")
        self.doc["events"][0]["priority"] = 5
        self.action, self.compose = self.doc["actionExpansion"]["definitions"]
        self.mount, self.repeat = self.doc["invocations"]
        self.slots = self.doc["events"][0]["segments"]

    def _reject(self, code, path):
        with self.assertRaises(Rejected) as caught:
            lower(self.doc)
        self.assertEqual(caught.exception.code, code)
        self.assertIn(path, caught.exception.path)

    def _compile(self, ordinary):
        catalog = _json(RULES / "0.2.11" / "method-catalog.json")
        definitions = tuple(Definition(**row) for row in ordinary.get("definitions", []))
        package = AuthorPackage(**{**ordinary, "definitions": definitions})
        compiled, diagnostics = compile_package(package, catalog, {})
        self.assertIsNotNone(compiled, diagnostics)
        return compiled

    def _only_repeat(self):
        self.doc["invocations"].remove(self.mount)
        self.slots["resultInvocationIds"].remove("use")

    def test_nested_special_and_distinct_mounts_match_published_index_and_compile(self):
        original = deepcopy(self.doc)
        ordinary, index = lower(self.doc)
        self.assertEqual(lower(self.doc), (ordinary, index))
        self.assertEqual(self.doc, original)
        self.assertEqual(index, _json(REPORTS / "composition" / "positive-compiled.json"))
        schema_dir = RULES / "0.2.12"
        source = _json(schema_dir / "action-expansion-v1.schema.json")
        registry = Registry().with_resource(source["$id"], Resource.from_contents(source))
        schema = _json(schema_dir / "compiled-index-v1.schema.json")
        Draft202012Validator(schema, registry=registry).validate(index)
        self.assertEqual((ordinary["schemaVersion"], ordinary["semanticVersion"]), ("0.2.11", "0.2.11"))
        self.assertNotIn("actionExpansion", ordinary)
        slots = ordinary["events"][0]["segments"]["resultInvocationIds"]
        self.assertEqual(slots, [call["id"] for call in ordinary["invocations"]])
        self.assertEqual(len(set(slots)), 2)
        self.assertTrue(all("expansionBinding" not in call for call in ordinary["invocations"]))
        self.assertEqual(self._compile(ordinary).methodBindings, ordinary["invocations"])
        ordinary["invocations"][0]["receiverBinding"]["instanceId"] = "mutated"
        self.assertEqual(index["choose"]["result"][0]["receiver"]["value"]["instanceId"], "C9")

    def test_plain_document_passes_through_and_mixed_event_preserves_ordinary_calls(self):
        plain = deepcopy(self.doc)
        plain.pop("actionExpansion")
        plain["invocations"] = []
        plain["events"][0]["segments"]["resultInvocationIds"] = []
        ordinary, index = lower(plain)
        expected = {**plain, "schemaVersion": "0.2.11", "semanticVersion": "0.2.11"}
        self.assertEqual(ordinary, expected)
        self.assertEqual(index, {})

        other_event = deepcopy(plain["events"][0])
        other_event["id"] = "other"
        other_event["segments"]["resultInvocationIds"] = ["other-call"]
        other_call = {"id": "other-call", "eventId": "other", "flowId": "turn",
                      "receiverBinding": _ref("material", "C9"),
                      "methodBinding": {"methodId": "T.CARD_FLIP"}, "parameters": {"facing": "face_up"}}
        ordinary_call = {**other_call, "id": "legacy", "eventId": "choose",
                         "parameters": [{"facing": "face_up"}, {"facing": "face_down"}]}
        self.doc["events"].append(other_event)
        self.doc["invocations"][1:1] = [other_call, ordinary_call]
        self.slots["resultInvocationIds"].insert(1, "legacy")
        ordinary, index = lower(self.doc)
        self.assertEqual(ordinary["events"][1], other_event)
        self.assertEqual(ordinary["invocations"][1:3], [other_call, ordinary_call])
        result = index["choose"]["result"]
        self.assertEqual([leaf["path"][0] for leaf in result], ["use", "legacy", "repeat"])
        self.assertEqual(result[1]["arguments"]["facing"], _literal("face_down"))
        self.assertNotIn("other", index)
        self._compile(ordinary)
        self.slots["resultInvocationIds"].insert(2, "legacy")
        twice, trace = lower(self.doc)
        self.assertEqual(twice["events"][0]["segments"]["resultInvocationIds"][1:3],
                         ["legacy", "legacy"])
        self.assertEqual([leaf["path"][0] for leaf in trace["choose"]["result"]],
                         ["use", "legacy", "legacy", "repeat"])
        self._compile(twice)

    def test_generated_id_does_not_replace_author_id(self):
        ordinary, _ = lower(self.doc)
        collision = ordinary["invocations"][0]["id"]
        original_call = {**ordinary["invocations"][0], "id": collision}
        self.doc["invocations"].append(original_call)
        self.slots["paymentInvocationIds"].append(collision)
        ordinary, index = lower(self.doc)
        self.assertEqual(ordinary["invocations"][0]["id"], f"{collision}-1")
        self.assertEqual(ordinary["invocations"][-1], original_call)
        self.assertEqual(index["choose"]["payment"][0]["path"], [collision])
        self._compile(ordinary)

    def test_transfer_and_face_literals_normalize_and_allow_ordinary_flow_control(self):
        fixture = _json(REPORTS / "c" / "l0" / "甲出牌.json")
        doc = fixture["document"]
        doc["definitions"].extend(fixture["materialImports"][0]["materials"])
        doc["schemaVersion"] = doc["semanticVersion"] = "0.2.12"
        self._compile({**doc, "schemaVersion": "0.2.11", "semanticVersion": "0.2.11"})
        move, transition = doc["invocations"]
        first = _step("move", "Z.TRANSFER", _ref("region", "H"),
                      members=[_ref("material", "C9")], target=_ref("region", "D"))
        second = _step("face", "Z.FACE", _ref("region", "D"), member=_ref("material", "C9"),
                       facing="face_down")
        doc["actionExpansion"] = {"version": "action-expansion/1", "definitions": [
            {"id": "play", "kind": "compose", "parameterTypes": {},
             "steps": [first, second]},
        ]}
        doc["invocations"][0] = {
            "id": move["id"], "eventId": move["eventId"], "flowId": move["flowId"],
            "expansionBinding": {"kind": "compose", "definitionId": "play", "arguments": {}},
        }
        ordinary, index = lower(doc)
        result = index["play"]["result"]
        self.assertEqual([(item["methodId"], item["terminal"]) for item in result],
                         [("Z.TRANSFER", False), ("Z.FACE", False), ("F.TRANSITION", True)])
        self.assertEqual(ordinary["invocations"][0]["parameters"], move["parameters"])
        self.assertEqual(result[0]["arguments"]["target"], _literal({"region": "D"}))
        self.assertEqual(ordinary["invocations"][1]["parameters"], {"member": "C9", "facing": "face_down"})
        self.assertEqual(ordinary["invocations"][2], transition)
        self.assertEqual(ordinary["events"][0]["segments"]["resultInvocationIds"][-1], "advance")
        self._compile(ordinary)

        first["arguments"] = {name: _literal(value) for name, value in move["parameters"].items()}
        second["arguments"]["member"] = _literal("C9")
        self.assertEqual(lower(doc), (ordinary, index))
        self.doc = doc
        first["arguments"]["members"] = _literal(["C9", _ref("material", "C9")])
        self._reject("TYPE", "play/result/playCard/move.arguments.members")

    def test_match_end_receives_event_source_and_requires_unique_final_slot(self):
        end = _step("end", "M.END", _ref("match", "$match"), reason="normal")
        self.compose["steps"].append(end)
        self._reject("CONTROL", "choose.result.use.call.end")
        self._only_repeat()
        ordinary, index = lower(self.doc)
        args = {"reason": "normal", "source": "choose"}
        self.assertEqual(ordinary["invocations"][-1]["parameters"], args)
        self.assertEqual(index["choose"]["result"][-1]["arguments"],
                         {name: _literal(value) for name, value in args.items()})
        self._compile(ordinary)
        end["arguments"]["source"] = _literal("another")
        self._reject("ARGUMENTS", "choose/result/repeat/end.arguments")
        end["arguments"].pop("source")
        self.doc["events"][0]["control"] = {"transition": "ready"}
        self._reject("CONTROL", "choose.control.transition")
        self.doc["events"][0].pop("control")
        self.slots["resultInvocationIds"].clear()
        self.slots["paymentInvocationIds"].append("repeat")
        self._reject("CONTROL", "choose/payment/repeat/end")

    def test_binding_uses_real_card_and_correct_owner(self):
        receiver = self.mount["expansionBinding"]["receiver"]
        receiver["value"] = _ref("material", "cardTemplate")
        self._reject("RECEIVER", "choose/result/use.receiver")
        receiver["value"] = _ref("region", "H")
        self._reject("TYPE", "choose/result/use.receiver")
        receiver["value"] = _ref("material", "C9")
        other = deepcopy(self.doc["definitions"][0])
        other["id"] = "other"
        self.doc["definitions"].append(other)
        self.action["ownerDefinitionId"] = "other"
        self._reject("OWNER", "choose/result/use.receiver")
        self.action["ownerDefinitionId"] = "D"
        self._reject("OWNER", "revealCard.ownerDefinitionId")

    def test_unknown_methods_and_all_unwired_sources_reject(self):
        face = self.compose["steps"][0]
        original_method = face["methodId"]
        face["methodId"] = "H.WRITE"
        self._reject("UNWIRED", "changeFace.steps.face.methodId")
        face["methodId"] = original_method
        args = self.mount["expansionBinding"]["arguments"]
        for source in (
            {"source": "actor"},
            {"source": "lockedInput", "roundId": "pick", "field": "side"},
            {"source": "query", "queryId": "picked"},
            {"source": "stepResult", "stepId": "one", "output": "picked"},
            {"source": "parameter", "name": "missing"},
        ):
            with self.subTest(source=source):
                args["facing"] = source
                self._reject("SOURCE", "choose/result/use.arguments.facing")
        args["facing"] = _literal("sideways")
        self._reject("TYPE", "choose/result/use/call/face.arguments.facing")

    def test_malformed_mount_and_ownership_are_rejected(self):
        self.mount["methodBinding"] = {"methodId": "T.CARD_FLIP"}
        self._reject("SHAPE", "invocations.use")
        self.mount.pop("methodBinding")
        self.mount["flowId"] = "other"
        self._reject("OWNERSHIP", "choose.result.use")
        self.mount["flowId"] = "turn"
        self.slots["paymentInvocationIds"].append("use")
        self._reject("DUPLICATE_SLOT", "choose.result.use")
        self.slots["paymentInvocationIds"].clear()
        self.slots["resultInvocationIds"].remove("use")
        self._reject("OWNERSHIP", "invocations.use.expansionBinding")

    def test_unmounted_cycles_and_depth_after_memoization(self):
        actions = self.doc["actionExpansion"]["definitions"]
        a = {"id": "a", "kind": "compose", "parameterTypes": {}, "steps": [
            {"id": "toB", "kind": "compose", "definitionId": "b", "arguments": {}},
        ]}
        b = {"id": "b", "kind": "compose", "parameterTypes": {}, "steps": [
            {"id": "toA", "kind": "compose", "definitionId": "a", "arguments": {}},
        ]}
        actions.extend([a, b])
        self._reject("CYCLE", "b.steps.toA.definitionId")
        del actions[-2:]

        prev = "changeFace"
        for i in range(7):
            path = f"branch{i}"
            actions.append({"id": path, "kind": "compose", "parameterTypes": {}, "steps": [
                {"id": "call", "kind": "compose", "definitionId": prev, "arguments": {}},
            ]})
            prev = path
        lower(self.doc)
        actions.append({"id": "overflow", "kind": "compose", "parameterTypes": {}, "steps": [
            {"id": "call", "kind": "compose", "definitionId": prev, "arguments": {}},
        ]})
        self._reject("DEPTH", "overflow")

    def test_leaf_and_visit_budgets_count_every_use(self):
        face = self.compose["steps"][0]
        self.compose["steps"] = [{**face, "id": f"face{i}"} for i in range(64)]
        self.assertEqual(len(lower(self.doc)[1]["choose"]["result"]), 128)
        self.compose["steps"].append({**face, "id": "extra"})
        self._reject("LEAF_LIMIT", "choose/result/repeat")

        self._only_repeat()
        self.repeat["expansionBinding"] = {"kind": "compose", "definitionId": "wide", "arguments": {}}
        self.doc["actionExpansion"]["definitions"] = [
            {"id": "wide", "kind": "compose", "parameterTypes": {}, "steps": [
                {"id": f"branch{i}", "kind": "compose", "definitionId": "middle", "arguments": {}}
                for i in range(85)
            ]},
            {"id": "middle", "kind": "compose", "parameterTypes": {}, "steps": [
                {"id": "inner", "kind": "compose", "definitionId": "bottom", "arguments": {}},
            ]},
            {"id": "bottom", "kind": "compose", "parameterTypes": {}, "steps": [
                _step("face", "T.CARD_FLIP", _ref("material", "C9"), facing="face_up"),
            ]},
        ]
        self.assertEqual(len(lower(self.doc)[1]["choose"]["result"]), 85)
        self.doc["actionExpansion"]["definitions"][0]["steps"].append(
            {"id": "branch85", "kind": "compose", "definitionId": "middle", "arguments": {}},
        )
        self._reject("VISIT_LIMIT", "choose/result/repeat/branch85")

    def test_version_shapes_and_duplicate_declaration_or_step_ids(self):
        self.doc["semanticVersion"] = "0.2.11"
        self._reject("VERSION", "semanticVersion")
        self.doc["semanticVersion"] = "0.2.12"
        self.doc["actionExpansion"]["definitions"].append(deepcopy(self.action))
        self._reject("DUPLICATE", "actionExpansion.definitions[2].id")
        self.doc["actionExpansion"]["definitions"].pop()
        self.compose["steps"].append(deepcopy(self.compose["steps"][0]))
        self._reject("DUPLICATE", "changeFace.steps[1].id")
        self.compose["steps"].pop()
        self.slots["paymentInvocationIds"] = {"invalid": "use"}
        self._reject("SHAPE", "events.choose.segments.paymentInvocationIds")
