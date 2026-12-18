"""Exercise a saved event or a real input batch in the current local author session."""
from uuid import uuid4
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QPushButton, QLabel,
                               QComboBox, QLineEdit, QDialogButtonBox)
from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime import region_event_install, wiring
from rules_v1.runtime.argument_sources import has_sources
from rules_v1.runtime.input_request import InputRequest
from rules_v1.runtime.region_event_debug import RegionEventItem
from rules_v1.runtime.saved_region_event_plan import build_saved_region_event_plan
from .card_ui import style_dialog


def show_live_flow(window):
    control = window._debug_session
    session = control.manager.sessions.get(control.session_id) if control and not control.closed else None
    if not session or not session.runtime.flow_start_progress:
        window._set_status("请配置开局流程，再点「编译并开局」。", error=True)
        return
    if session.runtime.flow_start_progress.phase != "ready" or session.status == "error":
        window._set_status("请先处理开局或运行时的错误。", error=True)
        return
    if not window._debug_use_external and window._debug_generation() != control.generation:
        window._set_status("工程已修改，请重新编译并开局。", error=True)
        return
    dialog = LiveFlowDialog(session, window)
    dialog.exec()
    current = control.status()
    if current.ok:
        window.debug_view.setPlainText("\n".join(window._describe_session(current.snapshot)))
    dialog.deleteLater()


