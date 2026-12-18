"""M027 订阅与限次页（M027-UI-C439）。

C439：「在 `rules_subscription_dialog.py` 新建
`RulesSubscriptionDialog(project, parent=None)` … 按 `open_event_dialog` 的
副本、确认校验、未保存标记与过期状态清理方式接入」。

要点（细则给定）：

- 用 `subscription_sources`、`read_subscription` 回显已有事件与配置；
- 发生段、限次、步数分别调 `edit_subscription(...)` 的
  `set/clear_trigger`、`set/clear_quota`、`set/clear_step_limit`；
- **步数属工程**，按版本显示可用性（0.2.11 起可写，旧版给「需另存升级」提示）；
- **零次显示 `0`**、**清除显示「不限次」**，不混成一个；
- 保留原配置，新增玩家限次依实际提交的玩家计次；
- 点应用只更新窗口草稿，失败**保留输入与诊断**；确定交回合法候选，取消不动原工程。
"""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QVBoxLayout, QWidget,
)

from . import material_document as md
from . import rules_subscription as rs

__all__ = ["RulesSubscriptionDialog"]

UNLIMITED = "不限次"
SEGMENT_LABELS = {"payment": "支付提交后", "result": "结果提交后"}
SCOPE_LABELS = {"state": "状态实例", "match": "本局"}
PERIOD_LABELS = {"state": "每次进入状态", "flow": "每次运行流程", "match": "每局",
                 "roundId": "按输入轮"}
OWNER_LABELS = {"actor": "按实际提交的玩家分别计次", "proposer": "按提议者（不可用）",
                "playerExpr": "按规则选出的一位玩家（不可用）",
                "playersExpr": "按规则选出的多位玩家（不可用）"}


def _disable_option(box: QComboBox, key: str) -> None:
    box.model().item(box.findData(key)).setEnabled(False)


def _owner_key(owner: Any) -> str:
    if isinstance(owner, Mapping):
        return next((key for key in ("playerExpr", "playersExpr") if key in owner), "")
    return owner or ""


