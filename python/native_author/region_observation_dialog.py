"""Author-only read preview of the running session."""
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QLabel, QComboBox,
                               QSpinBox, QDialogButtonBox, QPlainTextEdit)
from rules_v1.runtime.region_observation import observe, select
from .card_ui import style_dialog


def show_view(window):
    control = window._debug_session
    live = control.manager.sessions.get(control.session_id) if control and not control.closed else None
    if not live or not live.runtime.state.players:
        window._set_status("先添加玩家，编译并开局，再查看玩家能看到的区域。", error=True)
        return
    dialog = RegionView(live.runtime, window)
    dialog.exec()
    dialog.deleteLater()


class RegionView(QDialog):
    def __init__(self, runtime, parent=None):
        super().__init__(parent)
        self.runtime = runtime
        self.setWindowTitle("玩家视角")
        layout = QVBoxLayout(self)
        style_dialog(self, "查看区域", "切换玩家，查看该玩家此时可见的物件、朝向和数量。")
        self.player, self.area, self.mode, self.member = (QComboBox() for _ in range(4))
        self.index = QSpinBox()
        self.player.addItems(runtime.state.players)
        form = QFormLayout()
        layout.addLayout(form)
        self.form = form
        for title, box in (("玩家", self.player), ("区域", self.area), ("筛选", self.mode),
                           ("物件", self.member), ("第几件", self.index)):
            form.addRow(title, box)
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        layout.addWidget(self.result)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("返回调试")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.player.currentIndexChanged.connect(self.refresh)
        self.area.currentIndexChanged.connect(self.choose)
        self.mode.currentIndexChanged.connect(self.render)
        self.member.currentIndexChanged.connect(self.render)
        self.index.valueChanged.connect(self.render)
        self.resize(480, 470)
        self.refresh()

    def refresh(self):
        self.rows = observe(self.runtime, self.player.currentText())
        self.area.blockSignals(True)
        self.area.clear()
        self.area.addItems(list(self.rows))
        self.area.blockSignals(False)
        self.choose()

    def choose(self):
        self.row = self.rows.get(self.area.currentText(), {})
        members = self.row.get("members", [])
        for widget in (self.mode, self.member, self.index):
            widget.blockSignals(True)
        self.index.setRange(1, max(1, len(members)))
        self.index.setValue(1)
        self.member.clear()
        self.member.addItems(members)
        self.mode.clear()
        if members:
            for title, mode in (("全部可见物件", "all"), ("指定物件", "member"),
                                ("可见正面", "face_up"), ("可见背面", "face_down")):
                self.mode.addItem(title, mode)
            if self.row["ordered"]:
                for title, mode in (("第一件", "first"), ("最后一件", "last"), ("按序号", "index")):
                    self.mode.addItem(title, mode)
        for widget in (self.mode, self.member, self.index):
            widget.blockSignals(False)
        self.render()

    def render(self):
        mode = self.mode.currentData()
        self.form.setRowVisible(self.member, mode == "member")
        self.form.setRowVisible(self.index, mode == "index")
        self.form.setRowVisible(self.mode, bool(mode))
        lines = []
        if "count" in self.row:
            lines.append(f"物件总数  {self.row['count']}")
            for field, label in (("balances", "余额"), ("stocks", "库存")):
                lines.extend(f"{label}  {name} × {value}" for name, value in self.row[field].items())
        if mode:
            found = select(self.row, mode, member=self.member.currentText(), index=self.index.value())
            faces = {"face_up": "正面", "face_down": "背面"}
            lines.extend(f"{name}  {faces.get(self.row['facing'].get(name), '')}" for name in found)
            if not found:
                lines.append("没有符合条件的可见物件")
        self.result.setPlainText("\n".join(lines) or "没有可见内容")
