"""R211 / PLAN 86 第 2 步：**纯裁决**（内部协议 `region-arbitration/1`）。

输入 = 85 冻结出来的 `RegionCheckpoint`（含候选的不可变额度键与 `max`）
       ＋ 一份额度快照 ＋ 一个随机源。

输出 = `RegionArbitrationPlan`：每候选终态、抽签参与项与结果、额度增量、
       **稳定事项序**。

边界（PLAN 明写，务必守住）：

- **纯函数**：不写会话、不动 runtime、不占额度、不入队；**不问服务**。
- **不重判资格**：候选是 85 冻结的；这里只做**裁决**（超限/冲突/抽签）。
- **复用 `competition.conflicts`**：不另发明冲突判据。
- **非传递相容**：淘汰只作用于**直接邻居**；孤立项与不相邻项**不受牵连**。
- **孤立项不抽签**：没有冲突边可抽的时候**不消耗随机**。
- **共享额度联合占用**：一组相容候选占同一额度键时，
  **全成或全不变** —— 任何一项不够就整组不占。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .competition import Candidate, conflicts

# 内部协议版本（PLAN 86 发布）
ARBITRATION_PROTOCOL_VERSION = "region-arbitration/1"

# 每个候选的终态
PICKED = "picked"            # 获选（可入队）
OVER_QUOTA = "over_quota"    # 该额度键已满
OUTRANKED = "outranked"      # 同级冲突里抽签输了
LOST_TO_LAYER = "lost_to_layer"  # 更高优先级层已占满（本层整层让位时用）
REJECTED = "rejected"        # 资格或配置上不允许裁决（保原诊断）

# 计划层：从上到下先剔超限
LAYER_PRIORITY = "priority"


@dataclass(frozen=True)
class QuotaKey:
    """一个**不可变**额度键（服务内键）。

    `period_instance` 由调用方按**真实**来源给出（state 用 freeze 捕获的实状态、
    flow 核真实寿命、round 用真实代次）—— 本模块**不猜**，也不从定义名推。
    """

    event_id: str
    period_kind: str          # state / flow / match / round
    period_instance: str      # 真实实例标识
    owner_id: str = ""        # 空 = 本事件共享额度


@dataclass(frozen=True)
class QuotaSnapshot:
    """额度快照：`key -> 已用量`。**只读**，本模块不改它。"""

    used: Mapping[tuple[str, str, str, str], int] = field(default_factory=dict)

    def used_of(self, key: QuotaKey) -> int:
        return int(self.used.get((key.event_id, key.period_kind,
                                  key.period_instance, key.owner_id), 0) or 0)


@dataclass(frozen=True)
class ArbitrationItem:
    """一个候选的裁决结果。"""

    candidate_id: str
    key: tuple[str, str, str]        # (recordId, eventId, targetInstance)
    order: int                       # 冻结时的稳定序
    status: str                      # picked / over_quota / outranked / rejected
    reason: str = ""
    quota_key: QuotaKey | None = None
    quota_max: int | None = None
    quota_used_before: int = 0
    quota_used_after: int = 0
    drew: bool = False               # 是否**参与**抽签
    draw_rank: int | None = None     # 抽签给定次序（1 起）


@dataclass(frozen=True)
class RegionArbitrationPlan:
    """一次裁决的完整结果（**不可变**）。"""

    protocol_version: str
    checkpoint_id: str
    items: tuple[ArbitrationItem, ...]
    # **稳定事项序**：获选项按此序入队（冻结 order 为主键，同一 order 不重排）
    queue_order: tuple[str, ...] = ()
    # 额度增量：`key -> +n`（本计划**拟**占用，安装与否由调用方决定）
    quota_delta: tuple[tuple[QuotaKey, int], ...] = ()
    # 抽签记录（无冲突时为空，**不耗随机**）
    #
    # **R216**：扁平两个列表在**多轮**时看不出归属，所以另存 `draw_rounds`
    # 逐轮记录（那一轮**实际参与**的候选与**结果**）——
    # 扁平的 `draw_participants`/`draw_result` 保留给老调用方，不删。
    draw_participants: tuple[str, ...] = ()
    draw_result: tuple[str, ...] = ()
    # 逐轮：`(参与集合, 结果)`
    draw_rounds: tuple[tuple[tuple[str, ...], str], ...] = ()
    diagnostics: tuple[dict[str, str], ...] = ()

    # 确定顺序的直接竞争边，完整保留冻结批次中的结构。
    conflict_edges: tuple[tuple[str, str], ...] = ()

    @property
    def picked(self) -> tuple[ArbitrationItem, ...]:
        return tuple(one for one in self.items if one.status == PICKED)


def _stable_order_key(one: Any) -> tuple[int, str]:
    """稳定序：`order` 为主，`candidate_id` 兜底（不靠字典顺序）。"""
    return (int(getattr(one, "order", 0) or 0),
            str(getattr(one, "candidate_id", "") or ""))


def _as_competition_candidate(item: Any) -> Candidate:
    """把冻结候选适配成 `competition.conflicts` 的形状。

    **只借判据，不改语义**：`depends`/`exits` 都是精确实例元组，
    转成集合后才能做交集判定。
    """
    return Candidate(
        id=str(getattr(item, "candidate_id", "") or ""),
        depends=frozenset(getattr(item, "depends", ()) or ()),
        exits=frozenset(getattr(item, "exits", ()) or ()),
    )


def _draw_order(candidates: Sequence[Any], draw_source: Any) -> list[str]:
    """用**给定**随机源排一次序。

    - 空集合 → **不耗随机**，直接返回空；
    - 单项 → **不耗随机**（没有可抽的）；
    - 多项 → 逐项从 `draw_source` 取数排序（同样的源 → 同样结果）。
    """
    ids = [str(getattr(one, "candidate_id", "") or "") for one in candidates]
    if len(ids) <= 1:
        return ids
    keyed = []
    for one in ids:
        keyed.append((draw_source.randbelow(1 << 30), one))
    keyed.sort()
    return [one for _, one in keyed]


def prepare_region_arbitration(
    checkpoint: Any,
    quota_snapshot: QuotaSnapshot,
    draw_source: Any,
    *,
    quota_keys: Mapping[str, QuotaKey] | None = None,
    quota_keys_by_candidate: Mapping[str, Sequence[QuotaKey]] | None = None,
    quota_maxes: Mapping[str, int] | None = None,
) -> RegionArbitrationPlan:
    """按冻结检查点做**纯裁决**。

    **两种传键方式**（R213-ARBITRATION01）：

    - `quota_keys`：一个候选**一个**键（共享额度、或按 `actor`/`proposer` 单人）；
    - `quota_keys_by_candidate`：一个候选**多个**键
      （`playersExpr` 的联合玩家 —— **先去重再持多个键**）；
    - 两者都没给该候选 → **不限次**（无需额度键或账目），不是错误。

    所有键与 max 都由调用方按**真实来源**解析好传进来（85 捕获的实状态、
    真实流程寿命、真实代次）—— 本模块不解析来源，也不从定义名推断实例。
    """
    single = dict(quota_keys or {})
    many = dict(quota_keys_by_candidate or {})
    maxes = dict(quota_maxes or {})
    keys_by_candidate: dict[str, tuple[QuotaKey, ...]] = {}
    for cid, key in single.items():
        keys_by_candidate[cid] = (key,)
    for cid, seq in many.items():
        # 显式多键优先；**去重**（同一玩家出现两次不该算两个额度）
        deduped: list[QuotaKey] = []
        seen: set[tuple[str, str, str, str]] = set()
        for key in seq:
            slot = (key.event_id, key.period_kind, key.period_instance,
                    key.owner_id)
            if slot in seen:
                continue
            seen.add(slot)
            deduped.append(key)
        keys_by_candidate[cid] = tuple(deduped)
    candidates = sorted(
        (one for one in (getattr(checkpoint, "candidates", ()) or ())),
        key=_stable_order_key)

    diagnostics: list[dict[str, str]] = []
    # 本地额度账：从快照起步，裁决过程中累加（**不动** quota_snapshot）
    working: dict[tuple[str, str, str, str], int] = dict(quota_snapshot.used)

    def _used(key: QuotaKey) -> int:
        return int(working.get((key.event_id, key.period_kind,
                                key.period_instance, key.owner_id), 0) or 0)

    def _bump(key: QuotaKey, amount: int) -> None:
        slot = (key.event_id, key.period_kind, key.period_instance, key.owner_id)
        working[slot] = _used(key) + amount

    results: dict[str, ArbitrationItem] = {}
    picked_ids: list[str] = []
    draw_participants: list[str] = []
    draw_result: list[str] = []
    # **R216**：逐轮记录（那一轮实际参与的候选 + 结果）
    draw_rounds: list[tuple[tuple[str, ...], str]] = []
    # **R218**：**累积**的抽签排名 —— 一个候选可能在第 1 轮参与抽签、
    # 第 2 轮在"无冲突边"里按稳定序获选；那时 `rank_of` 会重置成空，
    # 于是它被标成"未参与抽签"（C 报的就是这条：C 参加首轮却标未参与）。
    drew_ranks: dict[str, int] = {}

    # ---- ① 候选集合（**R213**：没额度键 = 不限次，不是拒绝）----
    #
    # 85 的 `prepare_region_checkpoint` 只把**能解析来源**的候选交过来；
    # 这里若某候选**没有**键，按 PLAN 86 的语义就是**不限次**
    # （"不限次无需额度键或账目"）。
    candidates = [one for one in candidates
                  if str(getattr(one, "candidate_id", "") or "") != ""]

    # ==== 主循环（R213-ARBITRATION01 校正后的规则）====
    #
    # 每一轮：
    # 1. 取**尚存的最高优先级层**；
    # 2. 该层里若存在**真实冲突端点**，从这些端点按抽签取一项；
    #    该层没有冲突边 → 取**稳定顺序首项**（**不耗随机**）；
    # 3. 选中项**立即原子地**计划它的**全部**玩家额度键：
    #    **任何一个键不足就只淘汰这个候选、不扣任何键**；
    # 4. 成功则扣减，并把它**直接冲突邻居**从**全部剩余层**移除（非传递）；
    # 5. 重复到所有层都空。
    #
    # 这样"不同候选争同一末次"时，**稳定序先到者获选**；
    # "单候选多玩家"才要求联合全成。
    available: dict[str, Any] = {}
    keys_of: dict[str, tuple[QuotaKey, ...]] = {}
    for one in candidates:
        cid = str(getattr(one, "candidate_id", "") or "")
        available[cid] = one
        # 一个候选可以持**零个**（不限次）或**多个**（联合玩家）额度键
        multi = keys_by_candidate.get(cid, ())
        keys_of[cid] = tuple(multi)

    adapted = {cid: _as_competition_candidate(one)
               for cid, one in available.items()}

    # 只在冻结实例退出与执行依赖相交时连边。共写资源留给各段重验前提。
    candidate_ids = tuple(adapted)
    neighbors: dict[str, set[str]] = {cid: set() for cid in candidate_ids}
    edges: list[tuple[str, str]] = []
    for index, left in enumerate(candidate_ids):
        for right in candidate_ids[index + 1:]:
            if conflicts(adapted[left], adapted[right]):
                edges.append((left, right))
                neighbors[left].add(right)
                neighbors[right].add(left)

    def _max_of(cid: str) -> int:
        return int(maxes.get(cid, 0))

    def _used_slot(key: QuotaKey | None) -> int:
        if key is None:
            return 0
        return int(working.get((key.event_id, key.period_kind,
                                key.period_instance, key.owner_id), 0) or 0)

    def _quota_blocker(cid: str) -> QuotaKey | None:
        """返回第一份已满的玩家额度，或准许候选占用全部去重键。"""
        maximum = _max_of(cid)
        return next((key for key in keys_of[cid] if _used(key) >= maximum), None)

    while available:
        # 1. 尚存最高层
        top = max(available.values(),
                  key=lambda one: float(getattr(one, "priority", 0) or 0))
        top_priority = float(getattr(top, "priority", 0) or 0)
        layer_ids = sorted(
            (cid for cid, one in available.items()
             if float(getattr(one, "priority", 0) or 0) == top_priority),
            key=lambda cid: _stable_order_key(available[cid]))

        # **R214-ARBITRATION01**：**先按最新计划账剔除本层已超限的项**，
        # 再算冲突端点。否则"额度已满的项"仍会参与抽签，
        # 把本可直接获选的对手拖进随机（并且白耗随机）。
        checked: list[str] = []
        for cid in layer_ids:
            blocker = _quota_blocker(cid)
            if blocker is None:
                checked.append(cid)
            else:
                one = available[cid]
                used = _used(blocker)
                maximum = _max_of(cid)
                results[cid] = ArbitrationItem(
                    candidate_id=cid,
                    key=tuple(getattr(one, "key", ("", "", "")) or ("", "", "")),
                    order=int(getattr(one, "order", 0) or 0),
                    status=OVER_QUOTA,
                    reason=f"额度不足（{used}+1 > {maximum}）",
                    quota_key=blocker,
                    quota_max=maximum,
                    quota_used_before=used,
                    quota_used_after=used,
                    # **R220**：这一项可能**在前几轮参加过抽签**，后来因为
                    # **共享额度耗尽**才在这里出局 —— 也必须标成已参与，
                    # 否则"首轮参与、后轮因额度出局"会被漏标（C 报的这条）。
                    drew=(cid in drew_ranks),
                    draw_rank=drew_ranks.get(cid))
                del available[cid]
        if not checked:
            continue
        layer_ids = sorted(checked,
                           key=lambda cid: _stable_order_key(available[cid]))
        layer_set = set(layer_ids)

        # 2. 该层的真实冲突端点（**只在未超限的项之间**算）
        endpoints = {cid for cid in layer_ids if neighbors[cid] & layer_set}

        if endpoints:
            pool_ids = sorted(endpoints,
                              key=lambda cid: _stable_order_key(available[cid]))
            order = _draw_order([available[cid] for cid in pool_ids], draw_source)
            winner = order[0]
            draw_participants.extend(pool_ids)
            draw_result.append(winner)
            draw_rounds.append((tuple(pool_ids), winner))
            diagnostics.append({
                "code": "same_priority_conflict",
                "path": f"drawRounds[{len(draw_rounds) - 1}]",
                "message": "相同优先级的事件存在退出依赖冲突：" + "、".join(pool_ids),
            })
            rank_of = {cid: index + 1 for index, cid in enumerate(order)}
            # 累积（**只记第一次**，保留它真正参加的那一轮名次）
            for cid, rank in rank_of.items():
                drew_ranks.setdefault(cid, rank)
        else:
            # **该层无冲突边 → 取稳定顺序首项，不耗随机**
            winner = layer_ids[0]
            rank_of = {}

        # 3. 本轮已校验候选的全部键，期间未改账，现统一计划占用。
        one = available[winner]
        item_key = tuple(getattr(one, "key", ("", "", "")) or ("", "", ""))
        order_value = int(getattr(one, "order", 0) or 0)
        primary = keys_of[winner][0] if keys_of[winner] else None
        before = _used_slot(primary)
        for key in keys_of[winner]:
            _bump(key, 1)

        # 4. 扣减成功 → 记录获选，并把**直接冲突邻居**从**全部剩余层**移除
        results[winner] = ArbitrationItem(
            candidate_id=winner,
            key=item_key,
            order=order_value,
            status=PICKED,
            reason="",
            quota_key=primary,
            quota_max=_max_of(winner) if primary is not None else None,
            quota_used_before=before,
            quota_used_after=_used_slot(primary),
            drew=(winner in drew_ranks),
            draw_rank=drew_ranks.get(winner))
        picked_ids.append(winner)
        del available[winner]

        # **从全部剩余层**移除直接邻居（非传递：不相邻的不动）
        eliminated = neighbors[winner].intersection(available)
        for cid in eliminated:
            other = available[cid]
            pos_key = keys_of[cid][0] if keys_of[cid] else None
            results[cid] = ArbitrationItem(
                candidate_id=cid,
                key=tuple(getattr(other, "key", ("", "", "")) or ("", "", "")),
                order=int(getattr(other, "order", 0) or 0),
                status=OUTRANKED,
                reason=f"与获选项 {winner} 直接冲突",
                quota_key=pos_key,
                quota_max=_max_of(cid) if pos_key is not None else None,
                quota_used_before=(int(working.get((
                    pos_key.event_id, pos_key.period_kind,
                    pos_key.period_instance, pos_key.owner_id), 0) or 0)
                    if pos_key is not None else 0),
                quota_used_after=(int(working.get((
                    pos_key.event_id, pos_key.period_kind,
                    pos_key.period_instance, pos_key.owner_id), 0) or 0)
                    if pos_key is not None else 0),
                drew=(cid in drew_ranks),
                draw_rank=drew_ranks.get(cid))
            del available[cid]


    # ---- ⑤ 稳定事项序：获选项按**冻结 order** 排（同一 order 用 id 兜底）----
    queue_order = tuple(sorted(
        picked_ids,
        key=lambda cid: _stable_order_key(
            type("_S", (), {"order": results[cid].order,
                            "candidate_id": cid})())))

    # ---- ⑥ 额度增量（本计划**拟**占用）----
    #
    # **R213**：一个候选可能持有**多个**键（联合玩家），
    # 增量必须把它**全部**键都算进去 —— 只算主键会漏计另外几名玩家。
    delta: dict[QuotaKey, int] = {}
    for cid in picked_ids:
        for key in keys_of.get(cid, ()):
            delta[key] = delta.get(key, 0) + 1

    return RegionArbitrationPlan(
        protocol_version=ARBITRATION_PROTOCOL_VERSION,
        checkpoint_id=str(getattr(checkpoint, "checkpoint_id", "") or ""),
        items=tuple(results[cid] for cid in sorted(
            results, key=lambda cid: _stable_order_key(results[cid]))),
        queue_order=queue_order,
        quota_delta=tuple(delta.items()),
        draw_participants=tuple(draw_participants),
        draw_result=tuple(draw_result),
        draw_rounds=tuple(draw_rounds),
        diagnostics=tuple(diagnostics),
        conflict_edges=tuple(edges),
    )


def plan_to_json(plan: RegionArbitrationPlan) -> dict[str, Any]:
    """公开 JSON：camelCase、深复制、**不含内部计划**。"""
    def _key_json(key: QuotaKey | None) -> dict[str, str] | None:
        if key is None:
            return None
        return {"eventId": key.event_id, "periodKind": key.period_kind,
                "periodInstance": key.period_instance,
                "ownerId": key.owner_id}

    return {
        "protocolVersion": plan.protocol_version,
        "checkpointId": plan.checkpoint_id,
        "items": [
            {
                "candidateId": one.candidate_id,
                "key": {"recordId": one.key[0], "eventId": one.key[1],
                        "targetInstance": one.key[2]},
                "order": one.order,
                "status": one.status,
                "reason": one.reason,
                "quotaKey": _key_json(one.quota_key),
                "quotaMax": one.quota_max,
                "quotaUsedBefore": one.quota_used_before,
                "quotaUsedAfter": one.quota_used_after,
                "drew": one.drew,
                "drawRank": one.draw_rank,
            }
            for one in plan.items
        ],
        "queueOrder": list(plan.queue_order),
        "quotaDelta": [
            {"quotaKey": _key_json(key), "amount": amount}
            for key, amount in plan.quota_delta
        ],
        "drawParticipants": list(plan.draw_participants),
        "drawResult": list(plan.draw_result),
        # **R216**：逐轮记录 —— 调用方据此核对"每一轮实际参与集合与结果"，
        # 扁平的上面两个字段保留给老调用方。
        "drawRounds": [
            {"participants": list(names), "winner": winner}
            for names, winner in plan.draw_rounds
        ],
        "diagnostics": [dict(one) for one in plan.diagnostics],
        **({"conflictEdges": [
            {"leftCandidateId": left, "rightCandidateId": right}
            for left, right in plan.conflict_edges
        ]} if plan.conflict_edges else {}),
    }


def plan_fingerprint(plan: RegionArbitrationPlan) -> str:
    """计划指纹：同一输入 + 同一随机源 → 同一指纹（供幂等核对）。"""
    import json as _json
    payload = _json.dumps(plan_to_json(plan), ensure_ascii=False, sort_keys=True)
    return "sha256-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


__all__ = [
    "ARBITRATION_PROTOCOL_VERSION",
    "ArbitrationItem",
    "PICKED", "OVER_QUOTA", "OUTRANKED", "REJECTED",
    "QuotaKey", "QuotaSnapshot",
    "RegionArbitrationPlan",
    "plan_fingerprint", "plan_to_json",
    "prepare_region_arbitration",
]
