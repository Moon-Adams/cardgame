"""E06a. Quantities, linked stock-to-instance and plain recycling."""
from copy import deepcopy
import unittest
from region_event_session import RegionEventSessionManager
from tests.rules_v1.runtime.test_registration import _setup, _invocation


def resource_game():
    result = [
        _invocation("pay", "Z.QUANTITY", {"resource": "coin", "quantity": 2, "target": {"region": "bank"}}, region="R"),
        _invocation("take", "Z.ADJUST", {"kind": "stock", "key": "pawn-type", "delta": -2}, region="R"),
        *[_invocation(f"new{i}", "M.CREATE_T", {"definitionId": "pawn-type", "regionId": "R"})
          for i in (1, 2)],
    ]
    doc = _setup([], result)
    doc.update(schemaVersion="0.2.12", semanticVersion="0.2.12")
    doc["definitions"].extend([{"kind": "region", "id": "bank"},
                               {"kind": "material", "id": "coin", "body": {"materialKind": "resource"}}])
    doc["initialSetup"]["resourceRules"] = {
        "version": "resource-rules/1",
        "resources": [
            {"definitionId": "coin", "unit": "枚", "precision": 0,
             "stores": [{"region": "R", "kind": "balance", "initial": 3, "min": 1},
                        {"region": "bank", "kind": "balance", "initial": 0, "min": 0, "max": 2}]},
            {"definitionId": "pawn-type", "unit": "颗", "precision": 0,
             "stores": [{"region": "R", "kind": "stock", "initial": 2, "min": 0}]}],
        "conversions": [{"debit": "take", "create": ["new1", "new2"]}]}
    return doc


def start(doc):
    manager = RegionEventSessionManager()
    reply = manager.open({"package": doc, "planSource": "author", "entries": [{"eventId": "ev"}]})
    assert reply["ok"], reply
    return manager.sessions[reply["sessionId"]]


class TestResources(unittest.TestCase):
    def test_real_transfer_and_materialization(self):
        session = start(resource_game())
        trace = session.port.step()
        self.assertFalse(trace.diagnostic, trace.diagnostic)
        board = session.runtime.state
        self.assertEqual(board.region("R").balances["coin"], 1)
        self.assertEqual(board.region("bank").balances["coin"], 2)
        self.assertEqual(board.region("R").stocks["pawn-type"], 0)
        self.assertEqual(len(board.region("R").members), 2)
        for member in board.region("R").members:
            self.assertEqual(board.material_instances[member], "pawn-type")
        self.assertTrue(session.runtime.region_records[-1].regions)

    def test_limits_and_failed_second_creation_revert_every_step(self):
        for fail in ("min", "capacity", "count"):
            doc = resource_game()
            stores = doc["initialSetup"]["resourceRules"]["resources"]
            if fail == "min":
                stores[0]["stores"][0]["min"] = 2
            elif fail == "capacity":
                next(d for d in doc["definitions"] if d["id"] == "R")["body"]["capacities"]["members"] = 1
            else:
                stores[1]["stores"][0]["initial"] = 1
            session = start(doc)
            before = deepcopy(session.runtime.state)
            self.assertTrue(session.port.step().diagnostic)
            self.assertEqual(session.runtime.state, before)
            self.assertFalse(session.runtime.region_records)

    def test_duplicate_reference_wrong_denomination_and_legacy(self):
        for err in ("debit", "count", "unit", "old"):
            doc = resource_game()
            config = doc["initialSetup"]["resourceRules"]
            if err == "debit":
                config["conversions"][0]["create"][1] = "new1"
            if err == "count":
                doc["invocations"][1]["parameters"]["delta"] = -1
            if err == "unit":
                config["resources"].append(dict(config["resources"][0], unit="两"))
            if err == "old":
                doc.update(schemaVersion="0.2.11", semanticVersion="0.2.11")
            with self.assertRaisesRegex(AssertionError, "resourceRules"):
                start(doc)

    def test_recycle_retains_placed_material_and_facing(self):
        doc = resource_game()
        doc["initialSetup"].update(materials=[{"id": "p", "definitionId": "pawn-type"}],
                                   placements=[{"member": "p", "region": "bank", "facing": "face_down"}])
        doc["invocations"].append(dict(_invocation("back", "T.RECYCLE", {"target": {"region": "R"}}),
                                       receiverBinding={"kind": "material", "instanceId": "p"}))
        doc["events"][0]["segments"]["resultInvocationIds"].append("back")
        session = start(doc)
        trace = session.port.step()
        self.assertFalse(trace.diagnostic, trace.diagnostic)
        self.assertEqual(session.runtime.state.member_index()["p"], "R")
        self.assertEqual(session.runtime.state.placements["p"].facing, "face_down")
