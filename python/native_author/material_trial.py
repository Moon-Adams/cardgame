"""Try the current author candidate or one imported material snapshot in isolation."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QTabWidget, QVBoxLayout,
)

from .card_ui import style_dialog
from .material_document import find_material
from .material_library import kind_of


class MaterialTrial(QDialog):
    def __init__(self, package, selected_id=None, parent=None, *, source="物料草稿", allow_copy=False):
        super().__init__(parent)
        from .dice_trial import DiceTrial
        from .map_trial import MapTrial
        from .object_trial import ObjectTrial

        self.setWindowTitle("试用物料")
        self.resize(830, 620)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.dice = DiceTrial(package, selected_id, self)
        self.board = MapTrial(package, selected_id, self)
        self.objects = ObjectTrial(package, selected_id, self)
        for page, name in ((self.dice, "试掷骰子"), (self.board, "地图试走"), (self.objects, "物料操作")):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(page)
            self.tabs.addTab(scroll, name)
        layout.addWidget(self.tabs, 1)
        bar = QHBoxLayout()
        origin = QLabel(f"{source}  ·  {package.get('packageId', '')}  ·  第 {package.get('revision', 0)} 版")
        origin.setTextFormat(Qt.TextFormat.PlainText)
        origin.setWordWrap(True)
        bar.addWidget(origin, 1)
        self.walk = QPushButton("去地图试走")
        self.walk.setAutoDefault(False)
        self.walk.hide()
        self.walk.clicked.connect(self._use_roll)
        self.tabs.currentChanged.connect(self._show_link)
        bar.addWidget(self.walk)
        if allow_copy:
            self.copy_button = QPushButton("用示例新建物料包")
            self.copy_button.setAutoDefault(False)
            self.copy_button.clicked.connect(self.accept)
            bar.addWidget(self.copy_button)
        close = QPushButton("返回编辑器")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        bar.addWidget(close)
        layout.addLayout(bar)
        self.dice.rolled.connect(self._rolled)
        self.total = None
        self._totals = {}
        self.dice.die_picker.currentIndexChanged.connect(self._die_changed)
        kind = kind_of(find_material(package, selected_id)) if selected_id else None
        if kind in ("map", "pawn"):
            self.tabs.setCurrentIndex(1)
        elif kind in ("site_piece", "resource", "marker"):
            self.tabs.setCurrentIndex(2)
        style_dialog(self, "试用物料", "试用结果只保留到本窗口关闭。正式对局中的事件请到规则编辑器调试。")

    def _die_changed(self):
        self.total = self._totals.get(self.dice.die_picker.currentData())
        self._show_link()

    def _rolled(self, total):
        self._totals[self.dice.die_picker.currentData()] = total
        self.total = total
        self.board.set_roll(total)
        self._show_link()

    def _use_roll(self):
        if self.total is not None:
            self.tabs.setCurrentIndex(1)
            self.board.set_roll(self.total)

    def _show_link(self):
        board = self.tabs.currentIndex() == 1
        self.walk.setVisible(self.tabs.currentIndex() in (0, 1) and self.total is not None)
        if self.total is not None:
            self.walk.setText(f"采用 {self.total} 点" if board else "去地图试走")
