"""M039 组 10：用最近成功编译的作者配置重编并进行独立试玩。"""
from __future__ import annotations

from copy import deepcopy
import json
import math
from pathlib import Path
import re
import sys

from PySide6.QtCore import QProcess, QProcessEnvironment, QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

ROOT = Path(__file__).resolve().parents[2]
MODES = {
    "condition": "条件试玩（pc）",
    "method": "方法试玩",
    "field": "对象字段试玩",
    "setup": "只初始化",
    "input": "首个输入轮",
}
FIELD_TYPES = {"integer": "整数", "bool": "布尔", "text": "文本"}
MAX_SAFE_INTEGER = 2**53 - 1


class RunInputError(ValueError):
    def __init__(self, where: str, message: str):
        super().__init__(f"{where}：{message}")


def _entries(items):
    return [item for item in (items or ()) if isinstance(item, dict)]


def _unique(items, item_id, where):
    hits = [item for item in _entries(items) if item_id and item.get("id") == item_id]
    if len(hits) != 1:
        raise RunInputError(where, f"旧配置中无法唯一定位 {item_id!r}")
    return hits[0]


def _flow_for_mode(package, flow_id, mode):
    flow = _unique(package.get("flows"), flow_id, "flowId")
    if "cardCycle" in flow:
        raise RunInputError("flowId", "此流程使用卡牌循环，请在规则窗使用逐轮试玩")
    if mode == "input":
        if not flow.get("inputRounds"):
            raise RunInputError("inputRounds", "此流程未声明输入轮")
    elif flow.get("inputRounds"):
        raise RunInputError("flowId", "此流程声明了输入轮，请选择首个输入轮模式")
    return flow


def _invocation_state(package, flow, invocation_id):
    call = _unique(package.get("invocations"), invocation_id, "invocationId")
    event = _unique(package.get("events"), call.get("eventId"), "eventId")
    for owner in (call, event):
        if owner.get("flowId") not in (None, "", flow["id"]):
            raise RunInputError("invocationId", f"调用或事件属于流程 {owner['flowId']!r}")
    state = (event.get("binding") or {}).get("state")
    if not state or state not in flow.get("states", ()):
        raise RunInputError("binding.state", "事件没有属于所选流程的有效绑定状态")
    return state


def _field_inputs(package, flow_id):
    """对应旧网页从所选流程出口逆向收集可达读取节点的范围。"""
    fields = {}
    for collection in ("queries", "patterns"):
        for holder in _entries(package.get(collection)):
            graph = holder.get("expression") or {}
            nodes = {node.get("id"): node for node in _entries(graph.get("nodes"))}
            pending = [exit_.get("condition") for exit_ in _entries(graph.get("exits"))
                       if exit_.get("flow") == flow_id]
            seen = set()
            while pending:
                node_id = pending.pop()
                if not node_id or node_id in seen or node_id not in nodes:
                    continue
                seen.add(node_id)
                node = nodes[node_id]
                pending.extend(arg.get("from") for arg in _entries(node.get("args")))
                if node.get("kind") != "read":
                    continue
                where = f"{collection}.{holder.get('id')}.{node_id}"
                if graph.get("basis") != "committed_state":
                    raise RunInputError(where, "本入口支持 committed_state 字段读取")
                descriptor = node.get("type") or {}
                kind = descriptor.get("type")
                item_type = descriptor.get("itemType") if kind == "bounded_set" else None
                if kind not in FIELD_TYPES and not (
                        kind == "bounded_set" and item_type in FIELD_TYPES):
                    raise RunInputError(where, f"本入口不支持读取类型 {kind!r} {item_type or ''}")
                key = node.get("readFrom"), node.get("readField")
                if not all(key):
                    raise RunInputError(where, "读取节点缺少来源对象或字段")
                signature = kind, item_type
                if key in fields and fields[key] != signature:
                    raise RunInputError(".".join(key), "同一字段存在不同读取类型")
                fields[key] = signature
    return fields


