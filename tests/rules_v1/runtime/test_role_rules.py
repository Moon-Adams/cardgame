"""E10f roles use authoritative input, result, recovery and I6 observers."""
from copy import deepcopy
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.application.observer_service import ObserverService
from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.role_rules import KIND, compile_roles
from rules_v1.runtime.region_commit import ResumeMatch
from rules_v1.runtime.secret_roles import SecretRoles

SEATS = ["A", "B", "C", "D"]


def project(*, tie="skip", opposition_win="eliminate"):
    phases = [
        dict(kind="skill", inputId="look", eventId="inspect", roleId="seer",
             effect="inspect", tie="skip", markerDef="lens"),
        dict(kind="vote", inputId="vote", eventId="eliminate", tie=tie),
        dict(kind="death", inputId="react", eventId="retaliate", roleId="hunter",
             effect="eliminate", tie="skip", markerDef="shot"),
    ]
    states = ["setup", "night", "day", "death"]
    collected = [
        dict(id=phase["inputId"], stateId=state, mode="all", participantRefs=SEATS,
             collection=dict(version="input-collection/1", kind="integer", field="seat",
                             default=0, allowReplace=True, allowWithdraw=True))
        for phase, state in zip(phases, states[1:], strict=True)
    ]
    events = [dict(id=event, flowId="game", binding=dict(state=state), priority=5,
                   segments=dict(paymentInvocationIds=[], resultInvocationIds=[]))
              for event, state in zip(["assign", *(row["eventId"] for row in phases)], states, strict=True)]
    return dict(
        schemaVersion="0.2.12", semanticVersion="0.2.12", packageId="roles-test", revision=1,
        definitions=[*(dict(id=player, kind="player") for player in SEATS), *(
            dict(id=marker, kind="material", body=dict(materialKind="marker", attachmentKinds=["player"],
                                                       defaultUses=1)) for marker in ("lens", "shot"))],
        flows=[dict(id="game", states=states, inputRounds=collected)],
        events=events, invocations=[],
        initialSetup=dict(
            flowStart=dict(version="flow-start/1", flowId="game", entryState="setup",
                           groups=[], startEvents=[], states=[
                               dict(id=state, actors=SEATS if state != "setup" else [],
                                    input="locked" if state == "setup" else "open", enterEvents=[])
                               for state in states]),
            markerRules=dict(version="marker/1", rules=[dict(
                definitionId=key, repeat="keep", defaults={}, endOnExhaustion=True)
                for key in ("lens", "shot")]),
            observerRules=[dict(kind="invocation", id=row["inputId"],
                                audience=dict(kind="public"), parameterId="seat", options=[0, 1, 2, 3, 4])
                           for row in phases],
            roleRules=dict(version=KIND, flowId="game", assignEventId="assign",
                           factions=dict(majority="village", opposition="shade"),
                           oppositionWin=opposition_win, revealOnDeath=False, roles=[
                               dict(id="seer", count=1, faction="village", audience="self"),
                               dict(id="hunter", count=1, faction="village", audience="self"),
                               dict(id="shade", count=2, faction="shade", audience="faction"),
                           ], phases=phases),
        ),
    )


def open_match(doc, resume=None):
    manager = RegionEventSessionManager()
    opened = manager.open(dict(package=doc, entries=[dict(eventId="assign")], planSource="author"),
                          resume_path=ResumeMatch(resume) if resume else None)
    if not opened["ok"]:
        raise AssertionError(opened)
    return manager, manager.sessions[opened["sessionId"]]


def identity(runtime):
    rows = SecretRoles.from_payload(runtime.state.role_data["roles"])
    return {key: [row.player for row in rows.assignments if row.role == key]
            for key in ("seer", "hunter", "shade")}


def records(view):
    return [{field["fieldId"]: field["value"] for field in row["fields"]}
            for row in view["visibleRecords"] if row["eventCode"] == KIND]


def request(view, request_id, value):
    entry = view["availableInvocations"][0]
    group = entry["candidateSets"][0]
    return {**{key: view[key] for key in ("matchId", "snapshotId", "revision", "viewGeneration")},
            "requestId": request_id, "invocationSpecId": entry["invocationSpecId"],
            "parameterId": group["parameterId"], "context": entry["context"],
            "choice": dict(kind="value", value=SEATS.index(value) + 1 if value else 0)}


