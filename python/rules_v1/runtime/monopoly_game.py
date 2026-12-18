"""17A 大富翁首小片：把掷骰/落点/拍卖/购买/租金串成一局可跑的对局状态。

业务依据：G12 Monopoly 与 `reports/deepseek/rework-round28/a-17a-first-slice.md`（A 侧 agent_decided）。

**本模块只负责「一局怎么推进」**，规则数值仍全部来自 `Rules` 常量表：
- 掷骰 → 沿环形前进（过起点给奖励）→ 落点判定；
- 未售地产：购买，或**拒买必须进入拍卖**（G12 检验场景）；
- 已售地产：付租金（走 `settlement` 的净额结算）；
- 其它格：本片返回「未覆盖」，不假装处理。

**明确不在本片**：银行库存、抵押赎回、建房拆房、双骰与入狱、卡面、破产清算、胜者判定。
这些要么属后续片，要么需要 A 的产品判断（破产清算顺序不是可逆细节）。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Mapping

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime import dice as dice_module
from rules_v1.runtime.monopoly_turn import (
    Auction, Lot, Rules, Turn, advance, decline_to_auction, purchase, resolve_landing,
)
from rules_v1.runtime.scoring import ScoreBoard
from rules_v1.runtime.settlement import SettlementLeg, settle_regions
from rules_v1.runtime.monopoly_bankrupt import assess, retire
from rules_v1.runtime.turn_order import TurnOrder


@dataclass(frozen=True)
class MonopolyGame:
    """一局大富翁的最小状态：玩家、位置、现金、地产、回合指针。"""
    rules: Rules
    order: TurnOrder
    positions: Mapping[str, int]
    cash: Mapping[str, int]
    lots: Mapping[str, Lot]
    auction: Auction | None = None
    pending: Turn | None = None
    rounds: int = 0
    # 破产出局者；**资产如何分配不在本片**（清算顺序属待 A，见 docs/10）
    bankrupt: tuple[str, ...] = ()

    @classmethod
    def start(cls, players: tuple[str, ...], rules: Rules | None = None,
              lot_count: int = 12) -> "MonopolyGame":
        if not players:
            raise BusinessFailure("BUSINESS-001", "need at least one player")
        rules = rules or Rules()
        # R30-02b：开局按**已配置标价**构造地产。此前一律用 0，
        # 导致 `Rules.prices={'lot3':120}` 时买地扣 0。
        lots = {}
        for index in range(lot_count):
            lot_id = f"lot{index}"
            lots[str(index)] = Lot(lot_id, rules.prices.get(lot_id, 0))
        return cls(
            rules=rules,
            order=TurnOrder.start(players),
            positions={player: 0 for player in players},
            cash={player: rules.starting_cash for player in players},
            lots=lots,
        )

    # ---- 查询 ---------------------------------------------------------
    @property
    def current(self) -> str:
        return self.order.current

    def balance(self, player: str) -> int:
        return int(self.cash.get(player, 0))

    def owned(self, player: str) -> tuple[Lot, ...]:
        return tuple(lot for lot in self.lots.values() if lot.owner == player)

    def standings(self) -> tuple[tuple[int, str, int], ...]:
        """按「现金 + 已付购地价」排名；本片不引入折旧或市场价。"""
        board = ScoreBoard(scores={player: self.balance(player)
                                         + sum(lot.price for lot in self.owned(player))
                                   for player in self.cash})
        return board.rank(descending=True)

    # ---- 回合推进 -----------------------------------------------------
    def take_turn(self, roll) -> "MonopolyGame":
        """掷骰推进一回合。落点未售则进入「待决定」，已售则当场付租。"""
        # R30-02c：终态不得再推进普通对局动作
        if self.finished:
            raise BusinessFailure(
                "BUSINESS-001", "the game is over; no further turns")
        if self.pending is not None or self.auction is not None:
            raise BusinessFailure(
                "BUSINESS-001", "resolve the pending decision before taking a turn")
        player = self.current
        steps = int(roll.value)
        position, passed = advance(self.positions[player], steps, self.rules)
        cash = dict(self.cash)
        if passed:
            cash[player] = cash.get(player, 0) + self.rules.pass_start_bonus

        turn = resolve_landing(position, self.lots, self.rules)
        game = replace(self, positions={**self.positions, player: position},
                      cash=cash, rounds=self.rounds + 1)

        if turn.kind == "pay_rent" and turn.rent > 0 and turn.owner:
            game = game._pay_rent(player, turn)
            return game._next_player()
        if turn.kind == "buy_or_auction":
            # 记下这一待决属于谁（R30-02c）
            return replace(game, pending=replace(turn, player=player))
        # uncovered：本片不处理其它格，但仍要换手
        return game._next_player()

    def buy(self, buyer: str | None = None) -> "MonopolyGame":
        """购买待决定的地产并付价。"""
        turn = self._require_pending()
        # R30-02c：购买只能由**当前落点玩家**执行，不能替别人买
        if buyer is None:
            buyer = turn.player
        elif buyer != turn.player:
            raise BusinessFailure(
                "BUSINESS-001",
                f"{buyer} cannot buy {turn.lot_id}; it is {turn.player}'s decision")
        lot = next((item for item in self.lots.values()
                    if item.lot_id == turn.lot_id), None)
        if lot is None:
            raise BusinessFailure("BUSINESS-001", f"unknown lot {turn.lot_id}")
        if not lot.on_sale:
            raise BusinessFailure(
                "BUSINESS-001", f"lot {lot.lot_id} is already owned by {lot.owner}")
        price = lot.list_price
        if self.balance(buyer) < price:
            raise BusinessFailure(
                "BUSINESS-001",
                f"{buyer} cannot afford {lot.lot_id} ({self.balance(buyer)} < {price})")
        cash = dict(self.cash)
        cash[buyer] = cash.get(buyer, 0) - price
        # R30-02b：记录**实际取得价**，排名据此计资产
        lots = {key: (replace(item, owner=buyer, price=price)
                      if item.lot_id == lot.lot_id else item)
                for key, item in self.lots.items()}
        return replace(self, cash=cash, lots=lots, pending=None)._next_player()

    def decline(self) -> "MonopolyGame":
        """拒买：**强制进入拍卖**（G12 检验场景），不得跳过该格。"""
        turn = self._require_pending()
        return replace(self, auction=decline_to_auction(turn, self.lots), pending=None)

    def bid(self, player: str, amount: int) -> "MonopolyGame":
        """拍卖出价：**本局仍在场的参与者**都可以出价（R30-02a）。

        此前用 `order.require_current` 把竞价资格绑在移动回合指针上，
        结果只有落地玩家能出价——辅助 `Auction` 支持多人竞价，对局层却不行。
        移动回合与拍卖参与是两件事：回合指针只决定谁在移动。
        """
        if self.auction is None:
            raise BusinessFailure("BUSINESS-001", "no auction in progress")
        if player in self.bankrupt:
            raise BusinessFailure(
                "BUSINESS-001", f"{player} is out of the game and cannot bid")
        if player not in self.order.members:
            raise BusinessFailure(
                "BUSINESS-001", f"{player} is not a participant in this game")
        return replace(self, auction=self.auction.bid(
            player, amount, self.rules.auction_min_increment))

    def close_auction(self) -> "MonopolyGame":
        """结束拍卖：有人出价则成交，无人出价则**保持未售**。"""
        if self.auction is None:
            raise BusinessFailure("BUSINESS-001", "no auction in progress")
        settled = self.auction.settled()
        if settled is None:
            # 无人出价：地产保持未售，不销毁、不回收给银行
            return replace(self, auction=None)._next_player()
        buyer, amount = settled
        if self.balance(buyer) < amount:
            raise BusinessFailure(
                "BUSINESS-001",
                f"{buyer} cannot honor bid {amount} (cash {self.balance(buyer)})")
        lot_id = self.auction.lot_id
        # R30-02b：拍卖成交价即取得价，不是标价
        lots = {key: (replace(item, owner=buyer, price=amount)
                      if item.lot_id == lot_id else item)
                for key, item in self.lots.items()}
        cash = dict(self.cash)
        cash[buyer] = cash.get(buyer, 0) - amount
        return replace(self, auction=None, cash=cash, lots=lots)._next_player()

    # ---- 破产与终局 ---------------------------------------------------

    @property
    def finished(self) -> bool:
        """只剩一名未出局玩家即结束（G12：剩余玩家继续，直到胜者产生）。"""
        return len(self.order.members) <= 1

    @property
    def winner(self) -> str | None:
        return self.order.members[0] if self.finished else None

    def declare_bankrupt(self, player: str, due: int) -> "MonopolyGame":
        """判定并执行出局。

        **只做出局**：把该玩家移出回合顺序并记录；资产转移顺序属 A 的清算决定，
        本片不代签（`monopoly_bankrupt.settlement_order` 是显式注入点）。
        """
        verdict = assess(player, self.balance(player), due)
        if not verdict.retire:
            raise BusinessFailure(
                "BUSINESS-001",
                f"{player} can still pay {due} (cash {self.balance(player)})")
        if len(self.order.members) <= 1:
            raise BusinessFailure("BUSINESS-001", "cannot bankrupt the last player")
        order = retire(self.order, player)
        cash = dict(self.cash)
        cash[player] = 0
        # R30-02c：只清**属于该玩家**的待决与拍卖。
        # 无条件清空等于替别人跳过尚未处理的地产。
        pending = self.pending
        if pending is not None and pending.player == player:
            pending = None
        auction = self.auction
        if auction is not None and auction.high_bidder == player:
            auction = None
        return replace(self, order=order, cash=cash,
                       pending=pending, auction=auction,
                       bankrupt=self.bankrupt + (player,))

    # ---- 内部 ---------------------------------------------------------
    def _require_pending(self) -> Turn:
        if self.pending is None:
            raise BusinessFailure("BUSINESS-001", "no pending lot decision")
        return self.pending

    def _pay_rent(self, payer: str, turn: Turn) -> "MonopolyGame":
        owner = turn.owner
        if owner is None or owner == payer:
            return self
        if self.balance(payer) < turn.rent:
            raise BusinessFailure(
                "BUSINESS-001",
                f"{payer} cannot pay rent {turn.rent} (cash {self.balance(payer)})")
        # 用结算模块的区域语义承载现金：把每个玩家视为一个持有 gold 的区域
        cash = dict(self.cash)
        cash[payer] = cash[payer] - turn.rent
        cash[owner] = cash.get(owner, 0) + turn.rent
        return replace(self, cash=cash)

    def _next_player(self) -> "MonopolyGame":
        return replace(self, order=self.order.advance())


__all__ = ["MonopolyGame"]
