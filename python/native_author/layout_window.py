"""M030 桌面布局工作台（M030-UI-C419）。

空白布局、元素与画布尺寸操作写入工作台草稿；确定采用，取消恢复打开时的工程。
缩放与行动者视角只改变作者预览。
"""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QScrollArea, QVBoxLayout,
    QWidget,
)

from . import layout_model as lm
from .layout_canvas import WIDGET_SIZE_LIMIT
from . import material_document as md
from . import rules_document as rd

__all__ = ["LayoutWindow", "drag_geometry", "layer_step"]


def _shorten(text: str, limit: int = 24) -> str:
    """把过长的原文截短，避免超长输入把整段提示撑爆。"""
    return repr(text) if len(text) <= limit else repr(text[:limit])[:-1] + "…'"


def _is_ascii_decimal(text: str) -> bool:
    """是否**只**由 ASCII 数字 `0-9` 组成。

    C454 `QA-M030-SIZE-INPUT01-v1`：不能用 `str.isdigit()`——它接受 Unicode 上标
    （`'²'`）、全角数字等，而这些 `int()` 并不接受。这里把"看得像数字"和
    "真能转成十进制整数"分开，正是工单说的**可表示性判断**。
    """
    return bool(text) and all("0" <= one <= "9" for one in text)


def drag_geometry(element: Mapping[str, Any], dx: int, dy: int,
                  canvas: Mapping[str, Any] | None = None) -> dict:
    """把一次拖动翻译成新几何。**只收整数**，并夹在画布内（不小于 0）。

    返回 `{x, y, width, height}`，宽高沿用元素原值（拖动不改尺寸）。
    """
    for value in (dx, dy):
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError("拖动位移只接受整数")
    x = int(element.get("x", 0)) + dx
    y = int(element.get("y", 0)) + dy
    width = int(element.get("width", 0))
    height = int(element.get("height", 0))
    x = max(0, x)
    y = max(0, y)
    if isinstance(canvas, Mapping):
        limit_x = canvas.get("width")
        limit_y = canvas.get("height")
        if isinstance(limit_x, int) and limit_x > 0:
            x = min(x, max(0, limit_x - width))
        if isinstance(limit_y, int) and limit_y > 0:
            y = min(y, max(0, limit_y - height))
    return {"x": x, "y": y, "width": width, "height": height}


def layer_step(element: Mapping[str, Any], delta: int) -> int:
    """层级调整后的新 `zIndex`（整数，不小于 0）。"""
    if not isinstance(delta, int) or isinstance(delta, bool):
        raise ValueError("层级位移只接受整数")
    return max(0, int(element.get("zIndex", 0)) + delta)


