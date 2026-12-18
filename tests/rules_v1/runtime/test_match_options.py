"""E02a 本局参数、区域约束、观察者条件与权威快照。"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rules_v1.domain import match, region
from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain.match_options import check_match_options, validate_match_options_state
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.runtime.init import initialize_match
from rules_v1.runtime.recovery import commit_segment, recover
from rules_v1.runtime.store import SQLiteStore


def _package() -> AuthorPackage:
    return AuthorPackage(
        schemaVersion="0.2.11", semanticVersion="0.2.11", packageId="options", revision=0,
        definitions=[
            Definition("player", "alice"), Definition("player", "bob"),
            Definition("region", "H", body={"capacities": {"members": 1}}),
            Definition("region", "D", body={"capacities": {"members": 1}}),
            Definition("region", "mixed"),
            Definition("material", "card-model", body={"cardAttributes": {}}),
            Definition("material", "pawn-model", body={"materialKind": "pawn"}),
            Definition("material", "gold", body={"materialKind": "resource"}),
        ],
        initialSetup={
            "cards": [{"id": key, "definitionId": "card-model"} for key in ("A", "B")],
            "materials": [{"id": "pawn", "definitionId": "pawn-model"}],
            "placements": [{"member": "A", "region": "H"}, {"member": "B", "region": "D"}],
            "tableSetup": {"version": "table-setup/1", "seats": {"alice": "east"}, "relations": [
                {"kind": "region", "id": "H", "owner": "alice", "controllers": ["bob"]},
            ]},
            "matchOptions": {
                "version": "match-options/1", "playerCount": {"min": 2, "max": 2},
                "parameters": {
                    "goal": {"type": "integer", "filledBy": "author", "default": 3},
                    "practice": {"type": "boolean", "filledBy": "host", "default": False},
                    "eventName": {"type": "string", "filledBy": "host"},
                },
                "regions": {
                    "H": {"ordered": True, "memberKinds": ["card"], "visibility": {
                        "identity": "owner", "front": "hidden", "back": "owner",
                        "count": "controllers", "order": "hidden",
                    }},
                    "D": {"memberKinds": ["card"]},
                    "mixed": {"memberKinds": ["pawn"], "balanceKinds": ["gold"],
                              "stockKinds": ["pawn-model"], "balanceCaps": {"gold": 3},
                              "stockCaps": {"pawn-model": 1},
                              "combinedCapacity": {"limit": 5, "members": 1,
                                                   "balances": {"gold": 2}, "stocks": {"pawn-model": 1}}},
                },
            },
        },
    )


def _state():
    return initialize_match(_package(), "m",
                            match_parameters={"eventName": "Daily", "practice": True}).state


class MatchOptionsTests(unittest.TestCase):
    def test_initialize_fixed_author_and_host_values_and_validate_actual_players(self):
        state = _state()
        self.assertEqual(state.match_parameters, {"goal": 3, "practice": True, "eventName": "Daily"})
        self.assertTrue(state.region("H").ordered)
        with self.assertRaisesRegex(BusinessFailure, "playerCount"):
            validate_match_options_state(replace(state, players=("alice",)))
        with self.assertRaisesRegex(BusinessFailure, "玩家不能重复"):
            validate_match_options_state(replace(state, players=("alice", "alice")))
        for inputs, field in (({}, "eventName"), ({"goal": 4}, "goal"),
                              ({"eventName": "Daily", "practice": 1}, "practice")):
            with self.subTest(field=field), self.assertRaisesRegex(BusinessFailure, field):
                initialize_match(_package(), match_parameters=inputs)

    def test_compile_rejects_wrong_opening_member_and_type_bool_is_not_int(self):
        package = _package()
        setup = package.initialSetup
        setup["placements"][0]["region"] = "mixed"
        self.assertEqual(check_match_options(package.schemaVersion, setup, package.definitions)[0][0],
                         "initialSetup.placements[0].member")
        setup["matchOptions"]["parameters"]["goal"]["default"] = True
        self.assertIn("initialSetup.matchOptions.parameters.goal.default", {
            path for path, _ in check_match_options(package.schemaVersion, setup, package.definitions)
        })

    def test_runtime_member_capacity_type_and_final_exchange(self):
        state = _state()
        for source, target, member in (("H", "mixed", "A"), ("H", "D", "A")):
            with self.subTest(target=target), self.assertRaises(BusinessFailure):
                match.transfer_members(state, source, target, [member])
        with self.assertRaisesRegex(BusinessFailure, "duplicate"):
            match.exchange(state, "H", "D", ["A", "A"], ["B"])
        swapped = match.exchange(state, "H", "D", ["A"], ["B"])
        self.assertEqual(swapped.region("H").members, ("B",))
        self.assertEqual(swapped.region("D").members, ("A",))
        self.assertEqual(state.member_index(), {"A": "H", "B": "D"})

    def test_runtime_quantity_permissions_and_shared_limit_are_atomic(self):
        state = match.insert_unplaced(_state(), "pawn", "mixed")
        current = state.region("mixed")
        with self.assertRaisesRegex(BusinessFailure, "不接纳"):
            region.adjust_quantity(current, "stock", "gold", 1)
        with self.assertRaisesRegex(BusinessFailure, "gold 超过容量"):
            region.adjust_quantity(current, "balance", "gold", 4)
        with self.assertRaisesRegex(BusinessFailure, "pawn-model 超过容量"):
            region.adjust_quantity(current, "stock", "pawn-model", 2)
        with_gold = region.adjust_quantity(current, "balance", "gold", 2)
        with self.assertRaisesRegex(BusinessFailure, "共同容量"):
            region.adjust_quantity(with_gold, "stock", "pawn-model", 1)
        self.assertEqual(with_gold.stocks, {})
        self.assertEqual(region.adjust_quantity(with_gold, "balance", "gold", -1).balances, {"gold": 1})

    def test_view_uses_separate_aspects_and_current_owner_and_controller(self):
        state = _state()
        self.assertEqual(region.inspect_visible(state, "H", "alice"), {"region_id": "H", "members": ["A"]})
        self.assertEqual(region.inspect_visible(state, "H", "bob"),
                         {"region_id": "H", "count": 1, "balances": {}, "stocks": {}})
        self.assertEqual(region.inspect_visible(state, "H", ""), {"region_id": "H"})
        state = match.flip_batch(state, "H", ["A"], "face_down")
        self.assertEqual(region.inspect_visible(state, "H", "alice")["facing"], {"A": "face_down"})
        changed = replace(state, owners={("region", "H"): "bob"})
        self.assertNotIn("members", region.inspect_visible(changed, "H", "alice"))
        private = replace(changed.region("H"), policy=replace(
            changed.region("H").policy, visibility={"existence": "owner"}))
        self.assertIsNone(region.inspect_visible(changed.with_region(private), "H", "alice"))

    def test_author_session_runs_result_with_same_weighted_capacity(self):
        from region_event_session import RegionEventSessionManager

        package = {
            "schemaVersion": "0.2.11", "semanticVersion": "0.2.11",
            "packageId": "author-options", "revision": 0,
            "definitions": [
                {"kind": "player", "id": "alice"},
                {"kind": "region", "id": "mixed", "fields": ["balances", "stocks", "members"]},
                {"kind": "material", "id": "gold", "body": {"materialKind": "resource"}},
            ],
            "flows": [{"id": "main", "states": ["s1", "s2"], "entry": "s1"}],
            "events": [{"id": "ev", "flowId": "main", "priority": 0, "binding": {"state": "s1"},
                        "control": {"transition": "s2"},
                        "segments": {"paymentInvocationIds": ["cost"],
                                     "resultInvocationIds": ["reward"]}}],
            "invocations": [
                {"id": name, "flowId": "main", "eventId": "ev",
                 "receiverBinding": {"kind": "region", "instanceId": "mixed"},
                 "methodBinding": {"methodId": "Z.ADJUST"},
                 "parameters": {"kind": "balance", "key": "gold", "delta": delta}}
                for name, delta in (("cost", 1), ("reward", 2))
            ],
            "initialSetup": {"matchOptions": {
                "version": "match-options/1", "playerCount": {"min": 1, "max": 1},
                "parameters": {"roundName": {"type": "string", "filledBy": "host"}},
                "regions": {"mixed": {"balanceKinds": ["gold"],
                                      "combinedCapacity": {"limit": 4, "balances": {"gold": 2}}}},
            }},
        }
        manager = RegionEventSessionManager()
        request = {"package": package, "planSource": "author", "entries": [{"eventId": "ev"}]}
        rejected = manager.open(request)
        self.assertFalse(rejected["ok"])
        self.assertIn("roundName", rejected["error"])
        opened = manager.open({**request, "setup": {"matchParameters": {"roundName": "Morning"}}})
        self.assertTrue(opened["ok"], opened)
        session = manager.sessions[opened["sessionId"]]
        self.assertEqual(session.runtime.state.match_parameters, {"roundName": "Morning"})
        result = manager.command(opened["sessionId"], "step-1", "step", {})
        self.assertTrue(result["ok"], result)
        self.assertEqual(session.runtime.state.region("mixed").balances, {"gold": 1})
        self.assertEqual([row["segment"] for row in result["regionCommitRecords"]], ["payment"])

    def test_sqlite_restart_loads_relationships_parameters_and_region_policy(self):
        state = _state()
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "match.sqlite3")
            store = SQLiteStore(path)
            try:
                self.assertTrue(store.save_snapshot("m", 1, state))
                self.assertTrue(store.commit("m", 2, state))
                self.assertTrue(commit_segment(store, "m", 3, state))
            finally:
                store.conn.close()
            store = SQLiteStore(path)
            try:
                report = recover(store, "m")
                self.assertEqual(report.revision, 3)
                self.assertEqual(report.snapshot["owners"], state.owners)
                self.assertEqual(report.snapshot["controllers"], state.controllers)
                self.assertEqual(report.snapshot["match_parameters"], state.match_parameters)
                self.assertEqual(report.snapshot["regions"]["H"]["policy"]["member_kinds"], ["card"])
            finally:
                store.conn.close()


if __name__ == "__main__":
    unittest.main()
