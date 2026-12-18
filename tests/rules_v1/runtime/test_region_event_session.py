"""R173-71：本地显式事件实验会话（工具协议）。"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]

# 进程内用例要直接调 Manager（`_Worker` 是子进程，打补丁影响不到它）。
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
import tools.region_event_session as session_module  # noqa: E402


def _env():
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT / "python"), str(ROOT / "tools")])
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _package():
    """真实作者包：table 里两张正面朝上的牌，pile 空；事件 ev1 s1→s2。"""
    return {
        "schemaVersion": "0.2.0", "semanticVersion": "0.2.0",
        "packageId": "session-demo", "revision": 1,
        "definitions": [
            {"kind": "region", "id": "table",
             "fields": ["members", "balances", "stocks"]},
            {"kind": "region", "id": "pile",
             "fields": ["members", "balances", "stocks"]},
            {"kind": "material", "id": "a"},
            {"kind": "material", "id": "b"},
        ],
        "flows": [{"id": "main", "states": ["s1", "s2"]}],
        "events": [{"id": "ev1", "priority": 1, "flowId": "main",
                    "binding": {"state": "s1"},
                    "control": {"transition": "s2"}}],
        "invocations": [
            {"id": "pay1", "flowId": "main", "eventId": "ev1",
             "receiverBinding": {"instanceId": "table", "kind": "region"},
             "methodBinding": {"methodId": "Z.ADJUST"},
             "parameters": [{"kind": "balance"}, {"key": "gold"},
                            {"delta": 3}]},
            {"id": "move1", "flowId": "main", "eventId": "ev1",
             "receiverBinding": {"instanceId": "table", "kind": "region"},
             "methodBinding": {"methodId": "Z.TRANSFER"},
             "parameters": [{"members": ["a"]},
                            {"target": {"region": "pile"}}]},
            {"id": "face1", "flowId": "main", "eventId": "ev1",
             "receiverBinding": {"instanceId": "pile", "kind": "region"},
             "methodBinding": {"methodId": "Z.FACE"},
             "parameters": [{"member": "a"}, {"facing": "face_down"}]},
        ],
    }


def _payload(**over):
    payload = {
        "package": _package(),
        "setup": {"regions": [
            {"id": "table", "members": ["a", "b"]},
            {"id": "pile", "members": []},
        ]},
        "entries": [{"eventId": "ev1",
                     "paymentInvocationIds": ["pay1"],
                     "resultInvocationIds": ["move1", "face1"]}],
        "breakpoints": [],
    }
    payload.update(over)
    return payload


class _Worker:
    """一次进程内的询问器：写完关管道，避免 ResourceWarning。"""

    def __init__(self):
        self.proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-B",
             str(ROOT / "tools" / "region_event_worker.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
            env=_env(), cwd=str(ROOT))

    def ask(self, message):
        self.proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        return json.loads(self.proc.stdout.readline())

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            self.proc.stdin.close()
        except Exception:                                  # noqa: BLE001
            pass
        try:
            self.proc.wait(timeout=30)
        except Exception:                                  # noqa: BLE001
            self.proc.kill()
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:                              # noqa: BLE001
                pass
        return False


class WorkerProtocol(unittest.TestCase):
    """用**实际子进程**喂 JSON Lines，跨行保持同一局。"""

    def _worker(self, lines):
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-B",
             str(ROOT / "tools" / "region_event_worker.py")],
            input="".join(json.dumps(line, ensure_ascii=False) + "\n"
                          for line in lines),
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", env=_env(), cwd=str(ROOT))
        out = [json.loads(ln) for ln in (proc.stdout or "").splitlines() if ln.strip()]
        return proc.returncode, out, (proc.stderr or "")

    def test_session_snapshot_carries_region_commit_records(self):
        """82：会话响应必须带 `regionCommitRecords`，且 open 为空、step 有真实记录。"""
        with _Worker() as worker:
            opened = worker.ask({"requestId": "o1", "operation": "open",
                                 "payload": _payload()})
            self.assertTrue(opened["ok"], opened)
            # **open 不执行**：记录为空、序号为 0
            self.assertEqual(opened.get("regionCommitRecords"), [])
            self.assertEqual(opened.get("regionRecordSeq"), 0)

            session = opened["sessionId"]
            stepped = worker.ask({"requestId": "s1", "operation": "step",
                                  "sessionId": session, "commandId": "c1"})
            self.assertTrue(stepped["ok"], stepped)
            records = stepped.get("regionCommitRecords")
            self.assertIsInstance(records, list)
            self.assertTrue(records, "step 后应至少有一份真实记录")
            first = records[0]
            # 身份字段来自真实会话/事项
            self.assertEqual(first["kind"], "region_segment_committed")
            self.assertEqual(first["matchId"], opened["matchId"])
            self.assertEqual(first["authorDigest"], opened["authorDigest"])
            self.assertIn(first["segment"], ("payment", "result"))
            self.assertTrue(first["id"].startswith(first["matchId"]))
            # 来源范围元数据
            self.assertEqual(first["deliveryInstances"], [first["sourceInstance"]])
            self.assertTrue(first["globalSubscriptionOpen"])
            # 真实变更：支付记录必须真的带来余额变化
            if first["segment"] == "payment":
                changed = {one["regionId"] for one in first["regions"]}
                self.assertIn("table", changed)
            self.assertEqual(stepped["regionRecordSeq"], len(records))

    def test_cross_line_same_revision_and_payment(self):
        """一个进程内：open → step → status，revision/支付跨行一致。"""
        with _Worker() as worker:
            opened = worker.ask({"requestId": "r1", "operation": "open",
                                 "payload": _payload()})
            self.assertTrue(opened["ok"], opened)
            session = opened["sessionId"]
            base_revision = opened["revision"]
            # **open 不执行**：没有 trace，也没有支付
            self.assertNotIn("trace", opened)
            self.assertIsNone(
                opened["regions"]["regions"]["table"]["balances"].get("gold"))

            stepped = worker.ask({"requestId": "r2", "operation": "step",
                                  "sessionId": session, "commandId": "c1"})
            self.assertTrue(stepped["ok"], stepped)
            self.assertEqual(stepped["sessionId"], session)
            self.assertEqual(stepped["matchId"], opened["matchId"])
            self.assertEqual(len(stepped["trace"]), 1)
            trace = stepped["trace"][0]
            self.assertEqual(trace["phase"], "completed")
            self.assertEqual(trace["segmentStatus"], "segments_completed")
            # 支付与结果都真的落地
            self.assertEqual(
                stepped["regions"]["regions"]["table"]["balances"].get("gold"), 3)
            self.assertEqual(
                stepped["regions"]["placements"]["a"]["facing"], "face_down")
            self.assertEqual(stepped["flowStates"]["main"], "s2")
            revision_after_step = stepped["revision"]
            self.assertGreater(revision_after_step, base_revision)

            # **status 不执行**，跨行仍是同一 revision/支付
            status = worker.ask({"requestId": "r3", "operation": "status",
                                 "sessionId": session, "commandId": "c2"})
            self.assertTrue(status["ok"], status)
            self.assertEqual(status["revision"], revision_after_step)
            self.assertEqual(
                status["regions"]["regions"]["table"]["balances"].get("gold"), 3)
            self.assertEqual(len(status["trace"]), 0)      # 本次没执行
            self.assertEqual(len(status["traceAll"]), 1)   # 累计有一条

    def test_repeating_the_last_command_does_not_pay_twice(self):
        """**同 id 同内容重发 → 返回缓存不扣第二次**；同 id 不同内容 → 拒绝。"""
        with _Worker() as worker:
            opened = worker.ask({"requestId": "r1", "operation": "open",
                                 "payload": _payload()})
            session = opened["sessionId"]
            first = worker.ask({"requestId": "r2", "operation": "step",
                                "sessionId": session, "commandId": "same"})
            self.assertTrue(first["ok"], first)
            gold_after_first = first["regions"]["regions"]["table"]["balances"].get("gold")
            revision_after_first = first["revision"]

            again = worker.ask({"requestId": "r2", "operation": "step",
                                "sessionId": session, "commandId": "same"})
            self.assertTrue(again["ok"], again)
            self.assertEqual(again["revision"], revision_after_first)
            self.assertEqual(
                again["regions"]["regions"]["table"]["balances"].get("gold"),
                gold_after_first)
            # **82**：重放不能重复提交记录（序号与份数都不许涨）
            self.assertEqual(again["regionRecordSeq"], first["regionRecordSeq"])
            self.assertEqual(len(again["regionCommitRecords"]),
                             len(first["regionCommitRecords"]))

            conflict = worker.ask({"requestId": "r2", "operation": "step",
                                   "sessionId": session, "commandId": "same",
                                   "args": {"unexpected": True}})
            self.assertFalse(conflict["ok"])
            self.assertIn("different content", conflict["error"])

    def test_two_sessions_do_not_mix(self):
        with _Worker() as worker:
            one = worker.ask({"requestId": "r1", "operation": "open",
                              "payload": _payload()})
            two = worker.ask({"requestId": "r2", "operation": "open",
                              "payload": _payload()})
            self.assertNotEqual(one["sessionId"], two["sessionId"])
            self.assertNotEqual(one["matchId"], two["matchId"])

            worker.ask({"requestId": "r3", "operation": "step",
                        "sessionId": one["sessionId"], "commandId": "c1"})
            # 第二个会话**没有被推进**
            status_two = worker.ask({"requestId": "r4", "operation": "status",
                                     "sessionId": two["sessionId"],
                                     "commandId": "c2"})
            self.assertEqual(status_two["revision"], two["revision"])
            self.assertEqual(len(status_two["traceAll"]), 0)
            self.assertIsNone(
                status_two["regions"]["regions"]["table"]["balances"].get("gold"))

    def test_close_and_unknown_session_are_explicit(self):
        with _Worker() as worker:
            opened = worker.ask({"requestId": "r1", "operation": "open",
                                 "payload": _payload()})
            session = opened["sessionId"]
            closed = worker.ask({"requestId": "r2", "operation": "close",
                                 "sessionId": session, "commandId": "c1"})
            self.assertTrue(closed["ok"], closed)
            self.assertTrue(closed["closed"])
            # 旧会话具名失效
            after = worker.ask({"requestId": "r3", "operation": "status",
                                "sessionId": session, "commandId": "c2"})
            self.assertFalse(after["ok"])
            self.assertIn("unknown session", after["error"])

    def test_bad_json_and_missing_fields_answer_one_line(self):
        code, replies, _err = self._worker([
            {"requestId": "r1", "operation": "nope"},
        ])
        self.assertEqual(code, 0)
        self.assertEqual(len(replies), 1)
        self.assertFalse(replies[0]["ok"])
        self.assertEqual(replies[0]["requestId"], "r1")

    def test_compile_diagnostics_do_not_create_a_session(self):
        broken = _payload()
        broken["package"] = {**_package(), "flows": [{"id": "main", "states": []}]}
        broken["entries"] = [{"eventId": "ev1",
                              "paymentInvocationIds": [], "resultInvocationIds": []}]
        code, replies, _err = self._worker([
            {"requestId": "r1", "operation": "open", "payload": broken},
        ])
        self.assertEqual(code, 0)
        self.assertFalse(replies[0]["ok"])
        self.assertEqual(replies[0]["stage"], "compile")
        self.assertNotIn("sessionId", replies[0])

    def test_empty_entries_are_rejected(self):
        code, replies, _err = self._worker([
            {"requestId": "r1", "operation": "open",
             "payload": _payload(entries=[])},
        ])
        self.assertEqual(code, 0)
        self.assertFalse(replies[0]["ok"])
        self.assertEqual(replies[0]["stage"], "request")


class PlanSourceMustBeCurrent(unittest.TestCase):
    """PLAN 71②：源定义若不是当前状态，**明确拒绝**，不调 enter_state 去凑。"""

    def test_source_state_mismatch_is_rejected(self):
        # 事件声明的源是 s1，先让它跳到 s2 就无法满足 —— 这里用 setup 后的初始态
        # 直接把条目指向一个源不是 s1 的事件
        package = _package()
        package["events"] = package["events"] + [
            {"id": "ev2", "priority": 1, "flowId": "main",
             "binding": {"state": "s2"}, "control": {"transition": "s1"}}]
        payload = _payload(package=package)
        payload["entries"] = [{"eventId": "ev2",
                               "paymentInvocationIds": [],
                               "resultInvocationIds": []}]
        # ev2 的调用不存在也没关系（空段），但源状态 s2 不是当前 s1
        import json as _json
        env = _env()
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-B",
             str(ROOT / "tools" / "region_event_worker.py")],
            input=_json.dumps({"requestId": "r1", "operation": "open",
                               "payload": payload}, ensure_ascii=False) + "\n",
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", env=env, cwd=str(ROOT))
        reply = _json.loads((proc.stdout or "{}").splitlines()[0])
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(reply["stage"], "plan")
        self.assertIn("not the planned source", reply["error"])


if __name__ == "__main__":
    unittest.main()


class RequestIdIsNotCommandId(unittest.TestCase):
    """R175-CORRELATION01：`requestId` 是**传输身份**，`commandId` 只管幂等。"""

    def test_replies_carry_the_transport_request_id(self):
        with _Worker() as worker:
            opened = worker.ask({"requestId": "transport-1", "operation": "open",
                                 "payload": _payload()})
            self.assertEqual(opened["requestId"], "transport-1")
            session = opened["sessionId"]
            stepped = worker.ask({"requestId": "transport-2", "operation": "step",
                                  "sessionId": session, "commandId": "command-1"})
            # **应答带的是传输 id，不是 commandId**
            self.assertEqual(stepped["requestId"], "transport-2")
            self.assertTrue(stepped["ok"], stepped)
            self.assertEqual(
                stepped["regions"]["regions"]["table"]["balances"].get("gold"), 3)

    def test_two_transport_ids_with_one_command_id_each_correlate(self):
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t-open", "operation": "open",
                                 "payload": _payload()})
            session = opened["sessionId"]
            first = worker.ask({"requestId": "t-1", "operation": "step",
                                "sessionId": session, "commandId": "c-1"})
            second = worker.ask({"requestId": "t-2", "operation": "status",
                                 "sessionId": session, "commandId": "c-2"})
            self.assertEqual(first["requestId"], "t-1")
            self.assertEqual(second["requestId"], "t-2")
            self.assertEqual(second["revision"], first["revision"])

    def test_replay_with_a_new_request_id_pays_once(self):
        """换 `requestId` 重放同一条命令（同 `commandId`）→ 仍只付一次。"""
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t-open", "operation": "open",
                                 "payload": _payload()})
            session = opened["sessionId"]
            first = worker.ask({"requestId": "t-1", "operation": "step",
                                "sessionId": session, "commandId": "same"})
            gold = first["regions"]["regions"]["table"]["balances"].get("gold")
            replay = worker.ask({"requestId": "t-2", "operation": "step",
                                 "sessionId": session, "commandId": "same"})
            # **各自正确关联**
            self.assertEqual(replay["requestId"], "t-2")
            self.assertTrue(replay["ok"], replay)
            # **一次支付**
            self.assertEqual(replay["revision"], first["revision"])
            self.assertEqual(
                replay["regions"]["regions"]["table"]["balances"].get("gold"), gold)

    def test_rejection_also_carries_the_transport_request_id(self):
        with _Worker() as worker:
            rejected = worker.ask({"requestId": "t-bad", "operation": "open",
                                   "payload": _payload(entries=[])})
            self.assertFalse(rejected["ok"])
            # **拒绝路径也验关联**
            self.assertEqual(rejected["requestId"], "t-bad")
            unknown = worker.ask({"requestId": "t-unknown", "operation": "status",
                                  "sessionId": "nope", "commandId": "c"})
            self.assertFalse(unknown["ok"])
            self.assertEqual(unknown["requestId"], "t-unknown")

    def test_explicit_bad_command_id_is_rejected_not_fallen_back(self):
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t-open", "operation": "open",
                                 "payload": _payload()})
            session = opened["sessionId"]
            for bad in ("", None, 0, False, []):
                reply = worker.ask({"requestId": "t-x", "operation": "status",
                                    "sessionId": session, "commandId": bad})
                self.assertFalse(reply["ok"], f"commandId={bad!r} should be rejected")
                self.assertEqual(reply["requestId"], "t-x")


class OpenShapeIsStrict(unittest.TestCase):
    """R175-SHAPE01：显式非法形状**不会被 `or` 转成合法缺省**。"""

    def _open_with(self, payload_over):
        payload = _payload()
        payload.update(payload_over)
        with _Worker() as worker:
            return worker.ask({"requestId": "t", "operation": "open",
                               "payload": payload})

    def test_false_or_empty_string_segments_are_rejected(self):
        for bad in (False, "", {}, 0, None):
            payload = _payload()
            payload["entries"] = [{"eventId": "ev1",
                                   "paymentInvocationIds": bad,
                                   "resultInvocationIds": []}]
            with _Worker() as worker:
                reply = worker.ask({"requestId": "t", "operation": "open",
                                    "payload": payload})
            self.assertFalse(reply["ok"], f"paymentInvocationIds={bad!r} should be rejected")
            self.assertEqual(reply["stage"], "request")
            self.assertNotIn("sessionId", reply)

    def test_setup_must_be_an_object_when_given(self):
        for bad in (False, "", [], 0, None):
            reply = self._open_with({"setup": bad})
            self.assertFalse(reply["ok"], f"setup={bad!r} should be rejected")
            self.assertEqual(reply["stage"], "request")
            self.assertNotIn("sessionId", reply)

    def test_breakpoints_must_be_a_string_list_when_given(self):
        for bad in (False, "", {}, 0, None, [1], ["ok", None]):
            reply = self._open_with({"breakpoints": bad})
            self.assertFalse(reply["ok"], f"breakpoints={bad!r} should be rejected")
            self.assertEqual(reply["stage"], "request")

    def test_legal_empty_segments_and_empty_breakpoints_still_work(self):
        """**保合法空段/空断点**。"""
        reply = self._open_with({
            "entries": [{"eventId": "ev1", "paymentInvocationIds": [],
                         "resultInvocationIds": []}],
            "breakpoints": [],
        })
        self.assertTrue(reply["ok"], reply)
        self.assertIn("sessionId", reply)


class ArgsShapeIsStrict(unittest.TestCase):
    """R175-SHAPE01：`args=[]` **不能**被转成 `{}` 去清断点。"""

    def test_worker_rejects_non_object_args(self):
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t-open", "operation": "open",
                                 "payload": _payload(breakpoints=["ev1"])})
            session = opened["sessionId"]
            for bad in ([], False, "", 0):
                reply = worker.ask({"requestId": "t-a", "operation": "breakpoints",
                                    "sessionId": session, "commandId": "c-a",
                                    "args": bad})
                self.assertFalse(reply["ok"], f"args={bad!r} should be rejected")
                self.assertEqual(reply["requestId"], "t-a")

    def test_args_list_does_not_clear_breakpoints(self):
        """**`args=[]` 不能清掉断点**（原来会清，然后下一 run 真的跑起来）。"""
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t-open", "operation": "open",
                                 "payload": _payload(breakpoints=["ev1"])})
            session = opened["sessionId"]
            # 先确认断点真的生效：命中即暂停、不消费
            paused = worker.ask({"requestId": "t-run1", "operation": "run",
                                 "sessionId": session, "commandId": "c-run1"})
            self.assertTrue(paused["ok"], paused)
            self.assertEqual(len(paused["trace"]), 0)      # 命中 ev1 断点，没执行
            self.assertEqual(len(paused["pending"]), 1)
            revision_before = paused["revision"]

            # **args=[] 必须被拒**，且断点保持
            bad = worker.ask({"requestId": "t-bad", "operation": "breakpoints",
                              "sessionId": session, "commandId": "c-bad",
                              "args": []})
            self.assertFalse(bad["ok"])

            # 再 run 仍然命中同一个断点（断点没被清）
            again = worker.ask({"requestId": "t-run2", "operation": "run",
                                "sessionId": session, "commandId": "c-run2"})
            self.assertEqual(len(again["trace"]), 0)
            self.assertEqual(again["revision"], revision_before)
            self.assertEqual(len(again["pending"]), 1)

    def test_breakpoints_operation_needs_the_key(self):
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t-open", "operation": "open",
                                 "payload": _payload()})
            session = opened["sessionId"]
            missing = worker.ask({"requestId": "t-m", "operation": "breakpoints",
                                  "sessionId": session, "commandId": "c-m"})
            self.assertFalse(missing["ok"])

    def test_legal_empty_list_clears_breakpoints(self):
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t-open", "operation": "open",
                                 "payload": _payload(breakpoints=["ev1"])})
            session = opened["sessionId"]
            cleared = worker.ask({"requestId": "t-c", "operation": "breakpoints",
                                  "sessionId": session, "commandId": "c-c",
                                  "args": {"breakpoints": []}})
            self.assertTrue(cleared["ok"], cleared)
            # 清掉之后 run 真的执行
            ran = worker.ask({"requestId": "t-r", "operation": "run",
                              "sessionId": session, "commandId": "c-r"})
            self.assertEqual(len(ran["trace"]), 1)


class FailureRepliesCarryTheRealSnapshot(unittest.TestCase):
    """R175-ERRORVIEW01：失败回复要能**直接显示已付事实**。

    关键是把错误造在**支付已经提交之后**：包装器先跑真实的支付段，再抛
    `RuntimeError` —— 于是 `active` 未结清、已付保留、`status="error"`。
    """

    def test_paid_then_raised_shows_up_in_reply_and_status(self):
        from rules_v1.runtime import region_event_debug as debug_module

        real = debug_module.execute_region_segments

        def paid_then_explode(runtime, payment_calls, result_calls, **kwargs):
            # **真跑支付段**：这一步真的提交支付（并**保留调用方传的 record_context**，
            # 这样支付记录会真的产生 —— 82 要求失败响应带着它，而不是清成空）
            real(runtime, payment_calls, [], record_context=kwargs.get("record_context"))
            raise RuntimeError("boom after payment")

        # **进程内**直接调 Manager：`_Worker` 是子进程，进程内打补丁影响不到它。
        # 快照与错误路径是同一套代码；`requestId` 关联由 worker 层用例单独覆盖。
        manager = session_module.RegionEventSessionManager()
        debug_module.execute_region_segments = paid_then_explode
        try:
            opened = manager.open(_payload())
            self.assertTrue(opened["ok"], opened)
            session = opened["sessionId"]
            revision_before = opened["revision"]

            failed = manager.command(session, "c-1", "step", {})
            if True:
                self.assertFalse(failed["ok"], failed)
                self.assertEqual(failed["stage"], "runtime")
                # **不是只有 ok/stage/error**：同一会话的真实字段都在
                for field in ("authorDigest", "matchId", "revision", "flowStates",
                              "flowInstances", "pending", "active", "regions",
                              "trace", "traceAll",
                              # 82：失败快照沿同一真实字段，**不能清成空**
                              "regionCommitRecords", "regionRecordSeq"):
                    self.assertIn(field, failed, f"failure reply should carry {field}")
                # **已付记录必须还在**（错误不得吞掉它），且是真实支付记录
                records = failed["regionCommitRecords"]
                self.assertEqual(len(records), 1,
                                 f"错误前已提交的支付记录必须保留，实得 {records}")
                self.assertEqual(records[0]["segment"], "payment")
                self.assertEqual(records[0]["matchId"], opened["matchId"])
                self.assertEqual(failed["regionRecordSeq"], 1)
                # **已付**：支付段真的提交了金币
                self.assertGreater(failed["revision"], revision_before)
                self.assertEqual(
                    failed["regions"]["regions"]["table"]["balances"].get("gold"), 3)
                # **active 未结清**
                self.assertIsNotNone(failed["active"])
                self.assertEqual(failed["status"], "error")
                # **异常未形成完整 trace**
                self.assertEqual(len(failed["trace"]), 0)

                # **随后的 status 与错误回复一致**
                status = manager.command(session, "c-2", "status", {})
                self.assertTrue(status["ok"], status)
                self.assertEqual(status["revision"], failed["revision"])
                self.assertEqual(
                    status["regions"]["regions"]["table"]["balances"].get("gold"), 3)
                self.assertEqual(status["active"], failed["active"])
                self.assertEqual(status["status"], "error")

                # **不能执行下一项**：step/run 拒绝，且同样携快照
                for operation in ("step", "run"):
                    refused = manager.command(session, f"c-{operation}",
                                              operation, {})
                    self.assertFalse(refused["ok"], refused)
                    self.assertEqual(refused["stage"], "runtime")
                    self.assertIn("error", refused)
                    # 拒绝也带当前快照（已付仍可见）
                    self.assertEqual(refused["revision"], failed["revision"])
                    self.assertEqual(
                        refused["regions"]["regions"]["table"]["balances"].get("gold"), 3)
                    self.assertIn("traceAll", refused)
        finally:
            debug_module.execute_region_segments = real

    def test_unknown_session_has_no_fabricated_snapshot(self):
        """**不存在的 session 保持具名失败，不假造快照。**"""
        with _Worker() as worker:
            reply = worker.ask({"requestId": "t-x", "operation": "status",
                                "sessionId": "rs-nope", "commandId": "c-x"})
            self.assertFalse(reply["ok"])
            self.assertEqual(reply["stage"], "session")
            self.assertIn("unknown session id", reply["error"])
            self.assertNotIn("regions", reply)
            self.assertNotIn("authorDigest", reply)


class BreakpointRepliesKeepHistory(unittest.TestCase):
    """应用断点**不执行事项**，但**不能把已有执行记录看成被清空**。"""

    def test_apply_breakpoints_keeps_trace_all_and_has_empty_trace(self):
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t-open", "operation": "open",
                                 "payload": _payload()})
            session = opened["sessionId"]
            stepped = worker.ask({"requestId": "t-1", "operation": "step",
                                  "sessionId": session, "commandId": "c-1"})
            self.assertEqual(len(stepped["traceAll"]), 1)

            applied = worker.ask({"requestId": "t-2", "operation": "breakpoints",
                                  "sessionId": session, "commandId": "c-2",
                                  "args": {"breakpoints": ["ev1"]}})
            self.assertTrue(applied["ok"], applied)
            # **本次没执行事项**
            self.assertEqual(len(applied["trace"]), 0)
            # **但历史如实保留**
            self.assertEqual(len(applied["traceAll"]), 1)
            self.assertEqual(applied["traceAll"][0]["eventId"], "ev1")
            # 状态未被改动
            self.assertEqual(applied["revision"], stepped["revision"])

    def test_breakpoint_hit_consumes_nothing(self):
        """命中断点时 run **零消费**，且 pending 保持。"""
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t-open", "operation": "open",
                                 "payload": _payload(breakpoints=["ev1"])})
            session = opened["sessionId"]
            before = opened["revision"]
            ran = worker.ask({"requestId": "t-run", "operation": "run",
                              "sessionId": session, "commandId": "c-run"})
            self.assertTrue(ran["ok"], ran)
            self.assertEqual(len(ran["trace"]), 0)
            self.assertEqual(ran["revision"], before)
            self.assertEqual(len(ran["pending"]), 1)


class PlanSourceModes(unittest.TestCase):
    """R175-73⑤：`planSource` 决定两段从哪来。"""

    def _author_payload(self):
        """带保存事件段的 0.2.2 包；entries **只给 eventId**。"""
        package = _package()
        package["schemaVersion"] = "0.2.2"
        package["semanticVersion"] = "0.2.2"
        package["events"][0]["segments"] = {
            "paymentInvocationIds": ["pay1"],
            "resultInvocationIds": ["move1"],
        }
        return {"package": package,
                "setup": {"regions": [{"id": "table", "members": ["a"]},
                                      {"id": "pile", "members": []}]},
                "entries": [{"eventId": "ev1"}],
                "planSource": "author"}

    def test_default_is_experiment(self):
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t", "operation": "open",
                                 "payload": _payload()})
            self.assertTrue(opened["ok"], opened)
            self.assertEqual(opened["planSource"], "experiment")

    def test_author_mode_uses_saved_segments(self):
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t", "operation": "open",
                                 "payload": self._author_payload()})
            self.assertTrue(opened["ok"], opened)
            self.assertEqual(opened["planSource"], "author")
            session = opened["sessionId"]
            stepped = worker.ask({"requestId": "t2", "operation": "step",
                                  "sessionId": session, "commandId": "c1"})
            self.assertTrue(stepped["ok"], stepped)
            # **保存的两段真的驱动了执行**
            trace = stepped["trace"][0]
            self.assertEqual(trace["phase"], "completed")
            kinds = [fact["kind"] for fact in trace["facts"]]
            self.assertIn("payment_committed", kinds)
            self.assertIn("result_committed", kinds)
            self.assertEqual(
                stepped["regions"]["regions"]["table"]["balances"].get("gold"), 3)
            self.assertEqual(stepped["regions"]["placements"]["a"]["region"], "pile")

    def test_author_mode_brings_the_desktop_from_the_author_file(self):
        """**R229**：C 报「作者文件中的桌面和摆放还没有带入」。

        作者包在 `initialSetup.placements` 里声明了 `a` 在 `table`；
        作者模式下 `open` 必须**从 `initialize_match` 建出桌面**，
        而不是从空状态开始（那样 `table` 里一个成员都没有）。
        """
        payload = self._author_payload()
        package = payload["package"]
        # 作者文件里声明桌面：a 摆在 table
        package["initialSetup"] = {
            "placements": [{"member": "a", "region": "table"}],
        }
        # 请求里**不再显式给 regions** —— 桌面只能来自作者文件
        payload["setup"] = {}
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t", "operation": "open",
                                 "payload": payload})
            self.assertTrue(opened["ok"], opened)
            regions = opened["regions"]["regions"]
            self.assertIn("table", regions, f"作者文件里的 table 没带进来：{regions}")
            self.assertIn("a", regions["table"]["members"],
                          f"作者文件里的摆放没带进来：{regions['table']}")

    def test_author_mode_players_come_from_the_request(self):
        """**R232**：C 报「**玩家来源**待修」。

        响应现在**如实返回本局 players**，所以这条能直接断言。
        请求给了玩家 → 就用请求的（这是 `apply_setup` 一直以来的语义）；
        没给 → 保留建局推出的默认。
        """
        payload = self._author_payload()
        payload["players"] = ["p9", "p8"]
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t", "operation": "open",
                                 "payload": payload})
            self.assertTrue(opened["ok"], opened)
            self.assertEqual(list(opened.get("players") or []), ["p9", "p8"],
                             f"玩家没按请求来：{opened.get('players')}")

    def test_author_mode_players_default_when_request_omits_them(self):
        payload = self._author_payload()
        payload.pop("players", None)
        with _Worker() as worker:
            opened = worker.ask({"requestId": "t", "operation": "open",
                                 "payload": payload})
            self.assertTrue(opened["ok"], opened)
            self.assertEqual(list(opened.get("players") or []), ["p1", "p2"],
                             f"省略玩家时的默认不对：{opened.get('players')}")

    def test_author_mode_rejects_client_supplied_segments(self):
        payload = self._author_payload()
        payload["entries"] = [{"eventId": "ev1",
                               "paymentInvocationIds": ["pay1"],
                               "resultInvocationIds": []}]
        with _Worker() as worker:
            reply = worker.ask({"requestId": "t", "operation": "open",
                                "payload": payload})
            self.assertFalse(reply["ok"], reply)
            self.assertEqual(reply["stage"], "request")
            self.assertIn("not allowed", reply["error"])
            self.assertNotIn("sessionId", reply)

    def test_author_mode_requires_022(self):
        payload = self._author_payload()
        payload["package"]["schemaVersion"] = "0.2.1"
        payload["package"]["semanticVersion"] = "0.2.1"
        with _Worker() as worker:
            reply = worker.ask({"requestId": "t", "operation": "open",
                                "payload": payload})
            self.assertFalse(reply["ok"], reply)
            self.assertIn("0.2.2", reply["error"])

    def test_author_mode_needs_saved_segments(self):
        """0.2.2 但事件没配段 → 具名「尚未配置」。"""
        payload = self._author_payload()
        del payload["package"]["events"][0]["segments"]
        with _Worker() as worker:
            reply = worker.ask({"requestId": "t", "operation": "open",
                                "payload": payload})
            self.assertFalse(reply["ok"], reply)

    def test_unknown_plan_source_is_rejected(self):
        payload = _payload()
        payload["planSource"] = "magic"
        with _Worker() as worker:
            reply = worker.ask({"requestId": "t", "operation": "open",
                                "payload": payload})
            self.assertFalse(reply["ok"], reply)
            self.assertEqual(reply["stage"], "request")
            self.assertIn("unknown planSource", reply["error"])


class WorkerDoesNotSwallowExitSignals(unittest.TestCase):
    """PLAN 局部维护①：`KeyboardInterrupt` 要按**进程退出**处理。"""

    def test_main_only_catches_ordinary_exceptions(self):
        """源码级：`main` 的兜底是 `Exception`，不是 `BaseException`。"""
        import inspect
        import tools.region_event_worker as worker_module
        source = inspect.getsource(worker_module.main)
        self.assertIn("except Exception", source)
        # **不能再有 BaseException 兜底**
        self.assertNotIn("except BaseException", source)

    def test_handler_lets_keyboard_interrupt_escape(self):
        """行为级：`handle` 里抛 `KeyboardInterrupt` 时**不被转成回复**。"""
        from rules_v1.runtime import region_event_debug
        manager = session_module.RegionEventSessionManager()

        class Boom(BaseException):
            pass

        original = manager.open

        def explode(payload):
            raise KeyboardInterrupt("ctrl-c")

        manager.open = explode
        try:
            from tools.region_event_worker import handle
            with self.assertRaises(KeyboardInterrupt):
                handle(manager, json.dumps({"operation": "open",
                                            "requestId": "t",
                                            "payload": {}}))
        finally:
            manager.open = original
            del region_event_debug

    def test_handler_still_wraps_ordinary_exception(self):
        """普通 `Exception` 仍然变成带 `requestId` 的 worker 错误。"""
        manager = session_module.RegionEventSessionManager()

        def explode(payload):
            raise ValueError("boom")

        original = manager.open
        manager.open = explode
        try:
            from tools.region_event_worker import handle
            reply = handle(manager, json.dumps({"operation": "open",
                                                "requestId": "keep-me",
                                                "payload": {}}))
        finally:
            manager.open = original
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["stage"], "worker")
        # **带原 requestId**
        self.assertEqual(reply["requestId"], "keep-me")
        self.assertIn("ValueError", reply["error"])
