"""M027 事件发生订阅 / 自动推进步数 / 限次（M027-MODEL-C434）。

只做模型：不弹窗、不改盘。界面待模型验收。

## 三个字段落在哪里（**以已发布契约为准**）

对照 `packages/contracts/schema/rules-v1/0.2.9/author-package.schema.json`：

| 字段 | 位置 | 0.2.9 能否承载 |
| --- | --- | --- |
| `trigger` | **事件上**（`EventWithSegments.trigger`） | **能** |
| `quota` | **事件上**（`EventWithSegments.quota`） | **能** |
| `autoChainStepLimit` | **文档顶层** | **不能**，需 0.2.11 |

`trigger` 形状照 `RegionSegmentTrigger`：`{kind, eventId, segment}`，
`kind` 只允许 `region_segment_committed`（`eventTriggerForm.ts`），
`segment` 只允许 `payment` / `result`。
`quota` 形状照 `EventQuota`：`{max, period?, owner?}`（`eventQuotaForm.ts`
的 `quotaValueOf`）；`max` 是非负整数，`period`/`owner` 可省。

清除限次时删除 `quota`；`max=0` 表示允许零次。

## 操作名与参数

```python
edit_subscription(project, event_id,
                  operation="set_trigger",
                  trigger={"eventId": "qaDraw", "segment": "result"})

edit_subscription(project, event_id, operation="clear_trigger")

edit_subscription(project, event_id, operation="set_quota",
                  quota={"max": 3, "period": "match"})

edit_subscription(project, event_id, operation="clear_quota")

# 步数在**文档顶层**，所以 event_id 传 ""（或 None）
edit_subscription(project, "", operation="set_step_limit", step_limit=200)
edit_subscription(project, "", operation="clear_step_limit")
```

0.2.12 可以用 `trigger.scope="match"` 配成本局订阅。新限次配置只接受共享或
`owner="actor"`；按输入轮计次需要该事件绑定状态唯一声明的 `roundId`。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md

__all__ = [
    "AUTO_CHAIN_UPGRADABLE_VERSIONS",
    "AUTO_CHAIN_VERSION",
    "EVENT_OPERATIONS",
    "QUOTA_VERSION",
    "TRIGGER_KIND",
    "TRIGGER_SEGMENTS",
    "edit_subscription",
    "quota_round_id",
    "read_subscription",
    "supports_match_scope",
    "subscription_sources",
]

#: 承载 `autoChainStepLimit` 的版本（`autoChainBudgetForm.ts`）。
AUTO_CHAIN_VERSION = "0.2.11"
MATCH_SCOPE_VERSION = "0.2.12"
#: 可以显式升级到 `AUTO_CHAIN_VERSION` 的旧版本。
AUTO_CHAIN_UPGRADABLE_VERSIONS = tuple(
    f"0.2.{n}" for n in (2, 3, 4, 5, 6, 9))
#: 编译缺省（作者省略该键时的有效值）。
AUTO_CHAIN_DEFAULT_LIMIT = 1000
#: 限次首次出现的格式版本（`eventQuotaForm.ts` 的 `QUOTA_SCHEMA_VERSION`）。
QUOTA_VERSION = "0.2.4"
#: 契约里唯一允许的 `kind`。
TRIGGER_KIND = "region_segment_committed"
#: 契约里唯一允许的两个段。
TRIGGER_SEGMENTS = ("payment", "result")
#: 契约 `EventQuota.period` 的字符串取值（`author-package.schema.json` 0.2.9）。
QUOTA_PERIODS = ("state", "flow", "match")
#: 契约 `EventQuota.owner` 的字符串取值。
QUOTA_OWNERS = ("actor", "proposer")
#: 二进制安全整数上限（`2**53-1`）；`quota.max` 与 `autoChainStepLimit` 共用。
#: 超过它的值前端算不准、保存也过不了，所以编辑期就拒（C437 `QA-M027-RANGE01`）。
SAFE_INTEGER = 2 ** 53 - 1

EVENT_OPERATIONS = (
    "set_trigger",
    "clear_trigger",
    "set_quota",
    "clear_quota",
    "set_step_limit",
    "clear_step_limit",
)


def _document(project: Mapping[str, Any]) -> dict:
    document = project.get("document") if isinstance(project, Mapping) else None
    return document if isinstance(document, dict) else {}


def supports_match_scope(project: Mapping[str, Any]) -> bool:
    document = _document(project)
    return document.get("schemaVersion") == document.get("semanticVersion") == MATCH_SCOPE_VERSION


def _events(document: Mapping[str, Any]) -> list:
    events = document.get("events")
    return events if isinstance(events, list) else []


def _index_of(events: list, event_id: str) -> int:
    for position, one in enumerate(events):
        if isinstance(one, Mapping) and one.get("id") == event_id:
            return position
    return -1


def quota_round_id(project: Mapping[str, Any], event_id: str | None) -> str | None:
    """Return the unique input round declared for the event's bound state."""
    if not supports_match_scope(project):
        return None
    document = _document(project)
    events = _events(document)
    position = _index_of(events, event_id)
    if position < 0:
        return None
    event = events[position]
    state = (event.get("binding") or {}).get("state")
    if not state or not event.get("flowId"):
        return None
    rounds = [
        round_ for flow in document.get("flows", []) if flow.get("id") == event["flowId"]
        for round_ in flow.get("inputRounds", []) if round_.get("stateId") == state
    ]
    if len(rounds) != 1:
        return None
    round_id = rounds[0].get("id")
    return round_id if isinstance(round_id, str) and round_id.strip() else None


