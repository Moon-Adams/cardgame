"""82：**当前区域保存段的真实提交记录**（内部形状 `region-commit-local-v1` 候选）。

范围（PLAN 82 第 1 步，不夸大）：

- 这里的记录是**当前区域保存段**的事实：某次单步里，支付段或结果段
  **真的把区域/placements 改掉了**，就留一份记录；
- **不是** S06 的完整 `EventOccurrence`，**不冒充**正式发生路由；
- `kind` 固定 `region_segment_committed`，**不假造** `state_entered`/`input`/`timer`
  这些本片还没接入的来源；
- **不改作者导出 schema**，记录只活在运行时内存。

`sourceInstance` 是**本次执行实际依赖的源态**（结果跳转后仍保原来源）；
末尾控制的 `newInstance`/`targetState` 单独记，**两者不混**。
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

RECORD_KIND = "region_segment_committed"


@dataclass(frozen=True)
class RegionRecordContext:
    """一次区域段执行的**来源身份**（不接受 HTTP 伪造输入）。

    由调用方从**已核实的**会话/事项/计划取：`item.match_id`、
    `plan.author_digest`、`item.instance_id`、`plan.event_id`、`flow_id`、
    `item.source_instance`。
    """

    match_id: str
    author_digest: str
    item_id: str
    event_id: str
    flow_id: str
    source_instance: str
    actor_id: str | None = None

    def problems(self) -> list[str]:
        """进入段执行**之前**就该拒绝的缺项（支付前拒绝，不留半截记录）。"""
        found: list[str] = []
        for name, value in (
            ("match_id", self.match_id),
            ("author_digest", self.author_digest),
            ("item_id", self.item_id),
            ("event_id", self.event_id),
            ("flow_id", self.flow_id),
            ("source_instance", self.source_instance),
        ):
            if not isinstance(value, str) or value == "":
                found.append(name)
        return found


@dataclass(frozen=True)
class RegionCommitRecord:
    """一份区域段提交记录（**深复制快照**，返回副本不反写运行时）。"""

    id: str
    matchId: str
    eventId: str
    itemId: str
    flowId: str
    sourceInstance: str
    authorDigest: str
    segment: str                     # "payment" | "result"
    beforeRevision: int
    afterRevision: int
    kind: str = RECORD_KIND
    # 本片的订阅范围只是**记录元数据**：送达到源实例自身。
    deliveryInstances: tuple[str, ...] = ()
    globalSubscriptionOpen: bool = True
    calls: tuple[Mapping[str, Any], ...] = ()
    regions: tuple[Mapping[str, Any], ...] = ()
    control: Mapping[str, Any] | None = None
    field_of: Mapping[str, Any] = field(default_factory=dict)
    actor_id: str | None = None
    # 本局订阅在提交时捕获其跳转依赖，之后重入同名状态不会重定向旧记录。
    global_targets: tuple[tuple[str, str, str], ...] = ()


def _region_snapshot(state: Any) -> dict[str, dict[str, Any]]:
    """取各区域的**可比快照**（成员/余额/库存 + 真实版本的 + 物料摆放账）。

    **关键修正（QA-EC82-RECORD01）**：`placements` **不在 `RegionState` 上**，
    它是 `MatchState.placements`（按物料身份的放置账）。
    以前从 `RegionState` 找 `placements` 永远找不到，于是"翻面成功了但记录写无区域变化"。

    这里按**各物料前后 `region_id`** 把摆放账归到受影响区域：
    物料从 A 移到 B 时，**A 与 B 都会带各自的真实前后账**。
    """
    out: dict[str, dict[str, Any]] = {}
    regions = getattr(state, "regions", None)
    if not isinstance(regions, Mapping):
        return out
    # ① 区域自身的账与**真实版本**
    for name, region in regions.items():
        entry: dict[str, Any] = {}
        for field_name in ("members", "balances", "stocks"):
            if hasattr(region, field_name):
                value = getattr(region, field_name)
                if isinstance(value, Mapping):
                    entry[field_name] = {
                        str(k): (list(v) if isinstance(v, (list, tuple)) else v)
                        for k, v in value.items()
                    }
                elif isinstance(value, (list, tuple)):
                    entry[field_name] = list(value)
                else:
                    entry[field_name] = value
        # PLAN 要求：给出**实际** mapping/order/facing 版本前后值。
        #
        # R195 订正：字段真名是 **`mapping_revision`**，不是 `mapping_version`。
        # 之前写错名字，`hasattr` 静默为假 → 这个版本位一直没进记录（精度漏掉）。
        for version_field in ("mapping_revision", "order_version", "facing_version"):
            if hasattr(region, version_field):
                entry[version_field] = getattr(region, version_field)
        out[str(name)] = entry
    # ② 物料摆放账：按**该物料当前所在区域**归组
    placements = getattr(state, "placements", None)
    if isinstance(placements, Mapping):
        for member, record in placements.items():
            region_id = getattr(record, "region_id", None)
            if region_id is None or region_id not in out:
                continue
            bucket = out[region_id].setdefault("placements", {})
            bucket[str(member)] = {
                "region_id": region_id,
                "facing": getattr(record, "facing", None),
                "membership_revision": getattr(record, "membership_revision", None),
            }
    return out


def changed_regions(before_state: Any, after_state: Any) -> tuple[dict[str, Any], ...]:
    """只列**真的变了**的区域，并给出前后值。

    PLAN 要求：**同一区域版本变化或摆放变化都保记录**，且
    `placementsBefore/After` **按物料 ID**给出（值含 `region_id`/`facing`/`membership_revision`）。
    """
    before = _region_snapshot(before_state)
    after = _region_snapshot(after_state)
    changed: list[dict[str, Any]] = []
    for name in sorted(set(before) | set(after)):
        old = before.get(name, {})
        new = after.get(name, {})
        if old == new:
            continue
        entry: dict[str, Any] = {"regionId": name}
        for field_name in ("members", "balances", "stocks",
                           "mapping_revision", "order_version", "facing_version"):
            if field_name in old or field_name in new:
                entry[field_name + "Before"] = old.get(field_name)
                entry[field_name + "After"] = new.get(field_name)
        # 摆放账单独成对字段，值只含真实可比字段
        if "placements" in old or "placements" in new:
            entry["placementsBefore"] = _only_placement_leaves(old.get("placements"))
            entry["placementsAfter"] = _only_placement_leaves(new.get("placements"))
        changed.append(entry)
    return tuple(changed)


def _only_placement_leaves(bucket: Any) -> dict[str, dict[str, Any]]:
    """只保摆放账的**叶子字段**（深复制），不把内部对象交出去。"""
    if not isinstance(bucket, Mapping):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for member, record in bucket.items():
        if not isinstance(record, Mapping):
            continue
        out[str(member)] = {
            "region_id": record.get("region_id"),
            "facing": record.get("facing"),
            "membership_revision": record.get("membership_revision"),
        }
    return out


def global_targets(runtime):
    if getattr(getattr(runtime, "compiled", None), "schemaVersion", None) != "0.2.12":
        return ()
    suspended = getattr(runtime, "responses", {}).get("current") or {}
    return tuple((flow_id, state, runtime.flow_instance_ids[flow_id])
                 for flow_id, state in runtime.flow_states.items()
                 if runtime.flow_instance_ids.get(flow_id) and (
                     runtime.is_active_flow(flow_id) or
                     (flow_id == suspended.get("parent")
                      and runtime.flow_instance_ids[flow_id] == suspended.get("sourceInstance"))))


def build_commit_record(
    context: RegionRecordContext,
    *,
    seq: int,
    segment: str,
    before_revision: int,
    after_revision: int,
    calls: Sequence[Mapping[str, Any]],
    before_state: Any,
    after_state: Any,
    control: Mapping[str, Any] | None = None,
    targets: tuple[tuple[str, str, str], ...] = (),
) -> RegionCommitRecord:
    """构造一份记录。**只由真实提交路径调用**，不由回执/页面文本补造。"""
    if segment not in ("payment", "result"):
        raise ValueError(f"segment 只允许 payment/result，收到「{segment}」")
    return RegionCommitRecord(
        id=f"{context.match_id}#rec{seq}",
        matchId=context.match_id,
        eventId=context.event_id,
        itemId=context.item_id,
        flowId=context.flow_id,
        sourceInstance=context.source_instance,
        actor_id=context.actor_id, global_targets=targets,
        authorDigest=context.author_digest,
        segment=segment,
        beforeRevision=before_revision,
        afterRevision=after_revision,
        deliveryInstances=(context.source_instance,),
        globalSubscriptionOpen=True,
        # **深复制到叶子**（QA-EC82-SNAPSHOT01）：`dict(one)` 只复制一层，
        # 调用方改 `regions[0].balancesAfter.gold` 会反写内部记录。
        calls=copy.deepcopy(tuple(one for one in calls)),
        regions=copy.deepcopy(changed_regions(before_state, after_state)),
        control=copy.deepcopy(dict(control)) if control is not None else None,
    )


def record_to_json(record: RegionCommitRecord) -> dict[str, Any]:
    """给端口/页面的**可读副本**：**深复制到叶子**，改它不会反写运行时。

    QA-EC82-SNAPSHOT01 的原反例正是这一层：把 `regions[0].balancesAfter.gold`
    从 5 改成 999，下一次读内部记录变成 999 —— 因为以前只 `dict(one)` 复制了一层。
    """
    return copy.deepcopy({
        "id": record.id,
        "kind": record.kind,
        "matchId": record.matchId,
        "authorDigest": record.authorDigest,
        "itemId": record.itemId,
        "eventId": record.eventId,
        "flowId": record.flowId,
        "sourceInstance": record.sourceInstance,
        "deliveryInstances": list(record.deliveryInstances),
        "globalSubscriptionOpen": record.globalSubscriptionOpen,
        "segment": record.segment,
        "beforeRevision": record.beforeRevision,
        "afterRevision": record.afterRevision,
        "calls": [dict(one) for one in record.calls],
        "regions": [dict(one) for one in record.regions],
        "control": dict(record.control) if record.control is not None else None,
    })
