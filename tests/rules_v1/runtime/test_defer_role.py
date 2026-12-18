"""Deferred role elimination through locked observer input and SQLite recovery."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rules_v1.application.observer_service import ObserverService
from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.role_rules import FREE_KIND, compile_roles
from rules_v1.runtime.host_fields import read_field
from tests.rules_v1.runtime import test_role_rules as legacy


def project(*, tie="skip", death=False, parity=False, choice_group=None):
    doc = legacy.project()
    setup = doc["initialSetup"]
    profile = setup["roleRules"]
    profile.update(version=FREE_KIND, revealOnDeath=True, factions=[
        dict(name="village", win="none"),
        dict(name="shade", win="parity" if parity else "none"),
    ])
    profile.pop("oppositionWin")
    inspect, _, retaliate = profile["phases"]
    defer = dict(kind="skill", inputId="nominate", eventId="defer", roleId="shade",
                 effect="defer", markerDef=None, tie=tie)
    protect = dict(kind="skill", inputId="save", eventId="protect", roleId="hunter",
                   effect="protect", markerDef="shot", tie="skip")
    phases = [defer, inspect, protect]
    states = ["setup", "night", "lookout", "guard"]
    if death:
        retaliate["markerDef"] = None
        phases.append(retaliate)
        states.append("death")
    if choice_group is not None:
        protect["choiceGroup"] = choice_group
        phases.append(dict(kind="skill", inputId="trace", eventId="trace", roleId="hunter",
                           effect="inspect", markerDef="lens", tie="skip", choiceGroup=choice_group))
        states.append("trace")
        counts = {"hunter": 2, "shade": 1}
        for role in profile["roles"]:
            role["count"] = counts.get(role["id"], role["count"])
    profile["phases"] = phases
    state_rows = setup["flowStart"]["states"]
    state_rows[1:] = [dict(id=state, actors=legacy.SEATS, input="open", enterEvents=[])
                     for state in states[1:]]
    doc["flows"][0].update(states=states, inputRounds=[
        dict(id=phase["inputId"], stateId=state, mode="all", participantRefs=legacy.SEATS,
             collection=dict(version="input-collection/1", kind="integer", field="seat",
                             default=0, allowReplace=True, allowWithdraw=True))
        for phase, state in zip(phases, states[1:], strict=True)
    ])
    doc["events"][1:] = [
        dict(id=phase["eventId"], flowId="game", binding=dict(state=state), priority=5,
             segments=dict(paymentInvocationIds=[], resultInvocationIds=[]))
        for phase, state in zip(phases, states[1:], strict=True)
    ]
    setup["observerRules"] = [
        dict(kind="invocation", id=phase["inputId"], audience=dict(kind="public"),
             parameterId="seat", options=[0, 1, 2, 3, 4])
        for phase in phases
    ]
    return doc


class DeferredRoleTests(unittest.TestCase):
    def setUp(self):
        self.case = legacy.RoleRulesTests()
        self.case.setUp()

    def open_game(self, doc):
        self.manager, self.session = legacy.open_match(doc)
        self.roles = self.case.assign(self.manager, self.session)
        self.attach_observers()

    def attach_observers(self):
        self.runtime = self.session.runtime
        self.service = ObserverService(self.runtime)
        self.claims = {seat: self.service.grant(seat) for seat in legacy.SEATS}
        self.public = self.service.grant(None)

    def bind(self):
        self.case.bind(self.manager, self.session)

    def run_event(self, event, next_state):
        self.case.lock(self.manager, self.session)
        self.case.run_event(self.manager, self.session, event, next_state)

    def submit(self, player, target):
        self.case.submit(self.service, self.claims[player], target)

    def nominate(self, targets):
        self.bind()
        for shade, target in zip(self.roles["shade"], targets, strict=True):
            self.submit(shade, target)
        self.run_event("defer", "lookout")

    def inspect(self, target=None):
        self.bind()
        self.submit(self.roles["seer"][0], target)
        self.run_event("inspect", "guard")

    def options(self, principal):
        entries = self.service.project(principal)["availableInvocations"]
        return [row["value"] for entry in entries for group in entry["candidateSets"]
                for row in group["options"]]

    def public_records(self):
        return legacy.records(self.service.project(self.public))

    def charges(self):
        return [row["remaining"] for row in self.runtime.state.marker_data["active"].values()
                if row["definitionId"] == "shot"]

    def test_group_use_is_per_seat_and_resets_next_role_cycle(self):
        doc = project(choice_group="同轮二选一")
        self.open_game(doc)
        first, second = self.roles["hunter"]
        seer = self.roles["seer"][0]
        shade = self.roles["shade"][0]
        shade_number = legacy.SEATS.index(shade) + 1
        self.nominate((seer,))
        self.inspect()
        self.bind()
        self.submit(first, seer)
        self.submit(second, None)
        self.run_event("protect", "trace")

        directory = Path(self.enterContext(TemporaryDirectory()))
        path = directory / "choice-group.sqlite"
        self.manager.save_match(self.session.session_id, path)
        self.manager, self.session = legacy.open_match(doc, path)
        self.attach_observers()
        self.bind()
        self.assertEqual(self.options(self.claims[first]), [])
        self.assertIn(shade_number, self.options(self.claims[second]))
        self.assertEqual(self.runtime.input_round.eligible_players(), (second,))
        self.submit(second, shade)
        self.run_event("trace", "night")
        self.assertIn(dict(inspected=shade, faction="shade"), legacy.records(self.service.project(self.claims[second])))
        self.assertEqual(self.charges(), [1])

        self.nominate((seer,))
        self.inspect()
        self.bind()
        self.assertEqual(self.options(self.claims[first]), [])
        self.submit(second, seer)
        self.run_event("protect", "trace")
        self.bind()
        self.assertIn(shade_number, self.options(self.claims[first]))
        self.assertEqual(self.options(self.claims[second]), [])
        self.submit(first, shade)
        self.run_event("trace", "night")
        self.assertIn(dict(inspected=shade, faction="shade"), legacy.records(self.service.project(self.claims[first])))
        self.assertEqual(self.runtime.state.role_data["dead"], [])
        self.assertEqual(self.charges(), [])

    def test_group_blocks_later_stage_for_every_user_and_empty_round_locks(self):
        self.open_game(project(choice_group="mutual"))
        seer = self.roles["seer"][0]
        self.nominate((seer,))
        self.inspect()
        self.bind()
        for hunter in self.roles["hunter"]:
            self.submit(hunter, seer)
        self.run_event("protect", "trace")
        self.bind()
        self.assertEqual(self.runtime.input_round.eligible_players(), ())
        self.run_event("trace", "night")
        self.assertEqual(self.runtime.state.role_data["dead"], [])

    def test_compiler_limits_groups_to_named_free_skills(self):
        for value in ("", " 空格 ", None, 1):
            with self.subTest(value=value):
                doc = project()
                doc["initialSetup"]["roleRules"]["phases"][0]["choiceGroup"] = value
                with self.assertRaisesRegex(FieldError, "/phases/0/choiceGroup"):
                    compile_roles(doc)
        for doc, index in ((legacy.project(), 0), (project(death=True), 3)):
            doc["initialSetup"]["roleRules"]["phases"][index]["choiceGroup"] = "mutual"
            with self.assertRaisesRegex(FieldError, f"/phases/{index}/choiceGroup"):
                compile_roles(doc)

    def test_self_protection_and_exhaustion_survive_sqlite_reopen(self):
        doc = project()
        self.open_game(doc)
        hunter = self.roles["hunter"][0]
        seer = self.roles["seer"][0]
        self.nominate((hunter, hunter))
        state = self.runtime.state
        self.assertEqual(state.role_data["pendingElimination"], hunter)
        self.assertEqual(state.role_data["dead"], [])
        self.assertEqual(self.public_records(), [])
        self.assertEqual(self.charges(), [1])

        directory = Path(self.enterContext(TemporaryDirectory()))
        path = directory / "deferred.sqlite"
        self.manager.save_match(self.session.session_id, path)
        self.manager, self.session = legacy.open_match(doc, path)
        self.attach_observers()
        self.assertEqual(self.runtime.state.role_data, state.role_data)
        self.inspect(self.roles["shade"][0])
        self.bind()
        self.assertEqual(self.options(self.claims[hunter]), [0, legacy.SEATS.index(hunter) + 1])
        self.assertEqual(self.options(self.public), [])
        for seat in set(legacy.SEATS) - {hunter}:
            self.assertEqual(self.options(self.claims[seat]), [])
        self.assertEqual(self.public_records(), [])
        unauthorized = self.service.project(self.claims[seer])
        wrong_target = legacy.request(self.service.project(self.claims[hunter]), self.case.token(), seer)
        self.assertEqual(self.service.submit(self.claims[hunter], wrong_target)["status"], "rejected")
        self.submit(hunter, hunter)
        self.assertEqual(self.service.project(self.claims[seer]), unauthorized)
        self.case.lock(self.manager, self.session)
        self.assertEqual(self.charges(), [1])
        locked = directory / "locked-protect.sqlite"
        self.manager.save_match(self.session.session_id, locked)
        self.manager, self.session = legacy.open_match(doc, locked)
        self.attach_observers()
        self.case.run_event(self.manager, self.session, "protect", "night")
        self.assertNotIn("pendingElimination", self.runtime.state.role_data)
        self.assertEqual(self.runtime.state.role_data["dead"], [])
        self.assertEqual(self.public_records(), [])
        self.assertEqual(self.charges(), [])

        self.nominate((hunter, hunter))
        # The inspection marker was also exhausted in the first cycle.
        self.bind()
        self.run_event("inspect", "guard")
        self.bind()
        self.assertEqual(self.options(self.claims[hunter]), [])
        self.assertEqual(self.runtime.input_round.eligible_players(), ())
        self.run_event("protect", "night")
        self.assertEqual(self.runtime.state.role_data["dead"], [hunter])
        self.assertIn(dict(eliminated=hunter), self.public_records())

    def test_private_nonlethal_action_preserves_pending_target(self):
        doc = project()
        doc["queries"] = [
            dict(id=f"{seat}.charge", kind="host-field/1", field="charge",
                 target=dict(kind="player", instanceId=seat), type="integer", source="instance",
                 default=2, min=0, max=4, view="rule", writes=["add"])
            for seat in legacy.SEATS
        ]
        doc["initialSetup"]["roleRules"]["phases"][1].update(effect="actions", effects=[
            dict(target="selected", field="charge", operation="add", value=1),
        ])
        self.open_game(doc)
        seer, hunter = self.roles["seer"][0], self.roles["hunter"][0]
        self.nominate((seer, seer))
        self.inspect(hunter)
        self.assertEqual(read_field(self.runtime, f"{hunter}.charge", internal=True), 3)
        self.assertEqual(self.runtime.state.role_data["pendingElimination"], seer)
        self.assertEqual(self.runtime.state.role_data["dead"], [])
        self.assertEqual(self.public_records(), [])
        self.bind()
        self.submit(hunter, seer)
        self.run_event("protect", "night")
        self.assertEqual(self.runtime.state.role_data["dead"], [])
        self.assertEqual(self.charges(), [])

    def test_abstention_consumes_nothing_and_allows_death_reaction_before_victory(self):
        self.open_game(project(death=True, parity=True))
        hunter = self.roles["hunter"][0]
        self.nominate((hunter, hunter))
        self.assertIsNone(self.runtime.state.role_data["winner"])
        self.assertEqual(self.runtime.host.lifecycle.lifecycle, "active")
        self.inspect()
        self.assertIsNone(self.runtime.state.role_data["winner"])
        self.assertEqual(self.runtime.host.lifecycle.lifecycle, "active")
        self.bind()
        self.submit(hunter, None)
        self.run_event("protect", "death")
        self.assertNotIn("pendingElimination", self.runtime.state.role_data)
        self.assertEqual(self.runtime.state.role_data["dead"], [hunter])
        self.assertIsNone(self.runtime.state.role_data["winner"])
        self.assertIn(dict(eliminated=hunter), self.public_records())
        self.assertEqual(self.charges(), [1])
        self.bind()
        self.assertEqual(self.runtime.input_round.eligible_players(), (hunter,))
        self.submit(hunter, None)
        self.run_event("retaliate", "death")
        self.assertEqual(self.runtime.state.role_data["winner"], "shade")
        self.assertEqual(self.runtime.host.lifecycle.lifecycle, "ended")

    def test_tie_controls_pending_target_and_empty_window_locks(self):
        for tie in ("skip", "seat"):
            with self.subTest(tie=tie):
                self.open_game(project(tie=tie))
                hunter, seer = self.roles["hunter"][0], self.roles["seer"][0]
                selected = min(hunter, seer) if tie == "seat" else None
                self.nominate((hunter, seer))
                self.assertEqual(self.runtime.state.role_data["pendingElimination"], selected)
                self.inspect()
                self.bind()
                expected = [0, legacy.SEATS.index(selected) + 1] if selected else [0]
                self.assertEqual(self.options(self.claims[hunter]), expected)
                self.submit(hunter, None)
                self.run_event("protect", "night")
                self.assertEqual(self.runtime.state.role_data["dead"], [selected] if selected else [])
                self.assertEqual(self.charges(), [1])
                self.assertNotIn("pendingElimination", self.runtime.state.role_data)

    def test_compiler_rejects_wrong_kind_order_and_unclosed_windows(self):
        def insert_vote(phases):
            phase = phases[1]
            phases[1] = dict(kind="vote", inputId=phase["inputId"], eventId=phase["eventId"], tie="skip")

        mutations = {
            "protect first": lambda phases: phases.reverse(),
            "protect twice": lambda phases: phases[1].update(effect="protect"),
            "nested defer": lambda phases: phases[1].update(effect="defer"),
            "unclosed": lambda phases: phases.pop(),
            "immediate elimination": lambda phases: phases[1].update(effect="eliminate"),
            "death in window": lambda phases: phases[1].update(kind="death"),
            "defer as death": lambda phases: phases[0].update(kind="death"),
            "protect as death": lambda phases: phases[2].update(kind="death"),
            "vote in window": insert_vote,
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                doc = project()
                mutate(doc["initialSetup"]["roleRules"]["phases"])
                with self.assertRaisesRegex(FieldError, "/phases/"):
                    compile_roles(doc)
        doc = project()
        doc["initialSetup"]["roleRules"].update(version="roles/1", oppositionWin="eliminate",
                                               factions=dict(majority="village", opposition="shade"))
        with self.assertRaisesRegex(FieldError, "/phases/0/"):
            compile_roles(doc)


if __name__ == "__main__":
    unittest.main()
