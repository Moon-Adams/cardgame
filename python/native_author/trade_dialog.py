"""Property setup and ordered transactions in the shared rules draft."""
from copy import deepcopy

from PySide6.QtWidgets import QCheckBox, QDialogButtonBox, QLineEdit

from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.trade_rules import ACTIONS, CUSTOM, PATH, STEPS_VERSION, compile_trades, currencies
from rules_v1.compiler.vote_result import event_options, input_options
from .host_fields_dialog import _choices, _options, _number
from .host_rules import supported
from .material_document import Diagnostic, EditResult
from .pattern_dialog import _FormDialog, _Rows, _read_dialog
from .rules_document import validate_rules_project
from .trade_steps import SettlementStepDialog, step_summary


def apply_transaction_rule(project, edit):
    if not supported(project):
        return EditResult(None, [Diagnostic(PATH, "地产交易需要 0.2.12 工程")])
    result = deepcopy(project)
    doc = result["document"]
    setup = doc.setdefault("initialSetup", {})
    if edit is None:
        setup.pop("tradeRules", None)
    else:
        setup["tradeRules"] = deepcopy(edit)
        table = setup.get("tableSetup")
        if not table:
            return EditResult(None, [Diagnostic(PATH, "请先安排玩家席位与归属。")])
        relations = table["relations"]
        for lot in setup["tradeRules"].get("lots", ()):
            if "owner" in lot:
                owner = lot.pop("owner")
                if owner is not None and owner not in table["seats"]:
                    return EditResult(None, [Diagnostic(PATH, "请选择已入座的产权人")])
                relation = next((r for r in relations if r["kind"] == "region" and r["id"] == lot["region"]), None)
                if relation is None:
                    relations.append(dict(kind="region", id=lot["region"], owner=owner, controllers=[]))
                else:
                    relation["owner"] = owner
        config = setup["tradeRules"]
        if config.get("version") == STEPS_VERSION and isinstance(config.get("contracts"), list):
            known = {row["id"] for row in doc["definitions"] if row["kind"] == "region"}
            declared = {row["id"] for row in relations if row["kind"] == "region"}
            for row in config["contracts"]:
                steps = row.get("steps") if isinstance(row, dict) and row.get("action") == CUSTOM else None
                for step in steps if isinstance(steps, list) else ():
                    region = step.get("region") if isinstance(step, dict) and step.get("kind") == "owner" else None
                    if isinstance(region, str) and region in known - declared:
                        relations.append(dict(kind="region", id=region, owner=None, controllers=[]))
                        declared.add(region)
        try:
            compile_trades(doc)
        except FieldError as exc:
            return EditResult(None, [Diagnostic(exc.path, str(exc))])
    issues = validate_rules_project(result)
    return EditResult(None, issues) if issues else EditResult(result, detail={"changed": result != project})


_SECTIONS = {
    None: ("地产与交易", "配置余额账户、地块和交易。地块产权与开局归属同步保存。"),
    "accounts": ("玩家账户", "先在「余额与库存」为银行和各席设置余额，再选择各自的区域。"),
    "ownership": ("区域归属与收益", "选择地块的开局产权、租金和抵押款。可先配置地块，再设置结算账户。"),
    "transfers": ("交易与清偿", "把结算绑定到结果事件。可组合收付、变更区域归属和玩家离场。"),
}


def _select(options, value):
    box = _choices({})
    _options(box, ((str(item), item) for item in options), value)
    return box


def _add(form, label, control):
    control.setAccessibleName(label)
    form.addRow(label, control)


def _account_options(control, options, value, placeholder):
    rows = [(placeholder, None), *((key, key) for key in options)]
    if value is not None and value not in options:
        rows.append((f"已失效 · {value}", value))
    _options(control, rows, value)


