"""运行驱动：编译后真实执行 `MatchRuntime`，回传流程去向。

这是 R30-05 第 4 条要求的「实际 MatchRuntime 执行」：页面配置 → 编译 → 运行 →
观察流程去向是否随配置改变。**不在 JS 或驱动里模拟判定**，全部走产品入口。

请求：
    {"package": {...}, "values": {...}, "flowId": "main"}

输出：
    {"ok": true, "compile": {...}, "run": {"before": "s1", "after": "s2",
     "exits": [...], "batch": {...}}}
"""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from typing import Any, Mapping

from rules_v1.compiler import compile_package
from rules_v1.domain.errors import BusinessFailure
from rules_v1.domain.match import create_region, insert_unplaced
from rules_v1.model.instance import MatchState
from rules_v1.model.representations import AuthorPackage, Definition
from rules_v1.runtime.input_request import InputRequest
from rules_v1.runtime.match_runtime import InvocationRequest, MatchRuntime


class ExplicitNull:
    """**原始输入层**的「显式 `null`」标记。

    `AuthorPackage.autoChainStepLimit` 的 `None` 表示**缺键**（省略 → 编译补
    1000）。而 JSON 里**显式写 `null`** 是另一个意思：契约要求它**按字段报错**。
    两者在 Python 里都会变成 `None`，所以在这一层就用哨兵把区别保下来，
    交给 `_check_auto_chain_budget` 去诊断。
    """

    __slots__ = ()

    def __repr__(self) -> str:                       # 诊断里读得懂
        return "显式 null"

    def __bool__(self) -> bool:
        return False


#: 单例：显式 `null` 的唯一标记。
EXPLICIT_NULL = ExplicitNull()


def build_package(payload: dict[str, Any]) -> AuthorPackage:
    known = {field: payload[field] for field in (
        "schemaVersion", "semanticVersion", "packageId", "revision",
        "metadata", "flows", "events", "invocations",
        "queries", "patterns", "assets", "presentation", "initialSetup",
        "resultViews",
        # **87 / 0.2.11**：自动步数上限。这是**白名单**，
        # 之前漏掉会让作者的预算被**静默丢弃**（编译永远拿到缺省 1000）。
        "autoChainStepLimit", "actionExpansion") if field in payload}
    # **87**：显式 `null` ≠ 缺键。缺键保持不传（走编译缺省），
    # 显式 `null` 换成哨兵，让编译阶段**按字段报错**。
    if "autoChainStepLimit" in payload and payload["autoChainStepLimit"] is None:
        known["autoChainStepLimit"] = EXPLICIT_NULL
    raw = payload.get("definitions")
    if raw:
        known["definitions"] = tuple(
            Definition(**item) if isinstance(item, dict) else item for item in raw)
    return AuthorPackage(**known)


def describe_compiled(compiled: Any) -> dict[str, Any]:
    """编译产物摘要：页面据此展示流程与出口，并作为「配置进了产物」的证据。"""
    expressions = []
    for entry in getattr(compiled, "expressions", None) or []:
        graph = entry.get("graph") if isinstance(entry, dict) else None
        exits = (graph or {}).get("exits") or []
        expressions.append({
            "id": entry.get("id") if isinstance(entry, dict) else None,
            "exits": [
                {"id": item.get("id"), "flow": item.get("flow"),
                 "state": item.get("state"), "target": item.get("target")}
                for item in exits
            ],
        })
    return {
        "semanticVersion": getattr(compiled, "semanticVersion", None),
        "authorDigest": getattr(compiled, "authorDigest", None),
        "flows": {flow_id: (entry or {}).get("states")
                  for flow_id, entry in (getattr(compiled, "flowIndex", None) or {}).items()},
        "expressions": expressions,
        "methodBindingCount": len(getattr(compiled, "methodBindings", ()) or ()),
        # 89：本局**初始牌值**（建局时 `initialize_card_values` 用的就是这份初值）。
        # 页面要用它显示"两张牌各自落在哪张地图"，所以这里必须带出来——
        # 只报"编译成功"看不出牌的位置。
        "cardIndex": getattr(compiled, "cardIndex", None),
        "materialIndex": getattr(compiled, "materialIndex", None),
    }


def _card_values_summary(state: Any) -> dict[str, dict[str, Any]]:
    """本局牌值摘要：`{牌 id: {字段: 值}}`，值尽量压成 JSON 可读形态。

    位置是 `LocationRef(mapRef=ObjectRef(...), locationId=...)`，这里压成
    `{"mapId": 地图实例 id, "locationId": 地点}`，页面才能直接显示 `boardA/port`；
    其它本局身份对象压成 `{"kind","instanceId","matchId"}`。
    """
    summary: dict[str, dict[str, Any]] = {}
    values = getattr(state, "cardValues", None) or {}
    for card_id, fields in values.items():
        if not isinstance(fields, Mapping):
            continue
        bucket: dict[str, Any] = {}
        for name, value in fields.items():
            bucket[str(name)] = _readable_value(value)
        summary[str(card_id)] = bucket
    return summary


def _readable_value(value: Any) -> Any:
    """把运行端的值对象压成 JSON 可读形态（不改语义，只换表示）。"""
    location_id = getattr(value, "locationId", None)
    map_ref = getattr(value, "mapRef", None)
    if location_id is not None and map_ref is not None:
        return {"mapId": getattr(map_ref, "instanceId", None),
                "locationId": location_id}
    instance_id = getattr(value, "instanceId", None)
    if instance_id is not None:
        return {"kind": getattr(value, "kind", None),
                "instanceId": instance_id,
                "matchId": getattr(value, "matchId", None)}
    if isinstance(value, (list, tuple)):
        return [_readable_value(one) for one in value]
    return value