def _fail(project: Mapping[str, Any], problems: list[dict]) -> md.EditResult:
    """失败**不改输入**：原样返回，只带诊断。"""
    return md.EditResult(md._deep_copy(dict(project)), problems)


def _ok(package: dict, **detail: Any) -> md.EditResult:
    return md.EditResult(package, [], detail or {"changed": True})


def _problem(code: str, path: str, message: str) -> dict:
    return {"code": code, "path": path, "message": message}


def read_subscription(project: Mapping[str, Any], event_id: str) -> dict:
    """读一个事件的 `trigger` / `quota` 与文档的步数（**只读**）。"""
    document = _document(project)
    events = _events(document)
    position = _index_of(events, event_id)
    event = events[position] if position >= 0 else {}
    return {
        "eventId": event_id,
        "exists": position >= 0,
        "trigger": md._deep_copy(event.get("trigger")),
        "scope": event.get("subscriptionScope", "state"),
        "quota": md._deep_copy(event.get("quota")),
        "stepLimit": document.get("autoChainStepLimit"),
        "schemaVersion": document.get("schemaVersion"),
    }


def subscription_sources(project: Mapping[str, Any]) -> list[dict]:
    """列出**被订阅**的事件：`[(来源事件, 段, 订阅者)]` 的只读查询。

    照 `eventTriggerForm.ts`：「谁订阅了我」的只读查询，引用维护不在这里猜。
    """
    found: list[dict] = []
    for one in _events(_document(project)):
        if not isinstance(one, Mapping):
            continue
        trigger = one.get("trigger")
        if not isinstance(trigger, Mapping):
            continue
        found.append({
            "subscriber": one.get("id"),
            "sourceEventId": trigger.get("eventId"),
            "segment": trigger.get("segment"),
        })
    return found


