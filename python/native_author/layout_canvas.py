"""M030 原生 Qt 布局画布（M030-CANVAS-C422）。

C422：「前向独写 `layout_canvas.py` 和测试，先完成原生 Qt 画布，**绕开返修持有的
`layout_window.py`**」。所以本模块**不导入** `layout_window`，也不写作者工程。

契约（细则给定）：

- `LayoutCanvas(parent=None)`；`set_project(project, selected_id=None, actor_id=None)`
  刷新显示；选择发 `selected(str)`；完成操作发 `geometry_requested(str, dict)`；
- **画布只保留预览，不写入作者工程**——所有改动都通过信号交出去，由窗口决定是否采用；
- 按文档画布尺寸、元素 `zIndex`、区域/物料/按钮与**稳定命名面**显示矩形与图，
  复用现有素材解码（`layout_assets.resolve_element_face` 同族）；
- 空白 ID、旧重号**沿模型提示**（`layout_model.duplicate_ids`）；
- **按行动者过滤的预览**；
- 选择后鼠标拖动改 `x/y`，缩放手柄改 `width/height`；**Esc 取消**；方向键微调；
  **缩放视图时坐标按场景换算**；宽高为正；
- **禁止把已有小数值静默取整**（照 `presentationGesture.ts` 第 167 行
  「不 `Math.round`」——否则手势回写会把 20.5 变成 21）。

几何运算做成纯函数（`world_from_view` / `drag_geometry` / `resize_geometry` /
`nudge_geometry`），Qt 事件只做坐标换算与信号发射，这样拖动/缩放/取消都能单测。
"""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from base64 import b64decode

from . import layout_model as lm

__all__ = [
    "HANDLE_SIZE",
    "LayoutCanvas",
    "drag_geometry",
    "nudge_geometry",
    "resize_geometry",
    "world_from_view",
]

HANDLE_SIZE = 8          # 缩放手柄的屏幕边长（像素）
DEFAULT_SCALE = 1.0

#: Qt 控件的尺寸上限（`QWIDGETSIZE_MAX`）。超过它的 `setMinimumSize` 会被 Qt 截断。
#: **注意**：直接把 `QWIDGETSIZE_MAX` 本身设进去会被 Qt 当成"无效值"——实测
#: `setMinimumSize(16777215)` 之后 `minimumWidth()` 回读是 **0**，
#: 而 `16777214` 正常。所以能用的是 `WIDGET_SIZE_MAX - 1`。
WIDGET_SIZE_MAX = 16777215
#: 真正可以设给 Qt 的最大值。
WIDGET_SIZE_LIMIT = WIDGET_SIZE_MAX - 1


def _display_extent(width: float, height: float,
                    scale: float) -> tuple[int, int]:
    """把「场景 × 缩放」换算成**控件能表示的**最小尺寸（向上取整）。

    C454 `QA_M030-SIZE-INPUT01-v1`：旧大工程或大倍率会让乘积超出
    `WIDGET_SIZE_LIMIT`；这里钳住**显示**范围，工程原值不动。
    """
    import math
    shown_w = math.ceil(width * scale)
    shown_h = math.ceil(height * scale)
    return (min(max(shown_w, 0), WIDGET_SIZE_LIMIT),
            min(max(shown_h, 0), WIDGET_SIZE_LIMIT))
_KINDS = {"region": QColor("#c8e6c9"), "material": QColor("#bbdefb"),
          "button": QColor("#ffe0b2")}


def world_from_view(point: QPoint | tuple, scale: float,
                    offset: tuple[float, float] = (0.0, 0.0)
                    ) -> tuple[float, float]:
    """**视图坐标 → 场景坐标**：除以缩放、减去平移。

    `scale` 必须为正；这里**不做取整**（小数几何要原样保留）。
    """
    if not isinstance(scale, (int, float)) or scale <= 0:
        raise ValueError("缩放比例必须为正数")
    x = point.x() if isinstance(point, QPoint) else point[0]
    y = point.y() if isinstance(point, QPoint) else point[1]
    return ((x - offset[0]) / scale, (y - offset[1]) / scale)