class RoleRulesTests(unittest.TestCase):
    def setUp(self):
        self.step = 0

    def token(self):
        self.step += 1
        return f"command-{self.step}"

    def checked(self, result):
        self.assertTrue(result["ok"], result)
        return result

    def run_event(self, manager, session, event, state):
        result = self.checked(manager.schedule_command(session.session_id, self.token(), "run"))
        self.assertEqual(session.runtime.flow_states["game"], state, result)
        self.assertTrue(any(row.get("eventId") == event and row.get("segmentStatus") == "segments_completed"
                            for row in result["traceAll"]), result)

    def bind(self, manager, session):
        return self.checked(manager.input_command(session.session_id, self.token(), "open", {"flowId": "game"}))["view"]

    def lock(self, manager, session):
        batch = session.runtime.input_round
        return self.checked(manager.input_command(session.session_id, self.token(), "lock",
                             dict(roundId=batch.round_id, generation=batch.view_generation)))["view"]

    def assign(self, manager, session):
        self.run_event(manager, session, "assign", "night")
        return identity(session.runtime)

    def submit(self, service, principal, target):
        args = request(service.project(principal), self.token(), target)
        result = service.submit(principal, args)
        self.assertEqual(result["status"], "accepted", result)
        return args

    def test_night_vote_death_marker_and_restart(self):
        doc = project()
        manager, session = open_match(doc)
        identities = self.assign(manager, session)
        seer, hunter, shade = identities["seer"][0], identities["hunter"][0], identities["shade"][0]
        runtime = session.runtime
        self.bind(manager, session)
        service = ObserverService(runtime)
        claims = {seat: service.grant(seat) for seat in SEATS}
        public = service.grant(None)
        shown = service.project(claims[seer])
        self.assertEqual(records(shown), [dict(playerId=seer, role="seer", faction="village")])
        self.assertEqual(len(records(service.project(claims[shade]))), 2)
        self.assertEqual(records(service.project(public)), [])
        self.assertEqual(service.project(claims[hunter])["availableInvocations"], [])
        stale = self.submit(service, claims[seer], shade)
        self.assertEqual(records(service.project(public)), [])
        self.lock(manager, session)

        with TemporaryDirectory() as directory:
            path = Path(directory) / "roles.sqlite"
            manager.save_match(session.session_id, path)
            manager, session = open_match(doc, path)
            runtime = session.runtime
            service = ObserverService(runtime)
            with self.assertRaises(PermissionError):
                service.project(claims[seer])
            claims = {seat: service.grant(seat) for seat in SEATS}
            public = service.grant(None)
            self.run_event(manager, session, "inspect", "day")
            self.assertIn(dict(inspected=shade, faction="shade"), records(service.project(claims[seer])))
            self.assertEqual(records(service.project(public)), [])
            self.assertNotIn(dict(inspected=shade, faction="shade"), records(service.project(claims[hunter])))
            self.assertEqual([row["definitionId"] for row in runtime.state.marker_data["active"].values()], ["shot"])

            self.bind(manager, session)
            fresh_stale_id = dict(stale, requestId=self.token())
            self.assertEqual(service.submit(claims[seer], fresh_stale_id)["status"], "rejected")
            for seat, claim in claims.items():
                self.submit(service, claim, hunter if seat != hunter else None)
            self.lock(manager, session)
            self.run_event(manager, session, "eliminate", "death")
            self.assertEqual(runtime.state.role_data["dead"], [hunter])
            self.assertEqual(records(service.project(public)),
                             [{f"votes:{hunter}": 3, "tie": False, "chosen": hunter}, dict(eliminated=hunter)])
            self.bind(manager, session)
            self.assertEqual(service.project(claims[seer])["availableInvocations"], [])
            self.submit(service, claims[hunter], shade)
            self.lock(manager, session)
            self.run_event(manager, session, "retaliate", "night")
            self.assertEqual(runtime.state.role_data["dead"], [hunter, shade])
            self.bind(manager, session)
            for claim in claims.values():
                self.assertEqual(service.project(claim)["availableInvocations"], [])
            self.lock(manager, session)
            self.run_event(manager, session, "inspect", "day")
            self.bind(manager, session)
            survivor = next(seat for seat in identities["shade"] if seat != shade)
            self.assertEqual(service.project(claims[shade])["availableInvocations"], [])
            for seat in (seer, survivor):
                self.submit(service, claims[seat], survivor if seat == seer else None)
            self.lock(manager, session)
            self.run_event(manager, session, "eliminate", "death")
            self.bind(manager, session)
            self.lock(manager, session)
            self.run_event(manager, session, "retaliate", "death")
            self.assertEqual(runtime.host.lifecycle.lifecycle, "ended")
            self.assertEqual(runtime.state.role_data["winner"], "village")
            self.assertIn(dict(winner="village"), records(service.project(public)))
            self.assertEqual(service.project(public)["availableInvocations"], [])

    def test_anonymous_tie_rule_changes_outcome(self):
        for setting, expected in (("skip", []), ("seat", ["A"])):
            with self.subTest(tie=setting):
                manager, session = open_match(project(tie=setting))
                identities = self.assign(manager, session)
                service = ObserverService(session.runtime)
                self.bind(manager, session)
                self.submit(service, service.grant(identities["seer"][0]), None)
                self.lock(manager, session)
                self.run_event(manager, session, "inspect", "day")
                self.bind(manager, session)
                for seat, target in zip(SEATS, ("B", "A", "A", "B"), strict=True):
                    self.submit(service, service.grant(seat), target)
                self.lock(manager, session)
                self.run_event(manager, session, "eliminate", "death")
                view = service.project(service.grant(None))
                self.assertEqual(session.runtime.state.role_data["dead"], expected)
                votes = {"votes:A": 2, "votes:B": 2, "tie": True}
                if expected:
                    votes["chosen"] = "A"
                self.assertEqual(records(view)[0], votes)

    def test_opposition_wins_only_after_the_pending_death_window(self):
        manager, session = open_match(project())
        roles = self.assign(manager, session)
        seer, hunter = roles["seer"][0], roles["hunter"][0]
        runtime = session.runtime
        service = ObserverService(runtime)
        claims = {seat: service.grant(seat) for seat in SEATS}
        for victim in (seer, hunter):
            self.bind(manager, session)
            if victim == seer:
                self.submit(service, claims[seer], None)
            self.lock(manager, session)
            self.run_event(manager, session, "inspect", "day")
            self.bind(manager, session)
            for seat in SEATS:
                if seat not in runtime.state.role_data["dead"]:
                    self.submit(service, claims[seat], victim if seat != victim else None)
            self.lock(manager, session)
            self.run_event(manager, session, "eliminate", "death")
            self.assertIsNone(runtime.state.role_data["winner"])
            self.assertEqual(runtime.host.lifecycle.lifecycle, "active")
            self.bind(manager, session)
            if victim == hunter:
                self.submit(service, claims[hunter], None)
            self.lock(manager, session)
            self.run_event(manager, session, "retaliate", "death" if victim == hunter else "night")
        self.assertEqual(runtime.host.lifecycle.lifecycle, "ended")
        self.assertEqual(runtime.state.role_data["winner"], "shade")
        self.assertIn(dict(winner="shade"), records(service.project(service.grant(None))))

    def test_two_hidden_initial_states_have_the_same_unauthorized_views(self):
        def ordered_roles(seed):
            roles = ["seer", "hunter", "shade", "shade"]
            Random(seed).shuffle(roles)
            return roles

        seeds = {}
        for seed in range(100):
            shuffled = ordered_roles(seed)
            if shuffled[1] == "hunter":
                seeds.setdefault(shuffled.index("seer"), seed)
        seeds = list(seeds.values())[:2]
        self.assertEqual(len(seeds), 2)
        unauthorized = []
        seers = []
        for seed in seeds:
            manager, session = open_match(project())
            session.runtime.rng = Random(seed)
            roles = self.assign(manager, session)
            seers.extend(roles["seer"])
            self.bind(manager, session)
            service = ObserverService(session.runtime)
            hunter, public = service.grant("B"), service.grant(None)
            def capture():
                return tuple((records(view), view["availableInvocations"], view["publicReceipts"])
                             for view in (service.project(hunter), service.project(public)))
            public_before = service.project(public)
            hunter_before = service.project(hunter)
            before = capture()
            self.submit(service, service.grant(roles["seer"][0]), roles["shade"][0])
            self.assertEqual(service.project(public), public_before)
            self.assertEqual(service.project(hunter), hunter_before)
            self.lock(manager, session)
            self.run_event(manager, session, "inspect", "day")
            unauthorized.append((before, capture()))
        self.assertNotEqual(*seers)
        self.assertEqual(*unauthorized)

    def test_bad_authoring_does_not_compile(self):
        invalid = (
            lambda doc: doc["initialSetup"]["roleRules"]["roles"][0].update(count=True),
            lambda doc: doc["initialSetup"]["roleRules"]["phases"][2].update(markerDef="wrong"),
            lambda doc: doc["initialSetup"]["roleRules"]["phases"].reverse(),
            lambda doc: doc["flows"][0]["inputRounds"][0].update(mode="first"),
            lambda doc: doc["flows"][0]["inputRounds"][0]["collection"].update(onTimeout="night"),
            lambda doc: doc["initialSetup"].update(voteRules=[dict(eventId="inspect", inputId="look")]),
        )
        for mutate in invalid:
            doc = deepcopy(project())
            mutate(doc)
            with self.assertRaises(FieldError):
                compile_roles(doc)


if __name__ == "__main__":
    unittest.main()