class LotDialog(_FormDialog):
    def __init__(self, relations, row, parent):
        super().__init__("地块", "只转让归属时金额可留空。每件物料算一处设施，租金按基础金额和设施数相加。", parent)
        self.location = _select(relations, row.get("region"))
        self.owner = _select([None, *parent.wallets], row.get("owner"))
        self.owner.setItemText(0, "银行持有")
        self.form.addRow("所在区域", self.location)
        self.form.addRow("开局产权人", self.owner)
        self.inputs = {}
        for key, name in (("base", "基础租金"), ("perFacility", "每处设施加租"), ("credit", "抵押与赎回金额")):
            self.inputs[key] = QLineEdit(str(row.get(key, "")))
            self.inputs[key].setPlaceholderText("选填")
            self.form.addRow(name, self.inputs[key])
        self.mortgage = QCheckBox("开局已抵押，暂停收租")
        self.mortgage.setChecked(row.get("mortgaged", False))
        self.form.addRow(self.mortgage)

    def accept(self):
        try:
            amounts = {key: _number(field.text().strip() or "0", "金额") for key, field in self.inputs.items()}
        except ValueError as exc:
            self.notice.setText(str(exc))
            return
        if not self.location.currentData() or min(amounts.values()) < 0:
            self.notice.setText("请选择区域，金额请填零或正整数。")
            return
        if self.mortgage.isChecked() and not amounts["credit"]:
            self.notice.setText("开局已抵押时，请填写赎回金额。")
            return
        if not amounts["base"] or not amounts["credit"]:
            amounts["lotOptionsVersion"] = 2
        self.value = dict(region=self.location.currentData(), owner=self.owner.currentData(),
                          mortgaged=self.mortgage.isChecked(), **amounts)
        super().accept()


class ContractDialog(_FormDialog):
    def __init__(self, doc, row, parent):
        hint = "自定义清单按步骤顺序执行。买卖、租金等方式需要先设置玩家账户和地块。"
        super().__init__("结算事件", hint, parent)
        self.event = _select(event_options(doc), row.get("eventId"))
        self.places = [lot["region"] for lot in parent.lots.rows]
        self.has_accounts = parent.has_accounts()
        choices = {CUSTOM: "自定义结算"}
        if self.has_accounts and self.places:
            choices.update(ACTIONS)
        elif row.get("action") in ACTIONS:
            choices[row["action"]] = ACTIONS[row["action"]]
        self.action = _choices(choices)
        self.action.setCurrentIndex(max(0, self.action.findData(row.get("action"))))
        self.actor = _select(parent.wallets, row.get("actor"))
        self.price = QLineEdit(str(row.get("price", 1)))
        self.source = _select(dict.fromkeys(i for f, i in input_options(doc)), row.get("inputId"))
        self.form.addRow("结算事件", self.event)
        self.form.addRow("交易方式", self.action)
        self.form.addRow("买家、付租人或抵押人", self.actor)
        self.form.addRow("标价或拍卖底价", self.price)
        self.form.addRow("出价轮 · 同价先报者优先", self.source)
        self.order = _Rows("地块", row.get("regions", []), str, self._edit, ordered=True)
        self.form.addRow("地块与清偿顺序", self.order)
        self.steps = _Rows("结算步骤", row.get("steps", []), step_summary,
                           lambda current: _read_dialog(SettlementStepDialog(
                               current or {}, self, players=list(parent.wallets), regions=parent.regions,
                               has_accounts=self.has_accounts)), ordered=True)
        self.form.addRow("结算步骤", self.steps)
        self.action.currentIndexChanged.connect(self._mode)
        self._mode()

    def _mode(self):
        action = self.action.currentData()
        self.form.setRowVisible(self.source, action == "auction")
        self.form.setRowVisible(self.actor, action not in ("auction", CUSTOM))
        self.form.setRowVisible(self.price, action in ("sale", "auction"))
        self.form.setRowVisible(self.order, action != CUSTOM)
        self.form.setRowVisible(self.steps, action == CUSTOM)

    def _edit(self, current):
        from PySide6.QtWidgets import QInputDialog
        options = [r for r in self.places if r == current or r not in self.order.rows]
        if not options:
            self.notice.setText("请先在上一级添加地块。")
            return
        value, ok = QInputDialog.getItem(self, "选择地块", "地块", options,
                                        options.index(current) if current in options else 0, False)
        return value if ok else None

    def accept(self):
        action = self.action.currentData()
        event_id = self.event.currentData()
        if not event_id:
            self.notice.setText("请选择结算事件。")
            return
        if action == CUSTOM:
            if not self.steps.rows:
                self.notice.setText("请至少添加一个结算步骤。")
                return
            self.value = dict(action=action, eventId=event_id, steps=self.steps.rows)
            super().accept()
            return
        if not self.order.rows:
            self.notice.setText("请添加交易地块。")
            return
        data = dict(action=action, eventId=event_id, regions=self.order.rows)
        if action == "auction":
            data["inputId"] = self.source.currentData()
        else:
            data["actor"] = self.actor.currentData()
        if action in ("auction", "sale"):
            try:
                data["price"] = _number(self.price.text(), "价格")
            except ValueError as exc:
                self.notice.setText(str(exc))
                return
        self.value = data
        super().accept()


