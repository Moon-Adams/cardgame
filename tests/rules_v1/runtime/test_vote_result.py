"""L3 vote settlement through the authorized input, clock and result-session APIs."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.application.observer_service import ObserverService
from rules_v1.compiler.host_fields import FieldError, compile_fields
from rules_v1.compiler.vote_result import KIND, compile_votes
from rules_v1.runtime.host_fields import read_field
from rules_v1.runtime.region_commit import ResumeMatch


def project(*, disclosure="anonymous", default=1):
    count = dict(id="countVote", flowId="debate", binding=dict(state="closed"), priority=5,
                 quota=dict(max=1, period="match"),
                 segments=dict(paymentInvocationIds=[], resultInvocationIds=[]))
    votes = dict(id="vote", stateId="voting", mode="all", participantRefs=["A", "B"],
                 collection=dict(version="input-collection/1", kind="integer", field="ballot",
                                 onTimeout="closed", onMissing="closed", default=default,
                                 allowReplace=True, allowWithdraw=True))
    timers = [
        dict(target=dict(kind="match", instanceId="$match"), timerId=key,
             duration=3, unit="tick", start="automatic", suspension="continue",
             service=service, output="empty", delivery="global", eventId="countVote",
             allowed=["cancel"], **{"while": "always"})
        for key, service in (("voteDeadline", dict(kind="input", id="vote")),
                             ("sameTime", dict(kind="clock")))
    ]
    opening = dict(version="flow-start/1", flowId="debate", entryState="voting",
                   groups=[], startEvents=[], states=[
                       dict(id="voting", actors=["A", "B"], input="open", enterEvents=[]),
                       dict(id="closed", actors=[], input="locked", enterEvents=[]),
                   ])
    return {
        "schemaVersion": "0.2.12", "semanticVersion": "0.2.12", "packageId": "same-tick-vote", "revision": 1,
        "definitions": [dict(id=player, kind="player") for player in ("A", "B")],
        "flows": [dict(id="debate", states=["voting", "closed"], inputRounds=[votes])],
        "events": [dict(id="ready", flowId="debate", binding=dict(state="voting"), priority=1,
                        segments=dict(paymentInvocationIds=[], resultInvocationIds=[])), count],
        "invocations": [],
        "initialSetup": dict(flowStart=opening, hostLifecycle=dict(
            version="host-lifecycle/1", timers=timers, registers=[]),
            voteRules=[dict(id="yes", flowId="debate", inputId="vote", eventId="countVote",
                            value=1, fieldId="yesCount", disclosure=disclosure)]),
        "queries": [dict(id="yesCount", kind="host-field/1", target=dict(kind="match", instanceId="$match"),
                         source="instance", type="integer", field="yesVotes", default=0,
                         min=0, max=2, writes=["set"], view="public")],
    }


def open_match(doc, resume=None):
    manager = RegionEventSessionManager()
    opened = manager.open(dict(package=doc, entries=[], planSource="author"),
                          resume_path=ResumeMatch(resume) if resume else None)
    if not opened["ok"]:
        raise AssertionError(opened)
    session = manager.sessions[opened["sessionId"]]
    return manager, session


def submit(manager, session, request_id, player, value, binding=None, op="submit"):
    batch = session.runtime.input_round
    round_id, generation = binding or (batch.round_id, batch.view_generation)
    args = dict(player=player, roundId=round_id, generation=generation)
    if op == "submit":
        args["value"] = value
    return manager.input_command(session.session_id, request_id, op, args)


def project_visible(runtime):
    service = ObserverService(runtime)
    return [row for row in service.project(service.grant(None))["visibleRecords"] if row["eventCode"] == KIND]


class VoteResultTests(unittest.TestCase):
    def begin_vote(self, doc):
        manager, session = open_match(doc)
        opened = manager.input_command(session.session_id, "open-vote", "open", {"flowId": "debate"})
        self.assertTrue(opened["ok"], opened)
        return manager, session

    def test_same_tick_withdraw_default_and_resume_before_tally(self):
        doc = project()
        manager, session = self.begin_vote(doc)
        runtime, sid = session.runtime, session.session_id
        batch = runtime.input_round
        first_basis = batch.round_id, batch.view_generation
        first = submit(manager, session, "submit-a", "A", 1)
        self.assertTrue(first["ok"], first)
        self.assertTrue(submit(manager, session, "submit-b", "B", 4)["ok"])
        self.assertTrue(submit(manager, session, "withdraw-b", "B", None, op="withdraw")["ok"])
        reply = manager.advance_clock(sid, "deadline", 3)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(set(row["timerId"] for row in reply["result"]["items"]), {"voteDeadline", "sameTime"})
        self.assertEqual(runtime.state.host_slots["rounds"][-1]["at"], 3)
        self.assertEqual(runtime.input_history[-1]["values"], {"A": {"ballot": 1}, "B": {"ballot": 1}})
        self.assertEqual(runtime.input_history[-1]["reason"], "onTimeout")
        self.assertFalse(submit(manager, session, "new-at-deadline", "B", 0, first_basis)["ok"])
        self.assertEqual(submit(manager, session, "submit-a", "A", 1, first_basis), first)
        self.assertEqual(project_visible(runtime), [])

        with TemporaryDirectory() as workspace:
            path = Path(workspace) / "vote.sqlite"
            manager.save_match(sid, path)
            code = (
                "import json,sys; from pathlib import Path; "
                "from tests.rules_v1.runtime.test_vote_result import open_match,project,project_visible; "
                "from rules_v1.runtime.host_fields import read_field; "
                "m,s=open_match(project(),Path(sys.argv[1])); "
                "r=m.schedule_command(s.session_id,'settle','run'); "
                "assert r['ok'],r; again=m.schedule_command(s.session_id,'settle','run'); assert again.pop('replayed') is True and r==again,(r,again); "
                "m.save_match(s.session_id,Path(sys.argv[2])); "
                "print(json.dumps(dict(count=read_field(s.runtime,'yesCount'),"
                "history=s.runtime.state.host_history,record=project_visible(s.runtime),"
                "quota=[[list(slot), used] for slot, used in s.quota_used.items()])))"
            )
            settled_path = Path(workspace) / "settled.sqlite"
            result = subprocess.run([sys.executable, "-c", code, str(path), str(settled_path)],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data["count"], 2)
            self.assertEqual(len(data["quota"]), 1, data["quota"])
            self.assertEqual(data["quota"][0][0][0:2], ["countVote", "match"])
            self.assertEqual(data["quota"][0][0][-1], "")
            self.assertEqual(data["quota"][0][1], 1)
            self.assertEqual(len(data["history"]), 1)
            self.assertEqual(data["history"][0]["operation"], "set")
            self.assertEqual(len(data["record"]), 1)
            self.assertEqual(data["record"][0]["fields"], [
                dict(fieldId="value", value=1), dict(fieldId="count", value=2),
                dict(fieldId="submittedCount", value=1), dict(fieldId="defaultCount", value=1),
                dict(fieldId="emptyCount", value=0),
            ])
            resumed, restored = open_match(doc, settled_path)
            self.assertEqual(read_field(restored.runtime, "yesCount"), 2)
            self.assertEqual(project_visible(restored.runtime), data["record"])
            self.assertTrue(resumed.schedule_command(restored.session_id, "new-command", "run")["ok"])
            self.assertEqual(len(restored.runtime.state.vote_history), 1)
            self.assertEqual(len(restored.runtime.state.host_history), 1)

    def test_named_empty_vote_does_not_count_and_failed_host_write_publishes_nothing(self):
        for invalid in (False, True):
            with self.subTest(write_failure=invalid):
                doc = project(disclosure="named", default=None)
                if invalid:
                    doc["queries"][0]["max"] = 0
                manager, session = self.begin_vote(doc)
                self.assertTrue(submit(manager, session, "submit-a", "A", 1)["ok"])
                self.assertTrue(manager.advance_clock(session.session_id, "deadline", 3)["ok"])
                reply = manager.schedule_command(session.session_id, "settle", "run")
                runtime = session.runtime
                if invalid:
                    self.assertTrue(any(row["segmentStatus"] == "result_error" for row in reply["traceAll"]), reply)
                    self.assertEqual(read_field(runtime, "yesCount"), 0)
                    self.assertEqual(runtime.state.host_history, ())
                    self.assertEqual(project_visible(runtime), [])
                    continue
                self.assertTrue(reply["ok"], reply)
                self.assertEqual(read_field(runtime, "yesCount"), 1)
                fields = {row["fieldId"]: row["value"] for row in project_visible(runtime)[0]["fields"]}
                self.assertEqual(fields["ballot:A"], 1)
                self.assertEqual(fields["source:A"], "submitted")
                self.assertEqual(fields["source:B"], "empty")
                self.assertNotIn("ballot:B", fields)
                self.assertEqual(fields["emptyCount"], 1)

    def test_compiler_rejects_wrong_binding_and_boolean_ballot_match(self):
        for changes in ({"inputId": "old"}, {"eventId": "other"}, {"fieldId": "other"}, {"value": True}):
            with self.subTest(changes=changes):
                doc = project()
                doc["initialSetup"]["voteRules"][0].update(changes)
                with self.assertRaises(FieldError):
                    compile_votes(doc, compile_fields(doc)[0])
