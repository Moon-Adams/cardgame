"""P1 实例数据结构（不可变状态）。

运行状态按不可变值对象表达；domain 层方法对其做纯变换并返回新状态，
失败抛 BusinessFailure，保留调用前的状态。

放置关系集中保存在 MatchState.placements（按物料身份的放置账）：
membershipRevision 按实例保存并在无区期间保留；区域级另有 order_version
（重排）与 facing_version（翻面），不与位置版本混淆。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Mapping

PLAYER_PARTICIPATION_STATES = ("ready", "playing", "left")


@dataclass(frozen=True)
class PositionStamp:
    """四元位置戳：物料实例身份、membershipRevision、当前区域、mappingRevision。

    无区域时 region_id 为 None、mapping_revision 为固定空值 0。
    """
    instance_id: str
    membership_revision: int
    region_id: str | None
    mapping_revision: int


@dataclass(frozen=True)
class PlacementRecord:
    """单个物料的放置关系账项：所在区域、朝向与放置版本。"""
    region_id: str | None
    facing: str = "face_up"
    membership_revision: int = 0


@dataclass(frozen=True)
class RegionPolicy:
    """作者声明的区域限制，缺省沿用既有区域行为。"""

    ordered: bool | None = None
    member_kinds: tuple[str, ...] | None = None
    balance_kinds: tuple[str, ...] | None = None
    stock_kinds: tuple[str, ...] | None = None
    balance_caps: Mapping[str, int] = field(default_factory=dict)
    stock_caps: Mapping[str, int] = field(default_factory=dict)
    combined_limit: int | None = None
    member_weight: int = 0
    balance_weights: Mapping[str, int] = field(default_factory=dict)
    stock_weights: Mapping[str, int] = field(default_factory=dict)
    visibility: Mapping[str, str] = field(default_factory=dict)
    balance_minimums: Mapping[str, int] = field(default_factory=dict)
    stock_minimums: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class RegionTemplate:
    capacities: Mapping[str, int] = field(default_factory=dict)
    policy: RegionPolicy = field(default_factory=RegionPolicy)


@dataclass(frozen=True)
class RegionState:
    """区域实例不可变状态（区域内容本身）。

    members 为有序成员引用（每引用出现一次）；balances 为资源余额；stocks 为
    按类库存；capacities 为容量上限映射（键为计量单位，缺省无上限）。
    mapping_revision 为空间映射版本；order_version 为顺序版本；facing_version 为
    朝向版本。成员的位置版本在 MatchState.placements 中，不在此处。
    """
    region_id: str
    match_id: str
    definition_id: str
    members: tuple[str, ...] = ()
    balances: Mapping[str, int] = field(default_factory=dict)
    stocks: Mapping[str, int] = field(default_factory=dict)
    capacities: Mapping[str, int] = field(default_factory=dict)
    ordered: bool = False
    mapping_revision: int = 0
    order_version: int = 0
    facing_version: int = 0
    space_ref: object | None = None  # LocationRef | None
    policy: RegionPolicy = field(default_factory=RegionPolicy)
    include_attached_capacity: bool = False


@dataclass(frozen=True)
class MatchState:
    """对局实例不可变状态（P1 切片）。

    placements 为按物料身份的放置账；regions 保存区域内容；member_index 从
    placements 派生成员 → 区域反查索引。owners 与 controllers 分别保存归属与
    控制，以 (目标类型, 目标标识) 区分同名区域和物料。
    """
    match_id: str
    package_ref: str
    semantic_version: str
    lifecycle: str = "preparing"
    regions: Mapping[str, RegionState] = field(default_factory=dict)
    placements: Mapping[str, PlacementRecord] = field(default_factory=dict)
    players: tuple[str, ...] = ()
    seats: Mapping[str, str] = field(default_factory=dict)  # player -> seat
    # **R224/89**：本局**卡牌实例的当前值**（实例 id → 字段名 → 值）。
    # 来源是编译产物的 `cardIndex.initialValues`（定义初值叠加本牌覆盖），
    # 由建局时**独立拷贝**进本局 —— 这样两局之间、两张牌之间互不影响。
    # 缺省为空：旧包（没有卡牌声明）行为完全不变。
    # **R242**：0.2.6 的字段可以是 `integer` / `bool` / `enum`(字符串)，
    # 所以这里**不能写死 `int`** —— 原来标注成 `Mapping[str, int]` 与实际值不符。
    cardValues: Mapping[str, Mapping[str, object]] = field(
        default_factory=dict)
    # **R267-2（选项 A）**：本局每张牌的**当前形态**（实例 id → formId）。
    # 建局时由编译产物的 `cardIndex.instances[id].initialForm` 初始化；
    # 没有形态的实例**不出现**，旧包（无 cardForms）得到空表，行为完全不变。
    # 与 `cardValues` 同一层：`T.FORM` 读它取当前形态、写它更新形态。
    cardForms: Mapping[str, str] = field(default_factory=dict)
    owners: Mapping[tuple[str, str], str | None] = field(default_factory=dict)
    controllers: Mapping[tuple[str, str], tuple[str, ...]] = field(default_factory=dict)
    match_parameters: Mapping[str, int | bool | str] = field(default_factory=dict)
    player_count: tuple[int, int] | None = None
    member_kinds: Mapping[str, str] = field(default_factory=dict)
    participation: Mapping[str, str] = field(default_factory=dict)
    relation_actions: bool = False
    registration_enabled: bool = False
    region_removal_enabled: bool = False
    next_instance_number: int = 1
    reserved_instance_ids: tuple[str, ...] = ()
    retired_region_ids: tuple[str, ...] = ()
    material_instances: Mapping[str, str] = field(default_factory=dict)
    region_templates: Mapping[str, RegionTemplate] = field(default_factory=dict)
    attachments: Mapping[str, str] = field(default_factory=dict)
    host_values: Mapping[str, Mapping[str, object]] = field(default_factory=dict)
    score_history: tuple[Mapping[str, object], ...] = ()
    ending: Mapping[str, object] = field(default_factory=dict)
    hand_history: tuple[Mapping[str, object], ...] = ()
    vote_history: tuple[Mapping[str, object], ...] = ()
    compare_history: tuple[Mapping[str, object], ...] = ()
    role_data: Mapping[str, object] = field(default_factory=dict)
    trade_history: tuple[Mapping[str, object], ...] = ()
    penalty_history: tuple[Mapping[str, object], ...] = ()
    batch_history: tuple[Mapping[str, object], ...] = ()
    host_history: tuple[Mapping[str, object], ...] = ()
    host_slots: Mapping[str, object] = field(default_factory=dict)
    movement_data: Mapping[str, object] = field(default_factory=dict)
    facility_dice: Mapping[str, object] = field(default_factory=dict)
    marker_data: Mapping[str, object] = field(default_factory=dict)

    def participation_of(self, player_id: str) -> str:
        if player_id not in self.players:
            raise KeyError(player_id)
        return self.participation.get(player_id, "playing")

    @property
    def participating_players(self) -> tuple[str, ...]:
        return tuple(player for player in self.players
                     if self.participation.get(player, "playing") == "playing")

    @property
    def seat_players(self) -> dict[str, str]:
        """从本局玩家席位得到席位 → 玩家反查表。"""
        return {seat: player for player, seat in self.seats.items()}

    def region(self, region_id: str) -> RegionState:
        if region_id not in self.regions:
            raise KeyError(region_id)
        return self.regions[region_id]

    def with_region(self, region: RegionState) -> "MatchState":
        regions = dict(self.regions)
        regions[region.region_id] = region
        return replace(self, regions=regions)

    def with_placement(self, member: str, rec: PlacementRecord) -> "MatchState":
        placements = dict(self.placements)
        placements[member] = rec
        return replace(self, placements=placements)

    def position_stamp(self, member: str) -> PositionStamp:
        rec = self.placements.get(member)
        if rec is None:
            return PositionStamp(member, 0, None, 0)
        mapping_rev = 0
        if rec.region_id is not None and rec.region_id in self.regions:
            mapping_rev = self.regions[rec.region_id].mapping_revision
        return PositionStamp(member, rec.membership_revision, rec.region_id, mapping_rev)

    def member_index(self) -> dict[str, str]:
        """从放置账重建成员 → 区域唯一反查索引。"""
        index: dict[str, str] = {}
        for member, rec in self.placements.items():
            if rec.region_id is not None:
                index[member] = rec.region_id
        return index


__all__ = ["PLAYER_PARTICIPATION_STATES", "PositionStamp", "PlacementRecord",
           "RegionPolicy", "RegionTemplate", "RegionState", "MatchState"]
