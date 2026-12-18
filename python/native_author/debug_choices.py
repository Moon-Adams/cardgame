"""Author-only card choice controls for an existing local debug session."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QPlainTextEdit,
    QPushButton, QVBoxLayout,
)

from .debug_session import CommandResult, DebugSession


def _round_identity(waiting: dict) -> dict:
    flow = waiting.get("flowId")
    round_id = waiting.get("roundId")
    generation = waiting.get("roundGeneration")
    if flow and round_id and type(generation) is int:
        return {"flowId": flow, "roundId": round_id, "roundGeneration": generation}
    return {}


def _card_text(card: str, cards: dict) -> str:
    values = cards.get(card, {}).get("values", {})
    details = "，".join(f"{key} {value}" for key, value in values.items())
    return f"{card}（{details}）" if details else card


def _compare_problem(reply: dict) -> str:
    if not reply.get("ok"):
        return str(reply.get("error") or "没有收到有效回执")
    if not reply.get("sealedChoices"):
        return str(reply.get("message") or "本轮输入尚未封存")
    batch = reply.get("eventBatch") or {}
    if batch.get("failures") or not batch.get("executed"):
        details = batch.get("failures") or batch.get("diagnostics") or []
        return "；".join(map(str, details)) or "没有执行比较事件"
    records = (reply.get("settlement") or {}).get("settled", {})
    for event_id, record in records.items():
        if record.get("status") != "segments_completed":
            detail = record.get("diagnostic") or {}
            return f"{event_id} · {detail.get('reason') or record.get('status')}"
    return ""


class ChoiceDialog(QDialog):
    """Drive the author's existing match using the manager's card choice commands."""

    def __init__(self, session: DebugSession, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        self.session_id = session.session_id
        self.waiting: dict = {}
        self.choices: dict = {}
        self.penalty_colors: dict = {}
        self.cards: dict = {}
        self.submitted_cards: dict[str, str] = {}
        self.setWindowTitle("作者调试 · 同局选牌")
        self.resize(590, 410)

        self.state = QLabel()
        self.notice = QLabel()
        for label in (self.state, self.notice):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.seat = QComboBox()
        self.card = QComboBox()
        self.color = QComboBox()
        self.seat.currentIndexChanged.connect(self._show_cards)
        self.card.currentIndexChanged.connect(self._show_colors)
        self.color.currentIndexChanged.connect(self._sync_submit)
        self.form = form = QFormLayout()
        form.addRow("代席玩家", self.seat)
        form.addRow("本轮候选", self.card)
        form.addRow("万用牌分类", self.color)
        self.form.setRowVisible(self.color, False)

        self.submit_button = self._button("提交所选牌", self._submit)
        self.compare_button = self._button("收齐后比较", self._compare)
        self.retry_penalty_button = self._button("重新选牌", self._retry_penalty)
        self.retry_penalty_button.hide()
        self.refresh_button = self._button("刷新本轮", self.refresh)
        self.end_button = self._button("结束调试局", self._end_session)
        back = self._button("返回调试", self.reject)
        actions = QHBoxLayout()
        actions.addWidget(self.submit_button)
        actions.addWidget(self.compare_button)
        actions.addWidget(self.retry_penalty_button)
        actions.addWidget(self.refresh_button)
        footer = QHBoxLayout()
        footer.addWidget(self.end_button)
        footer.addStretch()
        footer.addWidget(back)

        self.results = QPlainTextEdit()
        self.results.setReadOnly(True)
        self.results.setPlaceholderText("比较后显示实际封存的输入、出口与得分。")
        layout = QVBoxLayout(self)
        layout.addWidget(self.state)
        layout.addLayout(form)
        layout.addLayout(actions)
        layout.addWidget(self.notice)
        layout.addWidget(QLabel("比较结果"))
        layout.addWidget(self.results, 1)
        layout.addLayout(footer)
        self.refresh()

    def _button(self, title, action) -> QPushButton:
        button = QPushButton(title)
        button.setAutoDefault(False)
        button.clicked.connect(action)
        return button

    def _command(self, operation: str, args: dict | None = None) -> dict:
        if self.session.closed or self.session_id != self.session.session_id:
            return {"ok": False, "error": "此调试局已关闭或已重开。"}
        command_id = self.session.next_command_id()
        try:
            reply = self.session.manager.command(self.session_id, command_id, operation, args or {})
        except Exception as exc:
            reply = {"ok": False, "error": f"回执未明，请核对状态：{exc}"}
        if operation in ("submitCardChoice", "chooseAndCompare"):
            self.session.last = CommandResult(
                operation=operation, command_id=command_id, ok=bool(reply.get("ok")),
                snapshot=reply, error=reply.get("error"))
        return reply

    def refresh(self) -> None:
        self._refresh("")

    def _refresh(self, message: str) -> None:
        status = self._command("status")
        live = bool(status.get("ok"))
        result = status.get("result") or {}
        ended = result.get("lifecycle") == "ended"
        waiting = status.get("waiting") or {}
        reply: dict = {}
        identity = _round_identity(waiting)
        if live and identity and not ended and not waiting.get("sealed"):
            reply = self._command("cardChoices", {"flowId": identity["flowId"]})
            waiting = reply.get("waiting") or {}
            if not reply.get("ok"):
                message = f"{message} 查询候选失败：{reply.get('error') or '没有有效回执'}".strip()
        elif not (live and waiting.get("penaltyRetry")):
            waiting = {}
        self.penalty_colors = reply.get("penaltyColors") or {}
        self.retry_penalty_button.setVisible(bool(waiting.get("penaltyRetry")))
        self.compare_button.setText("确认出牌" if waiting.get("penalty") else "收齐后比较")
        self.end_button.setEnabled(live)
        self.refresh_button.setEnabled(not self.session.closed)
        if not live and not self.session.closed:
            message = f"{message} 无法读取调试局：{status.get('error') or '没有有效回执'}".strip()
        if self.session.closed:
            title = "调试局已关闭，可返回调试后重开。"
        elif ended:
            title = "对局已结束，可返回调试或关闭会话。"
        elif not waiting:
            title = "当前没有可操作的选牌轮。"
        else:
            submitted = "、".join(
                f"{player}（{self.submitted_cards[player]}）" if (
                    _round_identity(waiting) == _round_identity(self.waiting)
                    and player in self.submitted_cards) else player
                for player in waiting.get("submitted", ()))
            title = (f"{waiting.get('flowId')} / {waiting.get('stateId')} · "
                     f"轮代次 {waiting.get('roundGeneration')}\n"
                     f"已提交：{submitted or '无'}")
            if waiting.get("complete"):
                if waiting.get("penaltyRetry"):
                    title += " · 出牌未结清，可重新选牌"
                else:
                    title += " · 已收齐，可确认出牌" if waiting.get("penalty") else " · 已收齐，可手动比较"
        self.state.setText(title)
        self.state.setToolTip(waiting.get("roundId") or "")
        self.notice.setText(message)
        if result and not self.results.toPlainText():
            self.results.setPlainText("最近已提交结果\n" + self._describe_result(result))
        self._show_round(waiting, reply.get("cardChoices") or {}, reply.get("cards") or {})

    def _show_round(self, waiting: dict, choices: dict, cards: dict) -> None:
        same_round = _round_identity(waiting) == _round_identity(self.waiting)
        previous_seat = self.seat.currentData() if same_round else None
        previous_card = self.card.currentData() if same_round else None
        if not same_round:
            self.submitted_cards.clear()
        self.waiting, self.choices, self.cards = waiting, choices, cards
        self.seat.blockSignals(True)
        self.seat.clear()
        for player in waiting.get("waitingFor", ()):
            self.seat.addItem(player, player)
        index = self.seat.findData(previous_seat)
        self.seat.setCurrentIndex(max(0, index))
        self.seat.blockSignals(False)
        self.seat.setEnabled(self.seat.count() > 0)
        self._show_cards()
        if previous_card is not None and previous_seat == self.seat.currentData():
            index = self.card.findData(previous_card)
            if index >= 0:
                self.card.setCurrentIndex(index)
        self.compare_button.setEnabled(
            bool(_round_identity(waiting)) and bool(waiting.get("complete"))
            and not waiting.get("sealed"))

    def _show_cards(self) -> None:
        player = self.seat.currentData()
        choices = self.choices.get(player, [])
        self.card.clear()
        self.card.addItem("选择一张牌…" if choices else "暂无可选牌")
        for card in choices:
            self.card.addItem(_card_text(card, self.cards), card)
        if len(choices) == 1:
            self.card.setCurrentIndex(1)
        self.card.setEnabled(bool(choices))
        self._show_colors()

    def _show_colors(self) -> None:
        colors = self.penalty_colors.get(self.card.currentData(), ())
        self.color.blockSignals(True)
        previous = self.color.currentData()
        self.color.clear()
        self.color.addItem("请选择分类…")
        for color in colors:
            self.color.addItem(color, color)
        self.color.setCurrentIndex(max(self.color.findData(previous), 0))
        self.color.blockSignals(False)
        self.form.setRowVisible(self.color, bool(colors))
        self._sync_submit()

    def _sync_submit(self) -> None:
        needs_color = self.card.currentData() in self.penalty_colors
        self.submit_button.setEnabled(
            bool(self.card.currentData()) and bool(_round_identity(self.waiting))
            and (not needs_color or self.color.currentData() is not None))

    def _retry_penalty(self) -> None:
        reply = self._command("retryPenaltyInput", _round_identity(self.waiting))
        self._refresh("请重新选择牌。" if reply.get("ok") else str(reply.get("error") or "重选失败。"))

    def _submit(self) -> None:
        player = self.seat.currentData()
        card = self.card.currentData()
        if not player or not card or not self.submit_button.isEnabled():
            return
        args = dict(_round_identity(self.waiting), player=player, cardId=card)
        if card in self.penalty_colors:
            args["penaltyColor"] = self.color.currentData()
        reply = self._command("submitCardChoice", args)
        receipt = reply.get("inputReceipt") or {}
        if reply.get("ok") and receipt.get("status") == "accepted":
            self.submitted_cards[player] = card
            message = f"{player} 已提交。"
        else:
            why = receipt.get("reason") or reply.get("error") or receipt.get("status")
            message = f"{player} 提交未受理：{why or '没有有效回执'}"
        self._refresh(message)

    @staticmethod
    def _describe_result(result: dict) -> str:
        scores = "，".join(f"{region} {value}" for region, value in result.get("scores", {}).items())
        return (f"出口：{result.get('exit') or '回执未提供'}\n"
                f"得分：{scores or '回执未提供'}")

    def _compare(self) -> None:
        if not self.compare_button.isEnabled():
            return
        identity = _round_identity(self.waiting)
        status = self._command("status")
        current = status.get("waiting") or {}
        # Legacy non-cycle comparisons do not check the caller's round identity.
        if not status.get("ok") or _round_identity(current) != identity or current.get("sealed"):
            self._refresh("比较未执行：显示的轮次已变化，请核对当前状态。")
            return
        reply = self._command("chooseAndCompare", identity)
        if self.waiting.get("penalty"):
            result = reply.get("penaltyResult")
            if not result:
                import re
                reason = str(reply.get("error") or "请查看事件调试。")
                capacity = re.search(r"capacity exceeded for (.+) \((\d+) > (\d+)\)", reason)
                if capacity:
                    hand, count, limit = capacity.groups()
                    reason = f"{hand} 最多容纳 {limit} 张，这次需要放入 {count} 张。请重新选牌。"
                self._refresh(f"本轮未完成：{reason}")
                return
            message = f"已出 {result['cardId']}。"
            if result["color"] is not None:
                message += f"当前分类 {result['color']}。"
            if result["count"]:
                message += f"{result['victim']} 已抽 {result['count']} 张。"
            if result.get("skipped", bool(result["count"])):
                message += "跳过下一席。"
            message += f"轮到 {result['nextPlayer']}。"
            self.results.appendPlainText(message)
            self._refresh("出牌已结清。")
            return
        problem = _compare_problem(reply)
        if problem:
            self._refresh(f"本轮未完成：{problem}")
            return
        inputs = "；".join(
            f"{player}：{_card_text(payload['cardId'], status.get('cards') or {})}"
            for player, payload in reply["sealedChoices"].items() if payload.get("cardId"))
        # Only a result segment committed by this command supplies this round's score.
        records = (reply.get("settlement") or {}).get("settled") or {}
        committed = [record for record in records.values() if record.get("resultCommitted")]
        summary = committed[-1] if committed else {
            "exit": (reply.get("flowStates") or {}).get(identity["flowId"])}
        self.results.appendPlainText(
            f"本轮输入：{inputs or '回执未提供'}\n{self._describe_result(summary)}\n")
        self._refresh("比较完成。")

    def _end_session(self) -> None:
        if self.session_id == self.session.session_id:
            reply = self.session.close()
            message = "调试局已关闭。" if reply.ok else f"关闭失败：{reply.error}"
            self._refresh(message)
