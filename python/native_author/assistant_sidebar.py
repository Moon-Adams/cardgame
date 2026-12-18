"""Shared in-editor assistant. Only the host can open a review or change a document."""
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget,
)
from .card_ui import apply_theme, appearance_button, label


@dataclass(frozen=True)
class EditorContext:
    document: str
    selection: str
    section: str
    state: str
    draft_key: tuple
    available: bool


class AssistantSidebar(QFrame):
    """Local request drafts stay in the current editor and out of its saved file."""

    def __init__(self, parent, context, review):
        super().__init__(parent)
        self.read_context = context
        self.review = review
        self._drafts = {}
        self._key = None
        self.setObjectName("assistantSidebar")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(label("创作助手", "title"), 1)
        self.move_side = QPushButton("移到左侧")
        self.move_side.setObjectName("fold")
        header.addWidget(self.move_side)
        self.fold = QPushButton("收起")
        self.fold.setObjectName("fold")
        self.fold.setToolTip("收起助手  Esc")
        header.addWidget(self.fold)
        layout.addLayout(header)
        self.status = label("模型未连接", "muted")
        layout.addWidget(self.status)
        card = QFrame()
        card.setObjectName("assistantContext")
        info = QVBoxLayout(card)
        info.setContentsMargins(12, 12, 12, 12)
        self.location = label("", "scope")
        self.document = label("", "muted")
        self.selection = label("", "section")
        for item in (self.location, self.document, self.selection):
            item.setTextFormat(Qt.TextFormat.PlainText)
            item.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            info.addWidget(item)
        layout.addWidget(card)
        self.preview = QPushButton("翻面预览…")
        if review is not None:
            self.preview.clicked.connect(lambda: review(""))
            layout.addWidget(self.preview)
        else:
            self.preview.hide()
        layout.addStretch(1)
        self.note = label("请求草稿", "section")
        self.note.setToolTip("仅在当前编辑器中保留，切换文件后清空。")
        layout.addWidget(self.note)
        self.request = QPlainTextEdit()
        self.request.setAccessibleName("助手请求草稿")
        self.request.setTabChangesFocus(True)
        self.request.setToolTip(self.note.toolTip())
        self.request.setMinimumHeight(64)
        self.request.setMaximumHeight(150)
        self.request.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        layout.addWidget(self.request, 2)
        actions = QHBoxLayout()
        self.clear = QPushButton("清空")
        self.clear.clicked.connect(self.request.clear)
        actions.addWidget(self.clear)
        actions.addStretch()
        self.send = QPushButton("发送")
        self.send.clicked.connect(self._review)
        actions.addWidget(self.send)
        layout.addLayout(actions)
        self.request.textChanged.connect(self._changed)
        self.hide()

    def new_document(self):
        self._key = None
        self._drafts.clear()
        self.request.clear()

    def rename_material(self, old_id, new_id):
        if old_id == new_id:
            return
        self._drafts = {((new_id, *key[1:]) if key[0] == old_id else key): text
                        for key, text in self._drafts.items()}
        self._key = None

    def revise_faces(self, material, operation, form, face, renamed):
        for key in list(self._drafts):
            if len(key) != 3 or key[0] != material:
                continue
            if operation == "reset" or (operation == "remove" and key[1] == form):
                del self._drafts[key]
            elif operation == "rename" and key[1:] == (form, face):
                self._drafts[material, form, renamed] = self._drafts.pop(key)
        self._key = None

    def _changed(self):
        text = self.request.toPlainText()
        if self._key is not None:
            if text:
                self._drafts[self._key] = text
            else:
                self._drafts.pop(self._key, None)
        self.note.setText("临时请求 · 换文件或关闭后清空" if text else "请求草稿")
        self.clear.setEnabled(bool(text))
        self.send.setEnabled(self._connected() and bool(text.strip()) and self._key is not None)

    def _connected(self):
        return self.review is not None and getattr(self.window(), "author_provider", None) is not None

    def sync(self):
        if self.isHidden():
            return
        context = self.read_context()
        key = context.draft_key if context.available else None
        if self._key != key:
            self._key = key
            self.request.setPlainText(self._drafts.get(key, ""))
        self.request.setEnabled(context.available)
        self.preview.setEnabled(context.available)
        self.request.setPlaceholderText("描述想要的修改…" if context.available else "请先新建或打开文件")
        self.location.setText("  ·  ".join(filter(None, (context.section, context.state))))
        for item, text in ((self.document, context.document), (self.selection, context.selection)):
            item.setText(item.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, 239))
            item.setToolTip(text)
            item.setVisible(bool(text))
        connected = self._connected()
        self.status.setText("已配置模型" if connected else "模型未连接")
        self.send.setText("检查请求…" if connected else "发送")
        self.send.setToolTip("在规则预览中确认发送" if connected else "模型未连接")
        self._changed()

    def _review(self):
        # Explicit handoff to the existing host review. No transport in this widget.
        self.sync()
        if self.send.isEnabled():
            self.review(self.request.toPlainText())


class EditorSurface(QWidget):
    """Keep the editing surface usable at its original minimum width."""

    def __init__(self, host, toolbar, context, review=None, on_width=None):
        super().__init__(host)
        self.editor = host.takeCentralWidget()
        self.editor.setParent(self)
        self.editor.show()
        self.on_width = on_width
        self.panel = AssistantSidebar(self, context, review)
        self.button = QPushButton("助手")
        self.button.setCheckable(True)
        self.button.setObjectName("assistantToggle")
        self.button.setToolTip("创作助手  Ctrl+Shift+J")
        self.appearance = appearance_button()
        toolbar.addWidget(self.appearance)
        toolbar.addWidget(self.button)
        self.button.toggled.connect(self._toggle)
        self.panel.fold.clicked.connect(self.button.click)
        self._left = False
        self.panel.move_side.clicked.connect(self._switch_side)
        self.shortcut = QShortcut(QKeySequence("Ctrl+Shift+J"), host)
        self.shortcut.activated.connect(self.button.click)
        self.escape = QShortcut(QKeySequence("Esc"), self.panel)
        self.escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.escape.activated.connect(self.button.click)
        host.setCentralWidget(self)
        apply_theme(host)

    def minimumSizeHint(self):
        return self.editor.minimumSizeHint()

    def sizeHint(self):
        return self.editor.sizeHint()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def _toggle(self, opened):
        self.panel.setVisible(opened)
        self._place()
        if opened:
            self.panel.raise_()
            self.panel.sync()
            if self.panel.request.isEnabled():
                self.panel.request.setFocus()
            else:
                self.panel.fold.setFocus()
        elif not QApplication.focusWidget() or not self.editor.isAncestorOf(QApplication.focusWidget()):
            self.button.setFocus()

    def _switch_side(self):
        self._left = not self._left
        self.panel.move_side.setText("移到右侧" if self._left else "移到左侧")
        self._place()

    def _place(self):
        width, height = self.width(), self.height()
        show = not self.panel.isHidden()
        side = min(312, width)
        # On small windows the drawer floats below the toolbar, leaving its toggle accessible.
        reserve = show and width - side >= max(860, self.editor.minimumSizeHint().width())
        space = width - side if reserve else width
        self.editor.setGeometry(0, 0, space, height)
        if self.on_width:
            self.on_width(space)
        if show:
            y = 10 if reserve else max(54, self.button.geometry().bottom() + 8)
            self.panel.move_side.setVisible(not reserve)
            x = 8 if not reserve and self._left else width - side
            self.panel.setGeometry(x, y, side - 8, max(1, height - y - 10))
