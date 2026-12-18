"""17A 首小片：掷骰移动、落点判定与「拒买必拍卖」。

业务依据：`新规则书/场景调研/01-桌游场景调研与编辑器功能需求.md` G12 Monopoly，
以及 A 侧业务表 `reports/deepseek/rework-round28/a-17a-first-slice.md`（agent_decided）。

**本模块只做机制，不含官方金额**：所有金额从 `Rules` 常量表读取，
A 锁定官方价目后只需替换该表，测试断言「等于常量」而非具体数字。

明确不在本片：银行库存、抵押赎回、建房拆房、双骰与入狱、卡面、破产清算、胜者判定。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Mapping, Sequence

from rules_v1.domain.errors import BusinessFailure


@dataclass(frozen=True)
class Rules:
    """可替换的金额与棋盘常量；本表是 agent_decided 占位值。"""
    starting_cash: int = 1500
    pass_start_bonus: int = 200
    board_size: int = 40
    dice_count: int = 2
    dice_faces: int = 6
    auction_min_increment: int = 10
    rents: Mapping[str, int] = field(default_factory=dict)
    prices: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Lot:
    """一块地产。

    `list_price` 是规则表里的**标价**（来自 `Rules.prices`）；`price` 是**实际取得价**。
    两者分开（R30-02b）：拍卖可能高于或低于标价成交，资产排名必须按真实付出计，
    否则「花了 20 拍到手」会显示成没花钱。
    """
    lot_id: str
    list_price: int
    price: int = 0
    owner: str | None = None

    @property
    def on_sale(self) -> bool:
        return self.owner is None


@dataclass(frozen=True)
class Auction:
    """进行中的拍卖。`high_bid` 为 None 表示尚无人出价。"""
    lot_id: str
    high_bid: int | None = None
    high_bidder: str | None = None

    def bid(self, player: str, amount: int, minimum_increment: int) -> "Auction":
        """出价必须严格递增且满足最小加价；否则拒绝且不改变拍品状态。"""
        if not player:
            raise BusinessFailure("BUSINESS-001", "bidder required")
        if not isinstance(amount, int) or isinstance(amount, bool):
            raise BusinessFailure("BUSINESS-001", "bid must be an integer")
        if amount <= 0:
            raise BusinessFailure("BUSINESS-001", "bid must be positive")
        current = self.high_bid if self.high_bid is not None else 0
        delta = amount - current
        if delta <= 0:
            raise BusinessFailure(
                "BUSINESS-001", f"bid must exceed the current price {current}")
        # R29-03：加价必须是**已配置单位的整数倍**，不是「至少差一个单位」。
        # 只判下界会放过 1 与 21 这类不落在单位网格上的出价。
        if delta % minimum_increment != 0:
            raise BusinessFailure(
                "BUSINESS-001",
                f"bid increment {delta} is not a multiple of {minimum_increment}")
        return replace(self, high_bid=amount, high_bidder=player)

    def settled(self) -> tuple[str, int] | None:
        """有人出价则返回 (买家, 成交价)；无人出价返回 None（拍品保持未售）。"""
        if self.high_bid is None or self.high_bidder is None:
            return None
        return self.high_bidder, self.high_bid


@dataclass(frozen=True)
class Turn:
    """一次落点的判定结果。`kind` 决定后续分支，必须显式区分。"""
    kind: str                       # buy_or_auction / pay_rent / uncovered
    position: int
    lot_id: str | None = None
    owner: str | None = None
    rent: int = 0
    passed_start: bool = False
    # R30-02c：这一待决属于谁。购买只能由本人执行，
    # 否则 p1 的落点会被别人买走。
    player: str = ""


def roll_total(roll) -> int:
    """按和的策略取骰点总数。"""
    return int(roll.value)


def advance(position: int, steps: int, rules: Rules) -> tuple[int, bool]:
    """沿环形棋盘前进；返回 (新位置, 是否经过或落到起点)。"""
    if steps < 0:
        raise BusinessFailure("BUSINESS-001", "steps must be non-negative")
    raw = position + steps
    passed = raw >= rules.board_size
    return raw % rules.board_size, passed


def resolve_landing(position: int, lots: Mapping[str, Lot],
                    rules: Rules) -> Turn:
    """按落点判定分支。未售地产给出「购买或拍卖」，绝不默认跳过。"""
    lot = lots.get(str(position))
    if lot is None:
        return Turn(kind="uncovered", position=position)
    if lot.on_sale:
        # G12 检验场景：拒买必须进入拍卖，因此这里返回 buy_or_auction 而不是「可跳过」
        return Turn(kind="buy_or_auction", position=position, lot_id=lot.lot_id)
    return Turn(kind="pay_rent", position=position, lot_id=lot.lot_id,
                owner=lot.owner,
                rent=int(rules.rents.get(lot.lot_id, 0)))


def decline_to_auction(turn: Turn, lots: Mapping[str, Lot]) -> Auction:
    """玩家拒买：**强制**进入拍卖（不得跳过该格）。"""
    if turn.kind != "buy_or_auction" or turn.lot_id is None:
        raise BusinessFailure("BUSINESS-001",
                              f"turn {turn.kind} has no lot to auction")
    lot = next((item for item in lots.values() if item.lot_id == turn.lot_id), None)
    if lot is None:
        raise BusinessFailure("BUSINESS-001", f"unknown lot {turn.lot_id}")
    # R29-03：用**当前**地产状态确认仍未售。拿着旧落点去开拍，
    # 会在别人已经买下之后拍出一块不属于未售池的地。
    if not lot.on_sale:
        raise BusinessFailure(
            "BUSINESS-001", f"lot {turn.lot_id} is already owned by {lot.owner}")
    return Auction(lot_id=turn.lot_id)


def purchase(turn: Turn, buyer: str, lots: Mapping[str, Lot]) -> Lot:
    """按标价购买；地产须仍未售。"""
    if turn.kind != "buy_or_auction" or turn.lot_id is None:
        raise BusinessFailure("BUSINESS-001", f"turn {turn.kind} is not purchasable")
    lot = next((item for item in lots.values() if item.lot_id == turn.lot_id), None)
    if lot is None:
        raise BusinessFailure("BUSINESS-001", f"unknown lot {turn.lot_id}")
    if not lot.on_sale:
        raise BusinessFailure("BUSINESS-001", f"lot {lot.lot_id} already owned")
    return replace(lot, owner=buyer)


__all__ = ["Auction", "Lot", "Rules", "Turn", "advance", "decline_to_auction",
           "purchase", "resolve_landing", "roll_total"]