def _step_summary(batch: Any) -> dict[str, Any]:
    """一步的摘要（与运行时同一套字段名）。"""
    outcome = getattr(batch, "outcome", None)
    return {
        "kind": getattr(batch, "kind", None),
        "exitId": getattr(batch, "exit_id", None),
        "selected": list(getattr(batch, "selected", ()) or ()),
        "outcomeKind": getattr(outcome, "kind", None),
        "conflicted": list(getattr(outcome, "conflicted", ()) or ()),
        "diagnostics": [str(item) for item in (getattr(outcome, "diagnostics", ()) or ())],
    }


def stop_reason(path: list[dict[str, Any]]) -> str:
    """把最后一步翻译成可分辨的停止原因。"""
    if not path:
        return "no steps"
    last = path[-1]
    kind = last.get("kind")
    if kind == "awarded":
        return "settled"
    if kind == "held":
        return "held: no exit condition holds"
    if kind == "paused":
        if last.get("conflicted"):
            return "paused: conflicting exits"
        if last.get("diagnostics"):
            return "paused: evaluation error"
        return "paused"
    return f"unknown: {kind}"


def _card_index_of(compiled: Any) -> dict[str, Any] | None:
    """取编译产物的 `cardIndex`（没有就 `None`）。

    **R230**：建局时交给 `initialize_match`，于是桌面（区域）、摆放与牌值
    一次性从作者的 `definitions`/`initialSetup` 建出来 ——
    这正是 C 230 报的「普通试玩仍为空桌」要补的那一步。
    """
    index = getattr(compiled, "cardIndex", None)
    if not isinstance(index, Mapping):
        return None
    return dict(index)


def _material_index_of(compiled: Any) -> dict[str, Any] | None:
    """取编译产物的 `materialIndex`（0.2.9 才有；旧版本没有就 `None`）。

    建局时交给 `initialize_match`，它据此把作者写的位置地址解析成**本局**
    的 `LocationRef`。旧版本传 `None`，既有行为不变。
    """
    index = getattr(compiled, "materialIndex", None)
    if not isinstance(index, Mapping):
        return None
    return dict(index)


