"""R202 / PLAN 84 第 1 步：**同一检查点的批次条件结果**（纯模型）。

本模块只做一件事：把「83 已求出的记录匹配」在**同一份快照**上逐项过一遍
既有的事件条件求值器，得到一个**不可变的批次视图**。

边界（PLAN 明写，务必守住）：

- **不含任何裁决**：`candidate` 只表示「该检查点上这条条件成立」，
  **不表示获选**；本模块不占额度、不抽签、不排序、不入队、不派生事件。
- **快照只取一次**：`values` / `flow_states` / `flow_instances` / `revision` /
  `record_order` 全部由**调用方在同一个同步调用里**捕获后传进来；
  本模块**不读 runtime、不重读、不在循环内二次采样**。
- **顺序按记录序 → 定义序**：`matches.events` 是**按事件定义分组**的，
  直接 `flatMap` 会丢掉「同一记录的多事件」的记录序语义。
  所以用 `record_order`（同次捕获的 `runtime.region_records` 的 id 顺序）作外层。
- **不重写求值器**：合法 `matched` 一律调既有 `preview_event_condition`，
  `candidate` / `hold` / `error` / `not_configured` 的原语义**原样保留**。
- **公开结果不可反写**：`values` 深复制后所有匹配项共用；
  输出的每项都是纯字符串/布尔，不携带任何可变引用。
"""

from __future__ import annotations

import copy
from collections.abc import Mapping as _MappingABC
from collections.abc import Sequence as _SequenceABC
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .event_condition import preview_event_condition

# 单条匹配项**没有**走到条件求值时的具名原因（不是"false"，不能混成 hold）。
HIT_REASONS = {
    "delivery_closed": "原送达实例已关闭（流程已跳转或同名状态重入）",
    "not_matched": "该记录段与事件定义不匹配",
    "unsupported": "过期的记录或不可支持的定义",
    "missing": "快照里没有这条记录",
}


@dataclass(frozen=True)
class ConditionBatchItem:
    """一条「记录 × 事件」在**本次检查点**上的条件结果。"""

    # ---- 来源身份（LLM/页面据此定位，不靠自然语言）----
    recordId: str
    eventId: str
    targetInstance: str
    segment: str

    # ---- 条件结果 ----
    # **是否真的调用了求值器**。False 时 conditionKind 是下面的具名原因之一。
    evaluated: bool
    conditionKind: str          # candidate / hold / conflict / error / not_configured
                                # / unsupported / 或 HIT_REASONS 的键
    ok: bool
    reason: str
    exitId: str
    target: str
    # **R203（RESULT01）**：`preview_event_condition` 的 `diagnostics` 实际是
    # **字符串列表**（不是 Mapping 列表）—— 原实现只收 Mapping，把真实缺值诊断全丢了。
    diagnostics: tuple[str, ...] = ()
    # **R203（RESULT01）**：冲突出口 id 列表（如 `["yes", "also"]`）。
    # 冲突必须显式带给后续消费者（85 的冻结拒绝要用），不能只剩一个 `ok=False`。
    conflicted: tuple[str, ...] = ()


@dataclass(frozen=True)
class RegionConditionBatchView:
    """一次批次查看的完整结果（**只读快照**）。"""

    ok: bool
    # 捕获时的身份（页面用它判"这份报告是否已过期"）
    sessionId: str
    matchId: str
    authorDigest: str
    revision: int
    # 同一份快照
    flowStates: tuple[tuple[str, str], ...]
    flowInstances: tuple[tuple[str, str], ...]
    recordCount: int
    items: tuple[ConditionBatchItem, ...]
    # **有任一 error** → 后续消费者必须显式判断，不能默认整批可用
    hasErrors: bool
    diagnostics: tuple[dict[str, str], ...] = ()


def _fail(code: str, message: str,
          *, session_id: str = "", match_id: str = "",
          author_digest: str = "", revision: int = 0) -> RegionConditionBatchView:
    """整批失败：**一条都不返回**，带具名错误（不能把异常降级成 hold）。"""
    return RegionConditionBatchView(
        ok=False,
        sessionId=session_id,
        matchId=match_id,
        authorDigest=author_digest,
        revision=revision,
        flowStates=(),
        flowInstances=(),
        recordCount=0,
        items=(),
        hasErrors=True,
        diagnostics=({"code": code, "where": "batch", "message": message},),
    )


def _hit_reason(hit: Any) -> str:
    """匹配项**没走到**条件求值时的具名原因（保持 83 的判定，不重新解释）。"""
    if bool(getattr(hit, "deliveryClosed", False)):
        return "delivery_closed"
    if bool(getattr(hit, "matched", False)):
        return "matched"       # 不应走到这里；防御
    return "not_matched"


def _hit_message(hit: Any, reason_key: str) -> str:
    """**R203（RESULT01）**：优先用 `MatchHit.reason` 原文。

    通用说明只能**另加**，不能覆盖具体原因 —— 之前我用固定文案替掉了原文，
    等于把 83 已给出的精确原因丢了。
    """
    original = str(getattr(hit, "reason", "") or "").strip()
    if original != "":
        return original
    return HIT_REASONS.get(reason_key, reason_key)


