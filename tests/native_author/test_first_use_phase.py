"""The first-use role phase helper prepares a reversible author candidate."""
from copy import deepcopy
from pathlib import Path
import unittest

from native_author.first_use_phase import prepare_phase
from native_author.rules_assembly import compile_project
from native_author.rules_document import read_rules_project
from region_event_session import RegionEventSessionManager
from rules_v1.application.observer_service import ObserverService
from rules_v1.runtime.secret_roles import SecretRoles


SOURCE = (Path(__file__).parents[2] / "reports" / "codex" / "usability" / "20261218-editor"
          / "首轮.json")
FLOW = "月夜轮转"
NIGHT = "预言家查验"
DAY = "白天投票"
SEATS = [f"{number}号" for number in range(1, 10)]


class FirstUsePhaseTests(unittest.TestCase):
    def setUp(self):
        loaded = read_rules_project(SOURCE.read_text(encoding="utf-8"))
        self.assertTrue(loaded.ok, loaded.diagnostics)
        self.project = loaded.package
        self.doc = self.project["document"]
        self.setup = self.doc["initialSetup"]

    def prepare(self, project, state):
        result = prepare_phase(project, FLOW, state)
        self.assertTrue(result.ok, result.diagnostics)
        return result

    def phase(self, result, kind):
        row = {key: result.detail[key] for key in ("inputId", "eventId")}
        row.update(kind=kind, tie="skip")
        if kind == "skill":
            row.update(roleId="预言家", effect="inspect", markerDef=None)
        return row

    def assert_rejected(self, project, state, message, flow=FLOW):
        before = deepcopy(project)
        result = prepare_phase(project, flow, state)
        self.assertFalse(result.ok)
        self.assertIsNone(result.package)
        self.assertIn(message, result.diagnostics[0].message)
        self.assertEqual(project, before)

    def test_nine_seats_assign_night_and_vote_compile_and_run(self):
        profile = self.setup.pop("roleRules")
        before = deepcopy(self.project)
        self.assertTrue(compile_project(self.project).ok)

        night = self.prepare(self.project, NIGHT)
        day = self.prepare(night.package, DAY)
        self.assertEqual(self.project, before)
        draft = day.package["document"]
        self.assertEqual(draft["initialSetup"]["flowStart"]["states"], [
            dict(id=state, actors=SEATS, input="open", enterEvents=[]) for state in (NIGHT, DAY)
        ])
        rounds = draft["flows"][0]["inputRounds"]
        self.assertEqual([row["participantRefs"] for row in rounds], [SEATS, SEATS])
        self.assertEqual([row["collection"]["default"] for row in rounds], [0, 0])
        self.assertEqual([row["options"] for row in draft["initialSetup"]["observerRules"]],
                         [list(range(10)), list(range(10))])
        profile.pop("nextState")
        profile["phases"] = [self.phase(night, "skill"), self.phase(day, "vote")]
        draft["initialSetup"]["roleRules"] = profile
        compiled = compile_project(day.package)
        self.assertTrue(compiled.ok, compiled.diagnostics)
        self.assert_rejected(day.package, DAY, "已有角色阶段")

        manager = RegionEventSessionManager()
        opened = manager.open(dict(package=compiled.document, entries=[dict(eventId=profile["assignEventId"])],
                                   planSource="author"))
        self.assertTrue(opened["ok"], opened)
        session_id = opened["sessionId"]
        runtime = manager.sessions[session_id].runtime
        assigned = manager.schedule_command(session_id, "assign", "run")
        self.assertTrue(assigned["ok"], assigned)
        self.assertEqual(runtime.flow_states[FLOW], NIGHT)
        identities = SecretRoles.from_payload(runtime.state.role_data["roles"]).assignments
        self.assertEqual(len(identities), 9)
        self.assertEqual({row.player for row in identities}, set(SEATS))
        seer = next(row.player for row in identities if row.role == "预言家")

        started = manager.input_command(session_id, "start-night", "open", {"flowId": FLOW})
        self.assertTrue(started["ok"], started)
        observer = ObserverService(runtime)
        self.assertEqual(observer.project(observer.grant(None))["availableInvocations"], [])
        self.assertEqual(observer.project(observer.grant(next(seat for seat in SEATS if seat != seer)))
                         ["availableInvocations"], [])
        principal = observer.grant(seer)
        view = observer.project(principal)
        entry, = view["availableInvocations"]
        group, = entry["candidateSets"]
        self.assertEqual([choice["value"] for choice in group["options"]],
                         [number for number in range(10) if number != SEATS.index(seer) + 1])
        request = {key: view[key] for key in ("matchId", "snapshotId", "revision", "viewGeneration")}
        submitted = observer.submit(principal, dict(
            request, requestId="skip", invocationSpecId=entry["invocationSpecId"],
            parameterId=group["parameterId"], context=entry["context"], choice={"kind": "value", "value": 0},
        ))
        self.assertEqual(submitted["status"], "accepted", submitted)
        batch = runtime.input_round
        locked = manager.input_command(session_id, "lock-night", "lock",
                                       dict(roundId=batch.round_id, generation=batch.view_generation))
        self.assertTrue(locked["ok"], locked)
        resolved = manager.schedule_command(session_id, "resolve-night", "run")
        self.assertTrue(resolved["ok"], resolved)
        self.assertEqual(runtime.flow_states[FLOW], DAY)
        started = manager.input_command(session_id, "start-vote", "open", {"flowId": FLOW})
        self.assertTrue(started["ok"], started)
        self.assertTrue(all(observer.project(observer.grant(seat))["availableInvocations"] for seat in SEATS))

    def test_reuse_existing_compatible_input_observation_and_event(self):
        night = self.prepare(self.project, NIGHT)
        draft = night.package["document"]
        declaration = draft["flows"][0]["inputRounds"][0]
        rule = draft["initialSetup"]["observerRules"][0]
        declaration["collection"].update(field="选座", allowReplace=False)
        rule.update(parameterId="选座", options=list(reversed(range(10))))
        draft["events"][-1]["priority"] = 3
        before = deepcopy(night.package)
        reused = self.prepare(night.package, NIGHT)
        self.assertEqual(reused.package, before)
        self.assertEqual(reused.detail, dict(inputId=night.detail["inputId"],
                                             eventId=night.detail["eventId"], changed=False))

    def test_add_missing_observation_preserving_existing_input_and_event(self):
        night = self.prepare(self.project, NIGHT)
        draft = night.package["document"]
        old_round = draft["flows"][0]["inputRounds"][0]
        old_round["collection"]["field"] = "选座"
        draft["events"][-1]["priority"] = 3
        draft["initialSetup"]["observerRules"] = []
        filled = self.prepare(night.package, NIGHT)
        self.assertTrue(filled.detail["changed"])
        self.assertEqual(filled.package["document"]["flows"][0]["inputRounds"], [old_round])
        self.assertEqual(filled.package["document"]["events"], draft["events"])
        self.assertEqual(filled.package["document"]["initialSetup"]["observerRules"][0]["parameterId"], "选座")

    def test_protect_explicitly_locked_or_limited_step(self):
        for actors, mode in ((SEATS, "locked"), (SEATS[:1], "open")):
            with self.subTest(actors=actors, mode=mode):
                self.setup["flowStart"]["states"] = [dict(id=NIGHT, actors=actors, input=mode, enterEvents=[])]
                self.assert_rejected(self.project, NIGHT, "已有锁定或限席设置")
        self.assert_rejected(self.project, "发身份", "开局之后")
        self.assert_rejected(self.project, NIGHT, "作者自建主流程", flow="其他流程")

    def test_protect_existing_input_or_observation_with_another_purpose(self):
        night = self.prepare(self.project, NIGHT)
        draft = night.package["document"]
        declaration = draft["flows"][0]["inputRounds"][0]
        declaration["collection"]["default"] = 1
        self.assert_rejected(night.package, NIGHT, "已有其他输入用途")
        declaration["collection"]["default"] = 0
        rule = draft["initialSetup"]["observerRules"][0]
        rule["audience"] = {"kind": "player", "playerId": SEATS[0]}
        self.assert_rejected(night.package, NIGHT, "的观察选项已有其他设置")


if __name__ == "__main__":
    unittest.main()