def apply_setup(state: MatchState, setup: dict, package,
                card_index: "Mapping[str, Any] | None" = None) -> tuple[MatchState, list[str]]:
    """按请求里的 `setup` 初始化真实对象，**不绕过作者定义与容量**。

    round40 QA-EC06-03④：原实现用 `region.get("capacity") or len(members)` 兜底，
    于是 capacity=0 也能塞进三个成员、不存在的 definitionId 也能建区——
    **初始化比作者包宽松**。这里改为：

    - 区域必须在作者包里定义过（`definitions` 里有 `kind="region"` 且 id 相同）；
    - 容量以**定义**为准（`definition.body.capacities`），调用方不能放宽；
    - 成员必须在作者包里定义为非区域对象。

    形状（最小）：
        {"regions": [{"id": "table", "members": ["a", "b", "c"]}]}
    """
    problems: list[str] = []
    # 请求可以调整玩家顺序，但开局关系中的玩家必须仍在本局。
    if state.seats or state.owners or state.controllers:
        referenced = set(state.seats)
        referenced.update(owner for owner in state.owners.values() if owner is not None)
        for group in state.controllers.values():
            referenced.update(group)
        missing = sorted(player for player in referenced if player not in state.players)
        if missing:
            return state, ["initialSetup.tableSetup 中的玩家未参加本局：" + "、".join(missing)]
    defined_regions: dict[str, object] = {}
    defined_members: set[str] = set()
    # **R234 / CARDREF01**：牌**模板**（`kind:"material"` 且带 `cardAttributes`）**不是**
    # 可摆对象 —— 能摆的是**实例**（`cardIndex.instances` 的键）。C 234 实测：
    #   - `left 再放 table` → 报「成员 ['left'] 未在作者包中定义（已定义对象：['playingCard']）」
    #   - `playingCard 模板进空 pile` → **被接受**（模板反被当成可摆对象）
    # 两个方向都错，根因是这里只按 `definitions` 建集合。
    card_templates: set[str] = set()
    for definition in getattr(package, "definitions", ()) or ():
        kind = getattr(definition, "kind", None)
        identifier = getattr(definition, "id", None)
        if not identifier:
            continue
        if kind == "region":
            defined_regions[identifier] = definition
        elif kind == "player":
            continue
        else:
            body = getattr(definition, "body", None) or {}
            if isinstance(body, Mapping) and "cardAttributes" in body:
                # 牌模板：**不进**可摆集合，另记一份以便给出可读的拒绝理由
                card_templates.add(identifier)
            else:
                defined_members.add(identifier)
    # 牌的**实例**才是可摆对象
    instances = (card_index or {}).get("instances") or {}
    if isinstance(instances, Mapping):
        for instance_id in instances:
            defined_members.add(str(instance_id))

    for region in setup.get("regions") or []:
        region_id = region.get("id")
        if not region_id:
            problems.append("setup region needs id")
            continue
        if region_id not in defined_regions:
            problems.append(
                f"region {region_id!r} 未在作者包中定义"
                f"（已定义区域：{sorted(defined_regions)}）")
            continue
        definition = defined_regions[region_id]
        capacities, capacity_problems = _defined_capacities(definition)
        if capacity_problems:
            problems.extend(capacity_problems)
            continue
        members = [str(one) for one in (region.get("members") or [])]
        unknown = [one for one in members if one not in defined_members]
        if unknown:
            # **R234**：如果写的其实是**牌模板**，要**明确说清**为什么不行 ——
            # 否则作者看到"未在作者包中定义（已定义对象：['playingCard']）"只会困惑：
            # 它明明在定义里。
            templates = [one for one in unknown if one in card_templates]
            hint = ""
            if templates:
                hint = (f"；{templates} 是**牌模板**（cardAttributes），"
                        f"能摆的是**开局声明的实例**（{sorted(instances)}）")
            problems.append(
                f"成员 {unknown} 未在作者包中定义（可摆对象：{sorted(defined_members)}"
                f"{hint}）")
            continue
        # 容量以定义为准：定义没写就不限，写了就必须装得下
        capacity = capacities.get("members") if capacities else None
        if capacity is not None and len(members) > capacity:
            problems.append(
                f"区域 {region_id} 容量 {capacity} 装不下 {len(members)} 个成员")
            continue
        # **R229/89**：C 要求「对旧请求的额外设置**区分已有区域、已摆成员和真正新增
        # 对象**，同一成员一次，冲突给出原区域与目标」。
        #
        # 原来这里对**已存在**的区域直接 `create_region` → 抛 `BUSINESS-001:
        # region table already exists`。于是"先用 `initialize_match` 建出桌面、
        # 再 `apply_setup` 补额外设置"这条正确路径反而失败。
        if region_id in state.regions:
            # 已建区域：**不重建**，只把成员补进去（容量仍按定义核）。
            # **R230**：C 报「旧作者请求的**区域有序标志**在 533 中丢失」——
            # 我 533 在这里直接 `continue`，请求里的 `ordered` 完全没应用。
            # **R231**：C 又报「**旧请求省略排序仍从有序变为无序**」——
            # 根因：`create_region` 的 `ordered` 默认是 **False**，
            # 而 `apply_setup` 一直传 `bool(region.get("ordered", True))`（默认 **True**）。
            # 旧路径建出的区域是"有序"；新路径经 `initialize_match` 建出来是"无序"。
            # 所以这里**省略时也要显式设成 True**，与旧语义一致。
            existing_region = state.regions[region_id]
            ordered_flag = bool(region.get("ordered", True))
            if existing_region.ordered is not ordered_flag:
                state = state.with_region(
                    replace(existing_region, ordered=ordered_flag))
            for member in members:
                existing = state.placements.get(member)
                if existing is not None and existing.region_id is not None:
                    # 同一成员只能摆一次；冲突时**给出原区域与目标**
                    if existing.region_id == region_id:
                        continue                    # 已在这个区域：幂等
                    problems.append(
                        f"成员 {member} 已在区域 {existing.region_id}，"
                        f"不能再摆到 {region_id}")
                    continue
                try:
                    state = insert_unplaced(state, member, region_id,
                                            facing=region.get("facing", "face_up"))
                except Exception as error:               # noqa: BLE001
                    problems.append(f"insert {member} -> {region_id}: {error}")
            continue
        try:
            state = create_region(state, region_id, "region",
                                  capacities=dict(capacities or {}),
                                  ordered=bool(region.get("ordered", True)))
        except Exception as error:                       # noqa: BLE001
            problems.append(f"create_region({region_id}): {error}")
            continue
        for member in members:
            # **R231**：C 要求「同一成员一次，**冲突给出原区域与目标**」。
            # 新建区域这条分支原来直接 `insert_unplaced`，抛的是
            # 「member a already has a region」—— **没说是哪个区域**，作者定位不到。
            existing_placement = state.placements.get(member)
            if existing_placement is not None \
                    and existing_placement.region_id is not None:
                if existing_placement.region_id == region_id:
                    continue                        # 已在这个区域：幂等
                problems.append(
                    f"成员 {member} 已在区域 {existing_placement.region_id}，"
                    f"不能再摆到 {region_id}")
                continue
            try:
                state = insert_unplaced(state, member, region_id,
                                        facing=region.get("facing", "face_up"))
            except Exception as error:                   # noqa: BLE001
                problems.append(f"insert {member} -> {region_id}: {error}")
    if any(key in (getattr(package, "initialSetup", None) or {}) for key in ("matchOptions", "attachedCapacity")):
        from rules_v1.domain.match_options import validate_match_options_state
        try:
            validate_match_options_state(state)
        except BusinessFailure as error:
            problems.append(str(error))
    return state, problems


