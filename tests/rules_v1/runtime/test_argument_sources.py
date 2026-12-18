"""Test source binding against the real saved event planner and live input rules."""

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import unittest

from region_event_session import RegionEventSessionManager
from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.argument_sources import bind_plan, can_commit_step, has_sources
from rules_v1.runtime.match_runtime import InputRequest
from rules_v1.runtime.region_segment_execution import _plan_all
from rules_v1.runtime.saved_region_event_plan import build_saved_region_event_plan


ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "reports" / "codex" / "initial-demo" / "lg1" / "c" / "l0" / "甲出牌-导出.json"
PLAYER = "甲"


def _document():
    document = json.loads(FIXTURE.read_text(encoding="utf-8"))
    document["schemaVersion"] = document["semanticVersion"] = "0.2.12"
    return document


def _ref(kind, instance_id):
    return {"kind": kind, "instanceId": instance_id}


def _source(kind, **details):
    return {"$source": {"source": kind, **details}}


class ArgumentSourcesTests(unittest.TestCase):
    def _open(self, document):
        manager = RegionEventSessionManager()
        opened = manager.open({"package": document, "planSource": "author", "entries": [{"eventId": "play"}]})
        self.assertTrue(opened["ok"], opened)
        return manager.sessions[opened["sessionId"]].runtime

    def _plan(self, runtime):
        return build_saved_region_event_plan(runtime.compiled, "play", allow_no_transition=True)

    def _mark(self, runtime, invocation_id, **params):
        rows = deepcopy(runtime.compiled.methodBindings)
        for row in rows:
            if row["id"] == invocation_id:
                row["parameters"].update(params)
                break
        else:
            self.fail(f"缺少调用 {invocation_id}")
        runtime.compiled = replace(runtime.compiled, methodBindings=rows)
        return self._plan(runtime)

    def _assert_read_only(self, runtime, action):
        before = (runtime.state, runtime.revision, runtime.rng.getstate(), tuple(runtime.draw_records),
                  runtime.region_records, dict(runtime.flow_instance_ids))
        outcome = action()
        self.assertIs(runtime.state, before[0])
        self.assertEqual((runtime.revision, runtime.rng.getstate(), tuple(runtime.draw_records),
                          runtime.region_records, dict(runtime.flow_instance_ids)), before[1:])
        return outcome

    def test_actor_binds_real_player_and_checks_relation_target(self):
        doc = _document()
        doc["initialSetup"]["relationActions"] = {"version": "relation-actions/1"}
        doc["definitions"].append({"kind": "player", "id": "p2"})
        relations = doc["initialSetup"]["tableSetup"]["relations"]
        next(row for row in relations if row["id"] == "C9").update(owner="p2")
        call = doc["invocations"][0]
        call.update(receiverBinding=_ref("material", "C9"), methodBinding={"methodId": "O.OWNER"},
                    parameters={"target": _ref("material", "C9"), "owner": "p2"})
        runtime = self._open(doc)
        self.assertFalse(has_sources(runtime.compiled, "play"))
        plan = self._mark(runtime, "playCard", owner=_source("actor"))
        self.assertTrue(has_sources(runtime.compiled, "play"))
        bound = self._assert_read_only(runtime, lambda: bind_plan(runtime, plan, PLAYER))
        self.assertEqual(bound.result_calls[0].params["owner"], PLAYER)
        self.assertEqual(plan.result_calls[0].params["owner"], _source("actor"))
        self.assertEqual(bound.flow_control_call, plan.flow_control_call)
        self.assertEqual(_plan_all(runtime, bound.result_calls)[0].owners["material", "C9"], PLAYER)
        with self.assertRaisesRegex(BusinessFailure, "操作者"):
            bind_plan(runtime, plan, "external")
        with self.assertRaisesRegex(BusinessFailure, "同一实际接收者"):
            bind_plan(runtime, self._mark(runtime, "playCard", target=_ref("region", "D")), PLAYER)

    def _face(self):
        doc = _document()
        doc["definitions"][0]["fields"] = ["cardId"]
        doc["flows"][0]["inputRounds"] = [{
            "id": "pick", "stateId": "S_wait", "mode": "all", "participantRefs": [PLAYER],
            "cardChoice": {"inputField": "cardId", "regionByPlayer": {PLAYER: "H"}},
        }]
        doc["invocations"][0].update(methodBinding={"methodId": "Z.FACE"},
                                     parameters={"member": "C9", "facing": "face_down"})
        runtime = self._open(doc)
        plan = self._mark(runtime, "playCard", member=_source("lockedInput", roundId="pick", field="cardId"))
        return runtime, plan

    def test_locked_choice_from_real_batch_and_fixed_call(self):
        runtime, plan = self._face()
        instance = runtime.flow_instance("S")
        opened = runtime.apply_flow_control("F.INPUT", "S", instance, {"invocationSpecId": "playCard"})
        with self.assertRaises(BusinessFailure):
            bind_plan(runtime, plan, PLAYER)
        request = InputRequest(requestId="pick-1", matchId=runtime.state.match_id,
                               flowId="S", stateId="S_wait", roundId=opened["batchId"],
                               roundGeneration=runtime.input_round.view_generation,
                               op="submit", player=PLAYER, payload={"cardId": "C9"})
        self.assertEqual(runtime.submit_input(request).status, "accepted")
        runtime.apply_flow_control("F.LOCK", "S", instance, {"batchId": opened["batchId"]})
        self.assertFalse(runtime.can_accept_flow_input("S", PLAYER))
        bound = self._assert_read_only(runtime, lambda: bind_plan(runtime, plan, PLAYER))
        self.assertEqual(bound.result_calls[0].params, {"member": "C9", "facing": "face_down"})
        self.assertEqual(_plan_all(runtime, bound.result_calls)[0].placements["C9"].facing, "face_down")
        wrong_round = self._mark(runtime, "playCard", member=_source("lockedInput", roundId="other", field="cardId"))
        with self.assertRaisesRegex(BusinessFailure, "本区选牌"):
            bind_plan(runtime, wrong_round, PLAYER)
        runtime.input_binding = {**runtime.input_binding, "invocationSpecId": "advance"}
        with self.assertRaisesRegex(BusinessFailure, "入口"):
            bind_plan(runtime, plan, PLAYER)

    def _query(self):
        doc = _document()
        doc["queries"] = [{"id": "publicCards", "expression": {"basis": "committed_state", "nodes": [{
            "id": "selection", "kind": "read", "type": {"type": "bounded_set", "itemType": "text"},
            "readFrom": "H", "readField": "members",
        }]}}]
        runtime = self._open(doc)
        plan = self._mark(runtime, "playCard", members=_source("query", queryId="publicCards"))
        return runtime, plan

    def test_query_resolves_own_public_area_into_real_member_ids(self):
        runtime, plan = self._query()
        bound = self._assert_read_only(runtime, lambda: bind_plan(runtime, plan, PLAYER))
        self.assertEqual(bound.result_calls[0].params, {"members": ["C9"], "target": {"region": "D"}})
        candidate, _, _ = _plan_all(runtime, bound.result_calls)
        self.assertEqual(candidate.region("D").members, ("C9",))
        runtime.compiled = replace(runtime.compiled, readPlans=[])
        with self.assertRaisesRegex(BusinessFailure, "编译读取计划"):
            bind_plan(runtime, plan, PLAYER)

    def test_query_blocks_private_zone_or_unauthorized_member_and_target(self):
        runtime, plan = self._query()
        original = runtime.state
        zone = original.region("H")
        hidden = replace(zone.policy, visibility={"identity": "owner"})
        runtime.state = original.with_region(replace(zone, policy=hidden))
        with self.assertRaisesRegex(BusinessFailure, "必须公开"):
            bind_plan(runtime, plan, PLAYER)
        runtime.state = original
        runtime.visibility = lambda actor, member: False
        with self.assertRaisesRegex(BusinessFailure, "不可读取"):
            bind_plan(runtime, plan, PLAYER)
        runtime.visibility = None
        runtime.state = replace(original, controllers={**original.controllers, ("region", "D"): ()})
        with self.assertRaisesRegex(BusinessFailure, "无权操作"):
            bind_plan(runtime, plan, PLAYER)

    def _chain(self):
        doc = _document()
        doc["definitions"].append({"kind": "region", "id": "E"})
        second = deepcopy(doc["invocations"][0])
        second.update(id="toE", receiverBinding=_ref("region", "D"),
                      parameters={"members": ["C9"], "target": {"region": "E"}})
        doc["invocations"].insert(1, second)
        doc["events"][0]["segments"]["resultInvocationIds"].insert(1, "toE")
        runtime = self._open(doc)
        plan = self._mark(runtime, "toE", members=_source("stepResult", stepId="playCard", output="movedMembers"))
        return runtime, plan

    def test_step_result_checks_real_successful_prefix_and_following_zone_permission(self):
        runtime, plan = self._chain()
        bound = self._assert_read_only(runtime, lambda: bind_plan(runtime, plan, PLAYER))
        first, second = bound.result_calls
        self.assertEqual(second.params, {"members": ["C9"], "target": {"region": "E"}})
        candidate, prior, _ = _plan_all(runtime, (first,))
        self.assertFalse(can_commit_step(second, []))
        self.assertFalse(can_commit_step(second, [(first, runtime.state, runtime.state)]))
        self.assertTrue(can_commit_step(second, prior))
        self.assertTrue(can_commit_step(first, []))
        staged = deepcopy(runtime)
        staged.state = candidate
        completed, _, _ = _plan_all(staged, (replace(first, receiver_id="D", params=second.params),))
        self.assertEqual(completed.region("E").members, ("C9",))
        runtime.state = replace(runtime.state, controllers={**runtime.state.controllers, ("region", "E"): ()})
        with self.assertRaisesRegex(BusinessFailure, "toE.*无权操作"):
            bind_plan(runtime, plan, PLAYER)

    def test_forward_wrong_output_and_wrong_source_slot_are_rejected(self):
        runtime, _ = self._chain()
        variations = [
            (_source("stepResult", stepId="toE", output="movedMembers"), "前序转移"),
            (_source("stepResult", stepId="playCard", output="other"), "前序转移"),
            (_source("actor"), "不支持指定来源"),
            ({"$source": {"source": "query"}, "extra": True}, "来源格式无效"),
        ]
        for source, reason in variations:
            with self.subTest(source=source):
                plan = self._mark(runtime, "toE", members=source)
                with self.assertRaisesRegex(BusinessFailure, reason):
                    bind_plan(runtime, plan, PLAYER)

    def test_repeated_ordinary_calls_keep_their_slots(self):
        doc = _document()
        doc["queries"] = [{"id": "publicCards", "expression": {"basis": "committed_state", "nodes": [{
            "id": "selection", "kind": "read", "type": {"type": "bounded_set", "itemType": "text"},
            "readFrom": "H", "readField": "members",
        }]}}]
        doc["invocations"].append({
            "id": "face", "eventId": "play", "flowId": "S",
            "receiverBinding": _ref("region", "H"), "methodBinding": {"methodId": "Z.FACE"},
            "parameters": {"member": "C9", "facing": "face_up"},
        })
        doc["events"][0]["segments"]["resultInvocationIds"][0:0] = ["face", "face"]
        runtime = self._open(doc)
        plan = self._mark(runtime, "playCard", members=_source("query", queryId="publicCards"))
        bound = bind_plan(runtime, plan, PLAYER)
        self.assertEqual([call.invocation_id for call in bound.result_calls], ["face", "face", "playCard"])
        self.assertEqual(_plan_all(runtime, bound.result_calls)[0].region("D").members, ("C9",))

    def test_sources_refuse_payments_triggers_and_non_active_scope(self):
        runtime, plan = self._query()
        with self.assertRaisesRegex(BusinessFailure, "普通结果段"):
            bind_plan(runtime, replace(plan, payment_calls=plan.result_calls), PLAYER)
        event = runtime.compiled.eventIndex["play"]
        compiled = runtime.compiled
        runtime.compiled = replace(compiled, eventIndex={"play": {**event, "trigger": {"source": "t"}}})
        with self.assertRaisesRegex(BusinessFailure, "普通结果段"):
            bind_plan(runtime, plan, PLAYER)
        runtime.compiled = compiled
        runtime.enter_state("S", "S_done")
        with self.assertRaisesRegex(BusinessFailure, "人工入口"):
            bind_plan(runtime, plan, PLAYER)
