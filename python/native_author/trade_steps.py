"""Edit one step of an ordered settlement in Qt."""
from PySide6.QtWidgets import QLineEdit

from .host_fields_dialog import _choices, _number, _options
from .pattern_dialog import _FormDialog


_STEP_NAMES = {"pay": "转移余额", "owner": "变更区域归属", "leave": "玩家离场"}


def step_summary(step):
    kind = step["kind"]
    if kind == "pay":
        return f'{step["payer"] or "银行"} → {step["payee"] or "银行"} · {step["amount"]}'
    if kind == "owner":
        return f'区域 {step["region"]} → {step["owner"] or "解除归属"}'
    return f'玩家离场 · {step["player"]}'


def _choose(values, current):
    control = _choices({})
    _options(control, values, current)
    return control


class SettlementStepDialog(_FormDialog):
    def __init__(self, row, parent, *, players, regions, has_accounts):
        hint = "各步骤按清单顺序执行，某一步失败则撤回本清单的全部变化。"
        if not has_accounts:
            hint += "转移余额前请先设置「玩家账户」。"
        super().__init__("结算步骤", hint, parent, height=330)
        available = {"pay": has_accounts, "owner": bool(regions), "leave": bool(players)}
        self.kind = _choices({key: name for key, name in _STEP_NAMES.items()
                              if available[key] or key == row.get("kind")})
        index = self.kind.findData(row.get("kind"))
        self.kind.setCurrentIndex(max(index, 0))

        player_choices = [(player, player) for player in players]
        accounts = [("银行", None), *player_choices]
        self.payer = _choose(accounts, row.get("payer"))
        self.payee = _choose(accounts, row.get("payee", players[0] if players else None))
        self.amount = QLineEdit(str(row.get("amount", 1)))
        self.region = _choose([(region, region) for region in regions], row.get("region"))
        self.owner = _choose([("解除归属", None), *player_choices], row.get("owner"))
        self.player = _choose(player_choices, row.get("player"))
        for label, control in (("操作", self.kind), ("付款方", self.payer), ("收款方", self.payee),
                               ("金额", self.amount), ("区域", self.region), ("归属", self.owner),
                               ("离场玩家", self.player)):
            control.setAccessibleName(label)
            self.form.addRow(label, control)
        self.kind.currentIndexChanged.connect(self._mode)
        self._mode()

    def _mode(self):
        groups = {"pay": (self.payer, self.payee, self.amount),
                  "owner": (self.region, self.owner), "leave": (self.player,)}
        for kind, controls in groups.items():
            for control in controls:
                self.form.setRowVisible(control, kind == self.kind.currentData())

    def accept(self):
        kind = self.kind.currentData()
        if kind == "pay":
            payer, payee = self.payer.currentData(), self.payee.currentData()
            try:
                amount = _number(self.amount.text(), "金额")
                if amount <= 0:
                    raise ValueError("金额应为正整数。")
                if payer == payee:
                    raise ValueError("请选择不同的付款方和收款方。")
            except ValueError as exc:
                self.notice.setText(str(exc))
                return
            self.value = dict(kind=kind, payer=payer, payee=payee, amount=amount)
        elif kind == "owner" and self.region.currentData() is not None:
            self.value = dict(kind=kind, region=self.region.currentData(), owner=self.owner.currentData())
        elif kind == "leave" and self.player.currentData() is not None:
            self.value = dict(kind=kind, player=self.player.currentData())
        else:
            self.notice.setText("请选择可用的结算操作及对象。")
            return
        super().accept()
