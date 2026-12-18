"""事件条件的**只读预览**（后置76 第 3 步）。

这个模块**不参与对局**：不建 `MatchRuntime`、不提交、不产生 revision / 支付 / 结果事实。
它只回答一个问题 ——「按这组**测试值**，这个事件的条件会判成什么」。

边界（PLAN 明确）：

- 只从 `compiled.eventIndex` 取**唯一**事件图；
- `values` 必须**给全实际读取的值**，缺了就是 `error`，**不补 0/false**；
- `candidate` 只表示"按这组值这个出口会成立"，**不代表已选中或已执行**；
- 本片只支持 `basis = "committed_state"`，其他合法 basis 返回 `unsupported`。
"""
from __future__ import annotations

import dataclasses

from typing import Any, Mapping

from rules_v1.model import expression as expression_model
from rules_v1.runtime.exit_eval import ExitOutcome, Snapshot, evaluate_exits

__all__ = ["SUPPORTED_BASIS", "preview_event_condition"]

#: 本片支持的条件基准。其他合法 basis（例如预览态）**保留原数据**，
#: 但预览侧明确回 `unsupported`，不猜语义。
#:
#: **89**：加入 `locked_input` —— 选牌比点的完成点要求「收齐后按实际牌值判出口」，
#: 而这类判定图的 basis 就是 `locked_input`。它的值来自 `MatchRuntime` 物化的
#: 已封口选牌桶（`selected:{玩家}:{字段}`）加上本局区域/卡牌值，
#: 仍然是「调用方给的 values」，不凭空取局内快照 —— 与本模块的纪律一致。
SUPPORTED_BASIS = frozenset({"committed_state", "locked_input"})

#: 结果 kind 的固定集合（`not_configured`/`unsupported` 是本片新增，其余沿用 exit_eval）。
_RESULT_KINDS = frozenset({
    "candidate", "hold", "conflict", "error", "not_configured", "unsupported",
})


def _blank(kind: str, reason: str = "", **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": kind not in {"error", "not_configured", "unsupported"},
        "kind": kind,
        "reason": reason,
        "exitId": "",
        "target": "",
        "diagnostics": [],
    }
    payload.update(extra)
    return payload


