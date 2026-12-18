"""直线/环地图只读查询（P1）。

地点用 (map_id, location_id) 精确定位；neighbor/distance/walk/path 为只读查询。
walk 按方向与步数返回每次访问（环上绕圈、保留重复访问）；distance 支持指定方向
或最短（环）。
"""
from __future__ import annotations

from dataclasses import dataclass

from rules_v1.domain.errors import BusinessFailure


@dataclass(frozen=True)
class MapState:
    map_id: str
    locations: tuple[str, ...]  # 顺序地点
    is_ring: bool = False

    def _index(self, location_id: str) -> int:
        if location_id not in self.locations:
            raise BusinessFailure("BUSINESS-001", f"unknown location {location_id}")
        return self.locations.index(location_id)

    def neighbor(self, location_id: str, direction: str) -> str | None:
        """返回指定方向的邻居；直线端点或空图返回 None。direction ∈ {prev, next}。"""
        if not self.locations:
            return None
        i = self._index(location_id)
        n = len(self.locations)
        if direction == "next":
            if i + 1 < n:
                return self.locations[i + 1]
            return self.locations[0] if self.is_ring else None
        if direction == "prev":
            if i - 1 >= 0:
                return self.locations[i - 1]
            return self.locations[-1] if self.is_ring else None
        raise BusinessFailure("BUSINESS-001", f"unknown direction {direction}")

    def walk(self, start: str, direction: str, steps: int) -> list[str]:
        """从 start 沿 direction 走 steps 步，返回每一步访问的地点（不含起点）。

        环上绕圈保留重复访问；直线越界报 BusinessFailure。
        """
        if not self.locations:
            raise BusinessFailure("BUSINESS-001", "empty map")
        if steps < 0:
            raise BusinessFailure("BUSINESS-001", "steps must be non-negative")
        if direction not in ("next", "prev"):
            raise BusinessFailure("BUSINESS-001", f"unknown direction {direction}")
        cur = self._index(start)
        n = len(self.locations)
        step = 1 if direction == "next" else -1
        out: list[str] = []
        for _ in range(steps):
            cur = (cur + step) % n if self.is_ring else cur + step
            if not self.is_ring and (cur < 0 or cur >= n):
                raise BusinessFailure("BUSINESS-001", "walk out of line map")
            out.append(self.locations[cur])
        return out

    def distance(self, a: str, b: str, direction: str | None = None) -> int:
        """距离；direction 指定时按方向（环上步数），None 时最短（环取较短者）。"""
        ia = self._index(a)
        ib = self._index(b)
        if direction == "next":
            return (ib - ia) % len(self.locations) if self.is_ring else ib - ia
        if direction == "prev":
            return (ia - ib) % len(self.locations) if self.is_ring else ia - ib
        if direction is not None:
            raise BusinessFailure("BUSINESS-001", f"unknown direction {direction}")
        if self.is_ring:
            n = len(self.locations)
            d = abs(ia - ib)
            return min(d, n - d)
        return abs(ia - ib)

    def path(self, a: str, b: str) -> list[str]:
        """从 a 到 b 的路径（含起终点）；环按较短方向，直线按下标方向。"""
        if not self.locations:
            raise BusinessFailure("BUSINESS-001", "empty map")
        ia = self._index(a)
        ib = self._index(b)
        n = len(self.locations)
        if self.is_ring:
            forward = (ib - ia) % n
            backward = (ia - ib) % n
            step = 1 if forward <= backward else -1
            out = [self.locations[ia]]
            cur = ia
            while cur != ib:
                cur = (cur + step) % n
                out.append(self.locations[cur])
            return out
        step = 1 if ib >= ia else -1
        out = []
        cur = ia
        while True:
            out.append(self.locations[cur])
            if cur == ib:
                break
            cur += step
        return out


__all__ = ["MapState", "neighbor", "distance", "walk", "path"]


def neighbor(m: MapState, location_id: str, direction: str) -> str | None:
    return m.neighbor(location_id, direction)


def distance(m: MapState, a: str, b: str, direction: str | None = None) -> int:
    return m.distance(a, b, direction)


def walk(m: MapState, start: str, direction: str, steps: int) -> list[str]:
    return m.walk(start, direction, steps)


def path(m: MapState, a: str, b: str) -> list[str]:
    return m.path(a, b)
