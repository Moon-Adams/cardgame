"""分叉与终点精确到达路径（P5/P6，TASK-15 第六批）。

飞行棋需要两件现有直线/环模型给不出的能力：**分叉邻接**（同一步可去多个地点）与
**终点精确到达**（步数必须刚好落在终点，超步要拒绝）。本模块只提供路径计算，不定义
“超步后回退多少”“撞子如何处理”等规则内容（属规则包 / A）。

语义（B 决定，记入 docs/15）：
- `branch_path(branches, start, target)`：按邻接表做 BFS 最短路，返回含起终点的元组；
  同层邻居按名称排序，保证结果确定；不可达抛 `BUSINESS_FAILURE`；起点等于终点返回单点。
- `exact_landing(map_state, start, steps, finish, direction="next")`：按直线/环推进 `steps` 步，
  只有**恰好落在 `finish`** 才返回 `True`；直线越界（超步）抛 `BusinessFailure`。
- `advance_exact(map_state, start, steps, direction="next")`：返回逐格访问序列（含起点），
  供需要展示路径的调用方使用；越界同样拒绝。
"""
from __future__ import annotations

from collections import deque
from typing import Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure
from rules_v1.query.map import MapState


def branch_path(branches: Mapping[str, Sequence[str]], start: str,
                target: str) -> tuple[str, ...]:
    """分叉图上的最短路径（含起终点）；不可达明确拒绝。"""
    if start == target:
        if start not in branches and not any(start in peers for peers in branches.values()):
            raise BusinessFailure("BUSINESS-001", f"unknown location {start}")
        return (start,)
    if start not in branches:
        raise BusinessFailure("BUSINESS-001", f"unknown location {start}")
    previous: dict[str, str] = {}
    seen = {start}
    queue: deque[str] = deque([start])
    while queue:
        node = queue.popleft()
        for peer in sorted(branches.get(node, ())):
            if peer in seen:
                continue
            seen.add(peer)
            previous[peer] = node
            if peer == target:
                route = [target]
                cursor = target
                while cursor != start:
                    cursor = previous[cursor]
                    route.append(cursor)
                return tuple(reversed(route))
            queue.append(peer)
    raise BusinessFailure("BUSINESS-001", f"no path from {start} to {target}")


def advance_exact(map_state: MapState, start: str, steps: int,
                  direction: str = "next") -> tuple[str, ...]:
    """按直线/环推进 steps 步并返回访问序列（含起点）；越界（超步）拒绝。"""
    if steps < 0:
        raise BusinessFailure("BUSINESS-001", "steps must be non-negative")
    visited = tuple(map_state.walk(start, direction, steps))  # 直线越界在此抛出
    return (start,) + visited


def exact_landing(map_state: MapState, start: str, steps: int, finish: str,
                  direction: str = "next") -> bool:
    """只有恰好落在 finish 才为 True；超步（直线越界）拒绝而不是返回 False。"""
    route = advance_exact(map_state, start, steps, direction)
    return route[-1] == finish


__all__ = ["branch_path", "advance_exact", "exact_landing"]