def drag_geometry(element: Mapping[str, Any], dx: float, dy: float,
                  canvas: Mapping[str, Any] | None = None) -> dict:
    """拖动：只改 `x/y`，宽高原样保留。

    C423 `QA-M030-GEOMETRY01`：**不做画布边界裁切**。v1 把 x/y 夹在
    `[0, 画布 - 宽高]` 里，于是负坐标元素左移会被拉回 0（起点 -0.5 左移 1
    本应得 -1.5，实际得 0）。画布边界是**视图**的事，几何本身允许负坐标；
    缩放换算由 `world_from_view` 负责，这里只做加法。

    `canvas` 参数保留只为签名兼容，不再参与计算。
    """
    x = float(element.get("x", 0)) + float(dx)
    y = float(element.get("y", 0)) + float(dy)
    return {"x": _keep(x), "y": _keep(y),
            "width": element.get("width", 0),
            "height": element.get("height", 0)}


def resize_geometry(element: Mapping[str, Any], dw: float, dh: float,
                    minimum: float = 1.0) -> dict:
    """缩放：只改 `width/height`，**必须为正**（小于 1 就夹到 1）。"""
    width = float(element.get("width", 0)) + float(dw)
    height = float(element.get("height", 0)) + float(dh)
    return {"x": element.get("x", 0), "y": element.get("y", 0),
            "width": _keep(max(minimum, width)),
            "height": _keep(max(minimum, height))}


def nudge_geometry(element: Mapping[str, Any], dx: float, dy: float,
                   canvas: Mapping[str, Any] | None = None) -> dict:
    """方向键微调：与拖动同口径。"""
    return drag_geometry(element, dx, dy, canvas)


def _keep(value: float) -> int | float:
    """**整数就还整数，小数原样保留**——绝不 `round`。

    `presentationGesture.ts` 第 167 行明确不取整：手势回写把 20.5 变成 21
    会与规则 04 的"几何只收整数"冲突，那是**明确拒绝**该值的场景，不是四舍五入。
    """
    number = float(value)
    return int(number) if number.is_integer() else number


