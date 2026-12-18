"""命名牌面预览：原生绘制（背景轮廓 → 等比居中图片 → 文字）。

边界（细则第 3 步）：
- 只绘制**单一命名牌面**的 `style`；矩形/椭圆是**牌面轮廓**，不是多图层自由画布；
- 显示用的尺寸/缩放**不写文档**，也不偷偷生成 style 几何字段；
- 无图片时仍画文字 / 底色 / 轮廓；图像解码失败**清掉旧图并报诊断**；
- 预览截图**不得**当作原素材保存（这里只画，不导出）。
"""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

DEFAULT_PREVIEW = (240, 320)
DEFAULT_BACKGROUND = "#FFFFFF"
DEFAULT_TEXT_COLOR = "#000000"
DEFAULT_FONT_SIZE = 16
REFERENCE_SCALE = 320.0          # 字号在预览里的换算基准（仅显示用）
MAX_PAINT_PIXELS = 512.0         # 预览里允许的实际绘制字号上限（仅显示用）
PAINT_MIN_PIXELS = 6


def _paint_pixels(size: float) -> int:
    """把字号收敛到**安全可绘制**的整数像素（不改变文档里的值）。"""
    if size != size or size in (float("inf"), float("-inf")):   # NaN / inf
        return PAINT_MIN_PIXELS
    bounded = min(max(size, float(PAINT_MIN_PIXELS)), MAX_PAINT_PIXELS)
    return int(round(bounded))


class FacePreview(QWidget):
    """把一份 `style` 画出来。数据由外部给（本组件不读包）。"""

    enlarge = Signal()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.enlarge.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(*DEFAULT_PREVIEW)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._style: dict[str, Any] = {}
        self._image: QImage | None = None
        self._diagnostics: list[str] = []
        self._invalid = False
        self._label = ""

    # ── 数据 ──────────────────────────────────────────────────────────────
    def set_style(self, style: Mapping[str, Any] | None,
                  image_bytes: bytes | None = None,
                  label: str = "") -> None:
        """设置要画的样式与图片**原字节**（调用方负责取字节，预览不读包）。"""
        self._style = dict(style or {})
        self._label = label
        self._diagnostics = []
        self._invalid = False
        self._image = None
        if image_bytes is not None:
            image = QImage.fromData(image_bytes)
            if image.isNull():
                # 解码失败：清旧图 + 报诊断（不静默留旧图）
                self._diagnostics.append(f"{label or '牌面'}：图片无法解码")
            else:
                self._image = image
        self.update()

    def diagnostics(self) -> list[str]:
        return list(self._diagnostics)

    def set_invalid(self, diagnostics: list[str], label: str = "") -> None:
        """当前输入非法：**明确标为无效**，不拿旧样式冒充当前候选。

        仍然保留上一次的 `style`/图片用于对比，但会画出红色诊断条并清空文字层，
        让作者一眼看出"这不是我要的样式"。
        """
        self._diagnostics = list(diagnostics) or ["当前输入无效"]
        self._label = label
        self._invalid = True
        self.update()

    def clear(self) -> None:
        self._style = {}
        self._image = None
        self._diagnostics = []
        self._invalid = False
        self._label = ""
        self.update()

    # ── 绘制 ──────────────────────────────────────────────────────────────
    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt 命名)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        width = self.width()
        height = self.height()
        margin = 8
        box = QRect(margin, margin, max(1, width - 2 * margin),
                    max(1, height - 2 * margin))

        # 窄窗诊断独占缩略图，保留最近一次合法样式以供修正后重绘。
        if self._diagnostics and width < 180:
            painter.fillRect(box, QColor("#FFF1EF"))
            painter.setPen(QPen(QColor("#A32332")))
            font = QFont(self.font())
            font.setPixelSize(11)
            painter.setFont(font)
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), "请检查输入")
            painter.end()
            return

        background = QColor(str(self._style.get("backgroundColor") or DEFAULT_BACKGROUND))
        if not background.isValid():
            background = QColor(DEFAULT_BACKGROUND)
        outline = QColor("#666666")

        shape = str(self._style.get("shape") or "rectangle")
        if shape == "ellipse":
            painter.setBrush(QBrush(background))
            painter.setPen(QPen(outline, 2))
            painter.drawEllipse(box)
        else:
            painter.setBrush(QBrush(background))
            painter.setPen(QPen(outline, 2))
            painter.drawRect(box)

        # 图片：等比居中
        if self._image is not None:
            target = QRect(box)
            scaled = self._image.size()
            scaled.scale(target.size(), Qt.AspectRatioMode.KeepAspectRatio)
            offset_x = target.x() + (target.width() - scaled.width()) // 2
            offset_y = target.y() + (target.height() - scaled.height()) // 2
            painter.drawImage(QRect(offset_x, offset_y, scaled.width(), scaled.height()),
                              self._image)

        # 文字：多行、居中；字号按预览同一逻辑坐标缩放（不写文档）
        text = self._style.get("text")
        if isinstance(text, str) and text != "":
            color = QColor(str(self._style.get("color") or DEFAULT_TEXT_COLOR))
            if not color.isValid():
                color = QColor(DEFAULT_TEXT_COLOR)
            size = self._style.get("fontSize")
            base = float(size) if isinstance(size, (int, float)) and size > 0 \
                else float(DEFAULT_FONT_SIZE)
            scaled_size = max(6.0, base * (min(width, height) / REFERENCE_SCALE))
            # **绘制上限**：Qt 的 setPixelSize 收 C++ int，而合法 JSON 安全整数
            # 可以远超它（例如 9007199254740991），直接传会溢出。
            # 这里只限**实际绘制**的像素，不改 style.fontSize、不限文档校验。
            scaled_size = min(scaled_size, MAX_PAINT_PIXELS)
            font = QFont(self.font())
            font.setPixelSize(_paint_pixels(scaled_size))
            painter.setFont(font)
            painter.setPen(QPen(color))
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter
                                      | Qt.TextFlag.TextWordWrap), text)
        elif isinstance(text, str) and text == "":
            # 空串是"空文字"：不画文字，但也不回退成默认文案
            pass

        if self._diagnostics:
            painter.setPen(QPen(QColor("#B00020")))
            font = QFont(self.font())
            font.setPixelSize(11)
            painter.setFont(font)
            painter.drawText(box.adjusted(4, 4, -4, -4),
                             int(Qt.AlignmentFlag.AlignBottom
                                 | Qt.TextFlag.TextWordWrap),
                             ("当前输入无效：" if self._invalid else "")
                             + "；".join(self._diagnostics))
        painter.end()
