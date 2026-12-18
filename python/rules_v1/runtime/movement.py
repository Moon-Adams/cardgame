"""逐步移动与步工作集（P5，TASK-13 内核侧）。

语义（B 决定，记入 docs/15；R10-04 起按移动发生身份与步闸门执行）：
- **移动发生 ID**：`begin_move` 由调用方提供本局内稳定的事项 ID（`occurrence`），重发同一移动
  复用该 ID，新移动换新 ID。步键包含该 ID 与步序号，因此相同路线的新移动不会碰撞旧工作。
- **一次一步**：本切片 `advance` 每次只推进一步；`steps>1` 明确拒绝，避免循环直接跨过中间地点。
- **步闸门**：每步先登记“地点处理工作”。当前步工作（含其派生二阶工作）未结清时，
  `advance` 拒绝；结清后才能续一步。最后一步也要先结清自己的工作，`is_complete` 才为真。
- **位置/进度/工作一起产出**：`advance` 返回 `(新状态, 新进度, 新工作集)`，三者同源。
- **移送**：`relocate` 改位置并取消当前移动与未执行续步；续步由位置戳检查继续拒绝。
- 资源转换与骰子不受影响。

范围边界：未接入 Flow 控制版本、设施与可视化编辑；不改冻结契约。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Mapping, Sequence

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.query.map import MapState


@dataclass(frozen=True)
class MovementProgress:
    """一次移动的进度：路线、移动发生 ID、已完成步数与取消标记。"""
    piece: str
    map_id: str
    occurrence: str
    route: tuple[str, ...]
    index: int = 0
    cancelled: bool = False
    active_work: str | None = None  # 刚走过那一步的地点处理工作键
    stamp: int = 0                  # begin_move 时该棋子的 membership_revision

    @property
    def origin(self) -> str:
        return self.route[0]

    @property
    def destination(self) -> str:
        return self.route[-1]

    @property
    def position(self) -> str:
        return self.route[self.index]

    @property
    def remaining(self) -> int:
        return 0 if self.cancelled else len(self.route) - 1 - self.index

    @property
    def done(self) -> bool:
        """位置是否已到终点；取消**不算**到达（完成还需步工作结清，见 `is_complete`）。"""
        return self.index >= len(self.route) - 1

    @property
    def step_key(self) -> str | None:
        """下一步的稳定工作键；已完成或已取消时为 None（含移动发生 ID）。"""
        if self.done:
            return None
        return (f"{self.map_id}:{self.occurrence}:{self.index}:"
                f"{self.position}->{self.route[self.index + 1]}")


@dataclass(frozen=True)
class StepWork:
    """步工作集：当前步的地点处理与其派生二阶工作必须全部结清才能续步。

    `movement` 绑定移动发生 ID：延续某次移动必须带它自己的（或首步的）工作集，
    用无关的空工作集续步会被拒绝。
    """
    pending: tuple[str, ...] = ()
    settled: frozenset[str] = frozenset()
    movement: str | None = None

    @property
    def sealed(self) -> bool:
        return not self.pending

    def register(self, key: str, movement: str | None = None) -> "StepWork":
        if not key:
            raise BusinessFailure("BUSINESS-001", "work key required")
        if key in self.settled:
            raise BusinessFailure("BUSINESS-001", f"work {key} already settled")
        if key in self.pending:
            raise BusinessFailure("BUSINESS-001", f"work {key} already pending")
        return replace(self, pending=self.pending + (key,),
                       movement=movement if movement is not None else self.movement)

    def settle(self, key: str, children: Sequence[str] = ()) -> "StepWork":
        """结清一个工作；可同时登记它派生的二阶工作（一次纯变换完成）。"""
        if key not in self.pending:
            raise BusinessFailure("BUSINESS-001", f"work {key} is not pending")
        pending = tuple(item for item in self.pending if item != key)
        for child in children:
            if not child:
                raise BusinessFailure("BUSINESS-001", "work key required")
            if child in self.settled or child in pending:
                raise BusinessFailure("BUSINESS-001", f"work {child} already known")
            pending = pending + (child,)
        return replace(self, pending=pending, settled=self.settled | {key})


def location_work_key(progress: MovementProgress) -> str:
    """刚走过那一步的地点处理工作键；尚未推进或已取消时拒绝。"""
    if progress.cancelled or progress.active_work is None:
        raise BusinessFailure("BUSINESS-001", "movement has no active step work")
    return progress.active_work


def current_step_sealed(progress: MovementProgress, work: StepWork) -> bool:
    """R11-01：当前这一步是否已完整封口（续步与完成共用同一判断）。

    需要同时满足：工作集属于本次移动、`active_work` 存在且已结清、派生工作全部结清。
    旧步即使属于同一次移动也不满足，因此不能冒充本步。
    """
    return (work.movement == progress.occurrence
            and progress.active_work is not None
            and progress.active_work in work.settled
            and not work.pending)


def is_complete(progress: MovementProgress, work: StepWork) -> bool:
    """移动完成 = 未被取消、位置到终点，且**当前步**已完整封口。"""
    if progress.cancelled or not progress.done:
        return False
    return current_step_sealed(progress, work)


def begin_move(state: MatchState, piece: str, map_state: MapState, destination: str,
               owners: Mapping[str, str], actor: str, occurrence: str) -> MovementProgress:
    """规划一次移动；`occurrence` 为本局内稳定的移动发生 ID。"""
    if not occurrence:
        raise BusinessFailure("BUSINESS-001", "movement occurrence id required")
    if piece not in state.placements:
        raise BusinessFailure("BUSINESS-001", f"unknown piece {piece}")
    owner = owners.get(piece)
    if owner is None:
        raise BusinessFailure("BUSINESS-001", f"piece {piece} has no owner")
    if owner != actor:
        raise BusinessFailure("BUSINESS-001", f"piece {piece} is not owned by {actor}")
    origin = state.placements[piece].region_id
    if origin is None:
        raise BusinessFailure("BUSINESS-001", f"piece {piece} is not placed")
    if origin == destination:
        raise BusinessFailure("BUSINESS-001", "already at destination")
    route = tuple(map_state.path(origin, destination))
    return MovementProgress(piece=piece, map_id=map_state.map_id, occurrence=occurrence,
                            route=route,
                            stamp=state.placements[piece].membership_revision)


def advance(state: MatchState, progress: MovementProgress, work: StepWork,
            steps: int = 1) -> tuple[MatchState, MovementProgress, StepWork]:
    """推进一步，返回 (新状态, 新进度, 新工作集)。

    当前步工作未结清时拒绝；本切片只允许一次一步；推进后登记新一步的地点处理工作。
    """
    if progress.cancelled:
        raise BusinessFailure("BUSINESS-001", "movement was cancelled")
    if steps != 1:
        raise BusinessFailure("BUSINESS-001", "this slice advances exactly one step at a time")
    if not work.sealed:
        raise BusinessFailure("BUSINESS-001",
                              f"current step work unsettled: {list(work.pending)}")
    # R11-01：首步允许携带调用方已封口的工作集（随后改绑本移动）；后续步必须用**本步**封口。
    if progress.index > 0:
        if not current_step_sealed(progress, work):
            raise BusinessFailure(
                "BUSINESS-001",
                f"current step is not sealed for movement {progress.occurrence}")
    # 位置戳：棋子被移走又移回（ABA）后，旧进度不得继续
    current_stamp = state.placements.get(progress.piece)
    if current_stamp is None or current_stamp.membership_revision != progress.stamp:
        raise BusinessFailure("BUSINESS-001", "stale movement continuation (position changed)")
    if progress.done:
        raise BusinessFailure("BUSINESS-001", "movement already at destination")
    source = progress.position
    target = progress.route[progress.index + 1]
    moved = match_domain.transfer_members(state, source, target, (progress.piece,))
    taken_key = progress.step_key
    if taken_key is None:
        raise BusinessFailure("BUSINESS-001", "movement has no pending step")
    # 每一步（含最后一步）都先进入地点处理，结清后 is_complete 才为真；
    # 位置戳随本步移动一起更新，这样“移走又移回”会被下一次 advance 识别为陈旧续步。
    updated = replace(progress, index=progress.index + 1,
                      active_work=f"{taken_key}:location",
                      stamp=moved.placements[progress.piece].membership_revision)
    registered = work.register(updated.active_work, updated.occurrence)
    return moved, updated, registered


def relocate(state: MatchState, progress: MovementProgress,
             region_id: str) -> tuple[MatchState, MovementProgress]:
    """强制移送（如入狱）：直接改位置并取消当前移动与未执行续步。"""
    if region_id not in state.regions:
        raise BusinessFailure("BUSINESS-001", f"unknown region {region_id}")
    source = progress.position
    if source == region_id:
        return state, replace(progress, cancelled=True)
    moved = match_domain.transfer_members(state, source, region_id, (progress.piece,))
    return moved, replace(progress, cancelled=True)


def convert_resource(state: MatchState, region_id: str, source_kind: str, target_kind: str,
                     amount: int, rate: int) -> MatchState:
    """按汇率转换同一区域两种余额；不足或参数非法时状态不变。"""
    if region_id not in state.regions:
        raise BusinessFailure("BUSINESS-001", f"unknown region {region_id}")
    if type(amount) is not int or type(rate) is not int or amount <= 0 or rate <= 0:
        raise BusinessFailure("BUSINESS-001", "amount and rate must be positive")
    if source_kind == target_kind:
        raise BusinessFailure("BUSINESS-001", "source and target kinds must differ")
    region = state.regions[region_id]
    held = region.balances.get(source_kind, 0)
    if held < amount:
        raise BusinessFailure("BUSINESS-001", f"insufficient {source_kind}: {held} < {amount}")
    from ..domain.region import adjust_quantity
    reduced = adjust_quantity(region, "balance", source_kind, -amount, attachments=state.attachments)
    return state.with_region(adjust_quantity(reduced, "balance", target_kind, amount * rate,
                                             attachments=state.attachments))

def roll_dice(rng: object, sides: int = 6) -> int:
    """掷骰：使用注入的随机源（`random.Random` 兼容），返回 1..sides。"""
    if sides < 2:
        raise BusinessFailure("BUSINESS-001", "dice needs at least 2 sides")
    return int(rng.randint(1, sides))


__all__ = [
    "MovementProgress", "StepWork", "begin_move", "advance", "relocate",
    "convert_resource", "roll_dice", "location_work_key", "is_complete",
    "current_step_sealed",
]
