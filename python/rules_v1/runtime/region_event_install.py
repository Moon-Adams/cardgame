"""86 第 3 步（端口侧）：把**获选事项**一次追加进活动端口。

纪律（PLAN 第 3 步）：

- 保留**原有事项、轨迹与断点**（只追加，不重排、不清空）；
- 事项 ID 必须**稳定且不重复**——同一 ID 再来是**幂等**，不是重复入队；
- 本方法**只追加**；额度记账、随机结果与回执由会话一并安装。
"""
from __future__ import annotations

from typing import Any, Sequence

from rules_v1.domain.errors import BusinessFailure

from .event_queue import EventQueue
from .region_event_debug import RegionEventDebugPort, RegionEventItem


def append_items(port: RegionEventDebugPort,
                 items: Sequence[RegionEventItem]) -> tuple[str, ...]:
    """把事项**追加**到端口与队列尾部，返回**实际新增**的 ID 元组。

    - 已在端口里的 ID 跳过（幂等，不重复入队、不重复扣额）；
    - 其它校验（匹配局、作者摘要）沿端口既有规则；
    - **保留**原 `items` / `_by_id` / `trace` / `breakpoints` / `status`。
    """
    if not items:
        return ()

    match_id = port.runtime.state.match_id
    digest = getattr(port.runtime.compiled, "authorDigest", None)

    added: list[RegionEventItem] = []
    seen = set(port._by_id)
    for item in items:
        if not isinstance(item.instance_id, str) or item.instance_id == "":
            raise BusinessFailure(
                "BUSINESS-001", "event item needs a non-empty instance id")
        if item.instance_id in seen:
            continue                     # 幂等：已入队的不再追加
        if item.match_id != match_id:
            raise BusinessFailure(
                "BUSINESS-001",
                f"event item {item.instance_id} belongs to match {item.match_id},"
                f" not {match_id}")
        if digest is not None and item.plan.author_digest != str(digest):
            raise BusinessFailure(
                "BUSINESS-001",
                f"event item {item.instance_id} belongs to another author "
                f"revision")
        seen.add(item.instance_id)
        added.append(item)

    if not added:
        return ()

    port.items = port.items + tuple(added)
    for item in added:
        port._by_id[item.instance_id] = item
    port.queue.pending.extend(one.instance_id for one in added)
    return tuple(one.instance_id for one in added)


def queue_state(port: RegionEventDebugPort) -> dict[str, Any]:
    """当前队列与事项的**只读**摘要（响应与页面用同一份）。"""
    return {
        "pending": list(port.queue.pending),
        "active": port.queue.active,
        "items": [one.instance_id for one in port.items],
        "trace": len(port.trace),
        "breakpoints": sorted(port.breakpoints),
        "status": port.status,
    }


def has_item(port: RegionEventDebugPort, instance_id: str) -> bool:
    return instance_id in port._by_id


def sync_status(port: RegionEventDebugPort) -> None:
    """让端口状态与队列**一致**（C277：不能 pending 有项却报 completed）。

    规则很简单：有 pending 就不是 `completed`；没 pending 且原来不是 `idle`
    就落回 `idle`。只动 `status`，不碰队列与事项。
    """
    pending = bool(getattr(port.queue, "pending", None))
    active = getattr(port.queue, "active", None)
    current = str(getattr(port, "status", "") or "")
    if pending:
        # 有未执行的事项：不能是终态
        if current in ("completed", "done", ""):
            port.status = "idle" if active is None else "running"
        return
    if current in ("completed", "done"):
        port.status = "idle"


def make_queue(pending: Sequence[str] | None = None) -> EventQueue:
    return EventQueue(pending=list(pending or ()))


__all__ = ["append_items", "has_item", "make_queue", "queue_state",
           "sync_status"]
