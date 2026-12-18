"""资产/状态标记（P5/P6，TASK-15 第二批）。

六包里大富翁的抵押、立直麻将的立直/振听、狼人杀的身份公开，都是同一类需求：给对象挂一个
**幂等可查的状态标记**，并能在段提交里持久化。本模块只提供通用标记集合，不定义任何具体
标记的业务含义（含义由规则包决定）。

语义（B 决定，记入 docs/15）：
- 标记是 `entity -> frozenset(mark)`；`grant` 重复挂同一标记明确拒绝（防止重复抵押/重复立直
  这类幂等 bug），`revoke` 未挂时同样拒绝。
- 查询：`has`/`all_of`/`entities_with`（后者按实体 id 排序，结果确定）。
- 可整体塞进 `HostState.marks`，与所属段共同提交并在重启后恢复。

范围边界：不做标记的时序/有效期（属规则包）、不做与区域的字段级绑定。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Iterable, Mapping

from rules_v1.domain.errors import BusinessFailure


@dataclass(frozen=True)
class Marks:
    """对象 → 标记集合。"""
    by_entity: Mapping[str, frozenset[str]] = field(default_factory=dict)

    def grant(self, entity: str, mark: str) -> "Marks":
        """挂一个标记；重复挂同一标记拒绝。"""
        if not entity or not mark:
            raise BusinessFailure("BUSINESS-001", "entity and mark required")
        current = self.by_entity.get(entity, frozenset())
        if mark in current:
            raise BusinessFailure("BUSINESS-001", f"mark {mark} already on {entity}")
        updated = dict(self.by_entity)
        updated[entity] = current | {mark}
        return replace(self, by_entity=updated)

    def revoke(self, entity: str, mark: str) -> "Marks":
        """撤一个标记；未挂时拒绝。"""
        if not entity or not mark:
            raise BusinessFailure("BUSINESS-001", "entity and mark required")
        current = self.by_entity.get(entity, frozenset())
        if mark not in current:
            raise BusinessFailure("BUSINESS-001", f"mark {mark} not on {entity}")
        remaining = current - {mark}
        updated = dict(self.by_entity)
        if remaining:
            updated[entity] = remaining
        else:
            updated.pop(entity, None)
        return replace(self, by_entity=updated)

    def has(self, entity: str, mark: str) -> bool:
        return mark in self.by_entity.get(entity, frozenset())

    def all_of(self, entity: str, marks: Iterable[str]) -> bool:
        current = self.by_entity.get(entity, frozenset())
        return all(mark in current for mark in marks)

    def entities_with(self, mark: str) -> tuple[str, ...]:
        return tuple(sorted(entity for entity, marks in self.by_entity.items() if mark in marks))

    def to_payload(self) -> dict[str, list[str]]:
        return {entity: sorted(marks) for entity, marks in sorted(self.by_entity.items())}

    @classmethod
    def from_payload(cls, payload: Mapping[str, object] | None) -> "Marks":
        """按载荷还原；形状不符抛 ValueError（持久化数据问题，不是业务拒绝）。"""
        if payload is None:
            return cls()
        if not isinstance(payload, Mapping):
            raise ValueError("marks payload must be an object")
        by_entity: dict[str, frozenset[str]] = {}
        for entity, marks in payload.items():
            if not isinstance(marks, (list, tuple)):
                raise ValueError("marks entry must be a list")
            by_entity[str(entity)] = frozenset(str(mark) for mark in marks)
        return cls(by_entity=by_entity)


__all__ = ["Marks"]
