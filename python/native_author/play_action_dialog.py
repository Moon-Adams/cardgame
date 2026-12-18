"""Submit a projected player action in the author's current debug match."""
from collections.abc import Mapping
import json
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from rules_v1.model.identity import ObjectRef
from rules_v1.runtime.match_runtime import InvocationRequest
from rules_v1.runtime.wiring import declared_parameters

from .card_ui import style_dialog


def show_play_action(window):
    """Use the match already opened by the rules window."""
    control = window._debug_session
    session = control.manager.sessions.get(control.session_id) if control and not control.closed else None
    if not session:
        window._set_status("请先点「编译并开局」。", error=True)
        return
    opening = session.runtime.flow_start_progress
    if session.status == "error" or (opening is not None and opening.phase != "ready"):
        window._set_status("请先处理开局或运行时的错误。", error=True)
        return
    if not window._debug_use_external and window._debug_generation() != control.generation:
        window._set_status("工程已修改，请重新编译并开局。", error=True)
        return
    dialog = PlayActionDialog(session, window)
    dialog.exec()
    current = control.status()
    if current.ok:
        window.debug_view.setPlainText("\n".join(window._describe_session(current.snapshot)))
    dialog.deleteLater()


class PlayActionDialog(QDialog):
    def __init__(self, session, parent=None, *, defer=False):
        self.defer = defer
        super().__init__(parent)
        self.session = session
        self.rt = session.runtime
        self._last_player = None
        self.last_request = None
        self.last_receipt = None
        self.view = None
        self.definitions = {item["id"]: item for item in self.rt.compiled.methodBindings}
        self.setWindowTitle("玩家动作")
        layout = QVBoxLayout(self)
        style_dialog(self, "玩家动作")

        self.players, self.actions = QComboBox(), QComboBox()
        for box in (self.players, self.actions):
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(16)
        self.where, self.details = QLabel(), QLabel()
        for label in (self.where, self.details):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form = QFormLayout()
        form.addRow("玩家视角", self.players)
        form.addRow("可用动作", self.actions)
        layout.addWidget(self.where)
        layout.addLayout(form)
        layout.addWidget(self.details)
        self.board = QScrollArea()
        self.board.setAccessibleName("桌面行动入口")
        self.board.setMinimumHeight(135)
        self.board.setMaximumHeight(270)
        self.board.hide()
        layout.addWidget(self.board)

        self.submit = QPushButton("加入调试队列" if defer else "提交动作")
        self.submit.setProperty("accent", True)
        self.replay = QPushButton("重放原请求")
        self.replay.setEnabled(False)
        refresh_button = QPushButton("刷新视角")
        buttons = QHBoxLayout()
        for button in (self.submit, self.replay):
            button.setAutoDefault(False)
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.receipt = QPlainTextEdit()
        self.receipt.setReadOnly(True)
        self.receipt.setAccessibleName("操作回执")
        self.receipt.setPlaceholderText("提交后显示请求编号和回执。")
        self.receipt.setMaximumHeight(116)
        layout.addWidget(self.receipt)

        self.projection = QPlainTextEdit()
        self.projection.setReadOnly(True)
        self.projection.setAccessibleName("玩家可见区域及对象")
        layout.addWidget(self.projection)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.addButton(refresh_button, QDialogButtonBox.ActionRole)
        refresh_button.setAutoDefault(False)
        close.button(QDialogButtonBox.Close).setText("返回调试")
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.resize(610, 440)

        self.players.currentIndexChanged.connect(self.refresh)
        self.actions.currentIndexChanged.connect(self.describe_action)
        self.submit.clicked.connect(self.submit_selected)
        self.replay.clicked.connect(self.replay_last)
        refresh_button.clicked.connect(self.refresh)
        self.refresh()

    def refresh(self):
        player = self.players.currentText()
        with QSignalBlocker(self.players):
            self.players.clear()
            self.players.addItems(list(self.rt.state.players or ()))
            if self.players.findText(player) >= 0:
                self.players.setCurrentText(player)

        selection = self.actions.currentText()
        player = self.players.currentText()
        if player != self._last_player:
            self._last_player = player
            self.receipt.clear()
            self.last_receipt = self.last_request = None
            for encoded in reversed(self.rt.request_contents.values()):
                data = json.loads(encoded)
                if (data.get("playerId") == player and data.get("invocationSpecId") in self.definitions
                        and data.get("requestId") in self.rt.submission_results):
                    self.last_request = InvocationRequest(**data)
                    break
            self.replay.setEnabled(self.last_request is not None)
        with QSignalBlocker(self.actions):
            self.actions.clear()
            if player:
                self.view = self.rt.project(ObjectRef(self.rt.state.match_id, "player", player))
                for action in self.view.availableInvocations:
                    key = action["invocationSpecId"]
                    event = self.definitions[key].get("eventId")
                    plan = (getattr(self.rt.compiled, "actionExpansionIndex", None) or {}).get(event)
                    label = plan["result"][0]["path"][0] if plan else key
                    self.actions.addItem(label, action)
                if self.actions.findText(selection) >= 0:
                    self.actions.setCurrentText(selection)
            else:
                self.view = None
        round_ = self.rt.input_round
        self.round_context = (round_.round_id, round_.view_generation) if round_ else (None, None)

        if self.view is None:
            self.where.setText("本局没有可选择的玩家。")
            self.projection.clear()
        else:
            self.where.setText(f"当前状态 {self.view.phase}  ·  投影版本 {self.view.viewGeneration}")
            visible = {}
            for member, region in self.view.visibleRegions:
                visible.setdefault(region, []).append(member)
            self.projection.setPlainText("\n".join(
                f"{region}  ·  {', '.join(members)}" for region, members in visible.items()
            ) or "当前没有可见对象。")
        self.describe_action()
        self._place_actions(player)

    def _place_actions(self, player):
        """Use layout positions only for the actions already granted in this seat's live view."""
        self.board.hide()
        old = self.board.takeWidget()
        if old:
            old.hide()
            old.deleteLater()
        doc = getattr(self.session, "document", None) or {}
        layout = doc.get("document", doc).get("presentation") or {}
        if not layout or not self.view:
            return
        visibility = {v.get("elementId"): v.get("actors", ()) for v in layout.get("actorVisibility", ())
                      if isinstance(v, dict)}
        # The chooser labels use saved invocation IDs, including the original parent of an expanded leaf.
        available = {self.actions.itemText(i): i for i in range(self.actions.count())}
        sheet = QWidget()
        size = layout.get("canvas", {})
        sheet.resize(max(1, round(size.get("width", 960))), max(1, round(size.get("height", 640))))
        first = None
        for element in sorted(layout.get("elements", ()), key=lambda e: e["zIndex"]):
            key = (element.get("binding") or {}).get("invocationSpecId")
            if not isinstance(key, str) or key not in available:
                continue
            allowed = visibility.get(element["id"])
            if allowed is not None and player not in allowed:
                continue
            index = available[key]
            caption = (element.get("style") or {}).get("text")
            label = caption if isinstance(caption, str) and caption.strip() else self.actions.itemText(index)
            button = QPushButton(label.replace("&", "&&"), sheet)
            button.setObjectName(element["id"])
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.setAutoDefault(False)
            button.setGeometry(*(round(element[k]) for k in ("x", "y", "width", "height")))
            button.clicked.connect(lambda _, i=index, owner=sheet: self._submit_button(owner, i))
            if first is None:
                first = button
        if first is None:
            sheet.deleteLater()
            return
        self.board.setWidget(sheet)
        self.board.show()
        self.board.ensureWidgetVisible(first)

    def _submit_button(self, sheet, index):
        if self.board.widget() is sheet:
            self.actions.setCurrentIndex(index)
            self.submit_selected()

    def describe_action(self):
        action = self.actions.currentData()
        self.submit.setEnabled(action is not None)
        if action is None:
            self.details.setText("当前玩家在此状态没有可提交的动作。")
            return

        call = self.definitions[action["invocationSpecId"]]
        method = call["methodBinding"]["methodId"]
        receiver = call.get("receiverBinding") or {}
        source = receiver.get("instanceId")
        params = declared_parameters(call)
        parts = [method]
        plan = (getattr(self.rt.compiled, "actionExpansionIndex", None) or {}).get(call.get("eventId"))
        if plan:
            for side, caption in (("payment", "支付"), ("result", "结果")):
                order = " → ".join(dict.fromkeys(leaf["path"][0] for leaf in plan[side]))
                if order:
                    parts.append(f"{caption} {order}")
        visible = {member for member, _ in self.view.visibleRegions}
        if source and receiver.get("kind") == "region":
            caption = "来源区" if method == "Z.TRANSFER" else "接收区"
            parts.append(f"{caption} {source}")
        elif source and receiver.get("kind") == "material" and source not in visible:
            parts.append("接收对象当前不可见")
        elif source:
            parts.append(f"接收者 {source}")
        members = params.get("members")
        if isinstance(members, (list, tuple)):
            names = [member for member in members if isinstance(member, str) and member in visible]
            if names:
                parts.append(f"对象 {', '.join(names)}")
            if len(names) < len(members):
                parts.append("另有绑定对象不可见" if names else "绑定对象当前不可见")
        target = params.get("target")
        if isinstance(target, Mapping) and target.get("region"):
            parts.append(f"目标区 {target['region']}")
        self.details.setText("  ·  ".join(parts))

    def submit_selected(self):
        action = self.actions.currentData()
        if action is None or self.view is None:
            return
        context = action["context"]
        round_id, round_generation = self.round_context
        self.send(InvocationRequest(
            requestId=uuid4().hex, matchId=self.view.matchId,
            stateInstance=context["stateInstance"], invocationSpecId=action["invocationSpecId"],
            inputVersion=context["inputVersion"], viewGeneration=context["viewGeneration"],
            batchId=context.get("batchId"), playerId=self.view.observerRef.instanceId,
            roundId=round_id, roundGeneration=round_generation,
        ))

    def replay_last(self):
        if self.last_request is not None:
            self.send(self.last_request, replay=True)

    def send(self, request, *, replay=False):
        self.last_request = request
        flow = self.definitions[request.invocationSpecId].get("flowId")
        source = self.rt.flow_instance(flow) if flow else None
        import sqlite3
        from rules_v1.runtime.region_commit import transaction
        try:
            with transaction(self.session):
                previous = self.rt.region_record_seq
                from rules_v1.runtime import response_windows
                requires_response = response_windows.rule(self.rt, self.definitions[request.invocationSpecId]["eventId"])
                if self.defer or requires_response:
                    reply = self.rt.defer_action(self.session.port, request)
                    self.session.status = self.session.port.status
                else:
                    reply = self.rt.submit_invocation(request)
                committed = self.rt.region_record_seq > previous
                if requires_response and not self.defer and reply.status == "accepted" and not replay:
                    if requires_response.get("timing") == "after":
                        self.session.port.step()
                    else:
                        response_windows.suspend(self.session.port)
                if not self.defer and not requires_response and (reply.status == "accepted" or committed) and source and not replay:
                    event = self.definitions[request.invocationSpecId].get("eventId")
                    self.session.port.retire_submission(source, event)
                    self.session.status = self.session.port.status
        except (ValueError, OSError, sqlite3.Error) as error:
            self.last_receipt = None
            self.receipt.setPlainText(f"进度保存失败，操作已撤回。{error}")
            self.replay.setEnabled(False)
            self.refresh()
            return
        self.last_receipt = reply
        if self.defer and reply.status == "accepted":
            self.accept()
            return
        if reply.status == "accepted" and "submit-" + request.requestId in self.rt.deferred_actions:
            outcome = "请求已接纳 · 请打开「处理响应」"
        elif reply.status == "accepted":
            outcome = "请求已接纳 · 执行成功"
        elif reply.status == "conflict":
            outcome = "请求内容冲突"
        elif request.requestId in self.rt.receipts:
            outcome = "请求已接纳 · 执行失败"
        else:
            outcome = "请求未接纳"
        prefix = "原请求重放" if replay else "操作请求"
        lines = [
            f"{prefix} {reply.requestId}  ·  玩家 {request.playerId}",
            f"{outcome}（{reply.status}）  ·  回执版本 {reply.acceptedVersion}",
        ]
        if reply.publicReason:
            lines.append(reply.publicReason)
        if reply.executionRef:
            lines.append(f"执行编号 {reply.executionRef}")
        self.receipt.setPlainText("\n".join(lines))
        self.replay.setEnabled(True)
        self.refresh()
