"""E07b authority through the compiled runtime and player-view/1 schema."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator
from region_event_session import RegionEventSessionManager
from rules_v1.application.observer_service import ObserverService, project_observer
from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.observer_rules import compile_observers
from rules_v1.domain.region import reorder

ROOT = Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "reports/codex/initial-demo/lg1/c/pattern/qt-project.json"
SCHEMA = ROOT / "packages/contracts/schema/rules-v1/player-view/1/player-view.schema.json"
PUBLIC = {"kind": "public"}
OWNER = {"kind": "player", "playerId": "p2"}
GROUP = {"kind": "group", "groupId": "voters"}


def sample_doc(mode="instance", *, vote=False, alternate=False):
    doc = json.loads(SAMPLE.read_bytes())["document"]
    setup = doc["initialSetup"]
    setup["matchOptions"] = {
        "version": "match-options/1",
        "regions": {"board": {"ordered": True, "memberKinds": ["card"]}},
    }
    if alternate:
        setup["placements"].reverse()
        setup["cards"][0]["values"]["rank"] = 50
    rule = {"kind": "invocation", "id": "pick", "parameterId": "cardId",
            "audience": PUBLIC, "positionMode": mode}
    item = {"id": "pick", "stateId": "choose", "mode": "all",
            "participantRefs": ["p1", "p2"],
            "cardChoice": {"inputField": "cardId", "regionByPlayer": {"p1": "board", "p2": "board"}}}
    if vote:
        del item["cardChoice"]
        item["collection"] = {"version": "input-collection/1", "kind": "integer", "field": "choice",
                              "allowReplace": True, "allowWithdraw": True}
        rule.update(parameterId="choice", options=[0, 1])
    if mode == "position":
        item["participantRefs"] = ["p1"]
        del item["cardChoice"]["regionByPlayer"]["p2"]
    doc["flows"][0]["inputRounds"] = [item]
    setup["observerRules"] = [
        {"kind": "group", "id": "voters", "players": ["p1", "p2"]},
        {"kind": "region", "id": "board", "audience": PUBLIC, "identityAudience": OWNER,
         "positionAudience": GROUP, "fields": {"rank": OWNER}},
        rule,
        {"kind": "record", "id": "pick", "audience": PUBLIC,
         "fields": {"responseCount": PUBLIC, "reason": GROUP, "secret": OWNER}},
        {"kind": "result", "id": "final", "audience": PUBLIC,
         "fields": {"lifecycle": PUBLIC, "score:p1": GROUP}},
    ]
    return doc


def opened(doc):
    manager = RegionEventSessionManager()
    card = "cardChoice" in doc["flows"][0]["inputRounds"][0]
    entries = [] if card else [dict(eventId="turnStart")]
    reply = manager.open(dict(package=doc, planSource="author", entries=entries, flowId="turn"))
    if not reply["ok"]:
        raise AssertionError(reply)
    session = manager.sessions[reply["sessionId"]]
    if not card:
        response = manager.input_command(session.session_id, "round-open", "open", {"flowId": "turn"})
        if not response["ok"]:
            raise AssertionError(response)
    return manager, session, ObserverService(session.runtime)


def request_from(view, request_id, option=0):
    invocation, = view["availableInvocations"]
    group, = invocation["candidateSets"]
    return {**{key: view[key] for key in ("matchId", "snapshotId", "revision", "viewGeneration")},
            "requestId": request_id, "invocationSpecId": invocation["invocationSpecId"],
            "context": deepcopy(invocation["context"]), "parameterId": group["parameterId"],
            "choice": deepcopy(group["options"][option])}


class ObserverTests(unittest.TestCase):
    def test_record_and_audience_rule_validation(self):
        doc = sample_doc()
        self.assertTrue(all(row["kind"] == "observer/1" for row in compile_observers(doc)))
        for replace in (
            {"kind": "group", "id": "voters", "players": ["missing"]},
            {"kind": "invocation", "id": "missing", "audience": PUBLIC, "parameterId": "choice",
             "options": [0, 1]},
            {"kind": "region", "id": "board", "audience": PUBLIC,
             "fields": {"rank": {"kind": "group", "groupId": []}}},
        ):
            bad = deepcopy(doc)
            bad["initialSetup"]["observerRules"].append(replace)
            with self.subTest(replace=replace), self.assertRaises(FieldError):
                compile_observers(bad)

    def test_anonymous_and_authorized_object_views_hold_across_hidden_worlds(self):
        outgoing = []
        owner_values = []
        resolved = []
        validator = Draft202012Validator(json.loads(SCHEMA.read_bytes()))
        for alternate in (False, True):
            _, session, service = opened(sample_doc(alternate=alternate))
            # Equal synthetic opaque allocations across these counterfactual worlds.
            with (
                patch("rules_v1.application.observer_service.token_urlsafe", side_effect=lambda size: "a" * size),
                patch("rules_v1.application.observer_service.token_hex", return_value="b" * 64),
            ):
                # Match IDs are allocated by the real manager. The client can only see its own match ID.
                rt = session.runtime
                old_id = rt.state.match_id
                self.assertIn(old_id, rt.input_round.round_id)
                from rules_v1.domain.match import rebind_match_id
                rt.state = rebind_match_id(rt.state, "counterfactual-match")
                rt.bind_input_round("turn", sequence=4)
                actor, owner, public = service.grant("p1"), service.grant("p2"), service.grant(None)
                view = service.project(actor)
                owner_view = service.project(owner)
                public_view = service.project(public)
                for payload in (view, owner_view, public_view):
                    validator.validate(payload)
                self.assertEqual(view["visibleObjects"], [])
                self.assertNotIn("members", public_view["visibleRegions"][0])
                self.assertEqual(public_view["availableInvocations"], [])
                self.assertEqual(view, service.project(actor))
                request = request_from(view, "blind-1")
                self.assertEqual(request["choice"], view["visibleRegions"][0]["members"][0]["target"])
                forged = deepcopy(request)
                forged["choice"]["handle"] = "f" * 64
                denied = service.submit(actor, forged)
                self.assertEqual(denied["publicReason"], "not-available")
                reply = service.submit(actor, request)
                self.assertEqual(reply["status"], "accepted")
                resolved.append(rt.input_round.responses["p1"]["cardId"])
                self.assertEqual(service.project(owner)["publicReceipts"], [])
                owner_values.append(owner_view["visibleObjects"][0]["fields"][0]["value"])
                outgoing.append((view, public_view, service.project(actor), denied, reply))
        self.assertEqual(outgoing[0], outgoing[1])
        self.assertNotEqual(resolved[0], resolved[1])
        self.assertNotEqual(owner_values[0], owner_values[1])

    def test_reorder_keeps_instance_but_expires_position_and_new_requests(self):
        for mode in ("position", "instance"):
            with self.subTest(mode=mode):
                _, session, service = opened(sample_doc(mode))
                actor = service.grant("p1")
                request = request_from(service.project(actor), "same")
                old = service.submit(actor, request)
                self.assertEqual(old["status"], "accepted")
                rt = session.runtime
                if mode == "instance":
                    owner = service.grant("p2")
                    self.assertEqual(service.submit(owner, request_from(service.project(owner), "same"))["status"],
                                     "accepted")
                board = rt.state.region("board")
                rt.state = rt.state.with_region(reorder(board, board.members[::-1]))
                rt.revision += 1
                self.assertEqual(service.submit(actor, request), old)
                self.assertEqual(service.submit(actor, dict(request, requestId="new"))["publicReason"],
                                 "view-expired")
                conflict = service.submit(actor, dict(request, parameterId="other"))
                self.assertEqual(conflict["status"], "conflict")
                locked = service.lock(actor, "same")
                if mode == "position":
                    self.assertEqual(locked["publicReason"], "view-expired")
                    self.assertEqual(rt.input_round.responses, {})
                    self.assertFalse(rt.input_sealed)
                else:
                    self.assertEqual(locked["status"], "locked")
                    self.assertEqual(rt.sealed_values["p1"]["cardId"], "low")

    def test_two_seats_can_pass_the_screen_and_lock_original_slots(self):
        doc = sample_doc("instance")
        doc["initialSetup"]["observerRules"][2]["positionMode"] = "position"
        _, session, service = opened(doc)
        for index, seat in enumerate(("p1", "p2")):
            actor = service.grant(seat)
            request = request_from(service.project(actor), seat, option=index)
            self.assertEqual(request["choice"]["kind"], "position")
            self.assertEqual(service.submit(actor, request)["status"], "accepted")
            service.revoke(actor)
        self.assertTrue(session.runtime.seal_input_round())
        self.assertEqual(session.runtime.sealed_values["p2"]["cardId"], "high")

    def test_exact_position_accepts_current_round_and_source_at_real_seal(self):
        _, session, service = opened(sample_doc("position"))
        player = service.grant("p1")
        request = request_from(service.project(player), "current", option=1)
        wrong_batch = deepcopy(request)
        wrong_batch["context"]["roundId"] = "foreign-batch"
        self.assertEqual(service.submit(player, wrong_batch)["publicReason"], "not-available")
        self.assertEqual(session.runtime.input_round.responses, {})
        self.assertEqual(service.submit(player, request)["status"], "accepted")
        self.assertTrue(session.runtime.seal_input_round())
        self.assertEqual(service.lock(player, "current")["status"], "locked")
        self.assertEqual(session.runtime.sealed_values["p1"]["cardId"], "high")
        self.assertEqual(service.project(player)["visibleRecords"][0]["fields"][0],
                         {"fieldId": "responseCount", "value": 1})

    def test_real_vote_zero_lock_groups_and_receipt_scope(self):
        _, session, service = opened(sample_doc(vote=True))
        player = service.grant("p1")
        other = service.grant("p2")
        public = service.grant(None)
        before = service.project(player)
        vote = request_from(before, "vote1")
        forged = dict(vote, choice={"kind": "value", "value": False})
        self.assertEqual(service.submit(player, forged)["publicReason"], "not-available")
        self.assertEqual(service.submit(player, vote)["status"], "accepted")
        self.assertEqual(service.submit(other, request_from(service.project(other), "vote1", 1))["status"],
                         "accepted")
        self.assertEqual(service.lock(player, "vote1")["status"], "locked")
        self.assertEqual(session.runtime.sealed_values, {"p1": {"choice": 0}, "p2": {"choice": 1}})
        public_log, = service.project(public)["visibleRecords"]
        self.assertEqual(public_log["fields"], [{"fieldId": "responseCount", "value": 2}])
        seen = service.project(other)["visibleRecords"]
        self.assertEqual(seen[0]["recordId"], public_log["recordId"])
        self.assertEqual(len(seen[0]["fields"]), 2)
        self.assertEqual(service.project(public)["publicReceipts"], [])
        service.revoke(player)
        self.assertEqual(service.submit(player, vote)["publicReason"], "not-available")
        renewed = service.grant("p1")
        self.assertEqual(service.submit(renewed, vote)["status"], "accepted")
        self.assertEqual(service.lock(renewed, "vote1")["status"], "locked")
        self.assertGreater(service.project(renewed)["viewGeneration"], before["viewGeneration"])
        with self.assertRaises(PermissionError):
            service.project(player)
        self.assertEqual(service.submit(renewed, dict(vote, matchId="foreign"))["publicReason"],
                         "not-available")

    def test_trusted_record_and_result_withhold_denied_fields_and_metadata(self):
        _, session, service = opened(sample_doc(vote=True))
        rt = session.runtime
        actor, owner, public = service.grant("p1"), service.grant("p2"), service.grant(None)
        rt.award({"p1": 0})
        from rules_v1.runtime.host_end import finish_match
        self.assertIsNone(service.project(actor)["result"])
        rt.host = finish_match(rt.host, ("test-result",)).host
        rt.revision += 1
        view = service.project(actor)
        binding = {key: view[key] for key in ("matchId", "snapshotId", "revision")}
        record = {"recordId": "record-allocated", "eventCode": "pick", "audience": PUBLIC, "fields": [
            {"audience": OWNER, "field": {"fieldId": "secret", "value": "face-private"}},
            {"audience": PUBLIC, "field": {"fieldId": "responseCount", "value": 0, "debug": "raw"}},
        ]}
        records = dict(binding, records=[record])
        projected = project_observer(public, rt, records)
        self.assertEqual(projected["result"]["fields"], [{"fieldId": "lifecycle", "value": "ended"}])
        self.assertEqual(projected["visibleRecords"][0]["fields"], [{"fieldId": "responseCount", "value": 0}])
        self.assertNotIn("face-private", json.dumps(projected))
        self.assertIn("face-private", json.dumps(project_observer(owner, rt, records)))
        self.assertIn({"fieldId": "score:p1", "value": 0}, view["result"]["fields"])
        with self.assertRaises(ValueError):
            project_observer(owner, rt, dict(records, revision=binding["revision"] - 1))



    def test_sqlite_reopens_actual_selection_and_requires_a_fresh_grant(self):
        from rules_v1.runtime.region_commit import ResumeMatch, transaction
        doc = sample_doc()
        manager, session, service = opened(doc)
        actor = service.grant("p1")
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "observer.sqlite"
            manager.save_match(session.session_id, path)
            with transaction(session):
                view = service.project(actor)
                request = request_from(view, "restart-accepted")
                accepted = service.submit(actor, request)
                self.assertEqual(accepted["status"], "accepted")

            fresh_manager = RegionEventSessionManager()
            launch = dict(package=doc, planSource="author", entries=[], flowId="turn")
            restored = fresh_manager.open(launch, resume_path=ResumeMatch(path))
            self.assertTrue(restored["ok"], restored)
            fresh = fresh_manager.sessions[restored["sessionId"]]
            refreshed_service = ObserverService(fresh.runtime)
            with self.assertRaises(PermissionError):
                refreshed_service.project(actor)
            self.assertEqual(fresh.runtime.input_round.responses, {"p1": {"cardId": "low"}})
            with transaction(fresh):
                renewed = refreshed_service.grant("p1")
                self.assertEqual(refreshed_service.submit(renewed, request), accepted)
                renewed_view = refreshed_service.project(renewed)
                self.assertGreater(renewed_view["viewGeneration"], view["viewGeneration"])
                self.assertEqual(renewed_view["publicReceipts"], [accepted])
                self.assertEqual(refreshed_service.submit(renewed, dict(request, requestId="expired"))["publicReason"],
                                 "view-expired")
                owner = refreshed_service.grant("p2")
                owner_request = request_from(refreshed_service.project(owner), "finished")
                self.assertEqual(refreshed_service.submit(owner, owner_request)["status"], "accepted")
                self.assertEqual(refreshed_service.lock(renewed, request["requestId"])["status"], "locked")
                self.assertEqual(fresh.runtime.sealed_values["p1"]["cardId"], "low")