def edit_subscription(project: Mapping[str, Any], event_id: str,
                      operation: str,
                      trigger: Any = None,
                      step_limit: Any = None,
                      quota: Any = None) -> md.EditResult:
    """设置或清除发生订阅、自动推进步数、限次。

    `operation` 取 `EVENT_OPERATIONS` 之一；`event_id` 对步数操作可传 `""`/`None`
    （步数在文档顶层）。**失败不改输入**，`md.EditResult` 带具名诊断。
    """
    if not isinstance(project, Mapping):
        return md.EditResult(None, [_problem("$", "$", "工程必须是对象")])
    if operation not in EVENT_OPERATIONS:
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-001", "operation",
                      f"未知操作 {operation!r}；只接受 "
                      f"{'/'.join(EVENT_OPERATIONS)}")])

    document = _document(project)
    version = str(document.get("schemaVersion") or "")
    events = _events(document)

    # ── 步数：文档顶层，且要 0.2.11 ────────────────────────────────────
    if operation in ("set_step_limit", "clear_step_limit"):
        return _edit_step_limit(project, operation, step_limit, version)

    # ── 事件级两个字段 ────────────────────────────────────────────────
    if not isinstance(event_id, str) or not event_id:
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-002", "events", "事件级操作要给事件 ID")])
    position = _index_of(events, event_id)
    if position < 0:
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-003", "$.events",
                      f"工程里没有事件 {event_id}")])

    package = md._deep_copy(dict(project))
    target_events = _events(_document(package))
    event = target_events[position]

    if operation in ("set_trigger", "clear_trigger"):
        return _edit_trigger(project, package, event, event_id, operation,
                             trigger, version, events)
    return _edit_quota(project, package, event, event_id, operation,
                       quota, version)


def _edit_step_limit(project: Mapping[str, Any], operation: str,
                     step_limit: Any, version: str) -> md.EditResult:
    """`autoChainStepLimit` 在**文档顶层**，`0.2.11` 才合法。"""
    document = _document(project)
    can_carry = version in (AUTO_CHAIN_VERSION, "0.2.12")
    if operation == "set_step_limit" and not can_carry:
        updatable = version in AUTO_CHAIN_UPGRADABLE_VERSIONS
        hint = (f"请先显式升级到 {AUTO_CHAIN_VERSION}"
                if updatable else f"{version or '（未声明）'} 无法承载自动步数")
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-010", "autoChainStepLimit",
                      f"旧契约 {version or '（未声明）'} 不能承载自动步数"
                      f"（autoChainStepLimit）；{hint}")])

    package = md._deep_copy(dict(project))
    target = _document(package)
    if operation == "clear_step_limit":
        had = "autoChainStepLimit" in target
        target.pop("autoChainStepLimit", None)
        return _ok(package, changed=had, operation=operation,
                   stepLimit=None)

    value = step_limit
    if isinstance(value, bool) or not isinstance(value, int):
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-011", "autoChainStepLimit",
                      f"步数必须是正整数，收到 {value!r}")])
    if value <= 0:
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-011", "autoChainStepLimit",
                      f"步数必须大于 0，收到 {value}")])
    # C437 `QA-M027-RANGE01`：与 `quota.max` 同口径限制到安全整数上限。
    # 原来没有上限，`9007199254740992` 能生成一个**保存不了**的候选。
    if value > SAFE_INTEGER:
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-011", "autoChainStepLimit",
                      f"步数不能超过 {SAFE_INTEGER}，收到 {value}")])
    target["autoChainStepLimit"] = value
    return _ok(package, changed=True, operation=operation, stepLimit=value)


