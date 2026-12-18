"""M030 布局样式与图片（独立控件，M030-STYLE-C437）。

只做控件：不渲染、不嵌工作台（「此单只交独立控件，渲染和嵌入另派」）。

## 对照的已发布实现

`packages/editor/src/rules-v1/presentationStyleForm.ts::parseElementStyleForm`
与 `mergeElementStyle`：

- `text`：字符串，**原样不 trim**（允许空与多行）；
- `color` / `backgroundColor`：**六位十六进制** `#RRGGBB`，原样保存；
- `fontSize`：**正有限数，不取整**；
- `shape`：只允许 `rectangle` / `ellipse`；
- 合并时**只碰这五个键**，其他 `style` 成员原样保留；
  元素其他成员（id/kind/几何/binding）与**数组位置**不动。

`presentationForm.ts::editPresentationImageInput`：`imageAssetId` trim 后
**必须在工程已有素材里**（`mediaType` 限 `image/png`/`image/jpeg`）；
空串表示**清除**（删键）。

## 一条纪律

**字号遵守当前规则文件写门，不能把面字号或几何的放行范围套到布局样式。**
所以本控件**不自己判版本**，把 `style` 交给 `layout_model.edit_element`，
由 `rules_document` 的写门决定——面里的 `fontSize` 与元素几何的小数是
**两套不同放行范围**，混用就会把 1.1.0 的面字号口径套到别处。

## 操作

```python
widget.set_element(project, "bg")
widget.set_style(text="标签", color="#ff0000", backgroundColor="#ffffff",
                 fontSize="12.5", shape="rectangle")
widget.apply_style()                       # 五个键一起写
widget.set_image("cardA-front")            # 已有素材 ID
widget.apply_image()                       # 设图
widget.set_image("")                       # 空串 = 清除
widget.apply_image()
```
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QVBoxLayout, QWidget,
)

from . import layout_model as lm
from . import material_document as md

__all__ = ["ELEMENT_SHAPES", "LayoutStyle"]

#: `parseElementStyleForm` 允许的两种形状。
ELEMENT_SHAPES = ("rectangle", "ellipse")
#: 允许的图片媒体类型。
IMAGE_MEDIA_TYPES = ("image/png", "image/jpeg")
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
_STYLE_KEYS = ("text", "color", "backgroundColor", "fontSize", "shape")


class LayoutStyle(QWidget):
    """样式与图片属性区。"""

    edited = Signal(str, dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project: dict = {}
        self._element_id: str | None = None
        self._build_ui()

    # ── 对外 ────────────────────────────────────────────────────────────
    def set_element(self, project: Mapping[str, Any],
                    element_id: str) -> bool:
        """回显 text / color / backgroundColor / fontSize / shape 与 imageAssetId。"""
        self._project = dict(project or {})
        element = self._find(element_id)
        if element is None:
            self._element_id = None
            self._say(f"工程里没有元素 {element_id}", error=True)
            return False
        self._element_id = str(element_id)
        style = element.get("style") if isinstance(element.get("style"),
                                                    Mapping) else {}
        self.text_box.setText(str(style.get("text", "") or ""))
        self.color_box.setText(str(style.get("color", "") or ""))
        self.background_box.setText(
            str(style.get("backgroundColor", "") or ""))
        raw_size = style.get("fontSize")
        self.size_box.setText("" if raw_size is None else str(raw_size))
        shape = str(style.get("shape", "") or "")
        index = self.shape_box.findData(shape)
        self.shape_box.setCurrentIndex(index if index >= 0 else 0)
        self._fill_images()
        image = style.get("imageAssetId")
        self.image_box.setCurrentText("" if image is None else str(image))
        self._say(f"已载入 {element_id} 的样式。")
        return True

    def element_id(self) -> str | None:
        return self._element_id

    @property
    def project(self) -> dict:
        """当前候选（最近一次成功应用之后的工程）。"""
        return self._project

    def style_values(self) -> dict:
        """当前输入框原文（供测试与窗口读取）。"""
        return {
            "text": self.text_box.text(),
            "color": self.color_box.text(),
            "backgroundColor": self.background_box.text(),
            "fontSize": self.size_box.text(),
            "shape": self.shape_box.currentData() or "",
        }

    def set_style(self, **values: Any) -> None:
        for key in _STYLE_KEYS:
            if key not in values:
                continue
            if key == "shape":
                index = self.shape_box.findData(str(values[key]))
                if index >= 0:
                    self.shape_box.setCurrentIndex(index)
            else:
                getattr(self, self._box_of(key)).setText(str(values[key]))

    def set_image(self, asset_id: str) -> None:
        self.image_box.setCurrentText(str(asset_id))

    def hint_text(self) -> str:
        return self._hint.text()

    # ── 应用 ────────────────────────────────────────────────────────────
    def apply_style(self) -> bool:
        """五个键一起写；**只碰这五个键**，其他 style 成员保留。"""
        if self._element_id is None:
            self._say("先选一个元素", error=True)
            return False
        values = self.style_values()
        problems: list[tuple[str, str]] = []
        # text 原样，不 trim
        if not isinstance(values["text"], str):
            problems.append(("style.text", "文字必须是字符串"))
        for key in ("color", "backgroundColor"):
            if not _HEX.match(values[key]):
                problems.append((f"style.{key}",
                                 f"颜色必须是 #RRGGBB：{values[key]!r}"))
        size_text = values["fontSize"].strip()
        size: float | None = None
        if size_text == "":
            problems.append(("style.fontSize", "字号必须是正有限数：''"))
        else:
            try:
                size = float(size_text)
            except ValueError:
                problems.append(("style.fontSize",
                                 f"字号必须是正有限数：{size_text!r}"))
                size = None
            else:
                if size != size or size in (float("inf"), float("-inf")) \
                        or size <= 0:
                    problems.append(("style.fontSize",
                                     f"字号必须是正有限数：{size_text!r}"))
                    size = None
        if values["shape"] not in ELEMENT_SHAPES:
            problems.append(("style.shape",
                             f"形状只能是 {' 或 '.join(ELEMENT_SHAPES)}："
                             f"{values['shape']!r}"))
        if problems:
            self._say("被拒：" + "；".join(f"{where} {why}"
                                          for where, why in problems),
                      error=True)
            return False

        element = self._find(self._element_id)
        style = (md._deep_copy(dict(element.get("style")))
                 if isinstance(element, Mapping)
                 and isinstance(element.get("style"), Mapping) else {})
        # **只合并这五个键**，其他未知成员原样保留
        style["text"] = values["text"]
        style["color"] = values["color"]
        style["backgroundColor"] = values["backgroundColor"]
        style["fontSize"] = int(size) if float(size).is_integer() else size
        style["shape"] = values["shape"]
        result = lm.edit_element(self._project, self._element_id, "update",
                                 style=style)
        return self._commit(result, f"已写入 {self._element_id} 的样式（草稿）")

    def apply_image(self) -> bool:
        """设图或（空串时）清除；图片必须是**工程已有素材**。

        `imageAssetId` 落在 **`element.style`** 里（不是 `binding`）——
        照 `presentationForm.ts::editPresentationImageInput`：它取
        `record.style` 的副本，空串时 `delete style.imageAssetId`。
        `Element` 的 `style` 允许扩展键，`binding` 不行（`additionalProperties:false`）。
        我第一版写进了 `binding`，是**读错了落点**。
        """
        if self._element_id is None:
            self._say("先选一个元素", error=True)
            return False
        asset_id = self.image_box.currentText().strip()
        element = self._find(self._element_id)
        style = (md._deep_copy(dict(element.get("style")))
                 if isinstance(element, Mapping)
                 and isinstance(element.get("style"), Mapping) else {})
        if asset_id == "":
            style.pop("imageAssetId", None)     # **空 = 删键**
        else:
            known = self.asset_candidates(self._project)
            if asset_id not in known:
                self._say(f"库里没有这张图片：{asset_id}", error=True)
                return False
            style["imageAssetId"] = asset_id
        result = lm.edit_element(self._project, self._element_id, "update",
                                 style=style)
        note = ("已清除图片" if asset_id == ""
                else f"已设图 {asset_id}")
        return self._commit(result,
                            f"{note}：{self._element_id}（草稿）")

    # ── 素材清单 ────────────────────────────────────────────────────────
    @staticmethod
    def asset_candidates(project: Mapping[str, Any]) -> list[str]:
        """工程里**已有素材**的 ID（`document.assets` 与导入快照里的都算）。"""
        document = (project.get("document") or {}) if isinstance(
            project, Mapping) else {}
        found: list[str] = []

        def push(value: Any) -> None:
            if isinstance(value, str) and value and value not in found:
                found.append(value)

        for one in document.get("assets") or []:
            if isinstance(one, Mapping):
                push(one.get("assetId") or one.get("id"))
        for snapshot in (project.get("materialImports") or []
                         if isinstance(project, Mapping) else []):
            if not isinstance(snapshot, Mapping):
                continue
            for one in snapshot.get("assets") or []:
                if isinstance(one, Mapping):
                    push(one.get("assetId") or one.get("id"))
        return found

    # ── 内部 ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        group = QGroupBox("样式与图片", self)
        form = QFormLayout(group)
        self.text_box = QLineEdit(group)
        form.addRow("文字（text）", self.text_box)
        self.color_box = QLineEdit(group)
        self.color_box.setPlaceholderText("#RRGGBB")
        form.addRow("文字颜色（color）", self.color_box)
        self.background_box = QLineEdit(group)
        self.background_box.setPlaceholderText("#RRGGBB")
        form.addRow("背景色（backgroundColor）", self.background_box)
        self.size_box = QLineEdit(group)
        self.size_box.setPlaceholderText("正有限数，不取整")
        form.addRow("字号（fontSize）", self.size_box)
        self.shape_box = QComboBox(group)
        for one in ELEMENT_SHAPES:
            self.shape_box.addItem(one, one)
        form.addRow("形状（shape）", self.shape_box)
        row = QHBoxLayout()
        self.style_button = QPushButton("应用样式", group)
        row.addWidget(self.style_button)
        row.addStretch(1)
        form.addRow("", row)

        self.image_box = QComboBox(group)
        self.image_box.setEditable(True)
        self.image_box.setToolTip("留空并点「应用图片」= 清除")
        form.addRow("图片（imageAssetId）", self.image_box)
        image_row = QHBoxLayout()
        self.image_button = QPushButton("应用图片", group)
        image_row.addWidget(self.image_button)
        image_row.addStretch(1)
        form.addRow("", image_row)

        self._hint = QLabel("", group)
        self._hint.setWordWrap(True)
        form.addRow("", self._hint)
        layout.addWidget(group)
        layout.addStretch(1)

        self.style_button.clicked.connect(self.apply_style)
        self.image_button.clicked.connect(self.apply_image)

    def _fill_images(self) -> None:
        self.image_box.clear()
        self.image_box.addItem("")
        for one in self.asset_candidates(self._project):
            self.image_box.addItem(one, one)

    @staticmethod
    def _box_of(key: str) -> str:
        return {"text": "text_box", "color": "color_box",
                "backgroundColor": "background_box",
                "fontSize": "size_box"}[key]

    def _find(self, element_id: str) -> dict | None:
        for one in lm.read_elements(self._project):
            if one.get("id") == element_id:
                return one
        return None

    def _commit(self, result, message: str) -> bool:
        if not result.ok:
            detail = result.diagnostics[0] if result.diagnostics else {}
            self._say("被拒：" + str(detail.get("message") or detail),
                      error=True)
            return False
        self._project = result.package
        self.edited.emit(self._element_id, result.package)
        self._say(message)
        return True

    def _say(self, message: str, error: bool = False) -> None:
        self._hint.setText(message)
        self._hint.setStyleSheet(
            "color:#b00020;" if error else "color:#1a6b1a;")
