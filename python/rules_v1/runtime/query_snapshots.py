"""显式查询已提交记录、段计划位置和冻结资格的读取依据。"""

from __future__ import annotations

from collections.abc import Mapping
from copy import copy, deepcopy
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import TYPE_CHECKING

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.expression import ExpressionGraph

from .exit_eval import ExitOutcome, Snapshot, evaluate_exits
from .region_occurrence import RECORD_KIND, RegionCommitRecord
from .region_segment_execution import _plan_all
from .saved_region_event_plan import build_saved_region_event_plan

if TYPE_CHECKING:
    from .match_runtime import MatchRuntime


@dataclass(frozen=True)
class FrozenEligibility:
    """同一次竞争资格查验的已提交版本、实状态与读值。"""

    match_id: str
    author_digest: str
    revision: int
    flow_instances: Mapping[str, str]
    flow_states: Mapping[str, str]
    _snapshot: Snapshot = field(repr=False)

    @property
    def snapshot(self) -> Snapshot:
        """返回独立快照供查看，调用者修改副本不会影响重查。"""
        return deepcopy(self._snapshot)


def _identity(runtime: MatchRuntime) -> tuple[str, str]:
    match_id = runtime.state.match_id
    digest = runtime.compiled.authorDigest
    if not isinstance(match_id, str) or not match_id or not isinstance(digest, str) or not digest:
        raise BusinessFailure("BUSINESS-001", "缺少本局标识或作者包摘要")
    return match_id, digest


def _record_field(record: RegionCommitRecord | Mapping, field_name: str) -> object:
    return record.get(field_name) if isinstance(record, Mapping) else getattr(record, field_name, None)


def history_snapshot(runtime: MatchRuntime, record_id: str, side: str) -> Snapshot:
    """读本局已提交记录中实际存在的区域字段，缺键由判定器定位。"""
    if not isinstance(record_id, str) or not record_id or side not in ("before", "after"):
        raise BusinessFailure("BUSINESS-001", "历史读取需要记录 ID 和 before/after 位置")
    match_id, digest = _identity(runtime)
    hits = [item for item in runtime.region_records if _record_field(item, "id") == record_id]
    if len(hits) != 1:
        raise BusinessFailure("BUSINESS-001", f"无法唯一找到历史记录 {record_id}")
    record = hits[0]
    if _record_field(record, "matchId") != match_id or _record_field(record, "authorDigest") != digest:
        raise BusinessFailure("BUSINESS-001", f"历史记录 {record_id} 不属于本局或当前工程")
    before = _record_field(record, "beforeRevision")
    after = _record_field(record, "afterRevision")
    if (_record_field(record, "kind") != RECORD_KIND
            or _record_field(record, "segment") not in ("payment", "result")
            or type(before) is not int or type(after) is not int
            or before < 0 or after != before + 1 or after > runtime.revision):
        raise BusinessFailure("BUSINESS-001", f"记录 {record_id} 缺少有效的已提交区域段信息")
    regions = _record_field(record, "regions")
    if not isinstance(regions, (list, tuple)):
        raise BusinessFailure("BUSINESS-001", f"记录 {record_id} 缺少已提交区域数据")
    values: dict[str, dict[str, object]] = {}
    suffix = side.capitalize()
    for region in regions:
        region_id = region.get("regionId") if isinstance(region, Mapping) else None
        if not isinstance(region_id, str) or not region_id or region_id in values:
            raise BusinessFailure("BUSINESS-001", f"记录 {record_id} 的变更区域标识无效")
        fields = {}
        for name in ("members", "balances", "stocks"):
            value = region.get(name + suffix)
            if value is not None:
                fields[name] = deepcopy(value)
        values[region_id] = fields
    return Snapshot(values=values)


def plan_snapshot(runtime: MatchRuntime, event_id: str, segment: str, position: int) -> Snapshot:
    """读取该段前 position 个普通调用规划后的工作区，位置 0 为段前。"""
    if not isinstance(event_id, str) or not event_id or segment not in ("payment", "result"):
        raise BusinessFailure("BUSINESS-001", "计划读取需要事件 ID 和 payment/result 段")
    if type(position) is not int or position < 0:
        raise BusinessFailure("BUSINESS-001", "计划位置必须是非负整数")
    if runtime.state.lifecycle == "ended":
        raise BusinessFailure("BUSINESS-001", "本局已结束，无法查看活动事件计划")
    plan = build_saved_region_event_plan(runtime.compiled, event_id, allow_no_transition=True)
    if (runtime._entry_flow_id() != plan.flow_id or not runtime.flow_instance(plan.flow_id)
            or runtime.flow_states.get(plan.flow_id) != plan.source_state):
        raise BusinessFailure("BUSINESS-001", f"事件 {event_id} 不属于当前活动流程实状态")

    calls = plan.payment_calls if segment == "payment" else plan.result_calls
    if segment == "result" and plan.match_end_call is not None:
        calls = calls[:-1]
    if position > len(calls):
        raise BusinessFailure("BUSINESS-001", f"事件 {event_id} 的 {segment} 段最多有 {len(calls)} 个普通调用")

    # 规划器使用本局随机源的副本。结果段从支付候选及其随机游标继续规划。
    workspace = copy(runtime)
    if segment == "result" and plan.payment_calls:
        workspace.state, _, payment_rng = _plan_all(workspace, plan.payment_calls)
        if payment_rng is not None:
            workspace.rng = payment_rng
    if position:
        workspace.state, _, _ = _plan_all(workspace, calls[:position])
    return Snapshot(values=deepcopy(workspace.condition_values()))


def freeze_eligibility(runtime: MatchRuntime) -> FrozenEligibility:
    """在同一同步读取中捕获真实流程实例和已提交判定值。"""
    match_id, digest = _identity(runtime)
    revision = runtime.revision
    instances = {}
    states = {}
    for flow_id, state in runtime.flow_states.items():
        instance = runtime.flow_instance(flow_id)
        if isinstance(instance, str) and instance:
            instances[flow_id] = instance
            states[flow_id] = state
    if not instances:
        raise BusinessFailure("BUSINESS-001", "本局没有可冻结的真实流程实例")
    return FrozenEligibility(
        match_id, digest, revision, MappingProxyType(instances), MappingProxyType(states),
        Snapshot(values=deepcopy(runtime.public_exit_values(runtime.condition_values()))),
    )


def run_frozen(runtime: MatchRuntime, frozen: FrozenEligibility, graph: ExpressionGraph) -> ExitOutcome:
    """在原先冻结的实状态和读值上判定一批正常出口。"""
    if _identity(runtime) != (frozen.match_id, frozen.author_digest):
        raise BusinessFailure("BUSINESS-001", "冻结资格不属于本局或当前工程")
    if graph.basis != "committed_state":
        raise BusinessFailure("BUSINESS-001", "冻结资格只支持 committed_state 判定图")
    exits = tuple(exit_ for exit_ in graph.exits if frozen.flow_states.get(exit_.flow) == exit_.state)
    if len({exit_.flow for exit_ in exits}) > 1:
        raise BusinessFailure("BUSINESS-001", "一次冻结资格判定只能读取同一个流程实状态")
    return evaluate_exits(replace(graph, exits=exits), frozen.snapshot)