def _edit_trigger(project: Mapping[str, Any], package: dict, event: dict,
                  event_id: str, operation: str, trigger: Any, version: str,
                  events: list) -> md.EditResult:
    """订阅写在**事件上**；`0.2.9` 已可承载（`event-trigger-versions.json`）。"""
    if operation == "clear_trigger":
        had = "trigger" in event or "subscriptionScope" in event
        event.pop("trigger", None)
        event.pop("subscriptionScope", None)
        return _ok(package, changed=had, operation=operation,
                   eventId=event_id)

    if version not in ("0.2.3", "0.2.4", "0.2.5", "0.2.6", "0.2.9",
                       AUTO_CHAIN_VERSION, "0.2.12"):
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-020", "trigger",
                      f"旧契约 {version or '（未声明）'} 不能承载事件订阅"
                      f"（trigger）")])
    if not isinstance(trigger, Mapping):
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-021", "trigger",
                      "订阅要给对象：{eventId, segment}")])
    source = trigger.get("eventId")
    segment = trigger.get("segment")
    kind = trigger.get("kind", TRIGGER_KIND)
    if kind != TRIGGER_KIND:
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-022", "trigger.kind",
                      f"kind 只接受 {TRIGGER_KIND!r}，收到 {kind!r}")])
    if not isinstance(source, str) or not source:
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-023", "trigger.eventId", "订阅要给来源事件 ID")])
    # C437 `QA-M027-SELF01`：**允许自订阅**（旧网页 `eventTriggerForm.ts` 明确支持），
    # 所以这里不再一律拒绝 `source == event_id`。来源存在性与段合法性照旧检查。
    if _index_of(events, source) < 0:
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-025", "trigger.eventId",
                      f"来源事件 {source} 不在工程里")])
    if segment not in TRIGGER_SEGMENTS:
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-026", "trigger.segment",
                      f"segment 只接受 {'/'.join(TRIGGER_SEGMENTS)}，"
                      f"收到 {segment!r}")])
    scope = trigger.get("scope", event.get("subscriptionScope", "state"))
    if scope == "match":
        if not supports_match_scope(project):
            return _fail(project, [_problem("SUB-027", "subscriptionScope",
                                            "本局订阅需要使用 0.2.12 规则与语义版本")])
        event["subscriptionScope"] = scope
    elif scope == "state":
        event.pop("subscriptionScope", None)
    else:
        return _fail(project, [_problem("SUB-027", "subscriptionScope", "接收范围请选择状态实例或本局")])
    event["trigger"] = {"kind": TRIGGER_KIND, "eventId": source,
                        "segment": segment}
    return _ok(package, changed=True, operation=operation,
               eventId=event_id, sourceEventId=source, segment=segment, scope=scope)


