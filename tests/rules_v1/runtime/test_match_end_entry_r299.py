"""QA-SETTLE-END01：普通入口不许结束本局；异局宿主不许被结束。

C299 的三条实测（都要有对应用例，且**断言"没有发生"而不只是"报错了"**）：
1. 普通 `submit_invocation(end-win)` → **必须 rejected**，且
   **分数不动、宿主仍 active、MatchState 仍 active**；
2. 注入**异局**宿主 → 结束必须失败，且宿主**不被结束**；
3. 未注入宿主时 → 具名拒绝（这条 C299 说已对，回归要留住）。
"""
from __future__ import annotations

import copy
import json
import pathlib
import sys
import unittest

sys.path.insert(0, "python")
sys.path.insert(0, "tools")
sys.stdout.reconfigure(encoding="utf-8")

from compile_run_driver import build_package  # noqa: E402
from rules_v1.compiler.compile import compile_package  # noqa: E402
from rules_v1.domain.errors import BusinessFailure  # noqa: E402
from rules_v1.runtime.host_runtime import HostLifecycle, HostState  # noqa: E402
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/TASK-00-15/20261201-round298"
          / "settlement-example.json")
CATALOG = ROOT / "packages/contracts/schema/rules-v1/0.2.11/method-catalog.json"


def _document() -> dict:
    return copy.deepcopy(json.loads(SAMPLE.read_text(encoding="utf-8")))


def _compiled(document: dict):
    compiled, diagnostics = compile_package(
        build_package(document),
        json.loads(CATALOG.read_text(encoding="utf-8")), {})
    if compiled is None:
        raise AssertionError([getattr(d, "message", "") for d in diagnostics])
    return compiled


def _runtime_at_win(document: dict) -> MatchRuntime:
    """造一个处于 win 状态的真实 runtime（用**真实**入口初始化，不自己拼）。"""
    package = build_package(document)
    compiled = _compiled(document)
    from rules_v1.runtime.init import initialize_match
    initialized = initialize_match(package, match_id="rm-test")
    runtime = MatchRuntime(state=initialized.state, compiled=compiled)
    flow_id = next(iter(runtime.flow_states))
    # 直接切到 win（这正是 C299 说的"处于 win 的真实 MatchRuntime"）
    runtime.flow_states[flow_id] = "win"
    return runtime


def _scores(runtime: MatchRuntime) -> dict[str, int]:
    regions = runtime.state.regions or {}
    out = {}
    for region_id in ("tableA", "tableB"):
        balances = getattr(regions.get(region_id), "balances", None) or {}
        out[region_id] = int(balances.get("score", 0) or 0)
    return out


def _request(runtime: MatchRuntime, invocation_id: str,
             request_id: str = "r1") -> InvocationRequest:
    return InvocationRequest(
        requestId=request_id,
        matchId=runtime.state.match_id,
        invocationSpecId=invocation_id,
        stateInstance=runtime.state_instance,
        inputVersion=runtime.revision,
        viewGeneration=runtime.revision,
        params={},
    )


class TestNormalEntryCannotEndMatch(unittest.TestCase):

    def test_normal_submit_is_rejected_and_nothing_changes(self):
        """普通入口必须被拒，且**分数/宿主/MatchState 都不动**。"""
        runtime = _runtime_at_win(_document())
        runtime.host = HostState(
            lifecycle=HostLifecycle(runtime.state.match_id))
        before_scores = _scores(runtime)
        before_revision = runtime.revision
        before_lifecycle = runtime.host.lifecycle.lifecycle
        before_state = runtime.host.lifecycle.lifecycle

        receipt = runtime.submit_invocation(_request(runtime, "end-win"))

        self.assertEqual(receipt.status, "rejected",
                         f"普通入口不许结束本局：{receipt}")
        self.assertIn("result segment", receipt.publicReason or "")
        # **断言"没有发生"** —— 只看报错是不够的
        self.assertEqual(_scores(runtime), before_scores,
                         "被拒后分数不能动")
        self.assertEqual(runtime.host.lifecycle.lifecycle, before_lifecycle,
                         "被拒后宿主不能结束")
        self.assertEqual(runtime.revision, before_revision,
                         "被拒后 revision 不能动")
        self.assertEqual(runtime.flow_states[
            next(iter(runtime.flow_states))], "win",
            "被拒后 MatchState 仍应在 win")
        self.assertEqual(before_state, before_lifecycle)

    def test_foreign_host_is_not_ended(self):
        """注入**异局**宿主：结束必须失败，且那个宿主**不被结束**。"""
        runtime = _runtime_at_win(_document())
        foreign = HostState(lifecycle=HostLifecycle("another-match"))
        runtime.host = foreign

        with self.assertRaises(BusinessFailure) as caught:
            runtime._method_match_end(
                {"id": "end-win",
                 "receiverBinding": {"kind": "match", "instanceId": "$match"},
                 "methodBinding": {"methodId": "M.END"}},
                _request(runtime, "end-win"))

        self.assertIn("不属于本局", str(caught.exception))
        self.assertEqual(foreign.lifecycle.lifecycle, "active",
                         "异局宿主不能被结束")

    def test_missing_host_is_named(self):
        """没注入宿主 → 具名拒绝（不留 AttributeError）。"""
        runtime = _runtime_at_win(_document())
        runtime.host = None
        with self.assertRaises(BusinessFailure) as caught:
            runtime._method_match_end(
                {"id": "end-win",
                 "receiverBinding": {"kind": "match", "instanceId": "$match"},
                 "methodBinding": {"methodId": "M.END"}},
                _request(runtime, "end-win"))
        self.assertIn("没有宿主", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