class RulesSubscriptionDialog(QDialog):
    """订阅 / 限次 / 步数编辑页。"""

    def __init__(self, project: Mapping[str, Any],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("订阅与限次")
        self.resize(760, 560)
        self._opened = md._deep_copy(dict(project))
        self._candidate = md._deep_copy(dict(project))
        self._changed = False
        self._adopted = False
        self._pending = False
        self._loading = False
        self._build_ui()
        self._refresh()

    # ── 对外契约 ────────────────────────────────────────────────────────
    @property
    def project(self) -> dict:
        """**已采用**的工程；未采用时等于打开时那份。"""
        return self._candidate if self._adopted else self._opened

    @property
    def changed(self) -> bool:
        return bool(self._changed)

    def apply(self) -> bool:
        return bool(self._adopted and self._changed)

    def mark_pending(self) -> None:
        self._pending = True

    def has_pending_input(self) -> bool:
        return bool(self._pending)

    def clear_pending(self) -> None:
        self._pending = False

    def accept(self) -> None:            # noqa: N802 - Qt 接口
        # C442 `QA-M027-UI-PENDING01`：有未写输入时**先整批应用**；
        # 校验失败就**保持打开**（控件原文与诊断都在），不关窗丢输入。
        if self.has_pending_input():
            if not self.apply_draft():
                return
            self.clear_pending()
        if self._changed:
            self._adopted = True
        super().accept()

    def reject(self) -> None:            # noqa: N802 - Qt 接口
        self._candidate = md._deep_copy(dict(self._opened))
        self._changed = False
        self._adopted = False
        self._pending = False
        super().reject()

    # ── 界面 ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        body = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("事件"))
        self.event_list = QListWidget(self)
        left.addWidget(self.event_list, 1)
        self.sources_label = QLabel("")
        self.sources_label.setWordWrap(True)
        left.addWidget(self.sources_label)
        body.addLayout(left, 1)

        right = QVBoxLayout()
        # 发生段
        trigger_group = QGroupBox("监听事件", self)
        trigger_form = QFormLayout(trigger_group)
        self.trigger_enabled = QCheckBox("启用订阅", trigger_group)
        trigger_form.addRow("", self.trigger_enabled)
        self.trigger_source = QComboBox(trigger_group)
        trigger_form.addRow("来源事件", self.trigger_source)
        self.trigger_segment = QComboBox(trigger_group)
        for one in rs.TRIGGER_SEGMENTS:
            self.trigger_segment.addItem(SEGMENT_LABELS[one], one)
        trigger_form.addRow("发生阶段", self.trigger_segment)
        self.trigger_scope = QComboBox(trigger_group)
        for key, label in SCOPE_LABELS.items():
            self.trigger_scope.addItem(label, key)
        if not rs.supports_match_scope(self._candidate):
            self.trigger_scope.setItemText(self.trigger_scope.findData("match"), "本局（需 0.2.12）")
            _disable_option(self.trigger_scope, "match")
        trigger_form.addRow("接收范围", self.trigger_scope)
        self.scope_hint = QLabel("", trigger_group)
        self.scope_hint.setWordWrap(True)
        trigger_form.addRow(self.scope_hint)
        right.addWidget(trigger_group)

        # 限次
        quota_group = QGroupBox("使用次数", self)
        quota_form = QFormLayout(quota_group)
        self.quota_enabled = QCheckBox("启用限次", quota_group)
        quota_form.addRow("", self.quota_enabled)
        # C442 `QA-M027-UI-RANGE01`：`QSpinBox` 上限 9999 且只能存 32 位整数，
        # 合法的 100001 回显成 9999、`9007199254740991` 直接 OverflowError 打不开窗口。
        # 改成可输入整数字符串的文本框：回显原样、应用时按十进制转 Python int。
        self.quota_max = QLineEdit(quota_group)
        # C445 `QA-M027-QUOTA-HINT01`：提示要写准——留空不是"不限次"（会被拒），
        # "不限次"只能靠**取消启用限次后应用**表达。原提示写「留空表示不限」，
        # 与实际校验相反。
        self.quota_max.setPlaceholderText(
            "次数上限（0 表示零次；取消启用限次后应用表示不限次）")
        self.quota_max.setToolTip(
            "0 表示零次；取消启用限次后应用表示不限次")
        quota_form.addRow("次数上限", self.quota_max)
        self.quota_period = QComboBox(quota_group)
        self.quota_period.addItem("随接收范围", "")
        self.quota_period.setToolTip("状态订阅默认每个状态实例计次，本局订阅默认整局计次。")
        for key, label in PERIOD_LABELS.items():
            self.quota_period.addItem(label, key)
        _disable_option(self.quota_period, "roundId")
        quota_form.addRow("重计周期", self.quota_period)
        self.quota_round = QComboBox(quota_group)
        self.quota_round.setAccessibleName("限次采用的输入轮")
        self.quota_form = quota_form
        quota_form.addRow("输入轮", self.quota_round)
        self.quota_owner = QComboBox(quota_group)
        self.quota_owner.addItem("共享次数", "")
        for key, label in OWNER_LABELS.items():
            self.quota_owner.addItem(label, key)
            if key != "actor":
                _disable_option(self.quota_owner, key)
        quota_form.addRow("次数归属", self.quota_owner)
        self.owner_hint = QLabel("", quota_group)
        self.owner_hint.setWordWrap(True)
        quota_form.addRow(self.owner_hint)
        self.quota_state = QLabel("", quota_group)
        self.quota_state.setWordWrap(True)
        quota_form.addRow("当前", self.quota_state)
        right.addWidget(quota_group)

        # 步数
        step_group = QGroupBox("自动推进步数（工程级）", self)
        step_form = QFormLayout(step_group)
        self.step_enabled = QCheckBox("启用步数上限", step_group)
        step_form.addRow("", self.step_enabled)
        self.step_value = QLineEdit(step_group)
        self.step_value.setPlaceholderText("步数上限（正整数）")
        step_form.addRow("步数", self.step_value)
        self.step_state = QLabel("", step_group)
        self.step_state.setWordWrap(True)
        step_form.addRow("当前", self.step_state)
        right.addWidget(step_group)

        buttons_row = QHBoxLayout()
        self.apply_button = QPushButton("应用（只改草稿）")
        buttons_row.addWidget(self.apply_button)
        buttons_row.addStretch(1)
        right.addLayout(buttons_row)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        right.addWidget(self.hint)
        body.addLayout(right, 2)
        layout.addLayout(body, 1)

        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, self)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

        self.event_list.itemSelectionChanged.connect(self._load_event)
        self.apply_button.clicked.connect(self.apply_draft)
        # C442 `QA-M027-UI-PENDING01`：作者一改输入就标 pending；
        # 程序回显时（`_loading`）不标。原来改了限次 2→3 再点确定，
        # 窗口直接关闭、实际采用的还是 2——输入变了却没人接手。
        self._connect_pending()

    def _connect_pending(self) -> None:
        """把每个作者可改的控件接到 `_note_author_edit`。"""
        for box in (self.trigger_source, self.trigger_segment, self.trigger_scope,
                    self.quota_period, self.quota_owner, self.quota_round):
            box.currentIndexChanged.connect(
                lambda _index: self._note_author_edit())
        for field in (self.quota_max, self.step_value):
            field.textChanged.connect(lambda _text: self._note_author_edit())
        for check in (self.trigger_enabled, self.quota_enabled,
                      self.step_enabled):
            check.stateChanged.connect(
                lambda _state: self._note_author_edit())

    def _note_author_edit(self) -> None:
        """作者改了输入 → 有待写内容（程序回显时跳过）。"""
        if getattr(self, "_loading", False):
            return
        self.mark_pending()
        self._explain_choices()

    # ── 刷新与回显 ──────────────────────────────────────────────────────
    def _refresh(self, select: str | None = None) -> None:
        self._loading = True
        try:
            self.event_list.blockSignals(True)
            self.event_list.clear()
            for one in self._events():
                item = QListWidgetItem(one)
                item.setData(Qt.ItemDataRole.UserRole, one)
                self.event_list.addItem(item)
            self.event_list.blockSignals(False)
            if select is not None:
                self.select_event(select)
            elif self.event_list.count():
                self.event_list.setCurrentRow(0)
        finally:
            self._loading = False
        self._load_event()

    def _events(self) -> list[str]:
        document = self._candidate.get("document") or {}
        return [str(one.get("id")) for one in document.get("events") or []
                if isinstance(one, Mapping) and one.get("id") is not None]

    def select_event(self, event_id: str) -> bool:
        for row in range(self.event_list.count()):
            if self.event_list.item(row).data(
                    Qt.ItemDataRole.UserRole) == event_id:
                self.event_list.setCurrentRow(row)
                return True
        return False

    def current_event(self) -> str | None:
        item = self.event_list.currentItem()
        return None if item is None else (
            item.data(Qt.ItemDataRole.UserRole) or None)

    def _load_event(self) -> None:
        if self._loading:
            return
        event_id = self.current_event()
        self._loading = True
        try:
            # 来源允许**本人**（细则第 1 点），所以候选是全量事件
            self.trigger_source.clear()
            for one in self._events():
                self.trigger_source.addItem(one, one)
            if event_id is None:
                self._explain_choices()
                return
            config = rs.read_subscription(self._candidate, event_id)
            trigger = config["trigger"]
            enabled = isinstance(trigger, Mapping)
            self.trigger_enabled.setChecked(enabled)
            self.trigger_scope.setCurrentIndex(self.trigger_scope.findData(config["scope"]))
            if enabled:
                index = self.trigger_source.findData(
                    trigger.get("eventId"))
                if index >= 0:
                    self.trigger_source.setCurrentIndex(index)
                index = self.trigger_segment.findData(
                    trigger.get("segment"))
                if index >= 0:
                    self.trigger_segment.setCurrentIndex(index)

            quota = config["quota"]
            self.quota_enabled.setChecked(isinstance(quota, Mapping))
            quota = quota or {}
            self.quota_max.setText(self._decimal_text(quota.get("max")))
            period = quota.get("period")
            self.quota_period.setCurrentIndex(self.quota_period.findData(
                "roundId" if isinstance(period, Mapping) else period or ""))
            declared_round = rs.quota_round_id(self._candidate, event_id)
            self.quota_period.model().item(self.quota_period.findData("roundId")).setEnabled(
                declared_round is not None)
            self.quota_period.setItemText(
                self.quota_period.findData("roundId"),
                "按输入轮" if declared_round is not None else "按输入轮（本状态无可用声明）")
            self.quota_round.clear()
            if declared_round is not None:
                self.quota_round.addItem(declared_round, declared_round)
            saved_round = period.get("roundId") if isinstance(period, Mapping) else None
            if saved_round and saved_round != declared_round:
                self.quota_round.addItem(f"{saved_round}（原配置，当前不可用）", saved_round)
                _disable_option(self.quota_round, saved_round)
            if saved_round:
                self.quota_round.setCurrentIndex(self.quota_round.findData(saved_round))
            self.quota_owner.setCurrentIndex(self.quota_owner.findData(_owner_key(quota.get("owner"))))
            self.quota_state.setText(f"当前：{quota['max']} 次" if quota else f"当前：{UNLIMITED}")

            step = config["stepLimit"]
            step_on = step is not None
            self.step_enabled.setChecked(step_on)
            if step_on:
                # C442：同样原样回显十进制
                self.step_value.setText(self._decimal_text(step))
            version = str((self._candidate.get("document") or {})
                          .get("schemaVersion") or "")
            if version in (rs.AUTO_CHAIN_VERSION, "0.2.12"):
                self.step_state.setText(
                    f"当前：{step} 步" if step_on
                    else "当前：未设（编译缺省 "
                         f"{rs.AUTO_CHAIN_DEFAULT_LIMIT}）")
                self.step_enabled.setEnabled(True)
                self.step_value.setEnabled(True)
            else:
                self.step_state.setText(
                    f"当前工程版本 {version} 不能承载步数；"
                    f"要设步数请先另存升级到 {rs.AUTO_CHAIN_VERSION}。")
                self.step_enabled.setEnabled(False)
                self.step_value.setEnabled(False)
        finally:
            self._loading = False
        self._update_sources()
        self._explain_choices()

    def _update_sources(self) -> None:
        sources = rs.subscription_sources(self._candidate)
        if not sources:
            self.sources_label.setText("当前没有被订阅的来源事件。")
            return
        listed = "；".join(
            f"{one['subscriber']} 接收 {one['sourceEventId']} 的{SEGMENT_LABELS.get(one['segment'], '该段提交后')}"
            for one in sources)
        self.sources_label.setText(listed)

    def _explain_choices(self) -> None:
        has_event = self.current_event() is not None
        self.trigger_enabled.setEnabled(has_event)
        receiving = has_event and self.trigger_enabled.isChecked()
        for widget in (self.trigger_source, self.trigger_segment, self.trigger_scope):
            widget.setEnabled(receiving)
        if self.trigger_scope.currentData() == "match":
            scope = ("可接收本局其他流程或状态的提交。提交时，订阅事件的绑定状态须已生效；"
                     "该状态实例结束后，记录不会补发。")
        else:
            scope = "仅接收送达本流程当前状态实例的记录。离开状态后即失效，再次进入同名状态也不会补发。"
        if not rs.supports_match_scope(self._candidate):
            scope += " 本局订阅需要 0.2.12。"
        self.scope_hint.setText(scope)
        self.scope_hint.setVisible(receiving)
        self.quota_enabled.setEnabled(has_event)
        quota = has_event and self.quota_enabled.isChecked()
        for widget in (self.quota_max, self.quota_period, self.quota_owner):
            widget.setEnabled(quota)
        owner = self.quota_owner.currentData()
        round_selected = self.quota_period.currentData() == "roundId"
        self.quota_form.setRowVisible(self.quota_round, quota and round_selected)
        self.quota_round.setEnabled(quota and round_selected)
        round_available = (self.quota_round.currentData() is not None
                           and self.quota_round.currentData() == rs.quota_round_id(
                               self._candidate, self.current_event()))
        if (round_selected and not round_available) or owner not in ("", "actor"):
            notice = "保留原限次配置。若要修改次数，请先选择可用的周期和次数归属。"
        else:
            notice = ("只按实际提交的玩家计次。自动触发没有该玩家时，此限次无法核验。"
                      if owner == "actor" else "同一周期内，所有触发共享这项次数。")
            if round_selected:
                notice += " 只在声明的当前输入轮有效。"
        self.owner_hint.setText(notice)
        self.owner_hint.setVisible(quota)

    def _quota_draft(self, previous: Mapping[str, Any]) -> dict[str, Any]:
        value: dict[str, Any] = {"max": self._parse_int(self.quota_max.text(), "次数上限")}
        period = self.quota_period.currentData()
        owner = self.quota_owner.currentData()
        legacy_round = False
        if period == "roundId":
            round_id = self.quota_round.currentData()
            declared_round = rs.quota_round_id(self._candidate, self.current_event())
            value["period"] = {"roundId": round_id}
            legacy_round = not round_id or round_id != declared_round
            if legacy_round and previous.get("period") != value["period"]:
                raise ValueError("请选择事件绑定状态已声明的输入轮")
        elif period:
            value["period"] = period
        if owner == "actor":
            value["owner"] = owner
        elif owner:
            if _owner_key(previous.get("owner")) != owner:
                raise ValueError("所选玩家来源尚未定，请选择共享次数或实际提交的玩家")
            value["owner"] = previous["owner"]
        if (legacy_round or owner not in ("", "actor")) and value != previous:
            raise ValueError("修改原限次前，请选择可用的周期和次数归属")
        return value

    # ── 应用（只改草稿）────────────────────────────────────────────────
    def apply_draft(self) -> bool:
        """把控件里的三项写进**草稿**；失败**保留输入与诊断**。

        C442 `QA-M027-UI-APPLY01`：三项必须在**同一份临时候选**上算完，
        全部成功后再**一次替换** `self._candidate`。原来每一步都直接
        `self._candidate = result.package`，于是"第①步成功、第②步失败"时
        ①的改动已经留在候选里——点确定就带进了工程。
        """
        event_id = self.current_event()
        if event_id is None:
            self._say("先选一个事件", error=True)
            return False
        # 临时候选：三项都在它上面滚，成功前一个字都不碰真正的候选
        working = self._candidate
        problems: list[str] = []

        def step(result) -> bool:
            nonlocal working
            if not result.ok:
                detail = result.diagnostics[0] if result.diagnostics else {}
                problems.append(str(detail.get("message") or detail))
                return False
            working = result.package
            return True

        # ① 发生订阅
        if self.trigger_enabled.isChecked():
            source = self.trigger_source.currentData()
            segment = self.trigger_segment.currentData()
            result = rs.edit_subscription(
                working, event_id, "set_trigger",
                trigger={"eventId": source, "segment": segment,
                         "scope": self.trigger_scope.currentData()})
        else:
            result = rs.edit_subscription(working, event_id,
                                          "clear_trigger")
        ok = step(result)
        # ② 限次
        if self.quota_enabled.isChecked():
            previous = rs.read_subscription(self._candidate, event_id)["quota"] or {}
            try:
                quota = self._quota_draft(previous)
            except ValueError as error:
                problems.append(str(error))
                ok = False
                result = None
            else:
                result = (rs.edit_subscription(working, event_id, "set_quota", quota=quota)
                          if quota != previous else None)
        else:
            result = rs.edit_subscription(working, event_id, "clear_quota")
        if result is not None:
            ok = step(result) and ok
        # ③ 步数
        if self.step_enabled.isChecked():
            try:
                step_limit = self._parse_int(self.step_value.text(), "步数上限")
            except ValueError as error:
                problems.append(str(error))
                ok = False
                result = None
            else:
                result = rs.edit_subscription(
                    working, "", "set_step_limit", step_limit=step_limit)
        else:
            result = rs.edit_subscription(working, "",
                                          "clear_step_limit")
        if result is not None:
            ok = step(result) and ok

        if not ok:
            # 失败：控件原文、上次合法草稿（`self._candidate`）与诊断都保留
            self._say("被拒：" + "；".join(problems), error=True)
            return False
        self._candidate = working          # **一次性**替换
        self._changed = True
        self._pending = False
        self._refresh(event_id)
        self._say(f"已写入 {event_id} 的订阅 / 限次与工程步数（草稿）")
        return True
        # ② 限次

    def _adopt(self, result) -> bool:
        if not result.ok:
            detail = result.diagnostics[0] if result.diagnostics else {}
            self._say("被拒：" + str(detail.get("message") or detail),
                      error=True)
            return False
        self._candidate = result.package
        self._changed = True
        return True

    @staticmethod
    def _decimal_text(value: Any) -> str:
        """把工程里的整数值**按十进制原样**转成控件文本。

        C442 `QA-M027-UI-RANGE01`：不能走 `QSpinBox.setValue`——它的 int 入口
        只有 32 位，`9007199254740991` 会 `OverflowError`，`100001` 会被截到上限。
        """
        if value is None:
            return ""
        if isinstance(value, bool):
            return ""
        if isinstance(value, int):
            return str(value)
        return str(value).strip()

    @staticmethod
    def _parse_int(text: str, label: str) -> int:
        """把控件文本按**十进制**转成 Python `int`；非法就给可读诊断。

        空串与非整数都拒绝（由调用方保留输入并提示）。
        """
        raw = (text or "").strip()
        if not raw:
            raise ValueError(f"{label} 不能为空")
        try:
            return int(raw, 10)
        except (TypeError, ValueError):
            raise ValueError(f"{label} 必须是十进制整数，收到 {raw!r}") from None

    def _say(self, message: str, error: bool = False) -> None:
        self.hint.setText(message)
        self.hint.setStyleSheet(
            "color:#b00020;" if error else "color:#1a6b1a;")
