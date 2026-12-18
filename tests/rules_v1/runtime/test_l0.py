"""TASK-06 L0 纵向闭环验收测试（I2 接纳、I3+I5 执行提交、I6 投影）。

R7-01—03：运行走真实编译绑定与流程索引，不再手写固定名称。
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from rules_v1.compiler import compile_package
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.model.identity import ObjectRef
from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.match_runtime import MatchRuntime, InvocationRequest

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "contracts" / "scenario-l0.json"


def _l0_inputs():
    raw = json.loads(_FIXTURES.read_text("utf-8"))["input"]
    a = raw["authorPackage"]
    author = AuthorPackage(
        schemaVersion=a["schemaVersion"], semanticVersion=a["semanticVersion"],
        packageId=a["packageId"], revision=a["revision"],
        definitions=tuple(Definition(**d) for d in a["definitions"]),
        flows=tuple(a.get("flows", [])), events=tuple(a.get("events", [])),
        invocations=tuple(a.get("invocations", [])), initialSetup=a.get("initialSetup"))
    return author, raw["methodCatalog"], raw.get("capabilityProfile", {})


def _l0_compiled(as_author: AuthorPackage | None = None):
    author, catalog, profile = _l0_inputs()
    compiled, diags = compile_package(as_author or author, catalog, profile)
    assert compiled is not None, [d.message for d in diags]
    return compiled


def _l0_runtime(capacity: int = 1, compiled=None) -> MatchRuntime:
    m = MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0")
    m = match_domain.create_region(m, "H", "hand")
    m = match_domain.create_region(m, "D", "discard", capacities={"members": capacity})
    m = match_domain.insert_unplaced(m, "C9", "H")
    return MatchRuntime(state=m, compiled=compiled or _l0_compiled())


def _req(request_id="Q", match_id="m1") -> InvocationRequest:
    return InvocationRequest(requestId=request_id, matchId=match_id,
                             stateInstance="S_wait", invocationSpecId="Q")


class TestL0(unittest.TestCase):
    def test_transfer_and_flow_commit(self):
        rt = _l0_runtime()
        req = _req()
        receipt = rt.accept_invocation(req)
        self.assertEqual(receipt.status, "accepted")
        rt.transfer_c9(req)
        self.assertEqual(rt.state.region("D").members, ("C9",))
        self.assertEqual(rt.state.region("H").members, ())
        self.assertEqual(rt.flow_states["F"], "S_done")
        view = rt.project(ObjectRef(matchId="m1", kind="player", instanceId="p1"))
        self.assertEqual(view.phase, "S_done")

    def test_duplicate_request_effect_once(self):
        rt = _l0_runtime()
        req = _req()
        rt.accept_invocation(req)
        rt.transfer_c9(req)
        # 同请求再次执行：效果一次（D 仍只有一个 C9）
        rt.transfer_c9(req)
        self.assertEqual(rt.state.region("D").members, ("C9",))
        self.assertEqual(rt.revision, 1)

    def test_cross_match_rejected(self):
        rt = _l0_runtime()
        receipt = rt.accept_invocation(_req(request_id="Q2", match_id="m2"))
        self.assertEqual(receipt.status, "rejected")
        self.assertIn("cross-match", receipt.publicReason)

    def test_capacity_failure_keeps_state(self):
        rt = _l0_runtime(capacity=0)  # D 容量 0
        req = _req()
        before = rt.state
        with self.assertRaises(BusinessFailure):
            rt.transfer_c9(req)
        # 失败保持前态
        self.assertEqual(rt.state, before)
        self.assertEqual(rt.state.region("H").members, ("C9",))

    def test_observer_view(self):
        rt = _l0_runtime()
        view = rt.project(ObjectRef(matchId="m1", kind="player", instanceId="p1"))
        self.assertEqual(view.phase, "S_wait")

    def test_changed_content_conflict(self):
        rt = _l0_runtime()
        r1 = rt.accept_invocation(InvocationRequest(
            requestId="Q", matchId="m1", stateInstance="S_wait",
            invocationSpecId="Q", params={"members": ["C9"]}))
        r2 = rt.accept_invocation(InvocationRequest(
            requestId="Q", matchId="m1", stateInstance="S_wait",
            invocationSpecId="Q", params={"members": ["C8"]}))
        self.assertEqual(r1.status, "accepted")
        self.assertEqual(r2.status, "conflict")


class TestService(unittest.TestCase):
    def test_service_roundtrip(self):
        from rules_v1.application.service import MatchService
        svc = MatchService()
        m = MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0")
        m = match_domain.create_region(m, "H", "hand")
        m = match_domain.create_region(m, "D", "discard", capacities={"members": 1})
        m = match_domain.insert_unplaced(m, "C9", "H")
        compiled = _l0_compiled()
        mid = svc.create_match(compiled, m)
        req = _req(request_id="Q", match_id=mid)
        receipt = svc.accept_invocation(mid, req)
        self.assertEqual(receipt.status, "accepted")
        svc.matches[mid].transfer_c9(req)
        view = svc.view(mid, ObjectRef(matchId=mid, kind="player", instanceId="p1"))
        self.assertEqual(view.phase, "S_done")
        self.assertEqual(svc.receipt(mid, "Q").status, "accepted")

    def test_multi_match_unique_identity(self):
        # QA-R3-09：同规则包创建多局分配唯一身份，不互相覆盖
        from rules_v1.application.service import MatchService
        svc = MatchService()
        compiled = _l0_compiled()
        m1 = svc.create_match(compiled, _l0_runtime().state)
        m2 = svc.create_match(compiled, _l0_runtime().state)
        self.assertNotEqual(m1, m2)
        self.assertEqual(len(svc.matches), 2)


_REF_KEYS = {"instanceId", "region", "objectRef", "definitionId", "player", "member"}


def _rename(obj, mapping: dict[str, str]):
    """按字段语义改名（与作者模型 renameDefinition 同范围，不替换普通文本）。"""
    if isinstance(obj, list):
        return [_rename(x, mapping) for x in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in _REF_KEYS and isinstance(v, str) and v in mapping:
                out[k] = mapping[v]
            elif k == "members" and isinstance(v, list):
                out[k] = [mapping.get(x, x) if isinstance(x, str) else x for x in v]
            else:
                out[k] = _rename(v, mapping)
        return out
    return obj


def _author_from_dict(raw: dict) -> AuthorPackage:
    return AuthorPackage(
        schemaVersion=raw["schemaVersion"], semanticVersion=raw["semanticVersion"],
        packageId=raw["packageId"], revision=raw["revision"],
        definitions=tuple(Definition(**d) for d in raw["definitions"]),
        flows=tuple(raw.get("flows", [])), events=tuple(raw.get("events", [])),
        invocations=tuple(raw.get("invocations", [])), initialSetup=raw.get("initialSetup"))


class TestConfigDrivenL0(unittest.TestCase):
    """R7-01/02/03：运行来自编译绑定与流程索引，不用固定样例名称。"""

    def test_renamed_config_runs(self):
        # R7-01/R7-03：C9→C10、p1→p2、H→Hand、D→Discard 后真实编译并执行
        catalog = _l0_inputs()[1]
        profile = _l0_inputs()[2]
        raw = json.loads(_FIXTURES.read_text("utf-8"))["input"]["authorPackage"]
        mapping = {"C9": "C10", "p1": "p2", "H": "Hand", "D": "Discard"}
        renamed = _rename(raw, mapping)
        # 定义 ID 由 renameDefinition 同步；引用键由 _rename 按字段语义更新
        renamed["definitions"] = [
            {"kind": d["kind"], "id": mapping.get(d["id"], d["id"])} for d in raw["definitions"]
        ]
        pkg = _author_from_dict(renamed)
        compiled, diags = compile_package(pkg, catalog, profile)
        self.assertIsNotNone(compiled, [d.message for d in diags])
        self.assertIn("Hand", compiled.definitionIndex)
        self.assertIn("Discard", compiled.definitionIndex)

        m = MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0")
        m = match_domain.create_region(m, "Hand", "region")
        m = match_domain.create_region(m, "Discard", "region", capacities={"members": 1})
        m = match_domain.insert_unplaced(m, "C10", "Hand")
        rt = MatchRuntime(state=m, compiled=compiled)
        self.assertEqual(rt.state_instance, "S_wait")

        view = rt.project(ObjectRef(matchId="m1", kind="player", instanceId="p2"))
        ctx = view.availableInvocations[0]["context"]
        req = InvocationRequest(requestId="R1", matchId="m1",
                                stateInstance=ctx["stateInstance"],
                                invocationSpecId="Q",
                                inputVersion=ctx["inputVersion"],
                                viewGeneration=ctx["viewGeneration"])
        receipt = rt.submit_invocation(req)
        self.assertEqual(receipt.status, "accepted")
        self.assertEqual(rt.state.member_index().get("C10"), "Discard")
        self.assertEqual(rt.flow_states["F"], "S_done")

    def test_changed_flow_states(self):
        # R7-01：S_wait/S_done 改成 S_pick/S_finished，初始与结果都随配置
        raw = json.loads(_FIXTURES.read_text("utf-8"))["input"]["authorPackage"]
        raw["flows"] = [{"id": "F", "states": ["S_pick", "S_finished"]}]
        raw["events"] = [{"id": "E", "binding": {"state": "S_pick"}, "priority": 5,
                          "result": [], "control": {"transition": "S_finished"}}]
        author, catalog, profile = _l0_inputs()
        compiled, diags = compile_package(_author_from_dict(raw), catalog, profile)
        self.assertIsNotNone(compiled, [d.message for d in diags])
        self.assertIsNotNone(compiled.flowIndex)
        self.assertEqual(compiled.flowIndex["F"]["states"], ["S_pick", "S_finished"])

        rt = _l0_runtime(compiled=compiled)
        self.assertEqual(rt.state_instance, "S_pick")
        req = InvocationRequest(requestId="R1", matchId="m1", stateInstance="S_pick",
                                invocationSpecId="Q", inputVersion=0, viewGeneration=0)
        self.assertEqual(rt.submit_invocation(req).status, "accepted")
        self.assertEqual(rt.flow_states["F"], "S_finished")

    def test_view_provides_context_and_submit_roundtrip(self):
        # R7-02：view 提供 Q 的真实 context，提交后原请求重发仍复用回执
        rt = _l0_runtime()
        view = rt.project(ObjectRef(matchId="m1", kind="player", instanceId="p1"))
        entry = view.availableInvocations[0]
        self.assertEqual(entry["invocationSpecId"], "Q")
        ctx = entry["context"]
        self.assertEqual(ctx["stateInstance"], "S_wait")
        self.assertEqual(ctx["inputVersion"], 0)
        req = InvocationRequest(requestId="R1", matchId="m1",
                                stateInstance=ctx["stateInstance"],
                                invocationSpecId="Q",
                                inputVersion=ctx["inputVersion"],
                                viewGeneration=ctx["viewGeneration"])
        first = rt.submit_invocation(req)
        self.assertEqual(first.status, "accepted")
        self.assertEqual(rt.revision, 1)
        # 状态已前进，重发原请求仍复用原回执、不产生第二次效果
        again = rt.submit_invocation(req)
        self.assertEqual(again.status, "accepted")
        self.assertEqual(again.executionRef, first.executionRef)
        self.assertEqual(rt.revision, 1)
        self.assertEqual(rt.state.region("D").members, ("C9",))
        # 新动作使用旧上下文被拒绝
        stale = InvocationRequest(requestId="R2", matchId="m1",
                                  stateInstance="S_wait", invocationSpecId="Q",
                                  inputVersion=0, viewGeneration=0)
        self.assertEqual(rt.submit_invocation(stale).status, "rejected")

    def test_unknown_invocation_rejected_without_effect(self):
        # R7-02/R7-03：未知调用拒绝且无业务效果
        rt = _l0_runtime()
        bad = InvocationRequest(requestId="X", matchId="m1", stateInstance="S_wait",
                                invocationSpecId="MISSING", inputVersion=0, viewGeneration=0)
        receipt = rt.submit_invocation(bad)
        self.assertEqual(receipt.status, "rejected")
        self.assertEqual(rt.revision, 0)
        self.assertEqual(rt.state.region("H").members, ("C9",))
        self.assertNotIn("F", {k for k, v in rt.flow_states.items() if v != "S_wait"})

    def test_capacity_failure_keeps_all_previous_state(self):
        # R7-03：容量失败保持物料、流程与 revision
        rt = _l0_runtime(capacity=0)
        req = InvocationRequest(requestId="R1", matchId="m1", stateInstance="S_wait",
                                invocationSpecId="Q", inputVersion=0, viewGeneration=0)
        receipt = rt.submit_invocation(req)
        self.assertEqual(receipt.status, "rejected")
        self.assertEqual(rt.revision, 0)
        self.assertEqual(rt.state.member_index().get("C9"), "H")
        self.assertEqual(rt.flow_states["F"], "S_wait")


def _snapshot(rt: MatchRuntime) -> dict:
    return {"members": rt.state.member_index(), "flows": dict(rt.flow_states),
            "revision": rt.revision}


class TestCallableStateAndParams(unittest.TestCase):
    """R8-02：投影与新请求共用可调用判定；当前 L0 参数是固定绑定。"""

    def _rt(self, capacity: int = 1) -> MatchRuntime:
        return _l0_runtime(capacity=capacity)

    def _submit(self, rt, request_id="R1", params=None):
        return rt.submit_invocation(InvocationRequest(
            requestId=request_id, matchId="m1", stateInstance=rt.state_instance,
            invocationSpecId="Q", inputVersion=rt.revision,
            viewGeneration=rt.revision, params=params))

    def test_completed_phase_stops_offering_and_rejects(self):
        rt = self._rt()
        self.assertEqual(self._submit(rt).status, "accepted")
        view = rt.project(ObjectRef(matchId="m1", kind="player", instanceId="p1"))
        self.assertEqual(view.availableInvocations, ())
        fresh = InvocationRequest(requestId="R2", matchId="m1",
                                  stateInstance=rt.state_instance, invocationSpecId="Q",
                                  inputVersion=rt.revision, viewGeneration=rt.revision)
        self.assertEqual(rt.accept_invocation(fresh).status, "rejected")
        self.assertEqual(rt.revision, 1)

    def test_fixed_target_override_rejected(self):
        rt = self._rt()
        before = _snapshot(rt)
        receipt = self._submit(rt, params={"target": {"region": "H"}})
        self.assertEqual(receipt.status, "rejected")
        self.assertEqual(_snapshot(rt), before)

    def test_missing_target_region_rejected(self):
        rt = self._rt()
        before = _snapshot(rt)
        receipt = self._submit(rt, params={"target": {"region": "MISSING"}})
        self.assertEqual(receipt.status, "rejected")
        self.assertEqual(_snapshot(rt), before)

    def test_wrong_member_type_rejected(self):
        rt = self._rt()
        before = _snapshot(rt)
        receipt = self._submit(rt, params={"members": 7})
        self.assertEqual(receipt.status, "rejected")
        self.assertEqual(_snapshot(rt), before)

    def test_undeclared_param_rejected(self):
        rt = self._rt()
        before = _snapshot(rt)
        receipt = self._submit(rt, params={"unknown": 1})
        self.assertEqual(receipt.status, "rejected")
        self.assertEqual(_snapshot(rt), before)

    def test_matching_and_empty_params_accepted(self):
        for params in (None, {}, {"members": ["C9"], "target": {"region": "D"}}):
            rt = self._rt()
            self.assertEqual(self._submit(rt, params=params).status, "accepted", params)
            self.assertEqual(rt.state.member_index().get("C9"), "D")


class TestAdmissionVersusExecution(unittest.TestCase):
    """R8-03：I2 接纳不等于执行完成；协调结果与接纳记录分别可查。"""

    def test_admitted_then_submit_executes_once(self):
        rt = _l0_runtime()
        req = InvocationRequest(requestId="R1", matchId="m1", stateInstance="S_wait",
                                invocationSpecId="Q", inputVersion=0, viewGeneration=0)
        admitted = rt.accept_invocation(req)
        self.assertEqual(admitted.status, "accepted")
        self.assertEqual(rt.state.member_index().get("C9"), "H")
        self.assertEqual(rt.revision, 0)
        executed = rt.submit_invocation(req)
        self.assertEqual(executed.status, "accepted")
        self.assertEqual(rt.state.member_index().get("C9"), "D")
        self.assertEqual(rt.flow_states["F"], "S_done")
        self.assertEqual(rt.revision, 1)
        # 重发复用协调结果，不产生第二次效果
        self.assertEqual(rt.submit_invocation(req), executed)
        self.assertEqual(rt.revision, 1)

    def test_capacity_failure_queryable_and_stable_on_retry(self):
        from rules_v1.application.service import MatchService
        svc = MatchService()
        rt = _l0_runtime(capacity=0)
        mid = svc.create_match(rt.compiled, rt.state)
        live = svc.matches[mid]
        req = InvocationRequest(requestId="R1", matchId=mid, stateInstance="S_wait",
                                invocationSpecId="Q", inputVersion=0, viewGeneration=0)
        first = svc.submit_invocation(mid, req)
        self.assertEqual(first.status, "rejected")
        self.assertIsNotNone(svc.receipt(mid, "R1"))
        self.assertEqual(svc.receipt(mid, "R1").status, "rejected")
        self.assertEqual(live.revision, 0)
        # 同一失败请求重发返回同一协调结果，不隐式重试
        self.assertEqual(svc.submit_invocation(mid, req), first)
        self.assertEqual(live.revision, 0)


if __name__ == "__main__":
    unittest.main()