def _defined_capacities(definition) -> tuple[dict[str, int] | None, list[str]]:
    """从区域定义取容量。

    返回 `(容量表, 诊断)`：**只有真正没写**才返回 `None`（表示不限）。

    R41-02③：原实现用 `isinstance(value, int)` 过滤，于是把
    `capacities.members` 写成本文 `"0"` 的作者定义**静默丢掉该项**，
    容量变成不限、三个成员照样装进去。**非法值不能当成没写**——
    作者以为自己限了 0，实际是无限。
    """
    body = getattr(definition, "body", None)
    if not isinstance(body, dict):
        return None, []
    if "capacities" not in body:
        return None, []
    raw = body["capacities"]
    region_id = getattr(definition, "id", "?")
    if not isinstance(raw, dict):
        return None, [f"区域 {region_id} 的 capacities 必须是对象，"
                      f"实际 {type(raw).__name__}"]
    capacities: dict[str, int] = {}
    problems: list[str] = []
    for key, value in raw.items():
        if isinstance(value, bool) or not isinstance(value, int):
            problems.append(
                f"区域 {region_id} 的容量 {key} 必须是整数，"
                f"实际 {value!r}（{type(value).__name__}）")
            continue
        if value < 0:
            problems.append(f"区域 {region_id} 的容量 {key} 不能为负：{value}")
            continue
        capacities[str(key)] = value
    return capacities, problems


def run_invocations(runtime: "MatchRuntime", invocations: list[str],
                    flow_id: str, state_name: str | None) -> list[dict]:
    """按顺序提交调用，逐条记录**真实效果**。

    这一步是作者闭环的最后一跳：编译通过不等于能跑，
    需要真的 `submit_invocation` 并看到状态变化。
    """
    results: list[dict] = []
    if state_name:
        runtime.enter_state(flow_id, state_name)
    for spec_id in invocations:
        request = InvocationRequest(
            requestId=f"ui:{spec_id}",
            matchId=runtime.state.match_id,
            stateInstance=runtime.state_instance,
            invocationSpecId=spec_id,
            batchId="ui-batch",
            inputVersion=runtime.revision,
            viewGeneration=runtime.revision,
            params={},
        )
        receipt = runtime.submit_invocation(request)
        results.append({
            "invocationSpecId": spec_id,
            "status": getattr(receipt, "status", ""),
            "reason": getattr(receipt, "publicReason", "") or "",
            "revision": runtime.revision,
        })
    return results


def region_summary(state: MatchState) -> dict:
    """把区域成员按实际顺序导出，供页面显示真实效果。"""
    placements = {
        member_id: {
            "region": getattr(placement, "region_id", None),
            "facing": getattr(placement, "facing", None),
        }
        for member_id, placement in (state.placements or {}).items()
    }
    return {
        "regions": {
            region_id: {
                "members": list(region.members),
                "balances": dict(getattr(region, "balances", {}) or {}),
            }
            for region_id, region in (state.regions or {}).items()
        },
        # FACE 改的是**朝向**：只导出成员名看不到真实效果
        "placements": placements,
    }


def serialize_diagnostic(diagnostic: Any) -> dict[str, Any]:
    """把一条 Diagnostic 序列化成页面可用的形状（保留来源）。

    `severity` 与 `source` 是页面定位问题所需的信息，不能只传 code/message。
    **不去解析 message 猜位置**：位置只认 `source`。`fieldPath` / `nodePath`
    缺失时保留 None，不用空串冒充"没有位置"。
    """
    source = getattr(diagnostic, "source", None)
    if source is None:
        serialized_source = None
    else:
        definition_id = getattr(source, "definitionId", "")
        serialized_source = {
            "definitionId": "" if definition_id is None else definition_id,
            "fieldPath": getattr(source, "fieldPath", None),
            "nodePath": getattr(source, "nodePath", None),
        }
    return {
        "code": getattr(diagnostic, "code", ""),
        "message": getattr(diagnostic, "message", str(diagnostic)),
        "severity": getattr(diagnostic, "severity", ""),
        "source": serialized_source,
    }


