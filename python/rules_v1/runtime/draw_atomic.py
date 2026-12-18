"""抽牌/罚牌原子组合（P5/P6，TASK-15 第六批）。

UNO 的“罚抽 N 张”、麻将的“摸牌”、狼人杀的“发牌”共用同一结构：**从有序牌堆顶部取 N 张，
按原顺序放进目标区域**，且要么整段成功、要么什么都不变。本模块只提供这一组合，不定义
罚抽数量、是否跳过回合等规则内容（属规则包 / A）。

语义（B 决定，记入 docs/15）：
- `draw_top(state, source, target, count)`：`count` 为正整数；从 `source.members` 的**前 N 个**
  （即牌堆序，见 `RegionState.members`）按原顺序转移到 `target`；返回 `(新状态, 抽出成员元组)`。
- 失败（数量非正、区域未知、牌堆不足、目标容量不足、同区抽取）都抛 `BusinessFailure`，
  且不返回部分结果（不可变值对象保证外部看不到半成品）。
- 抽出的成员在目标区域保持原相对顺序，便于“摸到的牌按序入手”。
"""
from __future__ import annotations

from typing import Sequence, Tuple

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState


def draw_top(state: MatchState, source_id: str, target_id: str,
             count: int) -> Tuple[MatchState, Tuple[str, ...]]:
    """从牌堆顶部抽 count 张到目标区域；失败不改状态。"""
    if not isinstance(count, int) or isinstance(count, bool):
        raise BusinessFailure("BUSINESS-001", "count must be an integer")
    if count <= 0:
        raise BusinessFailure("BUSINESS-001", "count must be positive")
    if source_id == target_id:
        raise BusinessFailure("BUSINESS-001", "cannot draw from the target region itself")
    for region_id in (source_id, target_id):
        if region_id not in state.regions:
            raise BusinessFailure("BUSINESS-001", f"unknown region {region_id}")
    pile = state.regions[source_id]
    if len(pile.members) < count:
        raise BusinessFailure("BUSINESS-001",
                              f"pile has {len(pile.members)} member(s), cannot draw {count}")
    drawn = tuple(pile.members[:count])
    # transfer_members 已在内部校验目标容量与成员归属；失败即抛，不产生部分状态
    updated = match_domain.transfer_members(state, source_id, target_id, drawn)
    return updated, drawn


def draw_penalty(state: MatchState, pile_id: str, player_region: str,
                 count: int) -> Tuple[MatchState, Tuple[str, ...]]:
    """罚抽的语义化别名：与 `draw_top` 同一实现，便于规则包表达“罚 N 张”。"""
    return draw_top(state, pile_id, player_region, count)


__all__ = ["draw_top", "draw_penalty"]