def _flow_pairs(raw: Any) -> tuple[tuple[str, str], ...]:
    """把 flow_states 归一成有序对，便于页面与测试比对。"""
    if isinstance(raw, _MappingABC):
        return tuple(sorted((str(k), str(v)) for k, v in raw.items()))
    if isinstance(raw, _SequenceABC) and not isinstance(raw, (str, bytes)):
        out: list[tuple[str, str]] = []
        for one in raw:
            if isinstance(one, _MappingABC):
                out.append((str(one.get("flowId", "")), str(one.get("state", ""))))
            else:
                out.append((str(getattr(one, "flowId", "")),
                            str(getattr(one, "state", ""))))
        return tuple(out)
    return ()


def evaluate_region_match_batch(
    compiled: Any,
    matches: Any,
    values: Mapping[str, Mapping[str, Any]] | None,
    flow_states: Any,
    flow_instances: Any,
    snapshot_revision: int,
    record_order: Sequence[str],
    *,
    session_id: str = "",
) -> RegionConditionBatchView:
    """把 83 的匹配在**同一份快照**上逐项过条件求值。

    `record_order` 必须是**同次捕获**的 `runtime.region_records` 的 id 顺序；
    `values` 由调用方用 `region_condition_values(runtime.state)` **只取一次**。
    """
    if matches is None:
        return _fail("no_match_report", "没有 83 的匹配报告",
                     session_id=session_id)
    if not bool(getattr(matches, "ok", False)):
        # 83 的匹配本身失败 → **整批失败**，不能拿半份匹配去求条件
        diags = getattr(matches, "diagnostics", ()) or ()
        first = diags[0] if diags else {}
        message = (first.get("message") if isinstance(first, _MappingABC) else None) \
            or "83 的匹配报告失败"
        return _fail("match_report_failed", str(message),
                     session_id=session_id,
                     match_id=str(getattr(matches, "matchId", "") or ""),
                     author_digest=str(getattr(matches, "authorDigest", "") or ""),
                     revision=int(snapshot_revision or 0))
    if not isinstance(values, _MappingABC):
        return _fail("no_values", "没有捕获到条件求值用的快照值",
                     session_id=session_id,
                     match_id=str(getattr(matches, "matchId", "") or ""),
                     author_digest=str(getattr(matches, "authorDigest", "") or ""),
                     revision=int(snapshot_revision or 0))
    if not isinstance(record_order, _SequenceABC) or isinstance(record_order, (str, bytes)):
        return _fail("no_record_order",
                     "缺少 record_order：批次必须按记录序展开，不能按事件分组合并",
                     session_id=session_id,
                     match_id=str(getattr(matches, "matchId", "") or ""),
                     author_digest=str(getattr(matches, "authorDigest", "") or ""),
                     revision=int(snapshot_revision or 0))

    # **深复制一次，所有匹配项共用这份** —— 谁也不许拿到可反写的引用
    values_snapshot = copy.deepcopy(dict(values))

    # 按定义分组 → 便于按记录序查"这条记录命中了哪些事件"
    events = getattr(matches, "events", ()) or ()
    hits_by_record: dict[str, list[Any]] = {}
    definition_order: list[str] = []
    for one in events:
        event_id = str(getattr(one, "eventId", "") or "")
        definition_order.append(event_id)
        for hit in (getattr(one, "hits", ()) or ()):
            rid = str(getattr(hit, "recordId", "") or "")
            hits_by_record.setdefault(rid, []).append(hit)

    # **R203（ORDER01）：`record_order` 是唯一排序依据，绝不补造。**
    #
    # 之前"匹配里出现但 record_order 缺失就追加到末尾"是**凭空编顺序** ——
    # 而 record_order 来自同一次捕获的真实记录顺序。任何 hit 的 recordId
    # 不在里面，说明快照与匹配不是同一次捕获，**整批拒绝**。
    ordered_records: list[str] = []
    seen: set[str] = set()
    for rid in record_order:
        key = str(rid)
        if key != "" and key not in seen:
            seen.add(key)
            ordered_records.append(key)
    missing = [rid for rid in hits_by_record if rid not in seen]
    if missing:
        return _fail("record_order_mismatch",
                     "匹配里的记录不在本次捕获的 record_order 中（"
                     + "、".join(sorted(missing)[:5])
                     + "）：快照与匹配不是同一次捕获",
                     session_id=session_id,
                     match_id=str(getattr(matches, "matchId", "") or ""),
                     author_digest=str(getattr(matches, "authorDigest", "") or ""),
                     revision=int(snapshot_revision or 0))

    items: list[ConditionBatchItem] = []
    has_errors = False
    for rid in ordered_records:
        hits = hits_by_record.get(rid, [])
        if not hits:
            continue
        # 同一记录内按**事件定义顺序**
        hits.sort(key=lambda h: definition_order.index(
            str(getattr(h, "eventId", "") or ""))
            if str(getattr(h, "eventId", "") or "") in definition_order
            else len(definition_order))
        for hit in hits:
            event_id = str(getattr(hit, "eventId", "") or "")
            target = str(getattr(hit, "targetInstance", "") or "")
            segment = str(getattr(hit, "segment", "") or "")
            if not bool(getattr(hit, "matched", False)):
                # 83 已判定这条不接收 → **不调求值器**，保它的具名原因
                reason_key = _hit_reason(hit)
                items.append(ConditionBatchItem(
                    recordId=rid, eventId=event_id, targetInstance=target,
                    segment=segment, evaluated=False, conditionKind=reason_key,
                    ok=False,
                    # **R203**：用 `MatchHit.reason` 原文，通用说明不覆盖它
                    reason=_hit_message(hit, reason_key),
                    exitId="", target="", diagnostics=(), conflicted=(),
                ))
                continue
            # **合法 matched 才求条件**，且**复用既有求值器**
            outcome = preview_event_condition(compiled, event_id, values_snapshot)
            kind = str(outcome.get("kind", "") or "")
            ok = bool(outcome.get("ok", False))
            if kind == "error":
                has_errors = True
            # **R203（RESULT01）**：真实 `diagnostics` 是**字符串列表**，原样收；
            # 同时收 `conflicted`（冲突出口 id 列表），不能只剩一个 ok=False。
            raw_diags = outcome.get("diagnostics") or ()
            diags: list[str] = []
            if isinstance(raw_diags, _SequenceABC) and not isinstance(raw_diags, (str, bytes)):
                for one in raw_diags:
                    diags.append(one if isinstance(one, str) else str(one))
            elif isinstance(raw_diags, dict):
                # 防御：万一将来改成 Mapping，也收成可读字符串
                for key, value in raw_diags.items():
                    diags.append(f"{key}: {value}")
            raw_conf = outcome.get("conflicted") or ()
            conflicted: list[str] = []
            if isinstance(raw_conf, _SequenceABC) and not isinstance(raw_conf, (str, bytes)):
                for one in raw_conf:
                    conflicted.append(str(one))
            items.append(ConditionBatchItem(
                recordId=rid, eventId=event_id, targetInstance=target,
                segment=segment, evaluated=True, conditionKind=kind, ok=ok,
                reason=str(outcome.get("reason", "") or ""),
                exitId=str(outcome.get("exitId", "") or ""),
                target=str(outcome.get("target", "") or ""),
                diagnostics=tuple(diags),
                conflicted=tuple(conflicted),
            ))

    if not items:
        # 有记录但没有任何「记录 × 事件」项：**明说没有**，不伪造成"全部通过"
        return RegionConditionBatchView(
            ok=True,
            sessionId=session_id,
            matchId=str(getattr(matches, "matchId", "") or ""),
            authorDigest=str(getattr(matches, "authorDigest", "") or ""),
            revision=int(snapshot_revision or 0),
            flowStates=_flow_pairs(flow_states),
            flowInstances=_flow_pairs(flow_instances),
            recordCount=len(ordered_records),
            items=(),
            hasErrors=False,
            diagnostics=({"code": "no_items", "where": "batch",
                          "message": "这份快照里没有可评估的「记录 × 事件」"},
                         ),
        )

    return RegionConditionBatchView(
        ok=True,
        sessionId=session_id,
        matchId=str(getattr(matches, "matchId", "") or ""),
        authorDigest=str(getattr(matches, "authorDigest", "") or ""),
        revision=int(snapshot_revision or 0),
        flowStates=_flow_pairs(flow_states),
        flowInstances=_flow_pairs(flow_instances),
        recordCount=len(ordered_records),
        items=tuple(items),
        hasErrors=has_errors,
        diagnostics=(),
    )


def batch_to_json(view: RegionConditionBatchView) -> dict[str, Any]:
    """公开 JSON：**全是纯值**，不含任何可反写的引用。"""
    return {
        "ok": view.ok,
        "sessionId": view.sessionId,
        "matchId": view.matchId,
        "authorDigest": view.authorDigest,
        "revision": view.revision,
        "flowStates": [[a, b] for a, b in view.flowStates],
        "flowInstances": [[a, b] for a, b in view.flowInstances],
        "recordCount": view.recordCount,
        "hasErrors": view.hasErrors,
        "items": [
            {
                "recordId": one.recordId,
                "eventId": one.eventId,
                "targetInstance": one.targetInstance,
                "segment": one.segment,
                "evaluated": one.evaluated,
                "conditionKind": one.conditionKind,
                "ok": one.ok,
                "reason": one.reason,
                "exitId": one.exitId,
                "target": one.target,
                # **R203**：独立列表（字符串诊断 + 冲突出口 id 列表）
                "diagnostics": [str(d) for d in one.diagnostics],
                "conflicted": [str(c) for c in one.conflicted],
            }
            for one in view.items
        ],
        "diagnostics": [dict(d) for d in view.diagnostics],
    }