def main() -> int:
    try:
        request = json.loads(sys.stdin.read())
    except json.JSONDecodeError as error:
        print(json.dumps({"ok": False, "stage": "parse", "error": str(error)}))
        return 0

    try:
        package = build_package(request.get("package") or {})
    except TypeError as error:
        print(json.dumps({"ok": False, "stage": "package", "error": str(error)}))
        return 0

    try:
        compiled, diagnostics = compile_package(
            package, request.get("methodCatalog") or {},
            request.get("capabilityProfile") or {})
    except Exception as error:
        print(json.dumps({"ok": False, "stage": "compile",
                          "error": f"{type(error).__name__}: {error}"}))
        return 0

    if diagnostics or compiled is None:
        print(json.dumps({
            "ok": True,
            "compile": {
                "diagnostics": [serialize_diagnostic(d) for d in diagnostics],
                "compiled": None},
            "run": None,
        }, ensure_ascii=False))
        return 0

    flow_id = request.get("flowId") or next(iter(compiled.flowIndex or {}), "main")

    # ---- R76-03：本次请求所选身份与调用组合的一致性（setup 之前） ----
    # 页面必须明确发送 flowId；这里只拦**显式**给出的错误身份，
    # 保持已有省略 flowId 的调用方兼容（上方 or 默认仍在）。
    def _identity_problems() -> list[str]:
        problems: list[str] = []
        declared = dict(getattr(compiled, "flowIndex", None) or {})
        explicit_flow = request.get("flowId")
        if explicit_flow is not None:
            # R143：**按原字符串**判归属，不 strip。
            # 显式传 `" main "` 时 `flow_id`（上面 L311）保留的是原文，
            # 而 `declared` 的键也是原 id；先 strip 再去查会把合法身份剥成不存在的名字。
            # 只有**真正的空串**才算空（`" main "` 是作者的合法身份，不能替它判空）。
            wanted = str(explicit_flow)
            if wanted == "":
                problems.append("flowId must not be empty")
            elif wanted not in declared:
                problems.append(f"unknown flow '{wanted}'")
        if problems:
            return problems
        # 显式 state 必须属于该 flow
        # flowIndex 的值是 dict（含 states），不是裸的 states 列表
        explicit_state = request.get("state")
        if explicit_state is not None:
            entry = declared.get(flow_id) or {}
            states = (entry.get("states") if isinstance(entry, dict)
                      else getattr(entry, "states", None)) or []
            if str(explicit_state) not in {str(s) for s in states}:
                problems.append(
                    f"state '{explicit_state}' is not declared in flow '{flow_id}'")
        # 调用归属必须与已解析 flow 一致
        invoked = request.get("invoke") or []
        if invoked:
            bindings = list(getattr(compiled, "methodBindings", ()) or ())

            def _field(item, name):
                """methodBindings 的元素可能是 dict 也可能是对象。"""
                if isinstance(item, dict):
                    return item.get(name)
                return getattr(item, name, None)

            for spec_id in invoked:
                match = next(
                    (b for b in bindings
                     if _field(b, "specId") == spec_id
                     or _field(b, "id") == spec_id
                     or _field(b, "invocationId") == spec_id),
                    None)
                if match is None:
                    # 编译期已判定的未知调用不在这里重复；跳过以免改变旧行为
                    continue
                bound_flow = _field(match, "flowId")
                if bound_flow is not None and str(bound_flow) != str(flow_id):
                    problems.append(
                        f"invocation '{spec_id}' belongs to flow '{bound_flow}',"
                        f" not '{flow_id}'")
        return problems

    identity_problems = _identity_problems()
    if identity_problems:
        print(json.dumps({
            "ok": False, "stage": "run",
            "error": "; ".join(identity_problems)}, ensure_ascii=False))
        return 0

    try:
        # 回合模式需要 players；单次模式不需要，但一次性给上更一致。
        # **R230/89**：C 230 报「**普通试玩仍为空桌**」—— 根因与 533 在会话侧
        # 修掉的那条一样：这里**先造空 `MatchState` 再 `apply_setup`**，
        # 而 `apply_setup` 只认请求里显式给的对象，**不会**从
        # `initialSetup.definitions/placements` 建桌面。
        #
        # 所以先用 `initialize_match` 建基（区域 + 摆放 + 牌值），
        # `apply_setup` 随后只补请求里的额外设置。
        # **建局失败就整体失败，不留下半成品**（与 533 同一条纪律）。
        from rules_v1.runtime.init import initialize_match
        try:
            initialized = initialize_match(
                package, match_id="ui-run",
                match_parameters=(request.get("setup") or {}).get("matchParameters"),
                card_index=_card_index_of(compiled),
                material_index=_material_index_of(compiled))
        except BusinessFailure as failure:
            print(json.dumps({
                "ok": False, "stage": "setup",
                "error": str(failure)}, ensure_ascii=False))
            return 0
        # **R234 / CARDREAD01**：玩家优先级 **请求 > 文件 > 旧默认**。
        # 原来这里直接 `tuple(request.get("players") or ("p1","p2"))` ——
        # 于是**文件里声明了 red/blue、请求没给玩家时，普通试玩仍是 p1/p2**，
        # 与作者会话（red/blue）不一致（C 234 的 `players_agree: false`）。
        _requested = tuple(request.get("players") or ())
        _from_file = tuple(initialized.state.players or ())
        if initialized.state.player_count is not None:
            _players = _requested if "players" in request else _from_file
        else:
            _players = _requested or _from_file or ("p1", "p2")
        start_config = (package.initialSetup or {}).get("flowStart")
        state = replace(initialized.state, lifecycle="active" if start_config else "running",
                        players=_players)
        # R38-04：按请求初始化真实对象（已有区域不重建，见 `apply_setup`）。
        setup = request.get("setup") or {}
        state, setup_problems = apply_setup(
            state, setup, package, card_index=_card_index_of(compiled))
        if setup_problems:
            print(json.dumps({
                "ok": False, "stage": "setup",
                "error": "; ".join(setup_problems)}, ensure_ascii=False))
            return 0
        runtime = MatchRuntime(state=state, compiled=compiled, flow_start=start_config)
        if start_config:
            progress = runtime.start_flow(request.get("requestId") or "ui-start")
            if not runtime.can_accept_flow_input(flow_id, request.get("playerId")):
                print(json.dumps({"ok": False, "stage": "flowStart", "flowStart": progress.as_dict(),
                                  "error": progress.diagnostic or "当前流程尚未向该玩家开放输入"},
                                 ensure_ascii=False))
                return 0
        # R166-65①：**运行开始之前**的真实快照（初始化已完成、任何分支都还没执行）。
        # `region_summary` 已经复制 members/balances/placements，后续执行不会别名改到它。
        before_regions = region_summary(runtime.state)
        before = runtime.flow_states.get(flow_id)
        # R35-02：`changed` 必须比**实际流程实例**，不能比状态定义名。
        # 单次 `s1 → s1` 自循环（预算 3）真的走了三步、换到 main#4，
        # 但状态名没变，旧写法一律报 changed=false，把「走了」说成「没走」。
        before_instance = runtime.flow_instance(flow_id)
        invocation_results: list[dict] = []
        # R33-02：按**字段是否存在**选模式，不看真假值。
        # `turnValues=[]` 是「零回合」，不能因为空就退回单次模式执行另一份 values。
        # R34-03：只在**字段省略**时取默认。显式 `maxSteps=0` 曾被
        # `or 16` 悄悄改成 16，于是「要求 0 步」变成「跑满 16 步」。
        budget_error: list[str] = []

        def _budget(default: int) -> int:
            """取步数上限；**只在字段省略时**用默认。

            显式 0 曾被 `or 16` 悄悄改成 16，于是「要求 0 步」变成「跑满 16 步」。
            非法值记进 `budget_error` 并在执行前统一返回，与 `turnValues`
            拒绝路径保持同一形状（不用 SystemExit，免得被桥包成 stage=python）。
            """
            if "maxSteps" not in request:
                return default
            raw = request["maxSteps"]
            if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
                budget_error.append("maxSteps must be a positive integer")
                return default
            return raw

        # R41-02④：**两种试玩模式互斥**。原先 turnValues 吞 invoke（75 前）
        # 或 invoke 优先、turnValues 被忽略（75 后）——两种都是「静默选一个」。
        # 分支顺序决定行为是不可接受的：调用方应看到诊断，而不是拿到一个
        # 碰巧被执行的结果。要改优先级，先改契约。
        _modes = [name for name in ("invoke", "turnValues", "inputSequence")
                  if name in request]
        if len(_modes) > 1:
            print(json.dumps({
                "ok": False, "stage": "run",
                "error": "试玩模式互斥：" + " 与 ".join(_modes) +
                         " 同时提供时无法判断作者意图"},
                ensure_ascii=False))
            return 0

        # R40-02③：**有 `invoke` 就走方法试玩**，不被多轮条件输入吞掉。
        # 页面默认多值 pc 会同时产生 `turnValues` 与 `invoke`；原先
        # turnValues 分支在前，结果返回 settled、invocations=[]，
        # 方法选择被静默忽略——作者看到的是条件流结果，以为方法没生效。
        if "inputSequence" in request:
            # TASK-14 S3：输入收集序列（单请求演示，见设计 §3.2）。
            sequence = request["inputSequence"]
            if not isinstance(sequence, list):
                print(json.dumps({"ok": False, "stage": "run",
                                  "error": "inputSequence must be an array"}))
                return 0
            total_steps = _budget(16)
            if budget_error:
                print(json.dumps({"ok": False, "stage": "run",
                                  "error": budget_error[0]}))
                return 0

            # R60-02：**保存每一次真实的 RunOutcome**，最后累计 steps。
            # 只取最后一个 outcome 会把前面真实推进的步骤丢掉——
            # 主例「p2 齐后 s1→s2」那一步就会从 path 里消失。
            # R60-02/R61-01：遇到这些停止原因必须**立即停止**处理后续条目，
            # 不能边报错边继续提交——那会让「第 3 条也受理了」看起来像成功。
            fatal_reasons = {"error", "conflict", "budget"}
            outcomes: list[Any] = []
            replies: list[dict] = []
            waiting_at: int | None = None
            sealed_snapshot: dict = {}
            sealed_flag = False
            # **88**：每次封印后事件批执行了什么（页面/CLI 可核对出口来源）
            input_batches: list[dict] = []
            # R62-02：**每个 requestId 首次分配到的轮上下文**（只存上下文，不是另一套回执）。
            # 同 id 重放沿用这里的值，保证重放能命中运行时的首次回执而不是被判成过期轮。
            round_context: dict[str, tuple[str, int | None]] = {}

            # ① 首次触发准备入口：让它自己完成「进入 → bind」。
            #    **不能硬编码 `{}` 与 `1`**（R61-01）：
            #    - 输入态之前若还有需要 values 的普通流程，空 values 会让首次就 error；
            #    - 输入态在多步之后时，`max_steps=1` 会提前预算停下、根本走不到声明态。
            #    所以传**同一份 `request.values`** 与**同一个总预算 `total_steps`**。
            first_outcome = runtime.run_until_held(
                request.get("values") or {}, flow_id, max_steps=total_steps)
            outcomes.append(first_outcome)
            if first_outcome.stop_reason in fatal_reasons:
                # ③ 准备阶段就出错/冲突/预算 → **不再尝试输入**。
                #    原先不管首次结果如何都继续提交，会让「其实没走到声明态」
                #    看起来像「输入被拒」，掩盖真正的失败原因。
                outcome = first_outcome
                turns = ()
                invocation_results = []
                input_replies = []
                input_waiting_at = None
                accumulated_steps = list(getattr(first_outcome, "steps", ()))
                sealed_snapshot = {}
                sealed_flag = False
                # 跳出整个序列分支：用一个标记让下面的 for 不执行
                sequence_blocked = True
            else:
                sequence_blocked = False

            for index, step in enumerate(sequence):
                if sequence_blocked:
                    break
                if not isinstance(step, dict):
                    replies.append({"step": index, "ok": False,
                                    "reason": "step must be an object"})
                    break
                # R60-03：**逐项校验必需上下文，不用 or/None 默认猜测**。
                # 缺什么就报什么（带步骤号与字段名），让作者能直接定位；
                # 拿请求级 flow_id 顶替、把缺 op 当 submit，都会把「配错了」
                # 报成「跑通了」，是最难查的一类。
                missing = [name for name in ("flowId", "stateId", "op", "player")
                           if not isinstance(step.get(name), str)
                           or not step.get(name)]
                if missing:
                    replies.append({
                        "step": index, "ok": False,
                        "reason": "missing required field(s): "
                                  + ", ".join(missing)})
                    break
                step_flow = str(step["flowId"])
                step_state = str(step["stateId"])
                player = str(step["player"])
                op = str(step["op"])
                payload = step.get("payload")
                if not isinstance(payload, dict):
                    replies.append({
                        "step": index, "ok": False,
                        "reason": "missing required field(s): payload"})
                    break
                # R62-02：**op 与绑定校验已移交 `submit_input` 的首次接纳分支**。
                # 原先在这里先拒 op 与绑定，结果是「已完成的同一 requestId 重放」
                # 根本到不了运行时——重放被当成错误，而不是返回首次回执。
                step_request_id = step.get("requestId")
                if not isinstance(step_request_id, str) or not step_request_id:
                    base = request.get("requestId")
                    base = base if isinstance(base, str) and base else "seq"
                    step_request_id = f"{base}#{index}"
                # 是否重放：看运行时是否已有该 id 的首次回执（调用前判断）
                is_replay = step_request_id in runtime.reply_snapshots
                if is_replay:
                    # 沿用**首次记录的**轮上下文；flow/state/op/player/payload 仍用本条内容，
                    # 这样「同 id 换内容/换 op」才会被 digest 查出 conflict。
                    round_id, generation = round_context.get(
                        step_request_id, ("", None))
                else:
                    # 新请求：读**真实**轮上下文，不编造轮
                    if runtime.input_round is None:
                        replies.append({"step": index, "ok": False,
                                        "reason": "no input round bound"})
                        break
                    round_id = (getattr(runtime.input_round, "round_id", "") or "")
                    generation = getattr(
                        runtime.input_round, "view_generation", None)
                    round_context[step_request_id] = (round_id, generation)
                input_request = InputRequest(
                    requestId=step_request_id,
                    matchId=runtime.state.match_id,
                    flowId=step_flow,
                    stateId=step_state,
                    player=player,
                    payload=dict(payload),
                    op=op,
                    roundId=round_id,
                    roundGeneration=generation,
                )
                input_reply = runtime.submit_input(input_request)
                if input_reply.status != "accepted":
                    replies.append({"step": index, "ok": False,
                                    "reason": input_reply.publicReason,
                                    "status": input_reply.status,
                                    "player": player})
                    break
                complete = input_reply.complete
                if is_replay:
                    # **权威重放**：只追加首次回执，不再 seal、不再推进，
                    # 也不按其历史 complete 重写当前 waitingAt。
                    replies.append({"step": index, "ok": True,
                                    "complete": complete,
                                    "waitingAt": waiting_at,
                                    "status": input_reply.status,
                                    "player": player,
                                    "replayed": True})
                    continue
                replies.append({"step": index, "ok": True, "complete": complete,
                                "waitingAt": None if complete else index,
                                "status": input_reply.status,
                                # **88 / C296**：带上**是谁提交的**。
                                # 只给序号的话，页面只能按位置猜"前 N 个人交了" ——
                                # 作者只交乙时会显示成"等乙"，正好说反。
                                "player": player})
                if not complete:
                    waiting_at = index
                    continue
                # ③ 齐则封印并推进一次，让出口真的走
                sealed_now = runtime.seal_input_round()
                # 推进前记下封印值：推进到新态会（正确地）清掉绑定与封印
                sealed_snapshot = dict(sealed_now)
                sealed_flag = True
                # **88**：先走**按图跳转**的事件批。
                #
                # 作者的比点事件（`compare`）出口带 `target`、没有
                # `control.transition`，只能由 `run_event_batch` 执行；
                # `run_until_held` 跑的是队列里的规则事件，看不见它 ——
                # 于是"收齐了但停在 choose"。事件批没有执行任何事项时
                # 再沿原样 `run_until_held`，既有行为不变。
                batch = runtime.run_event_batch(runtime.condition_values())
                batch_executed = list(batch.get("executed") or ())
                stepped = runtime.run_until_held(
                    request.get("values") or {}, step_flow,
                    max_steps=total_steps)
                outcomes.append(stepped)
                input_batches.append({
                    "executed": batch_executed,
                    "selected": list(batch.get("selected") or ()),
                    "failures": list(batch.get("failures") or ()),
                })
                waiting_at = None
                if stepped.stop_reason in fatal_reasons:
                    # R60-02：报错/冲突/预算到此为止，不处理后续条目
                    break

            # R60-02：**删除末尾无条件再推进**。原先这里又跑一次
            # run_until_held，导致 maxSteps=1 实际前进两次、
            # 且最后一次的 outcome 覆盖了真实推进记录。
            outcome = outcomes[-1] if outcomes else None
            turns = ()
            invocation_results = []
            input_replies = replies
            input_waiting_at = waiting_at
            accumulated_steps = [step_item for item in outcomes
                                 for step_item in getattr(item, "steps", ())]
        elif request.get("invoke"):
            # 方法调用试玩（R38-04）：不进事件循环，直接提交指定调用。
            # 这是「编译通过不等于能跑」的最后一跳——真的 submit_invocation。
            turns = ()
            invocation_results = run_invocations(
                runtime, list(request["invoke"]), flow_id,
                request.get("state") or None)
            outcome = None
            input_replies = []
            accumulated_steps = []
            input_waiting_at = None
            sealed_snapshot = {}
            sealed_flag = False
            input_batches = []
        elif "turnValues" in request:
            turn_values = request["turnValues"]
            if not isinstance(turn_values, list):
                print(json.dumps({"ok": False, "stage": "run",
                                  "error": "turnValues must be an array"}))
                return 0
            per_turn = _budget(16)
            if budget_error:
                print(json.dumps({"ok": False, "stage": "run",
                                  "error": budget_error[0]}))
                return 0
            turns = runtime.run_turns(
                turn_values, flow_id, max_steps_per_turn=per_turn)
            outcome = None
            input_replies = []
            input_waiting_at = None
            accumulated_steps = []
            sealed_snapshot = {}
            sealed_flag = False
            input_batches = []
        else:
            turns = ()
            input_replies = []
            input_waiting_at = None
            sealed_snapshot = {}
            sealed_flag = False
            input_batches = []
            accumulated_steps = []
            total_steps = _budget(16)
            if budget_error:
                print(json.dumps({"ok": False, "stage": "run",
                                  "error": budget_error[0]}))
                return 0
            outcome = runtime.run_until_held(
                request.get("values") or {}, flow_id, max_steps=total_steps)
        after = runtime.flow_states.get(flow_id)
        after_instance = runtime.flow_instance(flow_id)

        # **88**：把"当前这一轮每人能选什么牌"算出来给页面。
        # 只在**绑定了选牌轮**时给；没有声明的普通输入轮保持原样（空 dict）。
        card_choices: dict[str, list[str]] = {}
        card_choice_players: list[str] = []
        _round = getattr(runtime, "input_round", None)
        _binding = getattr(runtime, "input_binding", None) or {}
        _declaration = getattr(runtime, "_card_choice_declaration", None)
        _choice = _declaration() if callable(_declaration) else None
        if _round is not None and _choice:
            for _player in (_binding.get("participantRefs") or ()):
                card_choice_players.append(str(_player))
                try:
                    card_choices[str(_player)] = list(
                        runtime.card_choices_for(str(_player)))
                except Exception:                                # noqa: BLE001
                    # 候选查询失败**不该让整次试玩失败**：页面显示"查不到候选"，
                    # 作者仍能看到其他结果；CLI 调试也能继续。
                    card_choices[str(_player)] = []
    except Exception as error:
        print(json.dumps({"ok": False, "stage": "run",
                          "error": f"{type(error).__name__}: {error}"}))
        return 0

    print(json.dumps({
        "ok": True,
        "compile": {
            "diagnostics": [],
            "compiled": describe_compiled(compiled),
        },
        "run": {
            "flowId": flow_id,
            # R38-04：真实效果。`invocations` 是逐条提交结果，
            # `regions` 是提交后的实际成员与余额——页面据此显示"真的变了什么"。
            "invocations": invocation_results,
            "regions": region_summary(runtime.state),
            # R261-3：**本局**牌值（来自本次成功运行的 `runtime.state`，不是编译初值）。
            # 页面要从这里显示"两张牌各自落在哪张地图"；只编译或运行失败时不得冒充本局结果。
            "cardValues": _card_values_summary(runtime.state),
            # R166-65①：**运行前态**（可选字段，历史响应可省略）。
            # `regions` 仍是结束态；`before`/`after` 仍是原流程状态名。
            "beforeRegions": before_regions,
            **({"matchParameters": dict(state.match_parameters)} if state.match_parameters else {}),
            **({"flowStart": progress.as_dict()} if start_config else {}),
            "before": before,
            "after": after,
            "changed": before_instance != after_instance,
            "beforeInstance": before_instance,
            "afterInstance": after_instance,
            # 方法调用模式没有事件循环，用 `invoked` 明确区分于
            # settled / conflict / budget —— 不能借用其中任何一个的含义。
            "stopReason": (outcome.stop_reason if outcome is not None
                           else ("invoked" if invocation_results
                                 else (turns[-1]["stopReason"] if turns
                                       else "no turns"))),
            "exhausted": (bool(outcome.exhausted) if outcome is not None
                          else bool(turns and turns[-1].get("exhausted"))),
            "instance": (outcome.instance if outcome is not None
                         else (turns[-1]["instance"] if turns else None)),
            # 输入序列分支有 accumulated_steps；其余分支回落到 outcome.steps。
            # 曾把非输入分支也写成 []，导致 path 为空（runBridge 7 例失败）。
            "path": ([_step_summary(item) for item in accumulated_steps]
                     if accumulated_steps
                     else ([_step_summary(item) for item in outcome.steps]
                           if outcome is not None else [])),
            "stepCount": (len(accumulated_steps) if accumulated_steps
                          else ((len(outcome.steps) if outcome is not None else 0)
                                or sum(len(item["steps"]) for item in turns))),
            "turns": [dict(item) for item in turns],
            "revision": runtime.revision,
            # TASK-14 S3：逐条输入受理结果与等待位置（C 据此核对齐/未齐）
            "inputReplies": input_replies,
            # **88**：选牌轮的可选牌（由 `card_choices_for` 算，页面直接渲染下拉）。
            # 非选牌轮是空 dict —— 既有行为不变。
            "cardChoices": card_choices,
            # **88**：封印后事件批执行了什么（核对"是否真的走到出口"）
            "inputBatches": input_batches,
            "cardChoicePlayers": card_choice_players,
            "waitingAt": input_waiting_at,
            "sealed": sealed_flag,
            "sealedValues": sealed_snapshot,
        },
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