def _first_round(package, flow):
    first = flow["inputRounds"][0]
    state = first.get("stateId")
    if not state or state not in flow.get("states", ()):
        raise RunInputError("stateId", "首条输入声明缺少属于所选流程的状态")
    participants = first.get("participantRefs") or []
    if not participants:
        raise RunInputError("participantRefs", "首条输入声明没有参与者")
    choices = {}
    for player in participants:
        definition = _unique(package.get("definitions"), player, "participantRefs")
        choices[player] = [f for f in definition.get("fields", ()) if isinstance(f, str) and f]
    return state, choices


def _number(text):
    """解析网页输入支持的十进制及无符号进制字面量。"""
    try:
        if re.fullmatch(r"0(?:[xX][0-9a-fA-F]+|[bB][01]+|[oO][0-7]+)", text):
            value = float(int(text, 0))
        elif re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
            value = float(text)
        else:
            return None
    except (ValueError, OverflowError):
        return None
    if math.isfinite(value):
        return int(value) if value.is_integer() else value
    return None


def _typed_values(fields, raw_inputs):
    values = {}
    element_checks = {
        "integer": lambda x: (
            (type(x) is int and abs(x) <= MAX_SAFE_INTEGER)
            or (type(x) is float and x.is_integer() and abs(x) <= MAX_SAFE_INTEGER)),
        "bool": lambda x: type(x) is bool,
        "text": lambda x: isinstance(x, str),
    }
    for (owner, name), (kind, item_type) in fields.items():
        if (owner, name) not in raw_inputs:
            continue
        raw = raw_inputs[owner, name]
        where = f"{owner}.{name}"
        value = raw
        if kind != "text" and not raw.strip():
            continue
        if kind == "integer":
            value = _number(raw.strip())
            if value is None or not element_checks["integer"](value):
                raise RunInputError(where, "需要安全整数")
        elif kind == "bool":
            if raw not in ("true", "false"):
                raise RunInputError(where, "只能填写 true 或 false")
            value = raw == "true"
        elif kind == "bounded_set":
            try:
                value = json.loads(raw)
            except ValueError as error:
                raise RunInputError(where, f"需要 JSON 数组：{error}") from error
            if not isinstance(value, list) or not all(element_checks[item_type](x) for x in value):
                raise RunInputError(where, f"需要 {FIELD_TYPES[item_type]}数组")
            if item_type == "integer":
                value = [int(x) for x in value]
        values.setdefault(owner, {})[name] = value
    return values


def build_request(package, catalog, flow_id, mode, *, pc="", invocation_id="",
                  region="", members="", field_inputs=None, answers=None):
    """生成单次试玩请求，依赖和入口身份都取自传入的作者配置。"""
    flow = _flow_for_mode(package, flow_id, mode)
    request = {"package": package, "methodCatalog": catalog, "flowId": flow_id}
    if mode == "condition":
        turns = []
        for index, token in enumerate(pc.split(",")):
            value = _number(token.strip())
            if type(value) is not int:
                raise RunInputError(f"pc[{index}]", f"需要整数，实得 {token!r}")
            turns.append({"game": {"pc": value}})
        request.update({"values": turns[0]} if len(turns) == 1 else {"turnValues": turns})
    elif mode in {"method", "setup"}:
        member_ids = [member.strip() for member in members.split(",") if member.strip()]
        if not region.strip():
            raise RunInputError("regionId", "请输入区域 id")
        request["setup"] = {
            "regions": [{"id": region.strip(), "ordered": True, "members": member_ids}],
        }
        if mode == "method":
            if not member_ids:
                raise RunInputError("members", "方法试玩需要至少一个成员")
            request.update(invoke=[invocation_id], state=_invocation_state(package, flow, invocation_id))
        else:
            # 驱动以 turnValues 是否存在选择回合模式。零回合只建局和应用 setup。
            request["turnValues"] = []
    elif mode == "field":
        request["values"] = _typed_values(_field_inputs(package, flow_id), field_inputs or {})
    elif mode == "input":
        state, participants = _first_round(package, flow)
        sequence = []
        for player, available in participants.items():
            if not available or player not in (answers or {}):
                continue
            name, raw = answers[player]
            if name not in available:
                raise RunInputError(f"{player}.field", f"未声明的输入字段 {name!r}")
            text = raw.strip()
            if text:
                numeric = _number(text)
                sequence.append({
                    "flowId": flow_id, "stateId": state, "op": "submit",
                    "player": player, "payload": {name: text if numeric is None else numeric},
                })
        request["inputSequence"] = sequence
    else:
        raise RunInputError("mode", "未知试玩模式")
    return request


