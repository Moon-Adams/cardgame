"""One preview transaction. The host alone may adopt, undo or save."""
import json
from threading import Event
from uuid import uuid4

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout)
from python.author_agent.session import AuthorSession
from python.author_agent.exchange import LocalExchange
from python.author_agent.tools import call_tool
from python.author_agent.turn_parameters import parameters, summary


class Response(QObject):
    ready = Signal(object, object, object)


class ModelTask(QRunnable):
    def __init__(self, project, provider, instruction):
        super().__init__()
        self.session = AuthorSession(project, uuid4().hex)
        self.provider, self.instruction = provider, instruction
        self.stop = Event()
        if isinstance(provider, LocalExchange):
            self.provider = LocalExchange(provider.directory, timeout=provider.timeout,
                                          cancelled=self.stop.is_set)
        self.response = Response()

    def run(self):
        try:
            result = self.session.run(self.provider, self.instruction, cancelled=self.stop.is_set)
        except Exception:
            result = dict(ok=False, diagnostics=["模型请求失败，请检查连接，或改用手动预览"])
        self.response.ready.emit(self.stop, self.session, result)


class AuthorDialog(QDialog):
    def __init__(self, host, provider=None):
        super().__init__(host)
        self.host, self.provider, self.pending = host, provider, None
        self.source = host.applied
        self.original_path = host.path
        self.session = AuthorSession(self.source, uuid4().hex)
        self.setWindowTitle("作者助手 · 先预览，再采用")
        self.resize(670, 510)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.operation, self.direction = QComboBox(), QComboBox()
        for item in self.source["document"].get("invocations", []):
            if item["methodBinding"]["methodId"] == "Z.FACE":
                self.operation.addItem(item["id"], item)
        self.direction.addItem("正面", "face_up")
        self.direction.addItem("背面", "face_down")
        form.addRow("翻面调用", self.operation)
        form.addRow("目标朝向", self.direction)
        self.preview = QPushButton("预览并执行一次")
        form.addRow("使用当前工程与调试区的附加初始化", self.preview)
        self.instruction = QLineEdit()
        setup = self.source["document"].get("initialSetup") or {}
        options = parameters(self.source)
        example = (f"把{options[0]['name']}从 {options[0]['value']} 改为 {options[0]['value'] + 1}" if options else
                   "让剩下的一组自动排在最后" if setup.get("finishOrders") else
                   "修改普通格清单" if setup.get("landingRules") else
                   "把桌上的棋子翻到正面" if self.operation.count() else "描述想修改的规则")
        self.instruction.setPlaceholderText("例如，" + example)
        if not self.operation.count():
            for control in (self.operation, self.direction, self.preview):
                form.setRowVisible(control, False)
        self.ask = QPushButton("向已配置模型发送当前规则和请求" if provider else
                               "未配置模型，可手动预览" if self.operation.count() else "请先连接本机助手")
        self.ask.setEnabled(provider is not None)
        form.addRow("自然语言", self.instruction)
        self.local = QPushButton("选择本机助手交换文件夹…")
        self.local.clicked.connect(self.choose_local)
        form.addRow(self.local, self.ask)
        layout.addLayout(form)
        self.message = QLabel("预览仅修改副本。采用后可撤回本次修改，保存单独确认。")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        layout.addWidget(self.details)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.adopt = QPushButton("采用为草稿")
        self.undo = QPushButton("撤回本次采用")
        self.save = QPushButton("保存工程")
        close = QPushButton("关闭")
        for button in (self.adopt, self.undo, self.save, close):
            buttons.addWidget(button)
            button.setAutoDefault(False)
        self.preview.clicked.connect(self.try_edit)
        self.ask.clicked.connect(self.request_model)
        self.adopt.clicked.connect(self.apply)
        self.undo.clicked.connect(self.revert)
        self.save.clicked.connect(self.persist)
        close.clicked.connect(self.reject)
        self.operation.currentIndexChanged.connect(self.invalidate)
        self.direction.currentIndexChanged.connect(self.invalidate)
        self.instruction.textChanged.connect(self.invalidate)
        self.finished.connect(self.invalidate)
        self.set_adopted(False)

    def choose_local(self):
        directory = QFileDialog.getExistingDirectory(self, "选择本机助手正在读取的专用文件夹")
        if directory:
            self.invalidate()
            self.provider = LocalExchange(directory)
            self.ask.setText("发送至本机助手")
            self.ask.setEnabled(True)
            self.message.setText(f"发送后，指令、规则摘要和反馈会写入 {directory}。请先启动本机助手，回复文件留在此处。")

    def set_adopted(self, active):
        self.local.setEnabled(not active)
        self.adopt.setEnabled(False)
        self.undo.setEnabled(active)
        self.save.setEnabled(active)
        self.operation.setEnabled(not active)
        self.direction.setEnabled(not active)
        self.instruction.setEnabled(not active)
        self.ask.setEnabled(not active and self.provider is not None)
        self.preview.setEnabled(not active and self.operation.count() > 0)

    def invalidate(self):
        if self.pending:
            self.pending.set()
            self.pending = None
        self.adopt.setEnabled(False)
        self.session.cancel()
        self.details.clear()

    def try_edit(self):
        self.invalidate()
        s = AuthorSession(self.source, uuid4().hex)
        op = self.operation.currentData()
        face = self.direction.currentData()
        result = call_tool(s, s.request("edit_invocation", invocation_id=op["id"],
                                        bindings={"facing": face}))
        if result["ok"]:
            raw = op["parameters"]
            bindings = raw if isinstance(raw, dict) else {k: v for p in raw for k, v in p.items()}
            goal = dict(eventId=op["eventId"], member=bindings.get("member"),
                        region=op["receiverBinding"]["instanceId"], facing=face)
            result = call_tool(s, s.request("playtest", setup=self.host._setup_from_edit() or {},
                                            expected=goal))
        self.present(None, s, result)

    def request_model(self):
        self.invalidate()
        task = ModelTask(self.source, self.provider, self.instruction.text())
        self.pending = task.stop
        task.response.ready.connect(self.present)
        self.message.setText("正在请求。修改输入或关闭即可取消。")
        QThreadPool.globalInstance().start(task)

    @Slot(object, object, object)
    def present(self, token, session, result):
        if token is not self.pending or (token and token.is_set()):
            return
        self.pending = None
        if self.host.applied is not self.source:
            self.message.setText("工程已替换，关闭后重新打开助手。")
            return
        self.session = session
        # A transport can stop after a syntactically valid edit. Check each changed
        # flip against the actual saved event and the local launch configuration.
        if token and result["ok"]:
            before = {op["id"]: op for op in self.source["document"].get("invocations", [])}
            for op in session.candidate["document"].get("invocations", []):
                if op["methodBinding"]["methodId"] != "Z.FACE" or before.get(op["id"]) == op:
                    continue
                raw = op.get("parameters", {})
                bindings = raw if isinstance(raw, dict) else {k: v for p in raw for k, v in p.items()}
                goal = dict(eventId=op.get("eventId"), member=bindings.get("member"),
                            region=op["receiverBinding"]["instanceId"], facing=bindings.get("facing"))
                check = call_tool(session, session.request("playtest",
                                  setup=self.host._setup_from_edit() or {}, expected=goal))
                result.setdefault("local_checks", []).append(check)
                if not check["ok"]:
                    result["ok"] = False
                    break
        if result["ok"] and session.validation is None:
            result["validation"] = call_tool(session, session.request("validate"))
        changes = call_tool(session, session.request("preview_changes"))["changes"]
        ready = bool(result["ok"] and changes and session.preview == session.validation)
        note = summary(self.source, changes) if ready else ""
        hint = note + "。请核对后采用。" if note else "请核对差异和实际结果。"
        self.message.setText(hint if ready else "请查看诊断，调整请求或手动编辑。")
        self.details.setPlainText(json.dumps(dict(changes=changes, result=result),
                                             ensure_ascii=False, indent=2, default=str))
        self.adopt.setEnabled(ready)

    def current(self):
        if self.host.applied is not self.source:
            raise ValueError("工程已替换或手工修改，请重新预览")
        return self.source, self.session.generation

    def apply(self):
        try:
            candidate = self.session.apply(*self.current())
            if self.session.new_document:
                self.host.path = None
            if self.session.new_document and hasattr(self.host, "history"):
                self.host.history.reset()
                self.host._reset_debug_external_source()
            self.host._adopt_agent(candidate)
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        self.source = self.host.applied
        self.set_adopted(True)
        self.message.setText("已采用。关闭后可继续手改。撤回仅在本窗口中可用。")

    def revert(self):
        try:
            candidate = self.session.undo(*self.current())
            if self.session.new_document:
                self.host.path = self.original_path
            if self.session.new_document and hasattr(self.host, "history"):
                self.host.history.reset()
                self.host._reset_debug_external_source()
            self.host._adopt_agent(candidate)
        except ValueError as exc:
            self.message.setText(str(exc))
            return
        self.source = self.host.applied
        self.set_adopted(False)
        self.message.setText("已撤回到内存。磁盘文件保持不变。")

    def persist(self):
        try:
            if self.session.save(*self.current(), self.host.save_project):
                self.source = self.host.applied
                self.message.setText("已保存。撤回只改变草稿。")
            else:
                self.message.setText("保存取消或失败。已保留草稿。")
        except ValueError as exc:
            self.message.setText(str(exc))