class LayoutWindow(QDialog):
    """布局工作台：元素选择、拖动、层级、应用与取消。

    与其它独立页同一契约：`project` / `changed` / `apply()` /
    `mark_pending()` / `has_pending_input()` / `clear_pending()`；
    **取消保留打开时那份**。
    """

    def __init__(self, project: Mapping[str, Any],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("桌面布局")
        self.resize(760, 560)
        self._opened = md._deep_copy(dict(project))
        self._candidate = md._deep_copy(dict(project))
        self._changed = False
        self._pending = False
        # 刷新/回填期间置真：挡住程序化选择与属性区刷新引发的**循环信号**
        self._loading = False
        self._build_ui()
        self._refresh()

    # ── 对外契约 ────────────────────────────────────────────────────────
    @property
    def project(self) -> dict:
        return self._candidate

    @property
    def changed(self) -> bool:
        return bool(self._changed)

    def apply(self) -> bool:
        return bool(self._changed)

    def mark_pending(self) -> None:
        self._pending = True

    def has_pending_input(self) -> bool:
        return bool(self._pending)

    def clear_pending(self) -> None:
        self._pending = False

    def reject(self) -> None:            # noqa: N802 - Qt 接口
        self._candidate = md._deep_copy(dict(self._opened))
        self._changed = False
        self._pending = False
        super().reject()

    # ── 界面 ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        from PySide6.QtWidgets import QSplitter, QTabWidget

        from .layout_action_binding import LayoutActionBinding
        from .layout_canvas import WIDGET_SIZE_LIMIT, LayoutCanvas
        from .layout_face_binding import LayoutFaceBinding
        from .layout_fields import LayoutFields
        from .layout_style import LayoutStyle
        from .layout_visibility import LayoutVisibility

        layout = QVBoxLayout(self)
        canvas_top = QHBoxLayout()
        self.canvas_label = QLabel("")
        canvas_top.addWidget(self.canvas_label)
        self.create_canvas_button = QPushButton("创建空白布局")
        canvas_top.addWidget(self.create_canvas_button)
        canvas_top.addStretch(1)
        # M030-STYLE-SIZE-C444 第 2 点：画布尺寸入口
        canvas_top.addWidget(QLabel("宽"))
        self.canvas_width_box = QLineEdit(self)
        self.canvas_width_box.setFixedWidth(70)
        canvas_top.addWidget(self.canvas_width_box)
        canvas_top.addWidget(QLabel("高"))
        self.canvas_height_box = QLineEdit(self)
        self.canvas_height_box.setFixedWidth(70)
        canvas_top.addWidget(self.canvas_height_box)
        self.canvas_apply_button = QPushButton("改画布尺寸")
        canvas_top.addWidget(self.canvas_apply_button)
        layout.addLayout(canvas_top)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        # 左：元素列表 + 层级/拖动按钮
        left = QWidget(splitter)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(QLabel("元素（列表顺序按 zIndex 由低到高）"))
        self.element_list = QListWidget(left)
        left_layout.addWidget(self.element_list, 1)
        # C456 `QA-M030-BENCH-WIDTH01-v1`：六个按钮挤在**一行**会把对话框最小宽度
        # 撑到 ~1186，1024×576 工作区放不下（确定/取消被挤出屏幕）。
        # 拆成两行：新增与层级一行、方向与命名一行，最小宽度随之落回。
        self.add_button = QPushButton("加元素…")
        self.remove_button = QPushButton("删除…")
        self.remove_button.setAccessibleName("删除布局元素")
        self.up_layer_button = QPushButton("上移一层")
        self.down_layer_button = QPushButton("下移一层")
        self.left_button = QPushButton("← 拖")
        self.right_button = QPushButton("拖 →")
        self.face_button = QPushButton("命名面…")
        bar_top = QHBoxLayout()
        for one in (self.add_button, self.remove_button, self.up_layer_button,
                    self.down_layer_button):
            bar_top.addWidget(one)
        bar_top.addStretch(1)
        bar_bottom = QHBoxLayout()
        for one in (self.left_button, self.right_button, self.face_button):
            bar_bottom.addWidget(one)
        bar_bottom.addStretch(1)
        left_layout.addLayout(bar_top)
        left_layout.addLayout(bar_bottom)

        # 中：可滚动画布
        # C437 `QA-M030-SCROLL01`：画布要放进 `QScrollArea`，并按
        # 「场景宽高 × 当前缩放」向上取整设最小内容尺寸——否则 1200×900 的大场景
        # 在窄视口里只能看到左上角，右边和下边的元素点不到。
        self.canvas = LayoutCanvas(splitter)
        self.canvas_scroll = QScrollArea(splitter)
        self.canvas_scroll.setWidgetResizable(False)
        self.canvas_scroll.setAlignment(Qt.AlignmentFlag.AlignLeft
                                        | Qt.AlignmentFlag.AlignTop)
        self.canvas_scroll.setWidget(self.canvas)
        canvas_holder = QWidget(splitter)
        canvas_layout = QVBoxLayout(canvas_holder)
        canvas_layout.setContentsMargins(0, 0, 0, 0)
        canvas_layout.addWidget(QLabel("画布预览（拖动改位置、Esc 取消）"))
        zoom_row = QHBoxLayout()
        zoom_label = QLabel("缩放")
        self.zoom_box = QComboBox(canvas_holder)
        zoom_label.setBuddy(self.zoom_box)
        self.zoom_box.setAccessibleName("画布缩放")
        for percent in (50, 100, 150, 200):
            self.zoom_box.addItem(f"{percent}%", percent / 100)
        self.zoom_box.setCurrentIndex(self.zoom_box.findData(self.canvas.scale()))
        zoom_row.addWidget(zoom_label)
        zoom_row.addWidget(self.zoom_box)
        zoom_row.addStretch(1)
        canvas_layout.addLayout(zoom_row)
        canvas_layout.addWidget(self.canvas_scroll, 1)

        # 右：元素属性页
        self.fields = LayoutFields(splitter)
        self.face_binding = LayoutFaceBinding(splitter)
        self.action_binding = LayoutActionBinding(splitter)
        self.visibility = LayoutVisibility(splitter)
        self.style = LayoutStyle(splitter)
        self.tabs = QTabWidget(splitter)
        self.tabs.addTab(self.fields, "几何")
        self.tabs.addTab(self.style, "样式与图片")
        self.tabs.addTab(self.face_binding, "命名面")
        self.tabs.addTab(self.visibility, "显示设置")
        self.tabs.addTab(self.action_binding, "行动入口")

        splitter.addWidget(left)
        splitter.addWidget(canvas_holder)
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        splitter.setStretchFactor(2, 2)
        layout.addWidget(splitter, 1)

        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.add_button.clicked.connect(self.add_element)
        self.remove_button.clicked.connect(self.remove_element)
        self.create_canvas_button.clicked.connect(self.create_canvas)
        self.zoom_box.currentIndexChanged.connect(self._on_zoom_changed)
        self.up_layer_button.clicked.connect(lambda: self.change_layer(1))
        self.down_layer_button.clicked.connect(lambda: self.change_layer(-1))
        self.left_button.clicked.connect(lambda: self.drag(-10, 0))
        self.right_button.clicked.connect(lambda: self.drag(10, 0))
        self.face_button.clicked.connect(self.show_face)
        self.element_list.itemSelectionChanged.connect(self._on_list_selected)
        # 画布反选列表（刷新时不发信号，避免循环）
        self.canvas.selected.connect(self._on_canvas_selected)
        self.canvas.geometry_requested.connect(self._on_canvas_geometry)
        # 属性区改完都回到同一份最新候选
        self.fields.edited.connect(self._on_widget_edited)
        self.face_binding.edited.connect(self._on_widget_edited)
        self.action_binding.edited.connect(self._on_widget_edited)
        self.visibility.edited.connect(self._on_widget_edited)
        self.style.edited.connect(self._on_widget_edited)
        self.visibility.actor_changed.connect(self._on_actor_changed)
        self.canvas_apply_button.clicked.connect(self._apply_canvas_size)

    # ── 联动 ────────────────────────────────────────────────────────────
    def _on_list_selected(self) -> None:
        if self._loading:
            return
        self._sync_selection(self._current_id(), from_list=True)

    def _on_canvas_selected(self, element_id: str) -> None:
        if self._loading:
            return
        self._sync_selection(str(element_id), from_list=False)

    def _sync_selection(self, element_id: str | None,
                        from_list: bool) -> None:
        """按元素 ID 同步列表、画布与属性控件。

        `_refresh` 里已经在 `_loading=True` 的保护下调用本函数，
        所以这里**不能**再按 `_loading` 早退——否则属性区改完之后
        属性控件会跳过同步。
        """
        self.remove_button.setEnabled(element_id is not None)
        self.tabs.setEnabled(element_id is not None)
        self.action_binding.set_element(self._candidate, element_id)
        if element_id is None:
            return
        was_loading = self._loading
        self._loading = True
        try:
            if not from_list:
                for row in range(self.element_list.count()):
                    if self.element_list.item(row).data(
                            Qt.ItemDataRole.UserRole) == element_id:
                        self.element_list.setCurrentRow(row)
                        break
            else:
                self.canvas.set_project(self._candidate,
                                        selected_id=element_id,
                                        actor_id=self.canvas.actor_id())
            self.fields.set_element(self._candidate, element_id)
            self.face_binding.set_element(self._candidate, element_id)
            self.visibility.set_element(self._candidate, element_id)
            self.style.set_element(self._candidate, element_id)
        finally:
            self._loading = was_loading
        self._sync_canvas_extent()
        self._say_face()

    def _on_canvas_geometry(self, element_id: str, geometry: dict) -> None:
        """画布手势 → 模型 `update`；被拒时**恢复原几何**并提示。"""
        result = lm.edit_element(self._candidate, element_id, "update",
                                 geometry=geometry)
        if not self._adopt(result, f"已改 {element_id} 的几何（草稿）",
                           element_id):
            self._refresh(element_id)
            return

    def _on_widget_edited(self, element_id: str, package: dict) -> None:
        """采用属性区的最新候选，再刷新全部控件。"""
        self._candidate = package
        self._changed = True
        self._pending = False
        self._refresh(element_id)

    def _on_actor_changed(self, actor_id: object) -> None:
        """视角切换**只发预览**，不写工程。"""
        self.canvas.set_actor(actor_id if isinstance(actor_id, str) else None)

    @staticmethod
    def _canvas_size_limit(scale: float) -> float:
        return WIDGET_SIZE_LIMIT / scale

    def _on_zoom_changed(self, index: int) -> None:
        previous = self.canvas.scale()
        scale = self.zoom_box.itemData(index)
        size = lm.canvas_size(self._candidate) or {}
        limit = self._canvas_size_limit(scale)
        if any(isinstance(value, (int, float)) and value > limit
               for value in size.values()):
            blocked = self.zoom_box.blockSignals(True)
            self.zoom_box.setCurrentIndex(self.zoom_box.findData(previous))
            self.zoom_box.blockSignals(blocked)
            self._say(f"被拒：缩放至 {scale:.0%} 时画布宽高最多为 {limit:g}，"
                      "请先缩小画布", error=True)
            return
        self.canvas.set_scale(scale)
        self.canvas.resize(self.canvas.minimumSize())

    # ── 画布尺寸（M030-STYLE-SIZE-C444 第 2 点）────────────────────────
    def _apply_canvas_size(self) -> bool:
        """从文本控件**严格解析**正安全整数，再交 `edit_canvas_size`。

        非法值显示错误并**保留输入**；无布局时提示先创建布局
        （`edit_canvas_size` 会拒绝，见 `QA-M030-CANVAS-CREATE01`）。
        """
        width = self.canvas_width_box.text().strip()
        height = self.canvas_height_box.text().strip()
        problems: list[str] = []
        w = self._parse_size(width, "宽", problems)
        h = self._parse_size(height, "高", problems)
        if problems:
            self._say("；".join(problems), error=True)
            return False
        # C454 `QA-M030-SIZE-INPUT01-v1`：**采用候选之前**先核对 Qt 在当前缩放下
        # 能表示的显示范围。超限就提示可用范围并保旧，不要等到 setMinimumSize
        # 被 Qt 静默截断、画布与工程对不上。
        scale = self.canvas.scale()
        limit = int(self._canvas_size_limit(scale))
        if w > limit or h > limit:
            self._say(
                f"被拒：当前缩放 {scale:g} 下可显示的尺寸上限是 {limit}"
                f"（控件最大 {WIDGET_SIZE_LIMIT}）；收到 {w}×{h}，"
                f"请缩小尺寸或先降低缩放", error=True)
            return False
        result = lm.edit_canvas_size(self._candidate, w, h)
        if not result.ok:
            detail = result.diagnostics[0] if result.diagnostics else None
            message = (detail.get("message") if isinstance(detail, dict)
                       else str(detail))
            self._say("被拒：" + str(message), error=True)
            return False
        return self._adopt(result, f"已改画布为 {w}×{h}（草稿）",
                           self._current_id())

    @staticmethod
    def _parse_size(text: str, label: str,
                    problems: list[str]) -> int | None:
        """**严格**解析：只接受 ASCII 十进制整数原文，不取整、不放宽。

        C454 `QA-M030-SIZE-INPUT01-v1`：原来用 `text.isdigit()` 判数字——
        但 `'²'.isdigit()` 是 **True**（Unicode 上标也算 digit），随后 `int('²')`
        抛 `ValueError`，异常原文（`invalid literal for int() ...`）直接漏成提示。
        超长数字串同样会在转换处抛错。所以**先做可表示性判断**：
        只认 ASCII `0-9`，并在转换处兜住异常，两种情形都给具名提示。
        """
        if not text:
            problems.append(f"{label} 不能为空")
            return None
        if not _is_ascii_decimal(text):
            problems.append(
                f"{label} 只接受十进制整数（数字 0-9），收到 {_shorten(text)}")
            return None
        try:
            value = int(text, 10)
        except (ValueError, OverflowError):
            # 超长数字串（或本机 int 转换上限）走这里，不给内部异常原文
            problems.append(
                f"{label} 数字太长，无法转换为整数（共 {len(text)} 位）")
            return None
        if value <= 0:
            problems.append(f"{label} 必须大于 0，收到 {value}")
            return None
        if value > lm.SAFE_INTEGER:
            problems.append(f"{label} 超出支持范围（最大 {lm.SAFE_INTEGER}）")
            return None
        return value

    # ── 刷新 ────────────────────────────────────────────────────────────
    def _refresh(self, select: str | None = None) -> None:
        self._loading = True
        try:
            canvas = lm.canvas_size(self._candidate)
            self.create_canvas_button.setEnabled(
                self._candidate["document"].get("presentation") is None)
            self.canvas_label.setText(
                "画布：" + ("未建布局" if canvas is None
                            else f"{canvas['width']}×{canvas['height']}"))
            # 尺寸回显：**只读** `canvas_size`，未建布局时留空
            if canvas is None:
                self.canvas_width_box.clear()
                self.canvas_height_box.clear()
            else:
                self.canvas_width_box.setText(str(canvas["width"]))
                self.canvas_height_box.setText(str(canvas["height"]))
            elements = sorted(lm.read_elements(self._candidate),
                              key=lambda one: (int(one.get("zIndex", 0)),
                                               str(one.get("id"))))
            self.element_list.blockSignals(True)
            self.element_list.clear()
            for one in elements:
                item = QListWidgetItem(
                    f"{one.get('id')}｜{one.get('kind')}｜"
                    f"({one.get('x')},{one.get('y')}) "
                    f"{one.get('width')}×{one.get('height')}｜z={one.get('zIndex')}")
                item.setData(Qt.ItemDataRole.UserRole, one.get("id"))
                self.element_list.addItem(item)
            if select is not None:
                for row in range(self.element_list.count()):
                    if self.element_list.item(row).data(
                            Qt.ItemDataRole.UserRole) == select:
                        self.element_list.setCurrentRow(row)
                        break
            self.element_list.blockSignals(False)
            # 没有指定选择时，默认选第一个元素——否则属性区开页就是空的，
            # 作者得先点一下才看得到东西。
            if select is None and self.element_list.count():
                self.element_list.blockSignals(True)
                self.element_list.setCurrentRow(0)
                self.element_list.blockSignals(False)
                select = self._current_id()
            # **保持当前视角**
            self.canvas.set_project(self._candidate, selected_id=select,
                                    actor_id=self.canvas.actor_id())
        finally:
            self._loading = False
        self._sync_canvas_extent()
        duplicates = lm.duplicate_ids(self._candidate)
        if duplicates:
            listed = "、".join(f"{key}({places})"
                               for key, places in duplicates.items())
            self._say(f"注意：旧件有重号 {listed}；本页不改号，请先手工消歧。",
                      error=True)
        self._sync_selection(self._current_id(), from_list=True)


    def _current_id(self) -> str | None:
        item = self.element_list.currentItem()
        return None if item is None else (
            item.data(Qt.ItemDataRole.UserRole) or None)

    def _current_element(self) -> dict | None:
        wanted = self._current_id()
        for one in lm.read_elements(self._candidate):
            if one.get("id") == wanted:
                return one
        return None

    def _say(self, message: str, error: bool = False) -> None:
        """写入提示。**颜色跟随系统调色板**，拒绝与成功靠文字表达。

        C456 `QA-M030-BENCH-WIDTH01-v1`：原来硬编码 `#b00020`/`#1a6b1a`，
        在"黑底白字"等高对比主题下红字几乎读不出来。现在只用调色板的
        `WindowText` 前景色，错误与否由措辞（"被拒："/"已…"）区分。
        """
        self.hint.setText(message)
        self.hint.setStyleSheet("")
        shown = self.hint.palette()
        shown.setColor(QPalette.ColorRole.WindowText,
                       self.palette().color(QPalette.ColorRole.WindowText))
        self.hint.setPalette(shown)

    def _say_face(self) -> None:
        """选中元素时显示它的**稳定命名面**（引用按三个稳定 ID）。"""
        element = self._current_element()
        if element is None:
            return
        face = lm.resolve_element_face(self._candidate, str(element["id"]))
        if face is None:
            return
        if face.get("ok"):
            self._say(f"{element['id']} 的命名面：{face['materialId']}/"
                      f"{face['formId']}/{face['faceId']}"
                      f"（{face.get('displayName')}）")
        else:
            detail = (face.get("diagnostics") or [{}])[0]
            self._say("命名面解析失败：" + str(detail.get("message")), error=True)

    # ── 动作 ────────────────────────────────────────────────────────────
    def _sync_canvas_extent(self) -> None:
        """内容尺寸统一由画布自己按「场景 × 缩放」算（C442 共用一套口径）。

        原来窗口侧另算一遍，且画布还有 `setMinimumSize(320, 240)` 的固定下限，
        两者叠加导致小场景多滚、缩放后范围不更新。现在只委托。
        """
        sync = getattr(self.canvas, "_apply_content_extent", None)
        if callable(sync):
            sync()
            return
        import math
        canvas = getattr(self.canvas, "_canvas", None) or {}
        scale = float(self.canvas.scale())
        width = float(canvas.get("width", 0) or 0)
        height = float(canvas.get("height", 0) or 0)
        if width <= 0 or height <= 0:
            self.canvas.setMinimumSize(0, 0)
            return
        self.canvas.setMinimumSize(math.ceil(width * scale),
                                   math.ceil(height * scale))

    def _adopt(self, result, message: str, select: str | None = None) -> bool:
        if not result.ok:
            detail = result.diagnostics[0] if result.diagnostics else {}
            self._say("被拒：" + str(detail.get("message") or detail),
                      error=True)
            return False
        self._candidate = result.package
        self._changed = True
        self._pending = False
        self._refresh(select)
        self._say(message)
        return True

    def create_canvas(self) -> bool:
        result = lm.create_presentation(self._candidate)
        return self._adopt(result, "已创建空白布局（草稿）")

    def remove_element(self) -> bool:
        element_id = self._current_id()
        if element_id is None:
            return False
        answer = QMessageBox.question(
            self, "删除布局元素", f"删除所选布局元素 {_shorten(element_id)}？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return False
        result = lm.edit_element(self._candidate, element_id, "remove")
        width = self.canvas_width_box.text()
        height = self.canvas_height_box.text()
        if result.ok:
            # 先让画布取消已删除目标的手势，再选中剩下的元素。
            self.canvas.set_project(result.package, actor_id=self.canvas.actor_id())
        if not self._adopt(result, f"已删除元素 {element_id}（草稿）"):
            return False
        self.canvas_width_box.setText(width)
        self.canvas_height_box.setText(height)
        return True

    def add_element(self) -> bool:
        element_id, ok = QInputDialog.getText(self, "加元素", "元素 ID：")
        if not ok or not element_id.strip():
            self._say("已取消加元素")
            return False
        kind, ok2 = QInputDialog.getText(self, "加元素", "元素种类 kind：")
        if not ok2 or not kind.strip():
            self._say("已取消加元素")
            return False
        result = lm.edit_element(self._candidate, element_id.strip(), "create",
                                 kind=kind.strip())
        # C422 `QA-M030-SELECT01`：`_adopt` 已经通过 `_refresh(select)` 按**稳定 ID**
        # 定位到新增项了；这里再 `setCurrentRow(count()-1)` 会把选择覆盖成"最后一行"。
        # 列表按 `(zIndex, id)` 排序，新增一个 z 更低的元素根本不在最后一行，
        # 于是"加完选中的却是别的元素"。
        return self._adopt(result, f"已加元素 {element_id.strip()}（草稿）",
                           element_id.strip())

    def drag(self, dx: int, dy: int) -> bool:
        """按位移拖动当前元素；**整数**，并夹在画布内。"""
        element = self._current_element()
        if element is None:
            self._say("先选一个元素", error=True)
            return False
        try:
            geometry = drag_geometry(element, dx, dy,
                                     lm.canvas_size(self._candidate))
        except ValueError as error:
            self._say(str(error), error=True)
            return False
        if (geometry["x"], geometry["y"]) == (element.get("x"),
                                              element.get("y")):
            self._say("已经在边界，不能再往这个方向拖")
            return False
        result = lm.edit_element(self._candidate, str(element["id"]), "update",
                                 geometry=geometry)
        return self._adopt(
            result,
            f"{element['id']} → ({geometry['x']},{geometry['y']})（草稿）",
            str(element["id"]))

    def change_layer(self, delta: int) -> bool:
        """层级上下移：只改 `zIndex`，不改几何。"""
        element = self._current_element()
        if element is None:
            self._say("先选一个元素", error=True)
            return False
        depth = layer_step(element, delta)
        if depth == int(element.get("zIndex", 0)):
            self._say("层级已在边界")
            return False
        result = lm.edit_element(self._candidate, str(element["id"]), "update",
                                 z=depth)
        return self._adopt(result, f"{element['id']} 层级 → {depth}（草稿）",
                           str(element["id"]))

    def show_face(self) -> bool:
        """按**稳定命名面**报出当前元素的引用（三 ID）；无引用则说明。"""
        element = self._current_element()
        if element is None:
            self._say("先选一个元素", error=True)
            return False
        face = lm.resolve_element_face(self._candidate, str(element["id"]))
        if face is None:
            self._say(f"{element['id']} 没有绑定命名面（binding.appearance 为空）")
            return False
        self._say_face()
        return True

    def save_reopen(self, path: str) -> bool:
        """保存到文件再读回（供测试与"保存重开"验收用）。"""
        saved = rd.save_rules_project(self._candidate, path)
        if not saved.ok:
            detail = saved.diagnostics[0] if saved.diagnostics else {}
            self._say("保存失败：" + str(detail), error=True)
            return False
        from pathlib import Path
        back = rd.read_rules_project(Path(path).read_text(encoding="utf-8"))
        if not back.ok:
            detail = back.diagnostics[0] if back.diagnostics else {}
            self._say("重开失败：" + str(detail), error=True)
            return False
        self._candidate = back.package
        self._opened = md._deep_copy(dict(back.package))
        self._refresh()
        self._say("已保存并重开。")
        return True
