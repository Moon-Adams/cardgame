"""E06c tests from authored declarations through committed events and SQLite."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.compiler.facility_dice import FieldError, compile_facility_dice
from rules_v1.runtime.facilities import facility_level
from rules_v1.runtime.region_commit import ResumeMatch
from tests.rules_v1.runtime.test_registration import _invocation, _setup


def _material(call_id, method, receiver, **params):
    return {**_invocation(call_id, method, params),
            "receiverBinding": {"kind": "material", "instanceId": receiver}}


def _place(call_id):
    return _material(call_id, "T.PLACE", "innA", target={"region": "site"}, facing="face_up")


def _roll(call_id, die):
    return _material(call_id, "T.ROLL", die)


def facility_dice_document(payment=(), result=(), *, upgrade_cost=3, site_capacity=2):
    doc = _setup(payment, result, opt_in=False)
    doc.update(schemaVersion="0.2.12", semanticVersion="0.2.12")
    doc["definitions"].extend([
        {"id": "supply", "kind": "region"},
        {"id": "site", "kind": "region", "body": {"capacities": {"members": site_capacity}}},
        {"id": "salvage", "kind": "region"},
        {"id": "inn", "kind": "material", "body": {"materialKind": "site_piece"}},
        {"id": "coin", "kind": "material", "body": {"materialKind": "resource"}},
        {"id": "dice", "kind": "material", "body": {"materialKind": "die"}},
    ])
    setup = doc["initialSetup"]
    setup.update(
        materials=[{"id": member, "definitionId": definition}
                   for member, definition in (("innA", "inn"), ("dieA", "dice"), ("dieB", "dice"))],
        placements=[{"member": member, "region": "supply"}
                    for member in ("innA", "dieA", "dieB")],
        resourceRules={"version": "resource-rules/1", "conversions": [], "resources": [
            {"definitionId": "coin", "unit": "枚", "precision": 0,
             "stores": [{"region": "R", "kind": "balance", "initial": 10, "min": 0}]}
        ]},
        facilityDice={
            "version": "facility-dice/1",
            "facilities": [{
                "instanceId": "innA", "supplyRegion": "supply", "siteRegion": "site",
                "recycleRegion": "salvage", "maxLevel": 2,
                "costs": [{"region": "R", "kind": "balance", "key": "coin", "amount": cost}
                          for cost in (2, upgrade_cost)],
            }],
            "dice": [
                {"instanceId": member, "faces": [
                    {"id": "one", "value": 1}, {"id": "also-one", "value": 1, "weight": 2},
                    {"id": "star", "value": "★"},
                ]}
                for member in ("dieA", "dieB")
            ],
            "rolls": [],
        },
    )
    return doc


def _open(doc, resume=None):
    manager = RegionEventSessionManager()
    reply = manager.open({"package": doc, "planSource": "author", "entries": [{"eventId": "ev"}]},
                         resume_path=resume)
    assert reply["ok"], reply
    return manager, manager.sessions[reply["sessionId"]]


class FacilityDiceTests(unittest.TestCase):
    def test_same_facility_build_and_upgrade_changes_actual_configured_debit(self):
        for cost in (3, 7):
            with self.subTest(cost=cost):
                _, session = _open(facility_dice_document(result=[_place("buy"), _place("upgrade")],
                                                          upgrade_cost=cost))
                trace = session.port.step()
                self.assertFalse(trace.diagnostic, trace.diagnostic)
                board = session.runtime.state
                self.assertEqual(board.region("R").balances["coin"], 8 - cost)
                self.assertEqual(board.region("site").members, ("innA",))
                self.assertNotIn("innA", board.region("supply").members)
                self.assertEqual(facility_level(board.region("site"), "innA"), 2)
                self.assertEqual(board.placements["innA"].membership_revision, 2)
                self.assertEqual([(row["operation"], row["beforeLevel"], row["afterLevel"])
                                  for row in board.facility_dice["records"]],
                                 [("build", 0, 1), ("upgrade", 1, 2)])

    def test_recycle_keeps_identity_and_clears_level(self):
        back = _material("salvage", "T.RECYCLE", "innA", target={"region": "salvage"})
        _, session = _open(facility_dice_document(result=[_place("buy"), back]))
        trace = session.port.step()
        self.assertFalse(trace.diagnostic, trace.diagnostic)
        board = session.runtime.state
        self.assertEqual(board.region("salvage").members, ("innA",))
        self.assertEqual(board.region("site").members, ())
        self.assertNotIn("facility:innA", board.region("site").stocks)
        self.assertEqual(board.material_instances["innA"], "inn")
        self.assertEqual(board.facility_dice["records"][-1]["operation"], "recycle")

    def test_two_dice_reroll_one_then_set_face_with_persisted_facts(self):
        doc = facility_dice_document(result=[
            _roll("opening-roll", "dieA"), _roll("again", "dieB"),
            _material("fix", "T.SET_FACE", "dieA", face="star"),
        ])
        doc["initialSetup"]["facilityDice"]["rolls"] = [
            {"invocationId": "opening-roll", "dice": ["dieA", "dieB"]},
            {"invocationId": "again", "dice": ["dieB"], "rerollOf": "opening-roll"},
        ]
        manager, session = _open(doc)
        expected_rng = deepcopy(session.runtime.rng)
        draws = [expected_rng.randint(1, 4) for _ in range(3)]
        trace = session.port.step()
        self.assertFalse(trace.diagnostic, trace.diagnostic)
        runtime = session.runtime
        self.assertEqual(runtime.rng.getstate(), expected_rng.getstate())
        data = runtime.state.facility_dice
        original, reroll, set_face = data["records"]
        self.assertEqual([r["operation"] for r in data["records"]], ["roll", "reroll", "set_face"])
        faces = [None, "one", "also-one", "also-one", "star"]
        self.assertEqual([(r["instanceId"], r["face"]) for r in original["results"]],
                         [("dieA", faces[draws[0]]), ("dieB", faces[draws[1]])])
        self.assertEqual(reroll["sourceRollId"], original["id"])
        self.assertEqual(reroll["results"][0]["before"], original["results"][1]["face"])
        self.assertEqual(reroll["results"][0]["face"], faces[draws[2]])
        self.assertEqual(set_face["results"][0]["before"], original["results"][0]["face"])
        self.assertEqual(data["current"], {"dieA": "star", "dieB": faces[draws[2]]})
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "facility-dice.sqlite"
            manager.save_match(session.session_id, path)
            _, restored = _open(doc, ResumeMatch(path))
            self.assertEqual(restored.runtime.state.facility_dice, data)
            self.assertEqual(restored.runtime.rng.getstate(), expected_rng.getstate())

    def test_later_result_failure_rolls_back_result_rng_and_keeps_payment(self):
        for failure in ("level", "capacity", "money"):
            with self.subTest(failure=failure):
                # Preserve a payment roll. Every failing result already planned a second roll.
                count = 3 if failure == "level" else 2
                doc = facility_dice_document(payment=[_roll("payment-roll", "dieA")],
                                              result=[_roll("result-roll", "dieB"),
                                                      *(_place(f"level-{i}") for i in range(count))],
                                              upgrade_cost=9 if failure == "money" else 3,
                                              site_capacity=0 if failure == "capacity" else 2)
                _, session = _open(doc)
                runtime = session.runtime
                expected_rng = deepcopy(runtime.rng)
                expected_rng.randint(1, 4)
                self.assertTrue(session.port.step().diagnostic)
                self.assertEqual(runtime.rng.getstate(), expected_rng.getstate())
                self.assertEqual(runtime.state.region("R").balances["coin"], 10)
                self.assertEqual(runtime.state.region("site").members, ())
                self.assertEqual(runtime.state.region("site").stocks, {})
                self.assertEqual(set(runtime.state.facility_dice["current"]), {"dieA"})
                self.assertEqual([row["invocationId"] for row in runtime.state.facility_dice["records"]],
                                 ["payment-roll"])

    def test_missing_or_overwritten_original_roll_rejects_reroll(self):
        for prior in ([], [_roll("opening", "dieA"), _material("fix", "T.SET_FACE", "dieA", face="one")]):
            with self.subTest(prior=prior):
                doc = facility_dice_document(result=[*prior, _roll("again", "dieA")])
                if not prior:
                    # Keep the original call valid but execute it later in the segment.
                    doc["invocations"].append(_roll("opening", "dieA"))
                    doc["events"][0]["segments"]["resultInvocationIds"].append("opening")
                doc["initialSetup"]["facilityDice"]["rolls"] = [
                    {"invocationId": "again", "dice": ["dieA"], "rerollOf": "opening"},
                ]
                _, session = _open(doc)
                rng = session.runtime.rng.getstate()
                self.assertTrue(session.port.step().diagnostic)
                self.assertEqual(session.runtime.rng.getstate(), rng)
                self.assertEqual(session.runtime.state.facility_dice, {})

    def test_compiler_reports_stable_paths_for_invalid_reference_and_parameters(self):
        doc = facility_dice_document(result=[_roll("opening", "dieA"), _roll("again", "dieB")])
        doc["initialSetup"]["facilityDice"]["rolls"] = [
            {"invocationId": "again", "dice": ["dieB"], "rerollOf": "opening"},
        ]
        with self.assertRaises(FieldError) as rejected:
            compile_facility_dice(doc)
        self.assertEqual(rejected.exception.path, "/initialSetup/facilityDice/rolls/0/dice")

        doc["initialSetup"]["facilityDice"]["rolls"] = []
        doc["invocations"][0]["parameters"]["rng"] = "synthetic"
        with self.assertRaises(FieldError) as rejected:
            compile_facility_dice(doc)
        self.assertEqual(rejected.exception.path, "/invocations/0/parameters")