class LayoutCanvas(QWidget):
    """只读预览画布：显示矩形与命名面，几何改动经信号交给窗口。"""

    selected = Signal(str)
    geometry_requested = Signal(str, dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # C442：不再设固定下限，内容尺寸由 _apply_content_extent() 统一给出
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._project: dict = {}
        self._elements: list[dict] = []
        self._canvas: dict | None = None
        self._selected: str | None = None
        self._actor: str | None = None
        self._scale = DEFAULT_SCALE
        self._dragging = False
        self._origin: QPoint | None = None
        self._base: dict | None = None
        self._notice = ""

    # ── 公共接口 ────────────────────────────────────────────────────────
    def set_project(self, project: Mapping[str, Any],
                    selected_id: str | None = None,
                    actor_id: str | None = None) -> None:
        """刷新显示。**只读**：不修改传入工程。"""
        self._project = dict(project or {})
        self._elements = lm.read_elements(self._project)
        self._canvas = lm.canvas_size(self._project)
        self._actor = actor_id
        if selected_id is not None:
            self._selected = selected_id
        elif self._selected not in {one.get("id") for one in self._elements}:
            self._selected = None
        self._notice = self._duplicate_notice()
        # C442：改工程后也要重新算内容范围、并在目标隐藏时取消手势
        self._drop_gesture_if_hidden()
        self._apply_content_extent()
        self.update()

    def elements(self) -> list[dict]:
        return [dict(one) for one in self._elements]

    def selected_id(self) -> str | None:
        return self._selected

    def actor_id(self) -> str | None:
        return self._actor

    def scale(self) -> float:
        return self._scale

    def set_scale(self, scale: float) -> None:
        if scale <= 0:
            raise ValueError("缩放比例必须为正数")
        self._scale = float(scale)
        # C442 `QA-M030-SCROLL01`：缩放后内容范围要**立刻**跟着变
        #（1.123 倍时 1200×900 应为 1348×1011，不是仍停在 1200×900）
        self._apply_content_extent()
        self.update()

    def set_actor(self, actor_id: str | None) -> None:
        """切视角。C442：目标变隐藏时**取消**未完成的手势与预览。"""
        self._actor = actor_id
        self._drop_gesture_if_hidden()
        self.update()

    #: 说明：原来这里有个 `setMinimumSize(320, 240)`，会让 180×115 的小场景
    #: 横向多出 ~120 的无效滚动范围（C442 `QA-M030-SCROLL01`）。内容尺寸改由
    #: `_apply_content_extent()` 按「场景 × 缩放」向上取整统一给出。
    def _apply_content_extent(self) -> None:
        """按「场景宽高 × 当前缩放」向上取整设置本控件的最小尺寸。

        解除了原先 320×240 固定下限对内容范围的干扰；没有场景尺寸时归零，
        不留上一次的无效范围。

        C454 `QA-M030-SIZE-INPUT01-v1`：**Qt 控件的尺寸上限是 `QWIDGETSIZE_MAX`
        （16777215）**。旧大工程或大倍率缩放会让「场景 × 缩放」远超它，
        直接 `setMinimumSize` 会被 Qt 截断甚至告警。这里把**显示**范围钳到
        控件支持的区间，**工程里的原值一个字都不改**——作者看到的画布不至于
        失真，磁盘上的尺寸仍是原样。
        """
        import math
        scene = self._canvas or {}
        width = float(scene.get("width", 0) or 0)
        height = float(scene.get("height", 0) or 0)
        if width <= 0 or height <= 0:
            self.setMinimumSize(0, 0)
            return
        self.setMinimumSize(*_display_extent(width, height, self._scale))

    def _drop_gesture_if_hidden(self) -> None:
        """目标被隐藏时取消拖动/缩放与预览（C442 `QA-M030-HIDDEN-GESTURE01`）。

        `set_actor` 与 `set_project` 都会调它。取消后 `mouseReleaseEvent`
        都不会再提交几何——所以"按下后切视角再松手"不会改到隐藏元素。
        """
        if self._is_visible(self._selected):
            return
        self._dragging = False
        self._origin = None
        self._base = None
        self._clear_resize()

    def notice(self) -> str:
        """旧重号等提示（沿模型口径），供窗口显示。"""
        return self._notice

    def visible_elements(self) -> list[dict]:
        """按行动者过滤后的元素（预览用）：`actorVisibility` 里有本行动者才显示。"""
        if self._actor is None:
            return self.elements()
        visible: list[dict] = []
        document = self._project.get("document") or {}
        presentation = document.get("presentation") or {}
        entries = {one.get("elementId"): one.get("actors") or []
                   for one in presentation.get("actorVisibility") or []
                   if isinstance(one, dict)}
        for one in self._elements:
            identifier = one.get("id")
            if identifier not in entries:
                visible.append(one)          # 无条目 = 不按行动者过滤
            elif self._actor in entries[identifier]:
                visible.append(one)
        return visible

    def configure(self, scale: float = DEFAULT_SCALE) -> None:
        self._scale = float(scale)

    # ── 几何操作（供测试直接驱动，等价于真实指针对应动作）──────────────
    def begin_drag(self, element_id: str, at: tuple[float, float] | QPoint
                   ) -> dict | None:
        element = self._element(element_id)
        if element is None:
            return None
        self._selected = element_id
        self._dragging = True
        self._origin = QPoint(int(at[0]), int(at[1])) \
            if not isinstance(at, QPoint) else QPoint(at)
        self._base = dict(element)
        self.selected.emit(element_id)
        return self._base

    def drag_to(self, at: tuple[float, float] | QPoint) -> dict | None:
        if not self._dragging or self._base is None:
            return None
        point = at if isinstance(at, QPoint) else QPoint(int(at[0]),
                                                         int(at[1]))
        dx, dy = world_from_view(
            QPoint(point.x() - self._origin.x(),
                   point.y() - self._origin.y()), self._scale)
        geometry = drag_geometry(self._base, dx, dy, self._canvas)
        return geometry

    def finish_drag(self) -> dict | None:
        """完成拖动 → 发 `geometry_requested`；**不写工程**。"""
        if not self._dragging or self._base is None:
            return None
        element_id = str(self._base.get("id"))
        point = self._last_point()
        geometry = self.drag_to(point) if point is not None else dict(self._base)
        self._dragging = False
        self._origin = None
        self._base = None
        if geometry is not None:
            self.geometry_requested.emit(element_id, geometry)
        return geometry

    def cancel_drag(self) -> None:
        """Esc：放弃本次手势，不发信号、不改任何东西。"""
        self._dragging = False
        self._origin = None
        self._base = None
        self._say_cancelled()

    def _say_cancelled(self) -> None:
        self._notice = "已取消本次操作"

    _last: QPoint | None = None

    def _last_point(self) -> QPoint | None:
        return self._last

    def drag_by(self, element_id: str, dx: float, dy: float) -> dict | None:
        """按场景位移拖动（视图缩放已换算好），完成即发信号。"""
        element = self._element(element_id)
        if element is None:
            return None
        self._selected = element_id
        geometry = drag_geometry(element, dx, dy, self._canvas)
        self.selected.emit(element_id)
        self.geometry_requested.emit(element_id, geometry)
        return geometry

    def resize_by(self, element_id: str, dw: float, dh: float) -> dict | None:
        element = self._element(element_id)
        if element is None:
            return None
        self._selected = element_id
        geometry = resize_geometry(element, dw, dh)
        self.selected.emit(element_id)
        self.geometry_requested.emit(element_id, geometry)
        return geometry

    def nudged(self, element_id: str, dx: float, dy: float) -> dict | None:
        """方向键微调（整数步），完成即发信号。"""
        element = self._element(element_id)
        if element is None:
            return None
        geometry = nudge_geometry(element, dx, dy, self._canvas)
        self.selected.emit(element_id)
        self.geometry_requested.emit(element_id, geometry)
        return geometry

    # ── 内部 ────────────────────────────────────────────────────────────
    def _element(self, element_id: str) -> dict | None:
        for one in self._elements:
            if one.get("id") == element_id:
                return one
        return None

    def _duplicate_notice(self) -> str:
        try:
            duplicates = lm.duplicate_ids(self._project)
        except Exception:                # noqa: BLE001 - 无工程时忽略
            return ""
        if not duplicates:
            return ""
        return "旧件重号（不改号，只提示）：" + "、".join(
            f"{key}({places})" for key, places in duplicates.items())

    # ── Qt 事件 ─────────────────────────────────────────────────────────
    def paintEvent(self, event) -> None:      # noqa: N802 - Qt 接口
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#fafafa"))
        canvas = self._canvas
        if canvas:
            painter.setPen(QPen(QColor("#9e9e9e"), 1, Qt.PenStyle.DashLine))
            painter.drawRect(QRectF(0, 0, float(canvas.get("width", 0)) *
                                    self._scale,
                                    float(canvas.get("height", 0)) *
                                    self._scale))
        for one in sorted(self.visible_elements(),
                          key=lambda item: (item.get("zIndex", 0),
                                            str(item.get("id")))):
            rect = self._rect_of(one)
            style = self._style_of(one)
            # C423 `QA-M030-RENDER01`：有稳定命名面就画**真实图片**；
            # 没绑定时仍用种类色块 + ID 占位（退化路径不变）。
            preview = self._preview_geometry(one)
            draw_rect = self._rect_for(preview) if preview else rect
            painted = False
            if preview is None:
                # M030-STYLE-SIZE-C444 第 3 点：`style.imageAssetId` 优先
                style_pixmap = self._style_pixmap(one)
                if style_pixmap is not None:
                    painter.drawPixmap(draw_rect.toRect(), style_pixmap)
                    painted = True
                else:
                    pixmap = self._face_pixmap(one)
                    if pixmap is not None:
                        painter.drawPixmap(draw_rect.toRect(), pixmap)
                        painted = True
            if not painted:
                # 背景色：样式给了就用样式，否则用种类色块占位
                background = style.get("backgroundColor")
                colour = (QColor(str(background))
                          if isinstance(background, str) and background
                          and QColor(str(background)).isValid()
                          else _KINDS.get(str(one.get("kind")),
                                          QColor("#eeeeee")))
                if style.get("shape") == "ellipse":
                    painter.setBrush(colour)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawEllipse(draw_rect)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                else:
                    painter.fillRect(draw_rect, colour)
            painter.setPen(QPen(QColor("#424242"), 1))
            if style.get("shape") == "ellipse":
                painter.drawEllipse(draw_rect)
            else:
                painter.drawRect(draw_rect)
            # 文字：样式给了 `text` 就画它是，否则退回画元素 ID 作占位
            label = style.get("text")
            if not isinstance(label, str):
                label = str(one.get("id"))
            font = painter.font()
            size = style.get("fontSize")
            if isinstance(size, (int, float)) and not isinstance(size, bool) \
                    and size > 0:
                font.setPointSizeF(float(size))
            painter.setFont(font)
            colour_text = style.get("color")
            if isinstance(colour_text, str) and colour_text \
                    and QColor(str(colour_text)).isValid():
                painter.setPen(QPen(QColor(str(colour_text)), 1))
            painter.drawText(draw_rect.adjusted(3, 3, -3, -3),
                             Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignTop,
                             label)
            if one.get("id") == self._selected:
                painter.setPen(QPen(QColor("#1565c0"), 2))
                painter.drawRect(draw_rect)
                if preview is None:
                    painter.fillRect(self._handle_rect(draw_rect).toRect(),
                                     QColor("#1565c0"))
        if self._resizing and self._preview is not None:
            # 缩放预览：画一个虚线框提示将要采用的矩形
            painter.setPen(QPen(QColor("#1565c0"), 1, Qt.PenStyle.DashLine))
            painter.drawRect(self._rect_for(self._preview))
        painter.end()

    def _preview_geometry(self, element: Mapping[str, Any]) -> dict | None:
        """缩放手势进行中，选中元素显示预览矩形。"""
        if not self._resizing or self._preview is None:
            return None
        return self._preview if element.get("id") == self._selected else None

    def _rect_for(self, geometry: Mapping[str, Any]) -> QRectF:
        return QRectF(float(geometry.get("x", 0)) * self._scale,
                      float(geometry.get("y", 0)) * self._scale,
                      float(geometry.get("width", 0)) * self._scale,
                      float(geometry.get("height", 0)) * self._scale)

    def _style_of(self, element: Mapping[str, Any]) -> dict:
        """读元素的 `style`（M030-STYLE-SIZE-C444 第 3 点）。

        显示**文字、字色、背景、字号、形状**与有效图片。`style` 是自由对象，
        缺键就是没设——**不补默认值**，免得把作者的"没设"画成"设成某个值"。
        """
        style = element.get("style")
        return dict(style) if isinstance(style, Mapping) else {}

    def _style_pixmap(self, element: Mapping[str, Any]) -> QPixmap | None:
        """按 `style.imageAssetId` 取图片（走 `asset_candidates` 同一套来源）。

        来源冲突（同 ID 异值）时**不画**并给出提示——照细则要求
        「相同 ID 的异值素材应报告来源冲突」。
        """
        style = self._style_of(element)
        asset_id = style.get("imageAssetId")
        if not isinstance(asset_id, str) or not asset_id:
            return None
        from .layout_style import LayoutStyle
        candidates = LayoutStyle.asset_candidates(self._project)
        if asset_id not in candidates:
            return None
        raw, conflict = self._asset_bytes(asset_id)
        if conflict:
            self._notice = f"素材 {asset_id} 有多个不同内容，来源冲突，未绘制"
            return None
        if not raw:
            return None
        pixmap = QPixmap()
        if not pixmap.loadFromData(raw):
            return None
        return pixmap

    def _asset_bytes(self, asset_id: str) -> tuple[bytes | None, bool]:
        """按 ID 找素材字节；返回 `(字节, 是否来源冲突)`。"""
        digests: dict[str, bytes] = {}
        document = self._project.get("document") or {}
        slots: list = [document.get("assets")]
        for snapshot in self._project.get("materialImports") or []:
            if isinstance(snapshot, Mapping):
                slots.append(snapshot.get("assets"))
        for slot in slots:
            for one in slot or []:
                if not isinstance(one, Mapping):
                    continue
                identifier = one.get("assetId") or one.get("id")
                if identifier != asset_id:
                    continue
                digest = str(one.get("contentDigest") or "")
                raw = self._image_bytes(one)
                if raw and digest:
                    digests[digest] = raw
        if not digests:
            return None, False
        if len(digests) > 1:
            return None, True
        return next(iter(digests.values())), False

    def _face_pixmap(self, element: Mapping[str, Any]) -> QPixmap | None:
        """按**稳定绑定**取命名面的真实图片；拿不到就返回 None（走占位）。

        用 `layout_model.resolve_element_face` 定位（定义/形态/面三个稳定 ID），
        再取该素材的实际字节解码。两个元素共一面时都拿到同一张图；
        换图后两处一起变——因为每次绘制都重新解析，不缓存身份。
        """
        identifier = element.get("id")
        if not isinstance(identifier, str) or not identifier:
            return None
        try:
            resolved = lm.resolve_element_face(self._project, identifier)
        except Exception:                # noqa: BLE001 - 解析失败按占位处理
            return None
        if not resolved or not resolved.get("ok"):
            return None
        asset = resolved.get("asset")
        if not isinstance(asset, Mapping):
            return None
        raw = self._image_bytes(asset)
        if not raw:
            return None
        pixmap = QPixmap()
        if not pixmap.loadFromData(raw):
            return None
        return pixmap

    def _image_bytes(self, asset: Mapping[str, Any]) -> bytes | None:
        """从已导入快照里取该素材的实际字节。"""
        wanted = asset.get("packagePath")
        for slot in self._project.get("materialImports") or []:
            if not isinstance(slot, Mapping):
                continue
            for entry in slot.get("files") or []:
                if not isinstance(entry, Mapping):
                    continue
                if entry.get("packagePath") != wanted:
                    continue
                payload = entry.get("dataBase64")
                if isinstance(payload, str) and payload:
                    try:
                        return b64decode(payload)
                    except Exception:    # noqa: BLE001 - 坏基数按缺失处理
                        return None
        return None

    def _rect_of(self, element: Mapping[str, Any]) -> QRectF:
        return QRectF(float(element.get("x", 0)) * self._scale,
                      float(element.get("y", 0)) * self._scale,
                      float(element.get("width", 0)) * self._scale,
                      float(element.get("height", 0)) * self._scale)

    @staticmethod
    def _handle_rect(rect: QRectF) -> QRectF:
        return QRectF(rect.right() - HANDLE_SIZE / 2,
                      rect.bottom() - HANDLE_SIZE / 2,
                      HANDLE_SIZE, HANDLE_SIZE)

    def _is_visible(self, element_id: str | None) -> bool:
        """所选元素当前是否**可见**（C437 `QA-M030-HIDDEN-GESTURE01`）。

        `actorVisibility` 把元素滤掉时，手柄和方向键都不该动它——
        否则作者在 p2 视角下看不见这块，却在悄悄改候选。
        """
        if not element_id:
            return False
        return any(one.get("id") == element_id
                   for one in self.visible_elements())

    def mousePressEvent(self, event) -> None:   # noqa: N802 - Qt 接口
        self._last = event.pos()
        # C423 `QA-M030-RESIZE01`：**先**按视图坐标命中选择框右下手柄，
        # 命中就进缩放模式并记下起始矩形；否则走原有平移。
        # C437：命中手柄前先确认所选元素**可见**（隐藏项不给缩放）。
        if self._selected is not None and self._is_visible(self._selected):
            element = self._element(self._selected)
            if element is not None and self._handle_rect(
                    self._rect_of(element)).contains(
                        float(event.pos().x()), float(event.pos().y())):
                self._resizing = True
                self._resize_base = dict(element)
                self._resize_origin = event.pos()
                self._base = None
                self._origin = None
                self._dragging = False
                self.setFocus()
                self.update()
                return
        hit = self._hit(event.pos())
        if hit is None:
            return
        self._selected = str(hit.get("id"))
        self._base = dict(hit)
        self._origin = event.pos()
        self._dragging = True
        self.setFocus()
        self.selected.emit(self._selected)
        self.update()

    def mouseMoveEvent(self, event) -> None:    # noqa: N802 - Qt 接口
        self._last = event.pos()
        if self._resizing:
            # 用**从起点累计**的场景差值预览（不是逐帧增量，避免累积漂移）
            self._preview = self.resize_preview(event.pos())
            self.update()
            return
        if self._dragging:
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - Qt 接口
        self._last = event.pos()
        if self._resizing:
            geometry = self.resize_preview(event.pos())
            element_id = str((self._resize_base or {}).get("id"))
            self._clear_resize()
            if geometry is not None and element_id:
                # **只发一次**新几何
                self.geometry_requested.emit(element_id, geometry)
            self.update()
            return
        self.finish_drag()
        self.update()

    # ── 缩放（RESIZE01）────────────────────────────────────────────────
    _resizing = False
    _resize_base: dict | None = None
    _resize_origin: QPoint | None = None
    _preview: dict | None = None

    def resize_preview(self, at: QPoint | tuple[float, float]) -> dict | None:
        """按**起点累计**的视图位移算缩放预览；`x/y` 不动、宽高为正。"""
        if self._resize_base is None or self._resize_origin is None:
            return None
        point = at if isinstance(at, QPoint) else QPoint(int(at[0]),
                                                         int(at[1]))
        dx, dy = world_from_view(
            QPoint(point.x() - self._resize_origin.x(),
                   point.y() - self._resize_origin.y()), self._scale)
        return resize_geometry(self._resize_base, dx, dy)

    def _clear_resize(self) -> None:
        self._resizing = False
        self._resize_base = None
        self._resize_origin = None
        self._preview = None

    def keyPressEvent(self, event) -> None:     # noqa: N802 - Qt 接口
        if event.key() == Qt.Key.Key_Escape:
            # Esc：缩放手势回到起始矩形，**不发提交**
            if self._resizing:
                self._clear_resize()
                self._say_cancelled()
                self.update()
                return
            self.cancel_drag()
            self.update()
            return
        if self._selected is None:
            return
        # C437 `QA-M030-HIDDEN-GESTURE01`：隐藏项不接受方向键微调
        if not self._is_visible(self._selected):
            return
        step = 1
        moves = {Qt.Key.Key_Left: (-step, 0), Qt.Key.Key_Right: (step, 0),
                 Qt.Key.Key_Up: (0, -step), Qt.Key.Key_Down: (0, step)}
        if event.key() in moves:
            self.nudged(self._selected, *moves[event.key()])
            self.update()

    def _hit(self, point: QPoint) -> dict | None:
        """命中测试：**zIndex 高的先命中**（顶层优先）。"""
        for one in sorted(self.visible_elements(),
                          key=lambda item: (item.get("zIndex", 0),
                                            str(item.get("id"))), reverse=True):
            if self._rect_of(one).contains(float(point.x()), float(point.y())):
                return one
        return None
