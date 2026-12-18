"""设施升级与回收（P5，TASK-13 内核侧第二批）。

设施以区域库存表达：`stocks["facility:<id>"]` 即该设施的等级（0 表示未建，不保留键）。
这样升级/回收直接复用 `domain/region.adjust_quantity` 的库存语义（整数增量、下限与容量
上限核验），不新增契约字段，也不引入第二套计量。

语义（B 决定，记入 docs/15）：
- `upgrade_facility` 等级 +1，达到 `max_level` 后拒绝；容量若在区域 `capacities` 中用同名键
  声明，则还受该容量约束。
- `recycle_facility` 把设施整体移除（删除键），未建时拒绝；本批不做返还，返还与代价属于
  规则包（TASK-15）。
- 任一失败都不改变区域与对局状态（不可变值对象）。
"""
from __future__ import annotations

from dataclasses import replace
from typing import Mapping

from rules_v1.domain import region as region_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState, RegionState

FACILITY_PREFIX = "facility:"


def _key(facility_id: str) -> str:
    if not facility_id:
        raise BusinessFailure("BUSINESS-001", "facility id required")
    return f"{FACILITY_PREFIX}{facility_id}"


def facility_level(region: RegionState, facility_id: str) -> int:
    """该区域某设施当前等级；未建为 0。"""
    return int(region.stocks.get(_key(facility_id), 0))


def list_facilities(region: RegionState) -> tuple[tuple[str, int], ...]:
    """该区域已建设施（按 id 排序），只列等级大于 0 的项。"""
    items = []
    for key, level in region.stocks.items():
        if key.startswith(FACILITY_PREFIX) and level > 0:
            items.append((key[len(FACILITY_PREFIX):], int(level)))
    return tuple(sorted(items))


def _region(state: MatchState, region_id: str) -> RegionState:
    if region_id not in state.regions:
        raise BusinessFailure("BUSINESS-001", f"unknown region {region_id}")
    return state.regions[region_id]


def _with_region(state: MatchState, region: RegionState) -> MatchState:
    return replace(state, regions={**state.regions, region.region_id: region})


def upgrade_facility(state: MatchState, region_id: str, facility_id: str,
                     max_level: int = 3) -> MatchState:
    """设施等级 +1；已到上限、容量受限或参数非法时拒绝且状态不变。"""
    if max_level < 1:
        raise BusinessFailure("BUSINESS-001", "max_level must be positive")
    region = _region(state, region_id)
    key = _key(facility_id)
    current = facility_level(region, facility_id)
    if current >= max_level:
        raise BusinessFailure("BUSINESS-001",
                              f"facility {facility_id} already at max level {max_level}")
    upgraded = region_domain.adjust_quantity(region, "stock", key, 1, attachments=state.attachments)
    return _with_region(state, upgraded)


def recycle_facility(state: MatchState, region_id: str, facility_id: str) -> MatchState:
    """移除设施；未建或区域未知时拒绝且状态不变。"""
    region = _region(state, region_id)
    key = _key(facility_id)
    if facility_level(region, facility_id) <= 0:
        raise BusinessFailure("BUSINESS-001", f"facility {facility_id} is not built")
    stocks = {k: v for k, v in region.stocks.items() if k != key}
    return _with_region(state, replace(region, stocks=stocks))


__all__ = [
    "FACILITY_PREFIX", "facility_level", "list_facilities",
    "upgrade_facility", "recycle_facility",
]
