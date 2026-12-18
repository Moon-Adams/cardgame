"""Role victory and runoffs through authorized input, scheduler and persisted receipts."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rules_v1.application.observer_service import ObserverService
from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.role_rules import FREE_KIND, compile_roles
from tests.rules_v1.runtime import test_defer_role as deferred, test_role_rules as legacy


def project(*, vote_only=False):
    doc = legacy.project(tie="revote")
    profile = doc["initialSetup"]["roleRules"]
    profile.pop("oppositionWin")
    profile.update(version=FREE_KIND, factions=[
        dict(name="village", win="none"),
        dict(name="watch", win="none"),
        dict(name="shade", win="none"),
    ])
    profile["roles"][1]["faction"] = "watch"
    if vote_only:
        profile["phases"] = [profile["phases"][1]]
    return doc


class RoleOutcomesTests(unittest.TestCase):
    def setUp(self):
        self.case = legacy.RoleRulesTests()
        self.case.setUp()

    def start(self, doc, first_state="night"):
        self.manager, self.session = legacy.open_match(doc)
        self.case.run_event(self.manager, self.session, "assign", first_state)
        self.attach_observers()
        self.roles = legacy.identity(self.runtime)

    def attach_observers(self):
        self.runtime = self.session.runtime
        self.service = ObserverService(self.runtime)
        self.claims = {seat: self.service.grant(seat) for seat in legacy.SEATS}
        self.public = self.service.grant(None)

    def bind(self):
        self.case.bind(self.manager, self.session)

    def submit(self, voter, target):
        return self.case.submit(self.service, self.claims[voter], target)

    def settle(self, event, state):
        self.case.lock(self.manager, self.session)
        command = self.case.token()
        reply = self.case.checked(self.manager.schedule_command(self.session.session_id, command, "run"))
        self.assertEqual(self.runtime.flow_states["game"], state, reply)
        self.assertTrue(any(row.get("eventId") == event and row.get("segmentStatus") == "segments_completed"
                            for row in reply["traceAll"]), reply)
        return command, reply

    def inspect(self):
        self.bind()
        seer = self.roles["seer"][0]
        if seer not in self.runtime.state.role_data["dead"]:
            self.submit(seer, None)
        self.settle("inspect", "day")

    def options(self, principal):
        entries = self.service.project(principal)["availableInvocations"]
        return [row["value"] for entry in entries for group in entry["candidateSets"]
                for row in group["options"]]

    def tied_votes(self, a, b):
        c, d = [seat for seat in legacy.SEATS if seat not in (a, b)]
        return {a: b, b: a, c: a, d: b}

    def test_revote_has_fresh_input_restricts_ballot_and_remains_idempotent_after_reopen(self):
        doc = project()
        self.start(doc)
        self.inspect()
        hunter = self.roles["hunter"][0]
        shade = self.roles["shade"][0]
        self.bind()
        state_instance = self.runtime.flow_instance("game")
        first_round = self.runtime.input_round.round_id
        first_public = self.service.project(self.public)
        first_requests = {voter: self.submit(voter, target)
                          for voter, target in self.tied_votes(hunter, shade).items()}
        self.assertEqual(self.service.project(self.public), first_public)
        first_command, first_reply = self.settle("eliminate", "day")
        runoff_instance = self.runtime.flow_instance("game")
        self.assertNotEqual(runoff_instance, state_instance)
        first_result = {f"votes:{hunter}": 2, f"votes:{shade}": 2, "tie": True, "ballot": 1}
        self.assertEqual(legacy.records(self.service.project(self.public)), [first_result])
        self.assertEqual(self.runtime.state.role_data["dead"], [])

        path = Path(self.enterContext(TemporaryDirectory())) / "runoff.sqlite"
        self.manager.save_match(self.session.session_id, path)
        self.manager, self.session = legacy.open_match(doc, path)
        self.attach_observers()
        self.assertEqual(self.runtime.flow_instance("game"), runoff_instance)
        self.assertEqual(self.manager.schedule_command(self.session.session_id, first_command, "run"),
                         dict(first_reply, replayed=True))
        self.bind()
        self.assertNotEqual(self.runtime.input_round.round_id, first_round)
        self.assertEqual(self.options(self.public), [])
        self.assertCountEqual(self.runtime.input_round.eligible_players(), legacy.SEATS)
        seer = self.roles["seer"][0]
        for seat in legacy.SEATS:
            self.assertEqual(self.options(self.claims[seat]), [0, *[
                number for number, candidate in enumerate(legacy.SEATS, 1)
                if candidate in (hunter, shade) and candidate != seat
            ]])
        stale = dict(first_requests[seer], requestId=self.case.token())
        self.assertEqual(self.service.submit(self.claims[seer], stale)["status"], "rejected")
        outsider = next(seat for seat in legacy.SEATS if seat not in (hunter, shade, seer))
        forged = legacy.request(self.service.project(self.claims[seer]), self.case.token(), outsider)
        self.assertEqual(self.service.submit(self.claims[seer], forged)["status"], "rejected")
        for seat in legacy.SEATS:
            self.submit(seat, shade if seat == hunter else hunter)
        second_command, second_reply = self.settle("eliminate", "death")
        second_result = {f"votes:{hunter}": 3, f"votes:{shade}": 1, "tie": False,
                         "ballot": 2, "chosen": hunter}
        expected = [first_result, second_result, dict(eliminated=hunter)]
        self.assertEqual(legacy.records(self.service.project(self.public)), expected)
        self.assertNotIn("revoteCandidates", self.runtime.state.role_data)

        self.manager, self.session = legacy.open_match(doc, path)
        self.attach_observers()
        self.assertEqual(self.manager.schedule_command(self.session.session_id, second_command, "run"),
                         dict(second_reply, replayed=True))
        self.assertEqual(legacy.records(self.service.project(self.public)), expected)
        self.bind()
        self.assertEqual(self.runtime.input_round.eligible_players(), (hunter,))
        self.submit(hunter, None)
        self.settle("retaliate", "night")
        self.assertEqual(self.runtime.state.role_data["dead"], [hunter])

    def test_abstention_or_second_tie_completes_vote_and_first_tie_defers_victory(self):
        for first_tie, second_tie in ((False, False), (True, False), (True, True)):
            with self.subTest(first_tie=first_tie, second_tie=second_tie):
                doc = project(vote_only=True)
                doc["initialSetup"]["roleRules"]["factions"][2]["win"] = "parity"
                self.start(doc, "day")
                tied = self.tied_votes("A", "B")
                self.bind()
                for voter in legacy.SEATS:
                    self.submit(voter, tied[voter] if first_tie else None)
                self.settle("eliminate", "day")
                if first_tie:
                    self.assertIsNone(self.runtime.state.role_data["winner"])
                    self.assertEqual(self.runtime.host.lifecycle.lifecycle, "active")
                    self.bind()
                    for voter in legacy.SEATS:
                        self.submit(voter, tied[voter] if second_tie else None)
                    self.settle("eliminate", "day")
                self.assertEqual(self.runtime.state.role_data["dead"], [])
                self.assertNotIn("revoteCandidates", self.runtime.state.role_data)
                self.assertEqual(self.runtime.state.role_data["winner"], "shade")
                records = legacy.records(self.service.project(self.public))
                self.assertEqual([row["ballot"] for row in records if "ballot" in row],
                                 [1, 2] if first_tie else [1])
                self.assertEqual([row["tie"] for row in records if "ballot" in row],
                                 [True, second_tie] if first_tie else [False])

    def eliminate_and_react(self, victim, reaction=None, *, winner=None):
        self.inspect()
        self.bind()
        for voter in self.runtime.input_round.eligible_players():
            self.submit(voter, victim if voter != victim else None)
        self.settle("eliminate", "death")
        self.assertIsNone(self.runtime.state.role_data["winner"])
        self.bind()
        for player in self.runtime.input_round.eligible_players():
            self.submit(player, reaction)
        self.settle("retaliate", "death" if winner else "night")
        self.assertEqual(self.runtime.state.role_data["winner"], winner)

    def test_victory_groups_require_every_role_gone_and_a_surviving_own_seat(self):
        for structure, reaction in (("all", False), ("any", False), ("any", True)):
            with self.subTest(structure=structure, reaction=reaction):
                doc = project()
                groups = [["shade", "hunter"]] if structure == "all" else [["shade"], ["hunter"]]
                doc["initialSetup"]["roleRules"]["factions"][0].update(win="groups", targetGroups=groups)
                self.start(doc)
                shade, last_shade = self.roles["shade"]
                hunter, seer = self.roles["hunter"][0], self.roles["seer"][0]
                self.eliminate_and_react(shade)
                expected = "village" if structure == "any" and not reaction else None
                self.eliminate_and_react(hunter, seer if reaction else None, winner=expected)
                if structure == "all":
                    self.eliminate_and_react(last_shade, winner="village")
                if reaction:
                    self.assertIn(seer, self.runtime.state.role_data["dead"])
                    self.assertEqual(self.runtime.host.lifecycle.lifecycle, "active")
                else:
                    self.assertEqual(self.runtime.host.lifecycle.lifecycle, "ended")

    def test_opponents_only_filters_faction_and_rejects_forged_nomination(self):
        doc = deferred.project()
        doc["initialSetup"]["roleRules"]["phases"][0]["opponentsOnly"] = True
        self.start(doc)
        shade, ally = self.roles["shade"]
        self.bind()
        self.assertEqual(self.options(self.claims[shade]), [0, *[
            number for number, target in enumerate(legacy.SEATS, 1) if target not in (shade, ally)
        ]])
        forged = legacy.request(self.service.project(self.claims[shade]), self.case.token(), ally)
        self.assertEqual(self.service.submit(self.claims[shade], forged)["status"], "rejected")
        victim = self.roles["seer"][0]
        self.submit(shade, victim)
        self.submit(ally, victim)
        self.settle("defer", "lookout")
        self.assertEqual(self.runtime.state.role_data["pendingElimination"], victim)
        self.assertEqual(legacy.records(self.service.project(self.public)), [])

    def test_compiler_rejects_invalid_groups_or_phase_options(self):
        invalid = (None, [], [[]], [["unlisted"]], [["seer"]], [["shade", "shade"]],
                   [["hunter", "shade"], ["shade", "hunter"]], ["shade"])
        for groups in invalid:
            with self.subTest(groups=groups):
                doc = project()
                doc["initialSetup"]["roleRules"]["factions"][0].update(win="groups", targetGroups=groups)
                with self.assertRaisesRegex(FieldError, "/factions/0/targetGroups"):
                    compile_roles(doc)
        for extra in (dict(win="groups"), dict(targetGroups=[["shade"]])):
            doc = project()
            doc["initialSetup"]["roleRules"]["factions"][0].update(extra)
            with self.assertRaisesRegex(FieldError, "/factions/0/targetGroups"):
                compile_roles(doc)
        for doc, index in ((legacy.project(tie="revote"), 1), (project(), 0)):
            doc["initialSetup"]["roleRules"]["phases"][index]["tie"] = "revote"
            with self.assertRaisesRegex(FieldError, f"/phases/{index}/tie"):
                compile_roles(doc)
        for doc, index, value in ((deferred.project(), 0, False), (deferred.project(), 2, True),
                                  (legacy.project(), 0, True)):
            doc["initialSetup"]["roleRules"]["phases"][index]["opponentsOnly"] = value
            with self.assertRaisesRegex(FieldError, f"/phases/{index}/opponentsOnly"):
                compile_roles(doc)


if __name__ == "__main__":
    unittest.main()