def preview_event_condition(
    compiled: Any,
    event_id: str,
    values: Mapping[str, Mapping[str, Any]] | None,
    *, locked_values: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """按**测试值**预览一条事件的条件判定。

    `values` 形状：`{对象ID: {字段: 值}}`。**只用于预览**，不是局内快照。
    """
    index = getattr(compiled, "eventIndex", None) or {}
    if not isinstance(index, Mapping):
        return _blank("error", "编译产物没有事件索引")
    if not isinstance(event_id, str) or event_id == "":
        return _blank("error", "需要选择事件")
    event = index.get(event_id)
    if not isinstance(event, Mapping):
        return _blank("error", f"编译产物里没有事件 {event_id}")

    condition = event.get("condition")
    if not isinstance(condition, Mapping):
        return _blank("not_configured", f"事件 {event_id} 还没有配置条件")
    payload = condition.get("graph")
    if not isinstance(payload, Mapping):
        return _blank("not_configured", f"事件 {event_id} 还没有配置条件图")

    try:
        graph = expression_model.from_dict(dict(payload))
    except (KeyError, TypeError, ValueError) as failure:
        # **图配置坏值本应由编译阻断**；到这一步说明产物与编译不一致
        return _blank("error", f"条件图无法解析: {failure}")

    # ---- **先限定事件的解释范围**（PLAN 第 3 步）----
    #
    # 事件的资格图可能有多个 flow/state 的出口（复制时只保一个，但手写/旧包可能有多个）。
    # 只让**属于本事件 flowId + binding.state**的出口参与判定 ——
    # 其他 flow/source 的出口**既不参与真值冲突，也不贡献 else 条件**。
    event_flow = event.get("flowId")
    binding = event.get("binding")
    event_source = (binding.get("state")
                    if isinstance(binding, Mapping) else None)
    if not isinstance(event_flow, str) or event_flow == "":
        return _blank("error", f"事件 {event_id} 没有可用的 flowId，无法确定条件范围")
    if not isinstance(event_source, str) or event_source == "":
        return _blank("error", f"事件 {event_id} 没有可用的源状态，无法确定条件范围")

    scoped_exits = tuple(
        one for one in getattr(graph, "exits", ()) or ()
        if str(getattr(one, "flow", "") or "") == event_flow
        and str(getattr(one, "state", "") or "") == event_source
    )
    if not scoped_exits:
        return _blank(
            "error",
            f"事件 {event_id} 的条件图里没有属于 {event_flow}/{event_source} 的出口",
            flowId=event_flow, sourceState=event_source)
    graph = dataclasses.replace(graph, exits=scoped_exits)

    basis = str(getattr(graph, "basis", "") or "")
    if basis not in SUPPORTED_BASIS:
        return _blank(
            "unsupported",
            f"条件基准 {basis or '（未声明）'} 本预览未支持",
            basis=basis)

    if values is None:
        return _blank("error", "预览需要显式测试值（不能凭空取局内快照）")
    if not isinstance(values, Mapping):
        return _blank("error", "测试值必须是对象")

    # **显式复制**成 Snapshot：只认调用方给的，不做任何补值
    snapshot_values: dict[str, dict[str, object]] = {}
    for obj, fields in values.items():
        if not isinstance(obj, str) or not isinstance(fields, Mapping):
            continue
        snapshot_values[obj] = dict(fields)
    snapshot = Snapshot(values=snapshot_values, locked_values=locked_values or {})

    try:
        outcome: ExitOutcome = evaluate_exits(graph, snapshot)
    except KeyError as failure:
        # `Snapshot.read` 在字段缺失时抛 KeyError —— 正是「缺实际读取值」
        return _blank("error", f"缺少读取值: {failure}")
    except Exception as failure:  # noqa: BLE001 - 求值异常一律转成可读诊断
        return _blank("error", f"条件求值失败: {failure}")

    kind = str(getattr(outcome, "kind", "") or "error")
    if kind not in _RESULT_KINDS:
        kind = "error"
    candidate = getattr(outcome, "candidate", None)
    exit_id = str(getattr(candidate, "exit_id", "") or "") if candidate else ""
    target = str(getattr(candidate, "target", "") or "") if candidate else ""
    diagnostics = [str(one) for one in (getattr(outcome, "diagnostics", ()) or ())]
    conflicted = [str(one) for one in (getattr(outcome, "conflicted", ()) or ())]

    return {
        "ok": kind in {"candidate", "hold", "conflict"},
        "kind": kind,
        "reason": "",
        "exitId": exit_id,
        "target": target,
        "basis": basis,
        "diagnostics": diagnostics,
        "conflicted": conflicted,
        # **明确告知：这是预览，不是执行**
        "preview": True,
    }

def region_condition_values(state: Any) -> dict[str, dict[str, object]]:
    """把**真实对局状态**里的区域值取成条件求值用的形状。

    R190-81①：**只覆盖 `members` / `balances` / `stocks` 三个已存在的区域字段**。

    - `members` → `list(region.members)`（顺序照运行值，不排序）；
    - `balances` / `stocks` → **`dict(...)` 的深复制**，
      **不压成总数、不任取一个值、不创造 `balances.gold` 路径**；
    - 不读作者 `definitions`/`init`，**运行值就是运行值**。

    返回 `{regionId: {...}}`；整个结果也是新对象，改它不会反写 `state`。
    """
    regions = getattr(state, "regions", None) or {}
    values: dict[str, dict[str, object]] = {}
    if not isinstance(regions, Mapping):
        return values
    for region_id, region in regions.items():
        if not isinstance(region_id, str):
            continue
        values[region_id] = {
            "members": list(getattr(region, "members", ()) or ()),
            "balances": dict(getattr(region, "balances", {}) or {}),
            "stocks": dict(getattr(region, "stocks", {}) or {}),
        }
    return values


def runtime_condition_values(state: Any,
                             card_index: Any = None) -> dict[str, dict[str, object]]:
    """**本局已提交的判定值**：区域值 + **卡牌实例值**，合成一张快照。

    **R225/89**：这是「普通试玩」与「真执行」共用的**唯一取值入口** ——
    517 只在预览里合并了卡牌值，`advance_by_config` 那条真执行路径还没有统一入口。

    - 区域部分来自 `region_condition_values`（成员/余额/库存）；
    - 卡牌部分来自 `state.cardValues`（建局时从产物**独立拷贝**的本局值）；
    - **同名时区域值优先**（区域是既有通路，卡牌 id 不会与区域 id 撞）；
    - **只读本局状态，不读编译产物** —— 作者看到的就是本局已提交的值。
    """
    values = region_condition_values(state)
    card_values = getattr(state, "cardValues", None)
    if not isinstance(card_values, Mapping):
        return values
    for card_id, fields in card_values.items():
        if not isinstance(fields, Mapping):
            continue
        bucket = values.get(str(card_id))
        if bucket is None:
            values[str(card_id)] = {str(name): value
                                    for name, value in fields.items()}
        else:
            for name, value in fields.items():
                bucket.setdefault(str(name), value)

    # **R287 / C 252 工单 §2**：「接 `MatchRuntime` 与 `event_condition` 对应规则读值后
    # 再验实际玩法」。**派生字段不落库**（`cardValues` 只有实例值 + `fixed` 值），
    # 所以上面那份快照里**没有派生字段** —— 真实玩法的事件条件读它会缺键。
    # 这里在**调用方明确传了 `card_index`** 时，把派生字段按 `card_field` 求值补进去。
    # **不传 `card_index` 时行为完全不变**（既有 1569 条运行时测试不受影响）。
    if card_index is None:
        return values
    definitions = (card_index.get("definitions")
                   if isinstance(card_index, Mapping) else None)
    if not isinstance(definitions, Mapping):
        return values
    # 惰性导入：`init` 会牵进 `host_runtime`，模块级导入容易成环。
    from rules_v1.runtime.init import card_field
    for card_id, fields in card_values.items():
        if not isinstance(fields, Mapping):
            continue
        bucket = values.get(str(card_id))
        if not isinstance(bucket, dict):
            continue
        for name in _derived_field_names(card_id, definitions):
            if name in bucket:
                continue
            try:
                bucket[name] = card_field(state, str(card_id), name,
                                          definitions,
                                          card_index=card_index)
            except Exception:
                # 求值不了就不塞（保持"缺键"的既有语义），不静默塞个错值。
                continue
    return values


def _derived_field_names(card_id: str,
                         definitions: Mapping[str, object]) -> list[str]:
    """这张牌**自己定义**里所有 `source == "derived"` 的字段名。"""
    names: list[str] = []
    for _def_id, fields in definitions.items():
        if not isinstance(fields, Mapping):
            continue
        # 只有"这张牌的定义"才看：靠 `card_field` 自己判归属，这里全收集、
        # 由 `card_field` 决定该字段是否属于本牌（不属于会抛 KeyError → 跳过）。
        for fname, decl in fields.items():
            if (isinstance(decl, Mapping)
                    and str(decl.get("source") or "") == "derived"):
                if str(fname) not in names:
                    names.append(str(fname))
    return names


def _event_graph(compiled: Any, event_id: str) -> Any:
    """取事件的**已编译条件图**（ExpressionGraph）；取不到给 None。

    只做解析，不做判定 —— 判定仍由 preview_event_condition 唯一负责。
    """
    index = getattr(compiled, "eventIndex", None)
    if not isinstance(index, Mapping):
        return None
    event = index.get(event_id)
    if not isinstance(event, Mapping):
        return None
    condition = event.get("condition")
    if not isinstance(condition, Mapping):
        return None
    payload = condition.get("graph")
    if not isinstance(payload, Mapping):
        return None
    try:
        return expression_model.from_dict(dict(payload))
    except (KeyError, TypeError, ValueError):
        return None


def preview_runtime_event_condition(runtime: Any, event_id: str) -> dict[str, Any]:
    """按**当前实际调试局**预览一条事件的条件判定（只读）。

    R190-81①：与 `preview_event_condition` 的差别只有**值的来源** ——
    这里用会话 `runtime.state` 的真实区域值，而不是客户端给的测试值。

    **不做的事**：不重新编译、不建/换会话、不执行事件、不写 revision/队列/active/
    断点/trace/支付/结果，也不改 `runtime`。
    """
    if not isinstance(event_id, str) or event_id == "":
        return _blank("error", "需要选择事件")
    compiled = getattr(runtime, "compiled", None)
    if compiled is None:
        return _blank("error", "这次会话没有可用的编译产物")
    state = getattr(runtime, "state", None)
    if state is None:
        return _blank("error", "这次会话没有可用的对局状态")

    # **同一次同步调用里捕获**提交版本与流程寿命（不在下面重新读）
    revision = getattr(runtime, "revision", None)
    flow_states = dict(getattr(runtime, "flow_states", None) or {})
    flow_instances = dict(getattr(runtime, "flow_instance_ids", None) or {})

    # **R225/89**：走**统一取值入口**（区域值 + 本局卡牌值），
    # 与真执行路径 `MatchRuntime.condition_values()` 同一份来源。
    # **R287 / C 252 §2**：把产物里的 `cardIndex` 传下去 ——
    # 派生字段不落库，只有传了它才能把派生字段补进这份快照，
    # 否则真实玩法的事件条件读派生字段会缺键。
    values = runtime_condition_values(
        state, card_index=getattr(compiled, "cardIndex", None))
    # **89**：`locked_input` 的判定要读**已封口**的那张牌，而它的值由
    # `MatchRuntime._values_for_evaluation` 物化到 `selected:{玩家}:{字段}` 键下。
    # 不接这一步，`readFrom: {selectedCardOf, inputField}` 的节点会报
    # 「field not readable」，选牌比点的完成点就走不到出口。
    #
    # 只在**有绑定且已封印**时才补 —— 其它情况走原值，行为不变。
    augment = getattr(runtime, "_values_for_evaluation", None)
    if callable(augment):
        try:
            graph_for_augment = _event_graph(compiled, event_id)
            if graph_for_augment is not None:
                values = augment(graph_for_augment, values, str(
                    (dict(getattr(runtime, "input_binding", None) or {})
                     .get("flowId") or "")))
        except Exception:                      # noqa: BLE001
            # 补充失败**不吞**成"没有选牌"：就此保持原值，由下游按缺读取值
            # 给出具名诊断（那是可核对的失败，不是我猜一个值填进去）。
            values = runtime_condition_values(
                state, card_index=getattr(compiled, "cardIndex", None))
    event = (compiled.eventIndex or {}).get(event_id) or {}
    locked = getattr(runtime, "locked_snapshot", None)
    outcome = preview_event_condition(
        compiled, event_id, values,
        locked_values=locked(event.get("flowId")) if callable(locked) else {})
    # **深复制** outcome，避免调用方改到内部结构
    body = dict(outcome)
    body["diagnostics"] = list(outcome.get("diagnostics") or ())
    body["conflicted"] = list(outcome.get("conflicted") or ())

    return {
        "ok": bool(body.get("ok")),
        "eventId": event_id,
        "source": "runtime_committed",
        "revision": revision,
        "flowStates": flow_states,
        "flowInstances": flow_instances,
        "outcome": body,
    }
