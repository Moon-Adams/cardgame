"""17E 立直麻将：牌墙与摸打（ready 1）。

**依据来源与边界**：本片的需求来自 `docs/12-delivery-plan.md` 的 17E 条目
（ready 项「摸打与牌墙」）。`新规则书/场景调研/` 中**没有麻将的 G 场景条目**，
因此这里只实现**纯机制**，不涉及任何麻将业务数值：

- 摸牌复用既有 `draw_atomic.draw_top`（其设计文档即写明服务「麻将的摸牌」），
  不另写一份从牌堆取牌的逻辑；
- 牌墙**顺序有意义**：摸牌取墙头，不能任意挑；
- **牌墙耗尽是事实，不是流局**：`wall_exhausted` 只报告「摸不到牌了」；
  流局条件、听牌、中途流局都属 A/F 的判断，本模块不代签。

明确不在本模块：役/符/番/点数、立直与振听、和牌解释、吃碰杠响应裁决、
荒牌流局与听牌。这些都需要 A 的业务表或 F 的完备性论证。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.runtime.draw_atomic import draw_top


@dataclass(frozen=True)
class DrawResult:
    """一次摸打的结果。"""
    state: MatchState
    drawn: str | None          # 摸到的牌；牌墙已空时为 None
    discarded: str | None      # 打出的牌
    wall_remaining: int


def wall_size(state: MatchState, wall_id: str) -> int:
    """牌墙剩余张数。牌墙不存在时明确报错，不让 `KeyError` 泄漏给调用方。"""
    try:
        region = state.region(wall_id)
    except KeyError:
        raise BusinessFailure("BUSINESS-001", f"unknown wall {wall_id}") from None
    return len(region.members)


def wall_exhausted(state: MatchState, wall_id: str) -> bool:
    """牌墙是否已摸空。

    **这不等于流局**：流局还需要「荒牌」等条件，由 A 决定。这里只回答
    「还能不能摸到牌」。
    """
    return wall_size(state, wall_id) == 0


def draw_one(state: MatchState, wall_id: str, hand_id: str) -> tuple[MatchState, str | None]:
    """从牌墙**墙头**摸一张进手牌；牌墙为空时返回 `(原状态, None)`。

    牌墙为空是**正常终止条件**，不是错误——把它抛成异常会迫使调用方
    在每次摸牌前自己判断，反而容易漏判。返回 `None` 让调用方显式处理。
    """
    if wall_exhausted(state, wall_id):
        return state, None
    moved, drawn = draw_top(state, wall_id, hand_id, 1)
    return moved, drawn[0] if drawn else None


def discard(state: MatchState, hand_id: str, discard_id: str, member: str) -> MatchState:
    """从手牌打出一张到弃牌区。

    **打出的牌必须在手牌里**：否则会出现「凭空打出一张没摸到的牌」。
    同为手牌的同一张牌只能打一次（成员是实体，不是牌面值）。
    """
    hand = state.region(hand_id)
    if member not in hand.members:
        raise BusinessFailure("BUSINESS-001",
                              f"{member} is not in hand {hand_id}")
    return match_domain.transfer_members(state, hand_id, discard_id, (member,))


def take_turn(state: MatchState, wall_id: str, hand_id: str,
              discard_id: str, member: str | None = None) -> DrawResult:
    """一个完整摸打回合：摸一张，再打一张。

    `member` 为 `None` 时**不自动挑牌**——替玩家决定打哪张是业务决定，
    本模块只报告摸到了什么，由调用方决定弃哪张。
    """
    moved, drawn = draw_one(state, wall_id, hand_id)
    if drawn is None:
        return DrawResult(state=moved, drawn=None, discarded=None,
                          wall_remaining=wall_size(moved, wall_id))
    if member is None:
        return DrawResult(state=moved, drawn=drawn, discarded=None,
                          wall_remaining=wall_size(moved, wall_id))
    final = discard(moved, hand_id, discard_id, member)
    return DrawResult(state=final, drawn=drawn, discarded=member,
                      wall_remaining=wall_size(final, wall_id))


__all__ = ["DrawResult", "discard", "draw_one", "take_turn", "wall_exhausted",
           "wall_size"]
