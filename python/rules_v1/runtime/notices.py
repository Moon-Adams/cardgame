"""实例通知邮箱（P4，TASK-11 后续：跨进程通知的实际投递通道）。

此前 `HostLifecycle.notices` 只**记录**挂起/作废通知，重启后没有任何“哪些还没送达、何时算送达”
的状态，因此跨进程通知实际上没有投递通道。本模块补这一层：

语义（B 决定，记入 docs/15）：
- `post(notice)` 追加通知，位置（下标）稳定；
- `pending()` 返回尚未投递的 `(下标, notice)`，按登记顺序；
- `deliver(index)` 标记已投递；未知下标或重复投递明确拒绝；
- 载荷只存 `{instanceId, kind, reason}` 与已投递下标，可直接进 `HostState` 与快照同事务提交。

范围边界：本模块只提供“登记—待投—确认”的邮箱与持久化；真正的进程间传输（套接字/队列）不在本片，
前端提示也不在本片。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Mapping

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.host_runtime import InstanceNotice


@dataclass(frozen=True)
class NoticeMailbox:
    """实例通知邮箱：已登记通知 + 已投递下标。"""
    notices: tuple[InstanceNotice, ...] = ()
    delivered: frozenset[int] = frozenset()

    def post(self, notice: InstanceNotice) -> "NoticeMailbox":
        return replace(self, notices=self.notices + (notice,))

    def pending(self) -> tuple[tuple[int, InstanceNotice], ...]:
        return tuple((index, notice) for index, notice in enumerate(self.notices)
                     if index not in self.delivered)

    def deliver(self, index: int) -> "NoticeMailbox":
        if index < 0 or index >= len(self.notices):
            raise BusinessFailure("BUSINESS-001", f"unknown notice index {index}")
        if index in self.delivered:
            raise BusinessFailure("BUSINESS-001", f"notice {index} already delivered")
        return replace(self, delivered=self.delivered | {index})

    @property
    def pending_count(self) -> int:
        return len(self.pending())

    @property
    def delivered_count(self) -> int:
        return len(self.delivered)

    def to_payload(self) -> dict[str, object]:
        return {
            "notices": [
                {"instanceId": n.instance_id, "kind": n.kind, "reason": n.reason}
                for n in self.notices
            ],
            "delivered": sorted(self.delivered),
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, object] | None) -> "NoticeMailbox":
        if payload is None:
            return cls()
        if not isinstance(payload, Mapping):
            raise ValueError("mailbox payload must be an object")
        raw_notices = payload.get("notices") or ()
        if not isinstance(raw_notices, (list, tuple)):
            raise ValueError("mailbox notices must be a list")
        try:
            notices = tuple(
                InstanceNotice(str(item["instanceId"]), str(item["kind"]),
                               str(item.get("reason", "")))
                for item in raw_notices)
        except (KeyError, TypeError) as exc:
            raise ValueError(f"invalid notice entry: {exc}") from exc
        raw_delivered = payload.get("delivered") or ()
        if not isinstance(raw_delivered, (list, tuple)):
            raise ValueError("mailbox delivered must be a list")
        delivered: set[int] = set()
        for value in raw_delivered:
            index = int(value)
            if index < 0 or index >= len(notices):
                raise ValueError(f"mailbox delivered index out of range: {index}")
            delivered.add(index)
        return cls(notices=notices, delivered=frozenset(delivered))


__all__ = ["NoticeMailbox"]
