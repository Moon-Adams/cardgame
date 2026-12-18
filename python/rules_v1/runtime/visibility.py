"""观察者可见性策略（P6，TASK-14 内核侧第二批）。

给 `MatchRuntime.project` 提供可组合的过滤函数，使投影按观察者裁剪，而运行与执行仍使用
完整内部状态。默认（不配置策略）保持 L0 的全公开行为。

语义（B 决定，记入 docs/15）：
- `owner_visibility(hidden, owners)`：`hidden` 中的成员只对其属主可见；其余成员公开。
- `allowed_invocations(table)`：`table` 登记的调用只对列出的实例可见；未登记的调用公开。
- 两者都返回纯函数，不读取全局状态，便于按对局分别配置与测试。
"""
from __future__ import annotations

from typing import Callable, Iterable, Mapping


def owner_visibility(hidden: Iterable[str], owners: Mapping[str, str]
                     ) -> Callable[[str, str], bool]:
    """隐藏成员仅属主可见；未列入 hidden 的成员对所有观察者可见。"""
    hidden_set = frozenset(hidden)

    def visible(observer_id: str, member: str) -> bool:
        if member not in hidden_set:
            return True
        return owners.get(member) == observer_id

    return visible


def allowed_invocations(table: Mapping[str, Iterable[str]]
                        ) -> Callable[[str, Mapping[str, object]], bool]:
    """按「调用 id → 允许的实例 id」过滤可调用项；未登记的调用保持公开。"""
    normalized = {spec: frozenset(ids) for spec, ids in table.items()}

    def offered(observer_id: str, invocation: Mapping[str, object]) -> bool:
        allowed = normalized.get(str(invocation.get("id")))
        return True if allowed is None else observer_id in allowed

    return offered


__all__ = ["owner_visibility", "allowed_invocations"]