class TradeDialog(_FormDialog):
    def __init__(self, project, parent=None, *, section=None):
        title, hint = _SECTIONS[section]
        super().__init__(title, hint, parent, width=640, height=660 if section is None else 470,
                         accept="应用到工程")
        self.project, self.section = project, section
        doc = project["document"]
        setup = doc.get("initialSetup") or {}
        self.config = setup.get("tradeRules") or {}
        self.money = {key: values for key, values in currencies(doc).items() if values}
        self.currency = _choices({})
        _account_options(self.currency, self.money, self.config.get("currency"), "选择币种")
        self.bank = _choices({})
        self.wallets = {r["id"]: _choices({}) for r in doc["definitions"] if r["kind"] == "player"}
        self._sync(self.config)
        self.currency.currentIndexChanged.connect(self._currency_changed)

        owners = {r["id"]: r["owner"] for r in (setup.get("tableSetup") or {}).get("relations", [])
                  if r["kind"] == "region"}
        self.regions = [r["id"] for r in doc["definitions"] if r["kind"] == "region"]

        def lot_summary(lot):
            owner = lot.get("owner") or "银行"
            return f'{lot["region"]} · {owner} · 租金 {lot["base"]} + 每处 {lot["perFacility"]}'

        self.lots = _Rows("地块", [dict(row, owner=owners.get(row["region"])) for row in self.config.get("lots", [])],
                          lot_summary, lambda row: _read_dialog(LotDialog(self.regions, row or {}, self)))
        def contract_summary(row):
            if row["action"] == CUSTOM:
                return f'{row["eventId"]} · 自定义结算 · {len(row["steps"])} 步'
            return f'{row["eventId"]} · {ACTIONS[row["action"]]} · {" → ".join(row["regions"])}'

        self.contracts = _Rows("结算", self.config.get("contracts", []), contract_summary,
                               lambda row: _read_dialog(ContractDialog(doc, row or {}, self)))

        # Scoped entry points expose just their fields. The complete form remains
        # available from the original entry point.
        _add(self.form, "结算货币", self.currency)
        _add(self.form, "银行", self.bank)
        for player, box in self.wallets.items():
            _add(self.form, player + " 的钱包", box)
        self.form.addRow("地块", self.lots)
        self.form.addRow("结算", self.contracts)
        if section is not None:
            groups = {"accounts": (self.currency, self.bank, *self.wallets.values()),
                      "ownership": (self.lots,), "transfers": (self.contracts,)}
            for key, widgets in groups.items():
                if key != section:
                    for widget in widgets:
                        self.form.setRowVisible(widget, False)

        opening_hint = ""
        if section in (None, "accounts") and not self.money:
            opening_hint = "请先在「余额与库存」中添加余额资源。"
        if section == "ownership" and not self.regions:
            opening_hint = "请先创建区域，并在开局设置中安排玩家席位。"
            self.lots.add.setEnabled(False)
        if section == "transfers" and not event_options(doc):
            opening_hint = "请先在流程中创建有结果段的事件。"
            self.contracts.add.setEnabled(False)
        self.notice.setText(opening_hint)

        if self.config and section is None:
            remove = self.buttons.addButton("移除交易规则", QDialogButtonBox.ButtonRole.ActionRole)
            remove.setAutoDefault(False)
            remove.clicked.connect(lambda: self._finish(None))
        if section == "accounts" and self.config.get("currency"):
            reset = self.buttons.addButton("解除账户绑定", QDialogButtonBox.ButtonRole.ActionRole)
            reset.setAutoDefault(False)
            reset.clicked.connect(self._remove_accounts)
            if any(row["action"] != CUSTOM or any(step["kind"] == "pay" for step in row["steps"])
                   for row in self.config.get("contracts", [])):
                tip = "解除账户绑定前，请在「交易与清偿」移除依赖账户的交易和转账步骤。"
                reset.setEnabled(False)
                reset.setToolTip(tip)
                if not opening_hint:
                    self.notice.setText(tip)

    def _currency_changed(self):
        valid = self.money.get(self.currency.currentData(), ())
        stored = self.config.get("wallets", {})
        def prefer_available(current, saved):
            if current in valid:
                return current
            return saved if saved in valid else None

        self._sync(dict(bank=prefer_available(self.bank.currentData(), self.config.get("bank")),
                        wallets={player: prefer_available(box.currentData(), stored.get(player))
                                 for player, box in self.wallets.items()}))

    def has_accounts(self):
        return bool(self.currency.currentData() and self.bank.currentData() and self.wallets
                    and all(box.currentData() for box in self.wallets.values()))

    def _remove_accounts(self):
        lots = self.config.get("lots", [])
        contracts = self.config.get("contracts", [])
        if contracts:
            self._finish(dict(version=STEPS_VERSION, lots=lots, contracts=contracts))
        else:
            self._finish(dict(version="ownership/1", lots=lots, contracts=[]) if lots else None)

    def _sync(self, config):
        options = sorted(self.money.get(self.currency.currentData(), ()))
        _account_options(self.bank, options, config.get("bank"), "选择银行区域")
        for player, box in self.wallets.items():
            _account_options(box, options, config.get("wallets", {}).get(player), "选择钱包区域")

    def _finish(self, config):
        result = apply_transaction_rule(self.project, config)
        if not result.ok:
            self.notice.setText(str(result.diagnostics[0]))
            return
        self.value = result
        super().accept()

    def accept(self):
        if not self.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled():
            return
        draft = deepcopy(self.config)
        if self.section in (None, "accounts"):
            currency = self.currency.currentData()
            if self.section == "accounts" and not currency:
                self.notice.setText("请选择一个已配置余额的币种。")
                return
            if currency:
                draft.update(currency=currency, bank=self.bank.currentData(),
                             wallets={key: box.currentData() for key, box in self.wallets.items()})
            else:
                for key in ("currency", "bank", "wallets"):
                    draft.pop(key, None)
        if self.section in (None, "ownership"):
            draft["lots"] = self.lots.rows
        if self.section in (None, "transfers"):
            draft["contracts"] = self.contracts.rows
        draft.setdefault("lots", [])
        draft.setdefault("contracts", [])
        if any(row["action"] == CUSTOM for row in draft["contracts"]):
            draft["version"] = STEPS_VERSION
        elif draft["contracts"]:
            draft.pop("version", None)
        elif draft.get("currency"):
            draft["version"] = "accounts/1"
        elif draft["lots"]:
            draft["version"] = "ownership/1"
        else:
            draft = None
        self._finish(draft)


def show_trade_editor(window, section=None):
    project = window.applied
    if not project or not supported(project):
        window._set_status("请先新建或打开 0.2.12 工程。", error=True)
        return False
    result = _read_dialog(TradeDialog(project, window, section=section))
    if not result or not result.detail["changed"]:
        return False
    title, _ = _SECTIONS[section]
    if window.applied is not project:
        window._set_status(f"工程已经变化，请重新打开「{title}」。", error=True)
        return False
    window._adopt_agent(result.package)
    window._set_status(f"{title}已写入草稿。保存后重新编译开局。")
    return True
