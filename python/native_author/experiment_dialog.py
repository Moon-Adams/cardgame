"""Edit one temporary event queue for the current debugger."""
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
    QVBoxLayout,
)
from .card_ui import style_dialog


class ExperimentDialog(QDialog):
    def __init__(self, document, flow_id, start, parent=None):
        super().__init__(parent)
        self.start = start
        self.setWindowTitle("编排实验事项")
        self.resize(670,460)
        layout = QVBoxLayout(self)
        self.events = {e["id"]:e for e in document.get("events", []) if e.get("flowId")==flow_id}
        self.calls = {k:[i["id"] for i in document.get("invocations", [])
                         if i.get("eventId")==k] for k in self.events}
        self.selector = QComboBox()
        self.selector.addItems(list(self.events))
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        actions = QHBoxLayout()
        actions.addWidget(self.selector,1)
        for title, fn in (("添加事项", self.add), ("移除选中行",self.remove)):
            button = QPushButton(title)
            button.clicked.connect(fn)
            actions.addWidget(button)
        layout.addLayout(actions)
        layout.addWidget(self.hint)
        self.table = QTableWidget(0,3)
        self.table.setHorizontalHeaderLabels(["事件","支付动作","结果动作"])
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table,1)
        self.feedback = QLabel()
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.open_button = QPushButton("建立实验会话")
        self.open_button.clicked.connect(self.submit)
        row.addWidget(self.open_button)
        layout.addLayout(row)
        self.selector.currentIndexChanged.connect(self.show_calls)
        self.show_calls()
        style_dialog(self,"编排实验事项","按行添加事件，同一格中的动作按逗号分隔。实验只在这次调试中生效。")

    def show_calls(self):
        key = self.selector.currentText()
        ids = self.calls.get(key, [])
        self.hint.setText("可用动作  " + ("、".join(ids) or "当前事件没有动作，可留空。"))

    def add(self):
        key = self.selector.currentText()
        if not key:
            self.feedback.setText("此流程没有事件，请先在规则编辑中添加事件。")
            return
        index = self.table.rowCount()
        self.table.insertRow(index)
        self.table.setCellWidget(index,0,QLabel(key))
        segments = self.events[key].get("segments") or {}
        for col,name in enumerate(("paymentInvocationIds","resultInvocationIds"),1):
            default = self.calls[key] if not segments and col==2 else []
            self.table.setCellWidget(index,col,QLineEdit(", ".join(segments.get(name,default))))
        self.table.setCurrentCell(index,0)

    def remove(self):
        if self.table.currentRow()>=0:
            self.table.removeRow(self.table.currentRow())

    def submit(self):
        entries=[]
        for index in range(self.table.rowCount()):
            key=self.table.cellWidget(index,0).text()
            entry={"eventId":key}
            for col,name in enumerate(("paymentInvocationIds","resultInvocationIds"),1):
                editor=self.table.cellWidget(index,col)
                ids=[v.strip() for v in editor.text().replace("，",",").split(",") if v.strip()]
                if any(i not in self.calls[key] for i in ids):
                    self.feedback.setText(f"第 {index+1} 行，请选用事件 {key} 的动作。")
                    editor.setFocus()
                    return
                entry[name]=ids
            entries.append(entry)
        if not entries:
            self.feedback.setText("请添加一个实验事项。")
        elif self.start(entries):
            self.accept()
        else:
            self.feedback.setText(self.parent().status_label.text())
