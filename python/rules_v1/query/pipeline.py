"""有限集合查询流水线（P1）。

有类型有限无环流水线；节点为 source/filter/map/group/count/sum/order/distinct。
同一流水线使用同一依据（快照基准）；数量上限与计算预算按实际元素逐项计量，
超限抛 BudgetExceeded/LimitExceeded（携带节点与计量诊断），调用方保持原状。
"""
from __future__ import annotations

from typing import Any, Callable, Iterable, Sequence


class BudgetExceeded(Exception):
    def __init__(self, node: str, used: int, budget: int):
        self.node = node
        self.used = used
        self.budget = budget
        super().__init__(f"budget exceeded at {node}: used {used} > {budget}")


class LimitExceeded(Exception):
    def __init__(self, node: str, count: int, limit: int):
        self.node = node
        self.count = count
        self.limit = limit
        super().__init__(f"limit exceeded at {node}: {count} > {limit}")


class QueryPipeline:
    """一次查询流水线；所有节点共用一个预算与上限。"""

    def __init__(self, budget: int, source_limit: int, intermediate_limit: int):
        self.budget = budget
        self.source_limit = source_limit
        self.intermediate_limit = intermediate_limit
        self.used = 0

    def charge(self, n: int, node: str) -> None:
        self.used += n
        if self.used > self.budget:
            raise BudgetExceeded(node, self.used, self.budget)

    def source(self, items: Sequence[Any]) -> list[Any]:
        self.charge(1, "source")
        for _ in items:
            self.charge(1, "source")
        if len(items) > self.source_limit:
            raise LimitExceeded("source", len(items), self.source_limit)
        return list(items)

    def filter(self, items: Sequence[Any], predicate: Callable[[Any], bool]) -> list[Any]:
        self.charge(1, "filter")
        result: list[Any] = []
        for x in items:
            self.charge(1, "filter")
            if predicate(x):
                result.append(x)
        self._check_limit(result, "filter")
        return result

    def map(self, items: Sequence[Any], fn: Callable[[Any], Any]) -> list[Any]:
        self.charge(1, "map")
        result: list[Any] = []
        for x in items:
            self.charge(1, "map")
            result.append(fn(x))
        self._check_limit(result, "map")
        return result

    def count(self, items: Sequence[Any]) -> int:
        self.charge(1, "count")
        n = 0
        for _ in items:
            self.charge(1, "count")
            n += 1
        return n

    def sum(self, items: Sequence[Any], key: Callable[[Any], int]) -> int:
        self.charge(1, "sum")
        total = 0
        for x in items:
            self.charge(1, "sum")
            total += key(x)
        return total

    def group(self, items: Sequence[Any], key: Callable[[Any], Any],
              full_domain: Sequence[Any] | None = None) -> dict[Any, list[Any]]:
        """按键分组，成员保持原顺序；full_domain 给定完整分组域时保留零成员空组。"""
        self.charge(1, "group")
        groups: dict[Any, list[Any]] = {k: [] for k in (full_domain or [])}
        for x in items:
            self.charge(1, "group")
            groups.setdefault(key(x), []).append(x)
        self._check_limit(groups, "group")
        return groups

    def order(self, items: Sequence[Any], key: Callable[[Any], Any],
              reverse: bool = False) -> list[Any]:
        """稳定归并排序，同键按原顺序。先逐键求值计费，再逐比较计费后执行。"""
        self.charge(1, "order")
        keys: list[Any] = []
        for x in items:
            self.charge(1, "order")  # 键求值
            keys.append(key(x))

        def merge_sort(idxs: list[int]) -> list[int]:
            n = len(idxs)
            if n <= 1:
                return idxs
            mid = n // 2
            left = merge_sort(idxs[:mid])
            right = merge_sort(idxs[mid:])
            merged: list[int] = []
            i = j = 0
            while i < len(left) and j < len(right):
                self.charge(1, "order")  # 比较
                # 稳定：同键时升序左优先（<=），降序也左优先（>= 取反后 <）
                if reverse:
                    take_left = keys[left[i]] >= keys[right[j]]
                else:
                    take_left = keys[left[i]] <= keys[right[j]]
                if take_left:
                    merged.append(left[i])
                    i += 1
                else:
                    merged.append(right[j])
                    j += 1
            merged.extend(left[i:])
            merged.extend(right[j:])
            return merged

        result = [items[k] for k in merge_sort(list(range(len(items))))]
        self._check_limit(result, "order")
        return result

    def distinct(self, items: Sequence[Any], key: Callable[[Any], Any]) -> list[Any]:
        """按声明键去重，保留第一次出现。"""
        self.charge(1, "distinct")
        seen: set[Any] = set()
        result: list[Any] = []
        for x in items:
            self.charge(1, "distinct")
            k = key(x)
            if k not in seen:
                seen.add(k)
                result.append(x)
        self._check_limit(result, "distinct")
        return result

    def _check_limit(self, items: Any, node: str) -> None:
        n = len(items)
        if n > self.intermediate_limit:
            raise LimitExceeded(node, n, self.intermediate_limit)


__all__ = ["QueryPipeline", "BudgetExceeded", "LimitExceeded"]
