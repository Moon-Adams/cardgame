"""在物料窗浏览、放大并复用已校验候选中的卡牌。"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from copy import deepcopy

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
    QListView, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QSlider, QStackedWidget, QStyledItemDelegate,
    QStyle, QVBoxLayout, QWidget,
)

from . import material_document as md
from .card_ui import style_dialog
from .face_preview import FacePreview
from .layout_assets import read_named_faces

_THUMB_SIZE = QSize(114, 148)
_TILE_SIZE = QSize(132, 178)
_THUMB_CACHE_SIZE = 64
_SIDES = {"front": "正面", "back": "背面"}


def _copy_cards(package, source, names_text, replace_name):
    """校验整批 ID，复制卡片定义及扩展字段，共用原图片资产。"""
    seen = {card["id"]: None for card in package["materials"]}
    names = []
    for line, value in enumerate(names_text.splitlines(), 1):
        name = value.strip()
        if not name:
            continue
        if name in seen:
            prior = seen[name]
            if prior is None:
                raise ValueError(f"第 {line} 行：名称「{name}」已存在。")
            raise ValueError(f"第 {line} 行：与第 {prior} 行的名字「{name}」重复。")
        seen[name] = line
        names.append(name)
    if not names:
        raise ValueError("请输入至少一个新卡牌名称。")

    candidate = deepcopy(package)
    for name in names:
        clone = deepcopy(source)
        clone["id"] = name
        if replace_name:
            appearance = clone["body"].get("appearance") or {}
            for form in appearance.get("forms", []):
                for face in form["faces"]:
                    style = face.get("style", {})
                    if style.get("text") == source["id"]:
                        style["text"] = name
        candidate["materials"].append(clone)

    problems = md.validate_material_package(candidate)
    if not problems and candidate["formatVersion"] != md.NEW_FORMAT_VERSION:
        problems = md.validate_against_schema(candidate)
    if problems:
        raise ValueError(str(problems[0]))
    return candidate, names[0]


class _CopyDialog(QDialog):
    def __init__(self, package, source, parent):
        super().__init__(parent)
        self._package = package
        self._source = source
        self.result_package = None
        self.selected_id = None
        self.setWindowTitle("制作类似卡牌")
        self.resize(460, 300)
        layout = QVBoxLayout(self)

        hint = QLabel(f"以「{source['id']}」为底稿，每行输入一张新卡的名称。")
        hint.setTextFormat(Qt.TextFormat.PlainText)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.names_edit = QPlainTextEdit()
        self.names_edit.setAccessibleName("新卡牌名称，每行一个")
        self.names_edit.setPlaceholderText("例如，红桃四、红桃五各写一行")
        layout.addWidget(self.names_edit, 1)
        self.replace_name = QCheckBox("牌面只写了原牌名时，换成新牌名")
        layout.addWidget(self.replace_name)
        self.error = QLabel()
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        footer = QHBoxLayout()
        footer.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        self.create_button = QPushButton("创建副本")
        self.create_button.setProperty("accent", True)
        self.create_button.clicked.connect(self._create)
        footer.addWidget(self.create_button)
        layout.addLayout(footer)
        style_dialog(self, "制作类似卡牌")
        self.names_edit.setFocus()

    def _create(self):
        try:
            self.result_package, self.selected_id = _copy_cards(
                self._package, self._source, self.names_edit.toPlainText(),
                self.replace_name.isChecked(),
            )
        except ValueError as error:
            self.error.setText(str(error))
            self.error.show()
            self.names_edit.setFocus()
            return
        self.accept()


class _Thumbnails(QStyledItemDelegate):
    def __init__(self, gallery):
        super().__init__(gallery.grid)
        self._gallery = gallery
        self._renderer = FacePreview(gallery)
        self._renderer.setFixedSize(_THUMB_SIZE)
        self._renderer.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._renderer.hide()
        self._cache: OrderedDict[str, QPixmap | None] = OrderedDict()

    def sizeHint(self, option, index):  # noqa: N802
        return _TILE_SIZE

    def _thumbnail(self, material_id):
        if material_id in self._cache:
            self._cache.move_to_end(material_id)
            return self._cache[material_id]
        pixmap = None
        face = self._gallery._preferred_face(material_id)
        if face is not None:
            self._gallery._show_face(self._renderer, material_id, face)
            pixmap = self._renderer.grab()
            self._renderer.clear()
        self._cache[material_id] = pixmap
        if len(self._cache) > _THUMB_CACHE_SIZE:
            self._cache.popitem(last=False)
        return pixmap

    def paint(self, painter, option, index):
        material_id = index.data(Qt.ItemDataRole.DisplayRole)
        pixmap = self._thumbnail(material_id)
        box = option.rect.adjusted(3, 3, -3, -3)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.save()
        painter.setClipRect(option.rect)
        if selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(option.palette.highlight())
            painter.drawRoundedRect(box, 7, 7)
        painter.setFont(option.font)
        painter.setPen(option.palette.highlightedText().color() if selected
                       else option.palette.text().color())
        center = Qt.AlignmentFlag.AlignCenter
        if pixmap is None:
            painter.drawText(QRect(box.x(), box.y(), box.width(), _THUMB_SIZE.height()),
                             center, "暂无牌面")
        else:
            painter.drawPixmap(box.x() + (box.width() - _THUMB_SIZE.width()) // 2,
                               box.y(), pixmap)
        text_box = QRect(box.x() + 5, box.y() + _THUMB_SIZE.height(),
                         box.width() - 10, box.height() - _THUMB_SIZE.height())
        name = option.fontMetrics.elidedText(material_id, Qt.TextElideMode.ElideRight,
                                             text_box.width())
        painter.drawText(text_box, center, name)
        painter.restore()


class CardGallery(QDialog):
    """浏览候选包。确认编辑返回 ID，确认复制还返回新的完整候选包。"""

    def __init__(self, package, current_id, parent=None, *, zoom=False, target=None, read_only=False, single=False):
        super().__init__(parent)
        self._package = package
        self._cards = {
            material["id"]: material for material in package["materials"]
            if isinstance(material["body"].get("cardAttributes"), Mapping)
            and material["body"].get("materialKind", "card") == "card"
        }
        if single:
            self._cards = {m["id"]: m for m in package["materials"] if m["id"] == current_id}
        self._faces = {}
        self._target = target
        self._zoom = zoom
        self._face_key = None
        self.selected_id = None
        self.result_package = None

        self.setWindowTitle("卡牌画廊")
        self.resize(900, 600)
        layout = QVBoxLayout(self)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索卡牌名称")
        self.search.setAccessibleName("搜索卡牌名称")
        self.search.setClearButtonEnabled(True)
        filters.addWidget(self.search, 1)
        self.zoom_button = QPushButton()
        filters.addWidget(self.zoom_button)
        layout.addLayout(filters)

        self.pages = QStackedWidget()
        self.grid = QListWidget()
        self.grid.setAccessibleName("卡牌缩略图")
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setGridSize(_TILE_SIZE)
        self.grid.setUniformItemSizes(True)
        self.grid.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.grid.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self._thumbnails = _Thumbnails(self)
        self.grid.setItemDelegate(self._thumbnails)
        self.pages.addWidget(self.grid)

        preview_page = QWidget()
        preview_layout = QVBoxLayout(preview_page)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        controls = QHBoxLayout()
        face_caption = QLabel("牌面")
        self.face_box = QComboBox()
        self.face_box.setAccessibleName("选择牌面")
        self.face_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.face_box.setMinimumContentsLength(12)
        face_caption.setBuddy(self.face_box)
        controls.addWidget(face_caption)
        controls.addWidget(self.face_box, 1)
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(330, 480)
        self.zoom_slider.setValue(330)
        self.zoom_slider.setSingleStep(10)
        self.zoom_slider.setPageStep(30)
        self.zoom_slider.setMaximumWidth(140)
        self.zoom_slider.setAccessibleName("预览缩放")
        controls.addWidget(QLabel("缩放"))
        controls.addWidget(self.zoom_slider)
        preview_layout.addLayout(controls)
        self.preview_pages = QStackedWidget()
        self.preview_scroll = QScrollArea()
        self.preview_scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview = FacePreview()
        self.preview_scroll.setWidget(self.preview)
        self.preview_pages.addWidget(self.preview_scroll)
        no_face = QLabel("这张卡还没有设置牌面。")
        no_face.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_pages.addWidget(no_face)
        preview_layout.addWidget(self.preview_pages, 1)
        self.pages.addWidget(preview_page)

        self.empty = QLabel()
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pages.addWidget(self.empty)
        layout.addWidget(self.pages, 1)

        footer = QHBoxLayout()
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(self.status, 1)
        self.prev_button = QPushButton("上一张")
        self.next_button = QPushButton("下一张")
        self.copy_button = QPushButton("制作类似卡牌")
        self.edit_button = QPushButton("编辑所选卡")
        self.edit_button.setProperty("accent", True)
        close = QPushButton("关闭")
        for button in (self.prev_button, self.next_button, self.copy_button, close,
                       self.edit_button):
            button.setAutoDefault(False)
            footer.addWidget(button)
        layout.addLayout(footer)

        self.search.textChanged.connect(self._filter)
        self.grid.currentItemChanged.connect(self._update_selection)
        self.grid.itemActivated.connect(self._open_preview)
        self.zoom_button.clicked.connect(self._toggle_view)
        self.prev_button.clicked.connect(lambda: self._step(-1))
        self.next_button.clicked.connect(lambda: self._step(1))
        self.zoom_slider.valueChanged.connect(self._resize_preview)
        self.face_box.currentIndexChanged.connect(self._update_preview)
        self.copy_button.clicked.connect(self._copy)
        self.edit_button.clicked.connect(self._select_for_editing)
        close.clicked.connect(self.reject)
        self.read_only = read_only
        hint = "正在预览上次应用的牌面。修正当前输入后，可复制或切换卡牌。" if read_only else ""
        if single:
            self.setWindowTitle("外观预览")
            for button in (self.search, self.zoom_button, self.copy_button, self.edit_button, self.prev_button, self.next_button):
                button.hide()
        style_dialog(self, self.windowTitle(), hint)

        self._resize_preview(self.zoom_slider.value())
        self._populate("", current_id)
        self.search.setFocus()

    def _named_faces(self, material_id):
        if material_id not in self._faces:
            card = self._cards[material_id]
            faces = read_named_faces({"materials": [card]}, material_id)
            self._faces[material_id] = {
                (face["formId"], face["faceId"]): face for face in faces
            }
        return self._faces[material_id]

    def _preferred_face(self, material_id):
        faces = self._named_faces(material_id)
        if self._target and self._target[0] == material_id and self._target[1:] in faces:
            return self._target[1:]
        return next((key for key in faces if "front" in key), next(iter(faces), None))

    def _show_face(self, preview, material_id, face_key):
        form_id, face_id = face_key
        style, problems = md.read_face_style(
            {"materials": [self._cards[material_id]]}, material_id, form_id, face_id,
        )
        if problems:
            preview.clear()
            preview.set_invalid([str(problem) for problem in problems])
            return
        asset_id = style.get("imageAssetId")
        raw = md.image_bytes_of(self._package, asset_id) if asset_id else None
        preview.set_style(style, raw, label=self._face_caption(material_id, face_key))
        if asset_id and raw is None:
            preview.set_invalid(["找不到图片素材"])

    def _face_caption(self, material_id, face_key):
        form_id, face_id = face_key
        face = self._named_faces(material_id)[face_key]
        form_name = "标准" if form_id == "standard" else _SIDES.get(form_id, form_id)
        face_name = face["displayName"] or _SIDES.get(face_id, face_id)
        return f"{form_name} / {face_name}"

    def _current_id(self):
        item = self.grid.currentItem()
        return item.text() if item is not None else None

    def _filter(self, query):
        self._populate(query, self._current_id())

    def _populate(self, query, preferred_id):
        term = query.strip().casefold()
        self.grid.blockSignals(True)
        self.grid.clear()
        chosen = None
        for material_id in self._cards:
            if term not in material_id.casefold():
                continue
            item = QListWidgetItem(material_id)
            item.setToolTip(material_id)
            self.grid.addItem(item)
            if material_id == preferred_id:
                chosen = item
        if self.grid.count():
            self.grid.setCurrentItem(chosen or self.grid.item(0))
            self.grid.scrollToItem(self.grid.currentItem())
        self.grid.blockSignals(False)
        self._update_selection()

    def _update_selection(self):
        row = self.grid.currentRow()
        count = self.grid.count()
        material_id = self._current_id()
        self.prev_button.setEnabled(row > 0)
        self.next_button.setEnabled(0 <= row < count - 1)
        self.zoom_button.setEnabled(material_id is not None)
        for button in (self.copy_button, self.edit_button):
            button.setEnabled(material_id is not None and not self.read_only)
        status = f"{row + 1} / {count}   {material_id}" if material_id else ""
        self.status.setText(status)
        self.status.setToolTip(status)
        self.zoom_button.setText("返回画廊" if self._zoom else "放大牌面")
        if material_id is None:
            self.empty.setText("没有符合搜索条件的卡牌。" if self._cards else "物料包里还没有卡牌。")
            self.pages.setCurrentIndex(2)
        elif self._zoom:
            self.pages.setCurrentIndex(1)
            self._load_faces(material_id)
        else:
            self.preview.clear()
            self.pages.setCurrentWidget(self.grid)

    def _load_faces(self, material_id):
        faces = self._named_faces(material_id)
        face_key = self._face_key if self._face_key in faces else self._preferred_face(material_id)
        self.face_box.blockSignals(True)
        self.face_box.clear()
        for key in faces:
            self.face_box.addItem(self._face_caption(material_id, key), key)
        self.face_box.setCurrentIndex(list(faces).index(face_key) if faces else -1)
        self.face_box.blockSignals(False)
        self.face_box.setEnabled(bool(faces))
        self.zoom_slider.setEnabled(bool(faces))
        self.preview_pages.setCurrentIndex(0 if faces else 1)
        self._update_preview()

    def _update_preview(self):
        key = self.face_box.currentData()
        if key is None:
            self.preview.clear()
            return
        self._face_key = key
        self._show_face(self.preview, self._current_id(), key)
        self.preview.setToolTip("；".join(self.preview.diagnostics()))

    def _resize_preview(self, width):
        self.preview.setFixedSize(width, round(width * 4 / 3))

    def _step(self, delta):
        row = self.grid.currentRow() + delta
        if 0 <= row < self.grid.count():
            self.grid.setCurrentRow(row)
            self.grid.scrollToItem(self.grid.currentItem())

    def _open_preview(self, _item):
        self._zoom = True
        self._update_selection()
        self.face_box.setFocus()

    def _toggle_view(self):
        self._zoom = not self._zoom
        self._update_selection()
        if not self._zoom:
            self.grid.scrollToItem(self.grid.currentItem())
            self.grid.setFocus()

    def _select_for_editing(self):
        material_id = self._current_id()
        if material_id:
            self.selected_id = material_id
            self.accept()

    def _copy(self):
        source = self._cards.get(self._current_id())
        if source is None:
            return
        dialog = _CopyDialog(self._package, source, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.result_package = dialog.result_package
            self.selected_id = dialog.selected_id
            self.accept()
