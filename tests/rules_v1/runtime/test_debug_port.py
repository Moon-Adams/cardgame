"""TASK-12 后续验收：调试端口与真实对局的接线。

覆盖：按视图可调用项自动构造事件；单步执行真实提交（Q）并推进流程；断点前暂停且不消费事件；
提交被拒时跟踪记为 failed 且运行状态不变、调试可继续；完成后再步进明确结束；
显式给定事件序列；投影仍按观察者过滤。
未覆盖：DOM/面板、来源定位 UI、浏览器验证。
"""
from __future__ import annotations

import unittest

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.identity import ObjectRef
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import CompiledPackage
from rules_v1.runtime.debug_port import DebugPort
from rules_v1.runtime.match_runtime import MatchRuntime
from rules_v1.runtime.visibility import owner_visibility


def _compiled() -> CompiledPackage:
    return CompiledPackage(
        schemaVersion="0.1.9", semanticVersion="1.0.0", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        methodBindings=({"id": "Q", "flowId": "F", "eventId": "E",
                         "actorSelector": {"player": "p1"},
                         "receiverBinding": {"kind": "region", "instanceId": "H"},
                         "methodBinding": {"methodId": "Z.TRANSFER"},
                         "parameters": [{"members": ["C9"], "target": {"region": "D"}}]},),
        flowIndex={"F": {"id": "F", "states": ["S_wait", "S_done"]}},
        eventIndex={"E": {"id": "E", "binding": {"state": "S_wait"},
                          "control": {"transition": "S_done"}}})


def _state(capacity: int | None = None) -> MatchState:
    state = MatchState(match_id="m1", package_ref="pkg", semantic_version="1.0.0",
                       lifecycle="active", players=("p1", "p2"))
    state = match_domain.create_region(state, "H", "hand")
    state = match_domain.create_region(
        state, "D", "discard", capacities=({"members": capacity} if capacity is not None else None))
    return match_domain.insert_unplaced(state, "C9", "H")


def _observer(player: str = "p1") -> ObjectRef:
    return ObjectRef("m1", "player", player)


class TestDebugPort(unittest.TestCase):
    def test_attach_collects_available_invocations(self):
        port = DebugPort.attach(MatchRuntime(state=_state(), compiled=_compiled()),
                                _observer())
        self.assertEqual(port.pending_events, ("Q",))
        self.assertFalse(port.done)

    def test_step_executes_real_submission_and_advances_flow(self):
        runtime = MatchRuntime(state=_state(), compiled=_compiled())
        port = DebugPort.attach(runtime, _observer())
        entry = port.step()
        self.assertEqual(entry.phase, "completed")
        self.assertIn("receipt:accepted", entry.facts)
        self.assertEqual(runtime.state.member_index().get("C9"), "D")   # 真实转移
        self.assertEqual(runtime.state_instance, "S_done")              # 流程推进
        self.assertTrue(port.done)
        self.assertEqual(port.view().availableInvocations, ())

    def test_breakpoint_pauses_without_consuming_event(self):
        runtime = MatchRuntime(state=_state(), compiled=_compiled())
        port = DebugPort.attach(runtime, _observer())
        port.pause_at("Q")
        executed = port.run()
        self.assertEqual(executed, [])
        self.assertEqual(port.pending_events, ("Q",))
        self.assertEqual(runtime.state.member_index().get("C9"), "H")   # 未执行

    def test_rejected_submission_is_traced_and_state_kept(self):
        runtime = MatchRuntime(state=_state(capacity=0), compiled=_compiled())
        port = DebugPort.attach(runtime, _observer())
        entry = port.step()                       # 容量 0 → 提交被拒
        self.assertEqual(entry.phase, "failed")
        self.assertIn("receipt:rejected", entry.facts)
        self.assertEqual(runtime.state.member_index().get("C9"), "H")
        self.assertEqual(runtime.revision, 0)

    def test_explicit_events_and_observer_filtering(self):
        runtime = MatchRuntime(state=_state(), compiled=_compiled(),
                               visibility=owner_visibility({"C9"}, {"C9": "p1"}))
        port = DebugPort.attach(runtime, _observer("p2"), events=())
        self.assertEqual(port.pending_events, ())
        self.assertNotIn("C9", {m for m, _ in port.view().visibleRegions})


def _compiled_two_way() -> CompiledPackage:
    """两个可调用项：Q（H→D）与 Q2（D→H），用于“同一对局两次 attach”的场景。"""
    return CompiledPackage(
        schemaVersion="0.1.9", semanticVersion="1.0.0", packageId="pkg",
        authorDigest="d", compilerVersion="t",
        flowIndex={"F": {"id": "F", "states": ["S_wait", "S_done"]}},
        eventIndex={"E": {"id": "E", "binding": {"state": "S_wait"},
                          "control": {"transition": "S_done"}},
                    "E2": {"id": "E2", "binding": {"state": "S_done"},
                           "control": {"transition": "S_wait"}}},
        methodBindings=(
            {"id": "Q", "flowId": "F", "eventId": "E",
             "actorSelector": {"player": "p1"},
             "receiverBinding": {"kind": "region", "instanceId": "H"},
             "methodBinding": {"methodId": "Z.TRANSFER"},
             "parameters": [{"members": ["C9"], "target": {"region": "D"}}]},
            {"id": "Q2", "flowId": "F", "eventId": "E2",
             "actorSelector": {"player": "p1"},
             "receiverBinding": {"kind": "region", "instanceId": "D"},
             "methodBinding": {"methodId": "Z.TRANSFER"},
             "parameters": [{"members": ["C9"], "target": {"region": "H"}}]},
        ))


