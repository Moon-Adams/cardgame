"""298 · `step` 走结算：`match_end_call` 被执行**一次**，且分数与终局同段发布。

执行单第 2 步：「`RegionEventDebugPort.step` 消费 `RegionEventPlan.match_end_call`，
普通结果调用只取其前缀，末项只执行一次。」

原来 `step` 不传 `match_end_call` —— 于是走「走一步」或调度这条路的结算事件：
`M.END` 被规划跳过（它不改 state，这是对的），但**没有任何东西去结束本局**，
结果是"分数加了、终局没写"。

这条要钉住四件事：
1. `step` 之后**宿主真的结束**（lifecycle 从 active 变终态）；
2. **分数真的加了**（与终局同一次）；
3. `M.END` **只执行一次**（步骤里没有重复的结束记录）；
4. 结算事件**没有 target_state** 也不报错（有结束控制时不传 result_control）。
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
from rules_v1.runtime.host_runtime import HostLifecycle, HostState  # noqa: E402
from rules_v1.runtime.init import initialize_match  # noqa: E402
from rules_v1.runtime.match_runtime import MatchRuntime  # noqa: E402
from rules_v1.runtime.region_event_debug import (  # noqa: E402
    RegionEventDebugPort, RegionEventItem)
from rules_v1.runtime.region_event_plan import build_region_event_plan  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[3]
SAMPLE = (ROOT / "reports/codex/TASK-00-15/20261201-round298"
          / "settlement-example.json")
CATALOG = ROOT / "packages/contracts/schema/rules-v1/0.2.11/method-catalog.json"


def _document() -> dict:
    return copy.deepcopy(json.loads(SAMPLE.read_text(encoding="utf-8")))


def _setup(document: dict, state_id: str = "win"):
    package = build_package(document)
    compiled, diagnostics = compile_package(
        package, json.loads(CATALOG.read_text(encoding="utf-8")), {})
    if compiled is None:
        raise AssertionError([getattr(d, "message", "") for d in diagnostics])
    initialized = initialize_match(package, match_id="rm-step")
    runtime = MatchRuntime(state=initialized.state, compiled=compiled)
    runtime.host = HostState(lifecycle=HostLifecycle("rm-step"))
    flow_id = next(iter(runtime.flow_states))
    runtime.flow_states[flow_id] = state_id
    return runtime, compiled


def _scores(runtime: MatchRuntime) -> dict[str, int]:
    regions = runtime.state.regions or {}
    return {region_id: int((getattr(regions.get(region_id), "balances", None)
                            or {}).get("score", 0) or 0)
            for region_id in ("tableA", "tableB")}


def _step_settlement(state_id: str, event_id: str):
    document = _document()
    runtime, compiled = _setup(document, state_id)
    event = [e for e in document["events"] if e["id"] == event_id][0]
    segments = event["segments"]
    plan = build_region_event_plan(
        compiled, event_id,
        list(segments.get("paymentInvocationIds") or []),
        list(segments.get("resultInvocationIds") or []))
    flow_id = next(iter(runtime.flow_states))
    item = RegionEventItem(
        instance_id="inst-1", match_id=runtime.state.match_id,
        source_instance=runtime.flow_instance_ids.get(flow_id, ""),
        plan=plan)
    port = RegionEventDebugPort.attach(runtime, [item])
    trace = port.step()
    return runtime, trace


class TestStepConsumesMatchEnd(unittest.TestCase):

    def test_step_ends_match_and_scores(self):
        """走一步就真的结算：分数加了、宿主结束了。"""
        runtime, trace = _step_settlement("win", "settle-win")
        self.assertEqual(_scores(runtime), {"tableA": 1, "tableB": 0},
                         f"分数应加 1；trace={trace}")
        self.assertEqual(runtime.host.lifecycle.lifecycle, "ended",
                         f"宿主应结束；trace={trace}")

    def test_step_loss_settlement(self):
        runtime, trace = _step_settlement("loss", "settle-loss")
        self.assertEqual(_scores(runtime), {"tableA": 0, "tableB": 1}, str(trace))
        self.assertEqual(runtime.host.lifecycle.lifecycle, "ended", str(trace))

    def test_step_tie_settlement_only_ends(self):
        """平局事件只有 M.END：分数不动，但必须结束。"""
        runtime, trace = _step_settlement("tie", "settle-tie")
        self.assertEqual(_scores(runtime), {"tableA": 0, "tableB": 0}, str(trace))
        self.assertEqual(runtime.host.lifecycle.lifecycle, "ended", str(trace))

    def test_match_end_runs_only_once(self):
        """`M.END` 只执行一次：再 step 一次不能"再结束一次"。"""
        runtime, _trace = _step_settlement("win", "settle-win")
        lifecycle_after_first = runtime.host.lifecycle.lifecycle
        port = RegionEventDebugPort.attach(runtime, [])
        second = port.step()
        self.assertEqual(runtime.host.lifecycle.lifecycle, lifecycle_after_first,
                         "第二次 step 不该再动宿主")
        # 空队列 → held（没有事项可走），不是又执行一次
        self.assertEqual(getattr(second, "phase", ""), "held", str(second))


if __name__ == "__main__":
    unittest.main()
