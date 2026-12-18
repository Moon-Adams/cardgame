"""86 第 2 步：把**冻结检查点**翻译成**真实额度键**，交给纯裁决。

分工（PLAN 第 2 步）：

- `region_arbitration.prepare_region_arbitration` 是**已验证的纯算法**，直接复用；
- **本模块只解析来源**：从 `RegionCheckpoint`（85 冻结的真实值）、
  `MatchState`（已提交状态）、编译产物的 `eventIndex.quota` 算出
  `QuotaKey` / `quota_max`，不猜、不从定义名推断实例。

额度语义（0.2.4 引入，0.2.9 沿用）：

```
quota = { "max": <非负整数>,
          "period": "state" | "flow" | "match" | {"roundId": "..."},
          "owner": "actor" | "proposer" | {"playerExpr": "..."} | {"playersExpr": "..."} }
```

- `quota` **省略** = 不限次（不是 0）；
- `owner` 省略本事件共享额度（`owner_id = ""`）。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Collection, Mapping, Sequence

from rules_v1.runtime import region_arbitration as arbitration

#: 额度期作用域的合法取值（与契约一致）。
QUOTA_PERIODS = ("state", "flow", "match")


@dataclass(frozen=True)
class QuotaResolution:
    """一个候选的额度解析结果。

    **R280-2**：联合玩家（`playersExpr`）一个候选要持**多个**键 ——
    `keys` 是去重后的全部键，`key` 只是第一个（兼容旧读法）。
    """

    candidate_id: str
    #: `None` = 不限次（没有额度键，也就没有账）
    key: arbitration.QuotaKey | None = None
    maximum: int | None = None
    #: 缺来源时的定位原因（给了它就是**解析失败**，不是不限次）
    problem: str = ""
    #: **全部**去重后的键（联合玩家各占一格）；空 = 不限次
    keys: tuple[arbitration.QuotaKey, ...] = ()


def _quota_of(event: Mapping[str, Any] | None) -> Mapping[str, Any] | None:
    """取额度配置对象；调用方另行判断显式非法配置。"""
    if not isinstance(event, Mapping):
        return None
    quota = event.get("quota")
    return quota if isinstance(quota, Mapping) else None


def _identifier(value: object) -> str:
    return value if isinstance(value, str) and value.strip() else ""


def _period_instance(
    quota: Mapping[str, Any], *, flow_id: str, source_instance: str, match_id: str,
    state_bound: bool, round_instances: Mapping[str | tuple[str, str], str] | None,
    flow_lifetimes: Mapping[str, str] | None,
) -> tuple[str, str]:
    """用冻结实例、流程寿命或轮代次解析配置周期。"""
    if "period" not in quota:
        return ("state", source_instance) if state_bound else ("match", match_id)
    period = quota["period"]
    if period == "state":
        return "state", source_instance
    if period == "flow":
        # 旧单寿命流程沿其定义 ID；有寿命表时该流程必须存在于冻结表中。
        return "flow", flow_id if flow_lifetimes is None else _identifier(flow_lifetimes.get(flow_id))
    if period == "match":
        return "match", match_id
    if isinstance(period, Mapping) and set(period) == {"roundId"}:
        round_id = _identifier(period["roundId"])
        if round_id:
            bindings = round_instances or {}
            return "round", _identifier(bindings.get((flow_id, round_id), bindings.get(round_id)))
    return "", ""


def owner_kinds(quota: Mapping[str, Any] | None) -> tuple[str, str]:
    """读取归属配置；省略代表共享，非法显式配置单独标识。"""
    if quota is None or "owner" not in quota:
        return "", ""
    owner = quota["owner"]
    if isinstance(owner, str) and owner in ("actor", "proposer"):
        return owner, ""
    if isinstance(owner, Mapping) and len(owner) == 1:
        kind, value = next(iter(owner.items()))
        expr = _identifier(value)
        if kind in ("playerExpr", "playersExpr") and expr:
            return kind, expr
    return "invalid", ""


def needs_owner(quota: Mapping[str, Any] | None) -> bool:
    """是否显式指定了非共享额度归属。"""
    kind, _ = owner_kinds(quota)
    return bool(kind)


def _owner_problem(kind: str, expr: str, reason: str) -> str:
    label = f"{kind}({expr})" if expr else kind
    return f"额度归属 {label} 需要真实玩家来源：{reason}"


def resolve_quota_for_candidate(
    *,
    candidate: Any,
    event: Mapping[str, Any] | None,
    match_id: str,
    flow_states: Mapping[str, str],
    round_instances: Mapping[str | tuple[str, str], str] | None = None,
    owner_id: str = "",
    flow_lifetimes: Mapping[str, str] | None = None,
) -> QuotaResolution:
    """从冻结候选和受信玩家身份解析一份额度键。"""
    candidate_id = _identifier(getattr(candidate, "candidate_id", ""))
    quota = _quota_of(event)
    if quota is None:
        if isinstance(event, Mapping) and "quota" in event:
            return QuotaResolution(candidate_id=candidate_id, problem="额度配置必须为对象")
        return QuotaResolution(candidate_id=candidate_id)

    maximum = quota.get("max")
    if type(maximum) is not int or maximum < 0:
        return QuotaResolution(
            candidate_id=candidate_id, problem=f"额度上限不是非负整数：{maximum!r}")

    flow_id = _identifier(getattr(candidate, "flow_id", ""))
    source_instance = _identifier(getattr(candidate, "source_instance", ""))
    binding = event.get("binding")
    state_bound = (event.get("subscriptionScope") != "match"
                   and isinstance(binding, Mapping) and bool(_identifier(binding.get("state"))))
    period_kind, period_instance = _period_instance(
        quota, flow_id=flow_id, source_instance=source_instance, match_id=_identifier(match_id),
        state_bound=state_bound, round_instances=round_instances, flow_lifetimes=flow_lifetimes,
    )
    if not period_instance:
        period = quota.get("period", "state" if state_bound else "match")
        return QuotaResolution(
            candidate_id=candidate_id,
            problem=f"额度期限 {period!r} 缺少真实实例（流程 {flow_id or '?'}）",
        )

    kind, expr = owner_kinds(quota)
    if kind == "invalid":
        return QuotaResolution(candidate_id=candidate_id, problem="额度 owner 配置无效")
    if kind and not _identifier(owner_id):
        return QuotaResolution(
            candidate_id=candidate_id,
            problem=_owner_problem(kind, expr, "未解析到玩家"),
        )

    key = getattr(candidate, "key", ())
    event_id = _identifier(key[1]) if isinstance(key, (tuple, list)) and len(key) >= 2 else ""
    if not event_id:
        return QuotaResolution(candidate_id=candidate_id, problem="候选缺少事件 id")

    return QuotaResolution(
        candidate_id=candidate_id,
        key=arbitration.QuotaKey(event_id=event_id, period_kind=period_kind,
                                 period_instance=period_instance, owner_id=owner_id if kind else ""),
        maximum=maximum,
    )


def resolve_quotas(
    *,
    checkpoint: Any,
    event_index: Mapping[str, Any],
    match_id: str,
    round_instances: Mapping[str | tuple[str, str], str] | None = None,
    owner_of: Any = None,
    flow_lifetimes: Mapping[str, str] | None = None,
    valid_players: Collection[str] | None = None,
) -> tuple[list[QuotaResolution], tuple[str, ...]]:
    """解析候选。owner_of 提供冻结的玩家 ID 序列；联合归属验证全部再生成键。"""
    results: list[QuotaResolution] = []
    problems: list[str] = []
    flow_states = dict(getattr(checkpoint, "flow_states", ()) or ())
    for candidate in getattr(checkpoint, "candidates", ()) or ():
        event = _event_of(event_index, candidate)
        kind, expr = owner_kinds(_quota_of(event))
        owners: tuple[str, ...] = ()
        if kind and kind != "invalid":
            raw = owner_of(candidate) if callable(owner_of) else ()
            if not isinstance(raw, (tuple, list)) or not raw:
                reason = "未解析到玩家"
            elif kind != "playersExpr" and len(raw) != 1:
                reason = "必须恰好解析出一位玩家"
            elif any(not _identifier(owner) or (valid_players is not None and owner not in valid_players)
                     for owner in raw):
                reason = "包含无效玩家标识或非本局玩家"
            else:
                reason = ""
                owners = tuple(dict.fromkeys(raw))
            if reason:
                candidate_id = _identifier(getattr(candidate, "candidate_id", ""))
                problems.append(f"{candidate_id}: {_owner_problem(kind, expr, reason)}")
                continue

        item = resolve_quota_for_candidate(
            candidate=candidate, event=event, match_id=match_id, flow_states=flow_states,
            round_instances=round_instances, flow_lifetimes=flow_lifetimes,
            owner_id=owners[0] if owners else "",
        )
        if item.problem:
            problems.append(f"{item.candidate_id}: {item.problem}")
            continue
        if item.key is not None:
            remainder = tuple(replace(item.key, owner_id=owner) for owner in owners[1:])
            item = replace(item, keys=(item.key, *remainder))
        results.append(item)
    return results, tuple(problems)


def _event_of(event_index: Mapping[str, Any], candidate: Any) -> Any:
    key = getattr(candidate, "key", ())
    if isinstance(key, (tuple, list)) and len(key) >= 2:
        return event_index.get(str(key[1] or ""))
    return None


def build_quota_snapshot(used: Mapping[tuple[str, str, str, str], int],
                         ) -> arbitration.QuotaSnapshot:
    """从会话额度账造快照（**只读**副本）。"""
    return arbitration.QuotaSnapshot(used=dict(used))


def keys_by_candidate(
    resolutions: Sequence[QuotaResolution],
) -> dict[str, tuple[arbitration.QuotaKey, ...]]:
    """解析结果 → `prepare_region_arbitration` 的多键参数。

    **R280-2**：联合玩家的一个候选交**全部**键（去重已在解析时做过）；
    不限次的候选不出现（纯算法按"没有键"理解为不限次）。
    """
    out: dict[str, tuple[arbitration.QuotaKey, ...]] = {}
    for one in resolutions:
        keys = tuple(one.keys) if one.keys else (
            (one.key,) if one.key is not None else ())
        if keys:
            out[one.candidate_id] = keys
    return out


def maxes_by_candidate(
    resolutions: Sequence[QuotaResolution],
) -> dict[str, int]:
    """解析结果 → `quota_maxes`。"""
    return {one.candidate_id: int(one.maximum)
            for one in resolutions if one.maximum is not None}


def arbitrate(
    *, checkpoint: Any, resolutions: Sequence[QuotaResolution],
    used: Mapping[tuple[str, str, str, str], int], draw_source: Any,
) -> arbitration.RegionArbitrationPlan:
    """用**纯算法**裁决一次（不写任何状态）。"""
    return arbitration.prepare_region_arbitration(
        checkpoint,
        build_quota_snapshot(used),
        draw_source,
        quota_keys_by_candidate=keys_by_candidate(resolutions),
        quota_maxes=maxes_by_candidate(resolutions),
    )



def plan_to_json(plan: arbitration.RegionArbitrationPlan) -> dict[str, Any]:
    "裁决结果的**纯值**（转发给纯算法的序列化，不另写一份）。"
    return arbitration.plan_to_json(plan)

def consumed_by(plan: arbitration.RegionArbitrationPlan,
                resolutions: Sequence[QuotaResolution],
                ) -> dict[tuple[str, str, str, str], int]:
    """本次裁决**真正该记账**的增量（获选且持有额度键的那些）。"""
    keys = keys_by_candidate(resolutions)
    out: dict[tuple[str, str, str, str], int] = {}
    for item in plan.items:
        if item.status != "picked":
            continue
        for key in keys.get(item.candidate_id, ()):
            slot = (key.event_id, key.period_kind, key.period_instance,
                    key.owner_id)
            out[slot] = out.get(slot, 0) + 1
    return out