def _edit_quota(project: Mapping[str, Any], package: dict, event: dict,
                event_id: str, operation: str, quota: Any,
                version: str) -> md.EditResult:
    """限次写在**事件上**；`0.2.9` 已可承载（`EventQuota`）。"""
    if operation == "clear_quota":
        had = "quota" in event
        event.pop("quota", None)
        return _ok(package, changed=had, operation=operation,
                   eventId=event_id, quota=None)

    # 0.2.4 起才有 quota；0.2.2/0.2.3 没有
    if version not in ("0.2.4", "0.2.5", "0.2.6", "0.2.9", AUTO_CHAIN_VERSION, "0.2.12"):
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-030", "quota",
                      f"旧契约 {version or '（未声明）'} 不能承载限次配置"
                      f"（quota），请显式升级到 {QUOTA_VERSION}")])
    if not isinstance(quota, Mapping):
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-031", "quota",
                      "限次要给对象：{max, period?, owner?}")])
    raw_max = quota.get("max")
    # C437 `QA-M027-ZERO01`：`max` 接受 **0 到安全整数上限**。
    # `max=0` 表示「配置零次」（不是不限次——不限次是 `clear_quota` 删字段）。
    # v1 的 `raw_max <= 0` 把 0 也拒了，与 `eventQuotaForm.ts` 不一致；
    # 同时原来**没有**上限检查，`9007199254740992` 能被写进候选却保存不了。
    if isinstance(raw_max, bool) or not isinstance(raw_max, int):
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-032", "quota.max",
                      f"max 必须是整数，收到 {raw_max!r}")])
    if raw_max < 0:
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-032", "quota.max",
                      f"max 不能为负，收到 {raw_max}；"
                      f"零次写 0，不限次请清除限次")])
    if raw_max > SAFE_INTEGER:
        return md.EditResult(
            md._deep_copy(dict(project)),
            [_problem("SUB-032", "quota.max",
                      f"max 不能超过 {SAFE_INTEGER}，收到 {raw_max}")])

    if version == MATCH_SCOPE_VERSION:
        period = quota.get("period")
        if isinstance(period, Mapping):
            round_id = quota_round_id(project, event_id)
            if not round_id or dict(period) != {"roundId": round_id}:
                return _fail(project, [_problem("SUB-033", "quota.period",
                                                "限次周期需要本事件绑定状态唯一声明的输入轮")])
        owner = quota.get("owner")
        if owner is not None and owner != "actor":
            return _fail(project, [_problem("SUB-034", "quota.owner",
                                            "目前只支持按实际提交的玩家分别计次，或使用共享次数")])

    value: dict = {"max": raw_max}
    period = quota.get("period")
    if period is not None:
        # 契约 `EventQuota.period`：只允许 "state" / "flow" / "match"
        # 或 {"roundId": 非空串}（`author-package.schema.json` 0.2.9）
        if isinstance(period, str):
            if period not in QUOTA_PERIODS:
                return md.EditResult(
                    md._deep_copy(dict(project)),
                    [_problem("SUB-033", "quota.period",
                              f"period 只接受 {'/'.join(QUOTA_PERIODS)}"
                              f"或 {{roundId}}，收到 {period!r}")])
            value["period"] = period
        elif isinstance(period, Mapping) and "roundId" in period:
            round_id = period.get("roundId")
            if not isinstance(round_id, str) or not round_id:
                return md.EditResult(
                    md._deep_copy(dict(project)),
                    [_problem("SUB-033", "quota.period",
                              "period.roundId 必须是非空字符串")])
            value["period"] = {"roundId": round_id}
        else:
            return md.EditResult(
                md._deep_copy(dict(project)),
                [_problem("SUB-033", "quota.period",
                          f"period 只接受 {'/'.join(QUOTA_PERIODS)}"
                          f"或 {{roundId}}，收到 {period!r}")])
    owner = quota.get("owner")
    if owner is not None:
        # 契约 `EventQuota.owner`：只允许 "actor" / "proposer" /
        # {"playerExpr": 非空串} / {"playersExpr": 非空串}
        if isinstance(owner, str):
            if owner not in QUOTA_OWNERS:
                return md.EditResult(
                    md._deep_copy(dict(project)),
                    [_problem("SUB-034", "quota.owner",
                              f"owner 只接受 {'/'.join(QUOTA_OWNERS)}"
                              f"或 {{playerExpr}}/{{playersExpr}}，"
                              f"收到 {owner!r}")])
            value["owner"] = owner
        elif isinstance(owner, Mapping) and "playerExpr" in owner:
            expression = owner.get("playerExpr")
            if not isinstance(expression, str) or not expression:
                return md.EditResult(
                    md._deep_copy(dict(project)),
                    [_problem("SUB-034", "quota.owner",
                              "owner.playerExpr 必须是非空字符串")])
            value["owner"] = {"playerExpr": expression}
        elif isinstance(owner, Mapping) and "playersExpr" in owner:
            # 每玩家来源仍未定 —— 保持禁用
            return md.EditResult(
                md._deep_copy(dict(project)),
                [_problem("SUB-034", "quota.owner",
                          "每玩家 QUOTA 来源（playersExpr）尚未定，暂不接受")])
        else:
            return md.EditResult(
                md._deep_copy(dict(project)),
                [_problem("SUB-034", "quota.owner",
                          f"owner 只接受 {'/'.join(QUOTA_OWNERS)}"
                          f"或 {{playerExpr}}/{{playersExpr}}，"
                          f"收到 {owner!r}")])
    event["quota"] = value
    return _ok(package, changed=True, operation=operation,
               eventId=event_id, quota=value)