class TestReattachIdentity(unittest.TestCase):
    def test_reattach_uses_new_request_identity(self):
        """R12-03：重新 attach 后的合法动作不能复用旧请求 id（否则被判内容冲突）。"""
        runtime = MatchRuntime(state=_state(), compiled=_compiled_two_way())
        first = DebugPort.attach(runtime, _observer())     # Q: H→D
        self.assertEqual(first.step().phase, "completed")
        self.assertEqual(runtime.state.member_index().get("C9"), "D")

        second = DebugPort.attach(runtime, _observer())    # Q2: D→H
        step = second.step()
        self.assertEqual(step.phase, "completed")          # 未被旧请求冲突挡住
        self.assertNotIn("content changed", str(step.detail))
        self.assertEqual(len(runtime.receipts), 2)         # 两个会话各留一条


if __name__ == "__main__":
    unittest.main()

class TestRestartWithSameMatch(unittest.TestCase):
        # ---- R166-64：restart_with 的同局绑定 ----------------------------

        def test_restart_with_binds_session_and_runtime_to_the_new_match(self):
            """重开后 session/runtime/observer 同局；真实 step 只改新局，旧局保持旧结果。"""
            runtime = MatchRuntime(state=_state(), compiled=_compiled())
            port = DebugPort.attach(runtime, _observer())
            # ① 先执行旧局转移
            entry = port.step()
            self.assertEqual(entry.phase, "completed")
            self.assertEqual(runtime.state.member_index().get("C9"), "D")
            old_match_id = runtime.state.match_id
            old_state = runtime.state

            # ② 工厂建立"另一 matchId 的初始状态"
            def build():
                fresh_state = _state()
                rebind = match_domain.rebind_match_id(fresh_state, "m-restart")
                fresh_runtime = MatchRuntime(state=rebind, compiled=_compiled())
                observer = ObjectRef(fresh_runtime.state.match_id, "player", "p1")
                return fresh_runtime, observer

            new_match_id = port.restart_with(build, ["Q"])

            # ③ 三者同局
            self.assertEqual(new_match_id, "m-restart")
            self.assertEqual(port.session.match_id, "m-restart")
            self.assertEqual(port.runtime.state.match_id, "m-restart")
            self.assertIsNot(port.runtime, runtime)
            # ④ 旧 runtime 保持旧结果（成员仍是被转移后的 D）
            self.assertIs(runtime.state, old_state)
            self.assertEqual(runtime.state.match_id, old_match_id)
            self.assertEqual(runtime.state.member_index().get("C9"), "D")

            # ⑤ 真实 step 只改新局
            stepped = port.step()
            self.assertEqual(stepped.phase, "completed")
            self.assertIn("receipt:accepted", stepped.facts)
            self.assertEqual(port.runtime.state.member_index().get("C9"), "D")
            self.assertEqual(port.session.match_id, port.runtime.state.match_id)

        def test_restart_with_rejects_reused_runtime_and_keeps_the_old_port(self):
            """工厂复用旧 runtime → 拒绝，旧 port 身份/队列保持。"""
            runtime = MatchRuntime(state=_state(), compiled=_compiled())
            port = DebugPort.attach(runtime, _observer())
            before_session = port.session
            before_token = port._token
            before_pending = port.pending_events
            with self.assertRaises(BusinessFailure):
                port.restart_with(lambda: (runtime, _observer()), ["Q"])
            self.assertIs(port.runtime, runtime)
            self.assertIs(port.session, before_session)
            self.assertEqual(port._token, before_token)
            self.assertEqual(port.pending_events, before_pending)

        def test_restart_with_rejects_same_match_id_and_keeps_the_old_port(self):
            """工厂给出同一 matchId → 拒绝，旧 port 可继续原会话。"""
            runtime = MatchRuntime(state=_state(), compiled=_compiled())
            port = DebugPort.attach(runtime, _observer())
            same_id = runtime.state.match_id
            before_session = port.session
            with self.assertRaises(BusinessFailure):
                port.restart_with(
                    lambda: (MatchRuntime(state=_state(), compiled=_compiled()),
                             ObjectRef(same_id, "player", "p1")),
                    ["Q"])
            self.assertIs(port.session, before_session)
            # 旧会话仍可步进
            entry = port.step()
            self.assertEqual(entry.phase, "completed")

        def test_restart_with_does_not_replay_old_receipts(self):
            """新请求沿新 _token，不重用旧回执。"""
            runtime = MatchRuntime(state=_state(), compiled=_compiled())
            port = DebugPort.attach(runtime, _observer())
            old_token = port._token
            port.step()

            def build():
                fresh = MatchRuntime(state=match_domain.rebind_match_id(_state(), "m-second"),
                                     compiled=_compiled())
                return fresh, ObjectRef(fresh.state.match_id, "player", "p1")

            port.restart_with(build, ["Q"])
            self.assertNotEqual(port._token, old_token)
            entry = port.step()
            self.assertEqual(entry.phase, "completed")
            self.assertIn("receipt:accepted", entry.facts)