class LiveFlowDialog(QDialog):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.rt = session.runtime
        self.setWindowTitle("当前流程与输入")
        layout = QVBoxLayout(self)
        style_dialog(self, "当前流程与输入")
        self.where, self.notice = QLabel(), QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.input_hint = QLabel()
        self.input_hint.setWordWrap(True)
        self.events, self.calls, self.players = QComboBox(), QComboBox(), QComboBox()
        self.answer = QLineEdit()
        self.card = QComboBox()
        self.card.setAccessibleName("本轮可选牌")
        self._shown_round = None
        self.answer.setPlaceholderText("填写本轮选择")
        layout.addWidget(self.where)
        form = QFormLayout()
        self.form = form
        layout.addLayout(form)
        form.addRow("下一事件", self.events)
        self.play = QPushButton("执行所选事件")
        form.addRow(self.play)
        form.addRow("输入动作", self.calls)
        self.begin = QPushButton("开放输入")
        form.addRow(self.begin)
        form.addRow("代玩家", self.players)
        form.addRow("本轮选择", self.answer)
        form.addRow("本轮选牌", self.card)
        form.addRow(self.input_hint)
        self.submit = QPushButton("提交选择")
        self.lock = QPushButton("收齐后锁定")
        form.addRow(self.submit, self.lock)
        layout.addWidget(self.notice)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("返回调试")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(490, 400)
        for button, op in ((self.begin, "open"), (self.submit, "submit"),
                           (self.lock, "lock"), (self.play, "play")):
            button.clicked.connect(lambda _, action=op: self.act(action))
        self.players.currentIndexChanged.connect(self.refresh_card_choices)
        self.card.currentIndexChanged.connect(self.refresh_submit)
        self.events.currentIndexChanged.connect(self.refresh_play)
        self.refresh()

    def refresh(self):
        rt = self.rt
        self.flow = next((f for f in rt.flow_states if rt.is_active_flow(f)), None)
        selected_event, selected_call, selected_player = (
            self.events.currentText(), self.calls.currentText(), self.players.currentText()
        )
        with QSignalBlocker(self.events), QSignalBlocker(self.players):
            self.events.clear()
            self.calls.clear()
            self.players.clear()
            for button in (self.play, self.begin, self.submit, self.lock):
                button.setEnabled(False)
            self.card_field = None
            self.input_active = False
            self.input_hint.clear()
            if not self.flow or rt.state.lifecycle != "active":
                self.where.setText("流程已结束")
                self.refresh_card_choices()
                return
            self.instance = rt.flow_instance(self.flow)
            self.state = rt.flow_states[self.flow]
            self.where.setText(f"{self.flow}  ·  {self.state}")
            pending = self.session.port.pending_events
            for key, event in rt.compiled.eventIndex.items():
                if (event.get("flowId") == self.flow
                        and (event.get("binding") or {}).get("state") == self.state
                        and not rt.is_flow_start_event(key) and event.get("segments")):
                    self.events.addItem(key)
            for call in rt.compiled.methodBindings:
                if (call.get("flowId") == self.flow and self.events.findText(call.get("eventId", "")) >= 0
                        and (call.get("methodBinding") or {}).get("methodId") not in wiring.FLOW_RESULT_METHODS):
                    self.calls.addItem(call["id"])
            if self.calls.findText(selected_call) >= 0:
                self.calls.setCurrentText(selected_call)
            declaration = rt._input_declaration(self.flow, self.state) or {}
            field = (declaration.get("cardChoice") or {}).get("inputField")
            self.card_field = field if isinstance(field, str) and field else None
            round_ = rt.input_round
            binding = rt.input_binding or {}
            current_round = (round_ is not None and binding.get("flowId") == self.flow
                             and binding.get("stateId") == self.state
                             and binding.get("instanceId") == self.instance)
            self.input_active = current_round and not round_.locked
            self.begin.setEnabled(not self.input_active and self.calls.count() > 0 and bool(declaration))
            if self.input_active:
                for player in round_.participants:
                    if player not in round_.responses and rt.can_accept_flow_input(self.flow, player):
                        self.players.addItem(player)
                if self.players.findText(selected_player) >= 0:
                    self.players.setCurrentText(selected_player)
                self.where.setText(
                    f"{self.where.text()}  ·  已收 {len(round_.responses)} / {len(round_.participants)}")
                self.lock.setEnabled(round_.is_complete())
            if current_round and rt.input_sealed:
                self.where.setText(self.where.text() + "  ·  已锁定")
            if pending:
                self.events.setCurrentText(self.session.port._by_id[pending[0]].plan.event_id)
            elif self.events.findText(selected_event) >= 0:
                self.events.setCurrentText(selected_event)
            self.events.setEnabled(not pending)
        self.refresh_card_choices()

    def refresh_card_choices(self):
        use_cards = self.card_field is not None
        self.form.setRowVisible(self.card, use_cards)
        self.form.setRowVisible(self.answer, not use_cards)
        self.answer.setEnabled(self.input_active and self.players.count() > 0)
        player = self.players.currentText()
        round_ = self.rt.input_round
        context = (round_.round_id, round_.view_generation, player) if self.input_active and player else None
        previous = self.card.currentData() if context == self._shown_round else None
        self._shown_round = context
        choices = self.rt.card_choices_for(player) if use_cards and context is not None else ()
        with QSignalBlocker(self.card):
            self.card.clear()
            self.card.addItem("请选择一张牌", None)
            for member in choices:
                self.card.addItem(member, member)
            if previous in choices:
                self.card.setCurrentIndex(self.card.findData(previous))
        self.card.setEnabled(bool(choices))
        self.refresh_submit()
        self.refresh_play()

    def refresh_submit(self):
        self.submit.setEnabled(self.input_active and self.players.count() > 0
                               and (not self.card_field or self.card.currentData() is not None))

    def refresh_play(self):
        rt = self.rt
        event = self.events.currentText()
        dynamic = bool(event and has_sources(rt.compiled, event))
        self.play.setEnabled(bool(self.flow and rt.state.lifecycle == "active" and not dynamic
                                  and not self.input_active and event
                                  and (rt.can_accept_flow_input(self.flow) or rt.input_sealed)))
        if self.input_active and self.card_field and self.players.count() and not self.card.isEnabled():
            self.input_hint.setText("当前玩家没有可选的牌。可切换到其他参与玩家。")
        elif self.card_field and rt.input_sealed and rt.locked_snapshot(self.flow):
            self.input_hint.setText("已锁定选牌。请返回调试，点击「代玩家操作…」提交动作。")
        elif dynamic and not self.input_active:
            self.input_hint.setText("此事件读取动态参数，请通过「代玩家操作…」提交动作。")
        else:
            self.input_hint.clear()

    def input_payload(self, player, round_):
        if round_ is None or not player:
            raise ValueError("请先开放输入并选择待提交的玩家")
        if self.card_field:
            member = self.card.currentData()
            context = (round_.round_id, round_.view_generation, player)
            if context != self._shown_round or member not in self.rt.card_choices_for(player):
                raise ValueError("选牌已失效，请重新选择本轮可选牌")
            return {self.card_field: member}
        if not self.answer.text().strip():
            self.answer.setFocus()
            raise ValueError("请填写本轮选择")
        return {"chosen": self.answer.text()}

    def act(self, action):
        import sqlite3
        from rules_v1.runtime.region_commit import transaction
        try:
            with transaction(self.session):
                message = self._perform(action)
            if action == "submit":
                self.answer.clear()
        except (ValueError, BusinessFailure, OSError, sqlite3.Error) as error:
            message = str(error)
        self.refresh()
        self.notice.setText(message)

    def _perform(self, action):
        rt = self.rt
        if action == "open":
            rt.apply_flow_control("F.INPUT", self.flow, self.instance,
                                  {"invocationSpecId": self.calls.currentText(), "params": {}})
            message = "已开放输入"
        elif action == "submit":
            round_ = rt.input_round
            player = self.players.currentText()
            payload = self.input_payload(player, round_)
            reply = rt.submit_input(InputRequest(
                requestId=uuid4().hex, matchId=rt.state.match_id, flowId=self.flow, stateId=self.state,
                roundId=round_.round_id, roundGeneration=round_.view_generation, player=player,
                payload=payload))
            if reply.status != "accepted":
                raise ValueError(reply.publicReason)
            message = "已提交"
        elif action == "lock":
            rt.apply_flow_control("F.LOCK", self.flow, self.instance, {"batchId": rt.input_round.round_id})
            message = "已锁定本轮输入"
        else:
            message = self.execute_event()
        return message

    def execute_event(self):
        rt, port = self.rt, self.session.port
        key = self.events.currentText()
        if has_sources(rt.compiled, key):
            raise ValueError("此事件需通过「代玩家操作…」提交")
        if not (rt.can_accept_flow_input(self.flow) or rt.input_sealed):
            raise ValueError("当前状态不允许操作")
        if not port.pending_events:
            plan = build_saved_region_event_plan(rt.compiled, key)
            item = RegionEventItem(uuid4().hex, rt.state.match_id, self.instance, plan)
            region_event_install.append_items(port, [item])
            region_event_install.sync_status(port)
        trace = port.step()
        self.session.status = port.status
        if trace.diagnostic:
            return str(trace.diagnostic.get("reason") or trace.diagnostic)
        return f"已执行 {trace.event_id}"
