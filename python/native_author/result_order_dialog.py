"""Arrange compatible special results on a saved event."""
from collections import defaultdict
from copy import deepcopy

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QListWidget, QPushButton

from rules_v1.compiler.expanded_package import RESULT_KINDS, RESULT_ORDER

from .host_rules import supported
from .pattern_dialog import _FormDialog, _read_dialog
from .rules_document import validate_rules_project


_TITLE = "结算顺序"
_LABELS = dict(zip(RESULT_KINDS, ("统计投票", "身份与技能", "交易与清偿", "比牌与队伍计分",
                                 "罚牌与轮转", "每轮积分")))


def _rows(rows):
    return (row for row in rows if isinstance(row, dict)) if isinstance(rows, (list, tuple)) else ()


def _bound_results(document):
    """Read the author document directly so a stale order can be repaired in a draft."""
    setup = document.get("initialSetup") or {}
    roles = setup.get("roleRules")
    roles = roles if isinstance(roles, dict) else {}
    trade = setup.get("tradeRules")
    trade = trade if isinstance(trade, dict) else {}
    scores = (row.get("placement") for row in _rows(document.get("queries"))
              if row.get("kind") == "round-score/1")
    sources = (
        _rows(setup.get("voteRules")),
        ({"eventId": roles.get("assignEventId")}, *_rows(roles.get("phases"))),
        _rows(trade.get("contracts")),
        _rows(setup.get("compareRules")),
        _rows(setup.get("penaltyRules")),
        (row for row in scores if isinstance(row, dict)),
    )
    events = {row["id"] for row in _rows(document.get("events"))}
    result = defaultdict(list)
    for kind, rows in zip(RESULT_KINDS, sources):
        for row in rows:
            event_id = row.get("eventId")
            if isinstance(event_id, str) and event_id in events and kind not in result[event_id]:
                result[event_id].append(kind)
    return dict(result)


def _stored_orders(document):
    saved = (document.get("initialSetup") or {}).get("resultOrder")
    if not isinstance(saved, dict):
        return {}
    return {entry["eventId"]: [kind for kind in entry["kinds"] if isinstance(kind, str)]
            for entry in _rows(saved.get("events"))
            if isinstance(entry.get("eventId"), str) and isinstance(entry.get("kinds"), list)}


class ResultOrderDialog(_FormDialog):
    def __init__(self, project, parent=None):
        super().__init__(_TITLE, "同一事件有多项专门结算时，按列表从上到下执行，再执行普通结果动作。",
                         parent, width=550, height=380, accept="应用到工程")
        self.project = project
        document = project["document"]
        self.bound = _bound_results(document)
        self.orders = _stored_orders(document)
        names = {row["id"]: row.get("name") for row in _rows(document.get("events"))}
        self.events = QComboBox()
        self.events.setAccessibleName("选择事件")
        for event_id in dict.fromkeys([*self.bound, *self.orders]):
            name = names.get(event_id)
            label = f"{name}（{event_id}）" if name and name != event_id else event_id
            if event_id not in self.bound:
                label += " · 已无结算"
            self.events.addItem(label, event_id)
        self.kinds = QListWidget()
        self.kinds.setAccessibleName("结算执行顺序")
        self.kinds.setMinimumHeight(110)
        commands = QHBoxLayout()
        self.up = QPushButton("上移")
        self.down = QPushButton("下移")
        self.reset = QPushButton("恢复自动顺序")
        for button in (self.up, self.down, self.reset):
            button.setAutoDefault(False)
            commands.addWidget(button)
        self.form.addRow("事件", self.events)
        self.form.addRow("结算", self.kinds)
        self.form.addRow(commands)
        self.events.currentIndexChanged.connect(self._refresh)
        self.kinds.currentRowChanged.connect(self._enable_actions)
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        self.reset.clicked.connect(self._reset)
        self._refresh()

    def _order(self, event):
        bound = self.bound.get(event, [])
        saved = [kind for kind in self.orders.get(event, ()) if kind in bound]
        return list(dict.fromkeys([*saved, *bound]))

    def _refresh(self, _index=None, *, selected=0):
        event = self.events.currentData()
        self.kinds.clear()
        self.kinds.addItems([_LABELS[kind] for kind in self._order(event)])
        self.kinds.setCurrentRow(selected)
        self._enable_actions()
        if event is None:
            message = "请先为事件配置专门结算。"
        elif event not in self.bound:
            message = "这条记录已无可用结算，可移除已失效的顺序。"
        elif any(kind not in self.bound[event] for kind in self.orders.get(event, ())):
            message = "原顺序包含已移除的结算。请调整当前顺序，或恢复自动顺序。"
        elif event in self.orders:
            message = "正在使用此事件的自定顺序。"
        else:
            message = "正在使用自动顺序。"
        self.notice.setText(message)

    def _enable_actions(self, _row=None):
        row, count = self.kinds.currentRow(), self.kinds.count()
        event = self.events.currentData()
        self.up.setEnabled(row > 0)
        self.down.setEnabled(0 <= row < count - 1)
        self.reset.setText("恢复自动顺序" if event in self.bound else "移除失效记录")
        self.reset.setEnabled(event in self.orders)

    def _move(self, step):
        event = self.events.currentData()
        row = self.kinds.currentRow()
        order = self._order(event)
        other = row + step
        if 0 <= row < len(order) and 0 <= other < len(order):
            order[row], order[other] = order[other], order[row]
            self.orders[event] = order
            self._refresh(selected=other)

    def _reset(self):
        event = self.events.currentData()
        self.orders.pop(event, None)
        if event not in self.bound:
            self.events.removeItem(self.events.currentIndex())
        self._refresh()

    def accept(self):
        candidate = deepcopy(self.project)
        document = candidate["document"]
        if self.orders:
            document.setdefault("initialSetup", {})["resultOrder"] = {
                "version": RESULT_ORDER,
                "events": [dict(eventId=event, kinds=kinds) for event, kinds in self.orders.items()],
            }
        elif "initialSetup" in document:
            document["initialSetup"].pop("resultOrder", None)
        problems = validate_rules_project(candidate)
        if problems:
            self.notice.setText(problems[0].message)
            return
        self.value = candidate
        super().accept()


def show_result_order_editor(window):
    project = window.applied
    if not project or not supported(project):
        window._set_status("请新建或打开双 0.2.12 工程。", error=True)
        return False
    candidate = _read_dialog(ResultOrderDialog(project, window))
    if candidate is None or candidate == project:
        return False
    if window.applied is not project:
        window._set_status("工程已经变化，请重新打开结算顺序。", error=True)
        return False
    window._adopt_agent(candidate)
    window._set_status("结算顺序已应用到工程草稿。请保存并重新编译开局。")
    return True