class PreviousDialog(QDialog):
    def __init__(self, package, catalog, parent=None, *, expected_digest=None):
        super().__init__(parent)
        self.setWindowTitle("按最近成功配置重编并试玩")
        self.resize(680, 590)
        self._package = deepcopy(package)
        self._catalog = deepcopy(catalog)
        self._expected_digest = expected_digest
        self.last_result = None
        self._active_mode = None
        self._draft_fields = {}
        self._draft_answers = {}
        self._draft_choices = {}
        self._run_program = QProcess(self)
        self._run_program.setProgram(sys.executable)
        self._run_program.setArguments(["-X", "utf8", "-B", str(ROOT / "tools/compile_run_driver.py")])
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONPATH", str(ROOT / "python"))
        self._run_program.setProcessEnvironment(environment)
        self._run_program.started.connect(self._write_request)
        self._run_program.finished.connect(self._finished)
        self._run_program.errorOccurred.connect(self._process_error)
        self._timeout = QTimer(self, singleShot=True, interval=30000)
        self._timeout.timeout.connect(self._abort_run)

        layout = QVBoxLayout(self)
        source = QLabel(
            f"配置：{package.get('packageId', '未知工程')}　修订：{package.get('revision', '未知')}")
        source.setTextFormat(Qt.TextFormat.PlainText)
        source.setWordWrap(True)
        layout.addWidget(source)
        self._parameters = QWidget()
        parameters = QVBoxLayout(self._parameters)
        parameters.setContentsMargins(0, 0, 0, 0)
        top = QFormLayout()
        self.flow = QComboBox()
        for flow in _entries(self._package.get("flows")):
            flow_id = flow.get("id")
            if isinstance(flow_id, str) and flow_id:
                self.flow.addItem(flow_id, flow_id)
        self.mode = QComboBox()
        for mode, label in MODES.items():
            self.mode.addItem(label, mode)
        top.addRow("流程", self.flow)
        top.addRow("模式", self.mode)
        parameters.addLayout(top)

        self.pc = QLineEdit("5")
        self.invocation = QComboBox()
        self.region = QLineEdit()
        self.members = QLineEdit()
        self.members.setPlaceholderText("用逗号分隔成员 id")
        self._fixed = QFormLayout()
        for label, widget in (
                ("pc（逗号分隔，多值按回合）", self.pc), ("方法调用", self.invocation),
                ("区域 id", self.region), ("成员", self.members)):
            self._fixed.addRow(label, widget)
        self._fixed.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        parameters.addLayout(self._fixed)
        self._dynamic = QScrollArea()
        self._dynamic.setWidgetResizable(True)
        self._dynamic.setMaximumHeight(220)
        parameters.addWidget(self._dynamic)
        layout.addWidget(self._parameters)

        buttons = QHBoxLayout()
        self.run_button = QPushButton("按这份配置试玩")
        close = QPushButton("关闭")
        close.clicked.connect(self.reject)
        buttons.addWidget(self.run_button)
        self.source_button = QPushButton("查看记录来源…")
        self.source_button.setEnabled(False)
        self.source_button.clicked.connect(self.show_source)
        buttons.addWidget(self.source_button)
        buttons.addStretch()
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setPlaceholderText("编译诊断、步骤、回执和运行状态")
        layout.addWidget(self.result, 1)

        self.flow.currentIndexChanged.connect(self._refresh)
        self.mode.currentIndexChanged.connect(self._refresh)
        self.run_button.clicked.connect(self._run)
        for widget in (self.pc, self.region, self.members):
            widget.textChanged.connect(self._clear_result)
        self.invocation.currentIndexChanged.connect(self._clear_result)
        self._refresh()

    def show_source(self):
        if self.last_result:
            from .receipt_source import ReceiptSourceDialog
            dialog = ReceiptSourceDialog(self._package, self.last_result, self)
            dialog.exec()
            dialog.deleteLater()

    def _clear_result(self):
        self.source_button.setEnabled(False)
        self.last_result = None
        self.result.clear()
        self.status.clear()

    def _refresh(self):
        self._clear_result()
        mode = self.mode.currentData()
        flow_id = self.flow.currentData()
        self._field_controls = {}
        self._answer_controls = {}
        panel = QWidget()
        form = QFormLayout(panel)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self._dynamic.setWidget(panel)
        self._dynamic.setVisible(mode in {"field", "input"})
        self._fixed.setRowVisible(self.pc, mode == "condition")
        self._fixed.setRowVisible(self.invocation, mode == "method")
        for widget in (self.region, self.members):
            self._fixed.setRowVisible(widget, mode in {"method", "setup"})
        self.run_button.setEnabled(False)

        try:
            flow = _flow_for_mode(self._package, flow_id, mode)
            if mode == "method":
                self.invocation.clear()
                for call in _entries(self._package.get("invocations")):
                    ident = call.get("id")
                    try:
                        state = _invocation_state(self._package, flow, ident)
                    except RunInputError:
                        continue
                    self.invocation.addItem(f"{ident}（{state}）", ident)
                if not self.invocation.count():
                    raise RunInputError("invocationId", "所选旧流程没有可试玩的方法调用")
            elif mode == "field":
                for key, (kind, item_type) in _field_inputs(self._package, flow_id).items():
                    draft_key = (flow_id, *key)
                    raw, provided = self._draft_fields.get(draft_key, ("", False))
                    include = None
                    if kind == "bool":
                        editor = QComboBox()
                        for label, value in (("未提供", ""), ("false", "false"), ("true", "true")):
                            editor.addItem(label, value)
                        editor.setCurrentIndex(editor.findData(raw))
                        changed = editor.currentIndexChanged
                    elif kind == "text":
                        editor = QPlainTextEdit(raw)
                        editor.setFixedHeight(55)
                        changed = editor.textChanged
                        include = QCheckBox("提供文本（可为空）")
                        include.setChecked(provided)
                        form.addRow(include)
                    else:
                        editor = QLineEdit(raw)
                        changed = editor.textChanged
                    def save(*_, key=draft_key, widget=editor, checkbox=include):
                        self._save_field(key, widget, checkbox)
                    changed.connect(save)
                    if include is not None:
                        include.toggled.connect(save)
                    type_label = FIELD_TYPES[kind] if item_type is None else f"{FIELD_TYPES[item_type]}数组"
                    form.addRow(f"{'.'.join(key)}（{type_label}）", editor)
                    self._field_controls[key] = editor, include
                if not self._field_controls:
                    form.addRow(QLabel("所选流程没有可达的读取字段。"))
            elif mode == "input":
                state, participants = _first_round(self._package, flow)
                form.addRow(QLabel(f"状态：{state}。留空时跳过该参与者。"))
                for player, fields in participants.items():
                    if not fields:
                        form.addRow(f"{player}（无字段）", QLabel("跳过"))
                        continue
                    selector = QComboBox()
                    selector.addItems(fields)
                    owner = flow_id, player
                    selector.setCurrentText(self._draft_choices.get(owner, fields[0]))
                    value = QLineEdit(self._draft_answers.get((*owner, selector.currentText()), ""))
                    selector.currentTextChanged.connect(
                        lambda field, key=owner, edit=value: self._select_answer(key, field, edit))
                    value.textChanged.connect(
                        lambda text, key=owner, choice=selector: self._save_answer(
                            (*key, choice.currentText()), text))
                    row = QHBoxLayout()
                    row.addWidget(selector)
                    row.addWidget(value, 1)
                    form.addRow(player, row)
                    self._answer_controls[player] = selector, value
        except RunInputError as error:
            self.status.setText(str(error))
            return
        self.run_button.setEnabled(True)

    @staticmethod
    def _field_text(widget):
        if isinstance(widget, QComboBox):
            return widget.currentData()
        if isinstance(widget, QPlainTextEdit):
            return widget.toPlainText()
        return widget.text()

    def _save_field(self, key, widget, include):
        self._draft_fields[key] = self._field_text(widget), include is None or include.isChecked()
        self._clear_result()

    def _select_answer(self, key, field, editor):
        self._draft_choices[key] = field
        editor.setText(self._draft_answers.get((*key, field), ""))
        self._clear_result()

    def _save_answer(self, key, text):
        self._draft_answers[key] = text
        self._clear_result()

    def _run(self):
        self._clear_result()
        mode = self.mode.currentData()
        try:
            request = build_request(
                self._package, self._catalog, self.flow.currentData(), mode,
                pc=self.pc.text(), invocation_id=self.invocation.currentData(),
                region=self.region.text(), members=self.members.text(),
                field_inputs={
                    key: self._field_text(widget)
                    for key, (widget, include) in self._field_controls.items()
                    if include is None or include.isChecked()},
                answers={
                    player: (selector.currentText(), value.text())
                    for player, (selector, value) in self._answer_controls.items()},
            )
        except RunInputError as error:
            self.status.setText(str(error))
            return

        self._request_bytes = json.dumps(request, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self._active_mode = mode
        self._parameters.setEnabled(False)
        self.run_button.setEnabled(False)
        self.status.setText("正在重编并运行这份配置…")
        self._timeout.start()
        self._run_program.start()

    def _write_request(self):
        self._run_program.write(self._request_bytes)
        self._run_program.closeWriteChannel()

    def _finish_controls(self):
        self._active_mode = None
        self._request_bytes = b""
        self._timeout.stop()
        self._parameters.setEnabled(True)
        self.run_button.setEnabled(True)

    def _finished(self, exit_code, exit_status):
        mode = self._active_mode
        raw = bytes(self._run_program.readAllStandardOutput())
        stderr = bytes(self._run_program.readAllStandardError()).decode("utf-8", errors="replace")
        if mode is None:
            return
        self._finish_controls()
        try:
            if exit_code or exit_status != QProcess.ExitStatus.NormalExit:
                raise ValueError(f"运行驱动退出（{exit_code}）")
            answer = json.loads(raw)
            if not isinstance(answer, dict):
                raise ValueError("运行驱动返回了无效结果")
        except ValueError as error:
            self.status.setText(f"运行结果未知：{error}")
            self.result.setPlainText(stderr or raw.decode("utf-8", errors="replace"))
            return

        compiled = (answer.get("compile") or {}).get("compiled")
        if compiled and self._expected_digest and compiled.get("authorDigest") != self._expected_digest:
            self.status.setText("返回摘要与最近成功编译记录不一致，结果已丢弃。")
            return
        self.last_result = answer
        self.source_button.setEnabled(True)
        self.result.setPlainText(json.dumps(answer, ensure_ascii=False, indent=2))
        self.status.setText(_summarize(answer, mode))

    def _process_error(self, _error):
        if self._active_mode is not None and self._run_program.state() == QProcess.ProcessState.NotRunning:
            self._finish_controls()
            self.status.setText(f"运行驱动不可用：{self._run_program.errorString()}")

    def _abort_run(self):
        self.status.setText("运行超时，结果未知。可以重试。")
        self._active_mode = None
        self._run_program.kill()
        self._run_program.waitForFinished(1000)
        self._finish_controls()

    def done(self, result):
        if self._run_program.state() != QProcess.ProcessState.NotRunning:
            self._abort_run()
        super().done(result)


def _summarize(answer, mode):
    if not answer.get("ok"):
        return f"失败（{answer.get('stage')}）：{answer.get('error')}"
    if not (answer.get("compile") or {}).get("compiled"):
        return "重编译未通过。诊断和来源路径见结果。"
    run = answer.get("run")
    if not run:
        return "重编译完成，本次未产生运行结果。"
    if mode == "setup":
        return "初始化完成。结果包含实际区域成员和朝向。"
    if mode == "method":
        statuses = "、".join(str(receipt.get("status")) for receipt in run.get("invocations", ()))
        return f"方法回执：{statuses or '无'}。朝向及详细回执见结果。"
    movement = "已移动" if run.get("changed") else "未移动"
    stop = run.get("stopReason")
    if mode == "input":
        replies = run.get("inputReplies") or []
        if any(not reply.get("ok") for reply in replies):
            status = "有输入被拒绝"
        elif run.get("sealed"):
            status = "已收齐并封存"
        elif replies:
            status = "已提交部分输入"
        else:
            status = "本次无输入回执"
        return f"{status}，{movement}。停止原因：{stop}。输入回执见结果。"
    return f"{movement}。步骤 {run.get('stepCount', 0)}。停止原因：{stop}。"

