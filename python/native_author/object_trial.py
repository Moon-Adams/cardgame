"""Local trials for items that can be placed, held or attached."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QHBoxLayout, QLabel, QListWidget, QPushButton,
    QSpinBox, QVBoxLayout, QWidget,
)
from rules_v1.domain.errors import BusinessFailure

from .card_ui import label, tone
from .material_library import kind_of
from .material_maps import locations_of
from .material_profile import PROFILE_KEY, RESOURCE_MODES, SITE_PURPOSES, TITLES
from .trial_state import TrialState


def targets(package):
    yield "player", "p1", "玩家一"
    yield "player", "p2", "玩家二"
    for item in package.get("materials", []):
        kind, name = kind_of(item), item["id"]
        if kind == "map":
            for loc in locations_of(item["body"]):
                yield "location", f"loc:{len(name)}:{name}:{loc}", f"{name} / {loc}"
        elif kind in ("card", "pawn", "die"):
            yield kind, f"{kind}:{name}", f"{TITLES.get(kind, '卡牌')} · {name}"


class ObjectTrial(QWidget):
    def __init__(self, package, selected_id=None, parent=None):
        super().__init__(parent)
        self.state = TrialState()
        self.targets = list(targets(package))
        self.items = {m["id"]: m for m in package["materials"]
                      if kind_of(m) in ("marker", "site_piece", "resource")}
        box = QVBoxLayout(self)
        form = QFormLayout()
        self.item = QComboBox()
        self.target = QComboBox()
        for widget in (self.item, self.target):
            widget.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            widget.setMinimumContentsLength(16)
        for name, item in self.items.items():
            self.item.addItem(f"{TITLES[kind_of(item)]} · {name}", name)
        if selected_id in self.items:
            self.item.setCurrentIndex(self.item.findData(selected_id))
        form.addRow("试用物料", self.item)
        form.addRow("作用对象", self.target)
        box.addLayout(form)
        self.detail = label("", "muted")
        self.status = QLabel()
        for widget in (self.detail, self.status):
            widget.setTextFormat(Qt.TextFormat.PlainText)
            widget.setWordWrap(True)
            box.addWidget(widget)
        controls = QHBoxLayout()
        self.amount = QSpinBox()
        self.amount.setRange(1, 999999)
        self.amount.setPrefix("数量  ")
        controls.addWidget(self.amount)
        self.buttons = []
        for _ in range(3):
            button = QPushButton()
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, b=button: self.run(b.text()))
            self.buttons.append(button)
            controls.addWidget(button)
        self.buttons[0].setProperty("accent", True)
        controls.addStretch()
        box.addLayout(controls)
        box.addWidget(label("本次记录", "muted"))
        self.log = QListWidget()
        box.addWidget(self.log, 1)
        self.item.currentIndexChanged.connect(self.select)
        self.target.currentIndexChanged.connect(self.refresh)
        self.select()

    def select(self):
        self.name = self.item.currentData()
        item = self.items.get(self.name, {})
        self.kind = kind_of(item)
        raw = item.get("body", {}).get(PROFILE_KEY)
        self.profile = p = raw if isinstance(raw, dict) else {}
        self.mode = None
        self.target.blockSignals(True)
        self.target.clear()
        actions, allowed = (), ()
        hint = "在物料包中添加旗帜、设施、资源或状态标记后再来试用。"
        if self.kind == "marker":
            allowed = p.get("attachmentKinds")
            if not isinstance(allowed, list):
                allowed = []
            actions = ("授予", "使用一次", "移除")
            count = p.get("defaultUses")
            hint = f"每次授予可用 {count} 次，用完后自动移除。" if count is not None else "未设置次数，可手动移除。"
            if not allowed:
                hint = "在「设置状态标记」选择允许附着的对象。"
        elif self.kind == "site_piece":
            allowed = ("location",)
            self.mode = p.get("sitePurpose")
            if self.mode == "facility":
                actions = ("建造", "升级", "回收")
                hint = f"从 {p.get('defaultLevel', 1)} 级开始。这里只试等级变化，费用与耐久由游戏规则处理。"
            elif self.mode in ("flag", "disease_cube"):
                actions = ("放置", "收回")
                hint = f"{SITE_PURPOSES[self.mode]} · 选择地图上的地点进行摆放。"
            else:
                hint = "请在「设置旗帜与设施」选择摆放用途。"
        elif self.kind == "resource":
            allowed = ("player",)
            self.mode = p.get("resourceMode", "balance")
            if isinstance(self.mode, str) and self.mode in RESOURCE_MODES:
                actions = ("增加", "扣除")
                hint = RESOURCE_MODES[self.mode]
                if "resourceMode" not in p:
                    hint += "（试用默认）"
                if "denomination" in p:
                    hint += f" · 面额 {p['denomination']}"
            else:
                hint = "请在「设置资源」选择表示方式。"
        for kind, key, text in self.targets:
            if kind in allowed:
                self.target.addItem(text, key)
        self.target.blockSignals(False)
        if allowed and self.target.count() == 0:
            hint = "请先在地图中添加地点。" if self.kind == "site_piece" else "包里没有可附着的对象，请检查标记设置。"
        self.detail.setText(hint)
        self.amount.setVisible(self.kind == "resource")
        self.amount.setValue(1)
        for i, button in enumerate(self.buttons):
            button.setVisible(i < len(actions))
            button.setText(actions[i] if i < len(actions) else "")
            button.setEnabled(self.target.count() > 0)
        self.refresh()

    def refresh(self):
        key = self.target.currentData()
        tone(self.status, "")
        if not key:
            self.status.clear()
        elif self.kind == "marker":
            active = self.state.marks.has(key, self.name)
            left = self.state.uses.get((key, self.name))
            self.status.setText(f"剩余 {left} 次" if left is not None else ("已授予" if active else "未授予"))
        else:
            count = self.state.count(key, self.name, self.mode)
            unit = self.profile.get("unit", "") if self.kind == "resource" else "件"
            self.status.setText(f"当前等级  {count}" if self.mode == "facility" else f"当前数量  {count} {unit}")

    def run(self, action):
        key = self.target.currentData()
        if not key:
            return
        try:
            if self.kind == "marker":
                self.state.mark(key, self.name, action, self.profile.get("defaultUses"))
            elif self.kind == "resource":
                self.state.quantity(key, self.name, self.mode,
                                    self.amount.value() * (1 if action == "增加" else -1))
            else:
                self.state.site(key, self.name, self.mode, action, self.profile.get("defaultLevel"))
        except (BusinessFailure, ValueError) as error:
            self.status.setText(str(error))
            tone(self.status, "error")
            return
        self.refresh()
        self.log.insertItem(0, f"{self.target.currentText()}  ·  {action} {self.name}  ·  {self.status.text()}")
