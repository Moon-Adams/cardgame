"""Material library: group by type without changing package order or IDs."""
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QListWidgetItem, QPushButton, QVBoxLayout

from .material_maps import locations_of, material_kind_of
from .material_document import find_material

# Type, label, glyph, icon, editor, author-facing action and next rule configuration.
KINDS = {
    "card": ("卡牌", "卡", "#295BB1", "make_card", "新建卡牌", ""),
    "map": ("地图", "图", "#227459", "open_map_editor", "管理地点", "查看路线和地点，在规则中设置棋子位置。"),
    "pawn": ("棋子", "棋", "#9A502C", "open_pawn_editor", "管理棋子", "在规则中为棋子设置出发地点和移动动作。"),
    "site_piece": ("旗帜与设施", "旗", "#925091", "open_site_editor", "管理旗帜与设施", "在规则中放置旗帜和设施，设置所属位置。"),
    "resource": ("资源", "资", "#8B6318", "open_family_editor", "管理资源", "可用作筹码、货币或库存。"),
    "die": ("骰子", "骰", "#6552A4", "open_family_editor", "管理骰子", "每个面可以有不同的点数，也可以重复。"),
    "marker": ("状态标记", "标", "#A23E4D", "open_family_editor", "管理标记", "例如保护标记，记录附着对象和剩余次数。"),
    "other": ("其他", "其", "#526474", "", "", "保留原文件中的物料。"),
}
KIND_ROLE = Qt.ItemDataRole.UserRole + 1


def kind_of(material):
    body = (material or {}).get("body") or {}
    declared = body.get("materialKind")
    if declared is not None:
        return declared if isinstance(declared, str) and declared in KINDS else "other"
    return material_kind_of(body) or "other"


def _icon(kind):
    _, glyph, shade, *_ = KINDS[kind]
    pixmap = QPixmap(44, 44)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(shade))
    painter.drawRoundedRect(0, 0, 22, 22, 5, 5)
    font = painter.font()
    font.setPixelSize(13)
    painter.setFont(font)
    painter.setPen(Qt.GlobalColor.white)
    painter.drawText(0, 0, 22, 22, Qt.AlignmentFlag.AlignCenter, glyph)
    painter.end()
    return QIcon(pixmap)


def populate(w):
    groups = {key: [] for key in KINDS}
    for item in (w.applied or {}).get("materials", []):
        groups[kind_of(item)].append(item["id"])
    category = w.categories.currentData()
    if category not in groups or w.current_material_id not in groups[category]:
        category = ""
    w.categories.blockSignals(True)
    w.categories.clear()
    w.categories.addItem("全部物料", "")
    w.template_list.setIconSize(QSize(22, 22))
    for kind, names in groups.items():
        if not names and kind == "other":
            continue
        icon = _icon(kind)
        title = KINDS[kind][0]
        w.categories.addItem(icon, f"{title}  ·  {len(names)}" if names else f"新建{title}…", kind)
        for identity in names:
            item = QListWidgetItem(icon, identity)
            item.setData(Qt.ItemDataRole.UserRole, identity)
            item.setData(KIND_ROLE, kind)
            item.setToolTip(f"{title} · {identity}")
            w.template_list.addItem(item)
    w.categories.setCurrentIndex(w.categories.findData(category))
    w.categories.blockSignals(False)
    w._filtered_kind = category


def select_category(w):
    kind = w.categories.currentData()
    if kind:
        first = next((i for i in range(w.template_list.count())
                      if w.template_list.item(i).data(KIND_ROLE) == kind), None)
        if first is None:
            w.categories.blockSignals(True)
            w.categories.setCurrentIndex(w.categories.findData(w._filtered_kind))
            w.categories.blockSignals(False)
            open_kind(w, kind)
            if w.current_material_id and current_kind(w) == kind:
                w.categories.setCurrentIndex(w.categories.findData(kind))
            return
        if current_kind(w) != kind:
            w.template_list.setCurrentRow(first)
            if current_kind(w) != kind:  # Author cancelled, or the draft was invalid.
                w.categories.blockSignals(True)
                w.categories.setCurrentIndex(w.categories.findData(w._filtered_kind))
                w.categories.blockSignals(False)
                return
    w._filtered_kind = kind
    w.find_card.clear()
    w._filter_templates()
    w.sections.setCurrentIndex(0)


def current_kind(w):
    if w.applied is None or w.current_material_id is None:
        return "card"
    return kind_of(find_material(w.applied, w.current_material_id))


def open_kind(w, kind):
    if kind in ("resource", "marker", "die"):
        return w.open_family_editor(kind)
    action = KINDS[kind][3]
    if action:
        return getattr(w, action)()


def build_details(w):
    w.kind_box = QGroupBox()
    layout = QVBoxLayout(w.kind_box)
    w.kind_help = QLabel()
    w.kind_help.setWordWrap(True)
    w.kind_help.setObjectName("muted")
    layout.addWidget(w.kind_help)
    w.kind_summary = QLabel()
    w.kind_summary.setTextFormat(Qt.TextFormat.PlainText)
    w.kind_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    w.kind_summary.setWordWrap(True)
    layout.addWidget(w.kind_summary)
    row = QHBoxLayout()
    w.profile_button = QPushButton()
    w.profile_button.setProperty("accent", True)
    w.profile_button.clicked.connect(w.edit_material_profile)
    w.manage_button = QPushButton()
    w.manage_button.clicked.connect(lambda: open_kind(w, current_kind(w)))
    row.addWidget(w.profile_button)
    row.addWidget(w.manage_button)
    layout.addLayout(row)
    return w.kind_box


def show_details(w):
    kind = current_kind(w)
    title, _, _, _, action, hint = KINDS[kind]
    card = kind == "card"
    w.sections.setTabText(0, "卡牌属性" if card else title + "属性")
    w.sections.setTabText(1, "牌面设计" if card else "外观设计")
    w.integer_group.setVisible(card)
    w.reference_group.setVisible(card)
    w.readonly_group.hide()
    w.kind_box.setVisible(not card)
    w.capability_group.setVisible(card)
    w.proof_title.setText("牌面预览" if card else "外观预览")
    w.kind_create_button.setVisible(not card and bool(action))
    w.kind_create_button.setText("新建或管理" + title + "…")
    w.quick_card_button.setVisible(card or not action)
    w.add_template_button.setVisible(card or not action)
    w.gallery_button.setText("总览与复制…" if card else "卡牌总览…")
    w.design_button.setText("编辑牌面…" if card else "编辑外观…")
    if card:
        return
    w.kind_box.setTitle(title)
    w.kind_help.setText(hint)
    w.manage_button.setVisible(bool(action))
    w.manage_button.setText(action + "…")
    w.profile_button.setVisible(bool(action))
    w.profile_button.setText("设置" + title + "…")
    from .material_profile import profile_summary
    lines = []
    if kind == "map":
        body = find_material(w.applied, w.current_material_id)["body"]
        places = locations_of(body)
        lines.append(f"地点（{len(places)}）  " + " → ".join(places))
    if action:
        lines.append(profile_summary(w.applied, w.current_material_id))
    w.kind_summary.setText("\n".join(filter(None, lines)))


def create_appearance(w, kind):
    """Give an unillustrated piece its first editable face in the existing format."""
    from . import material_document as md
    identity = w.current_material_id
    result = md.add_form(w.applied, identity, "standard")
    if result.ok:
        result = md.add_face(result.package, identity, "standard", "front")
    if result.ok:
        result = md.set_face_style(result.package, identity, "standard", "front", {
            "text": identity, "color": "#FFFFFF", "backgroundColor": KINDS[kind][2],
            "shape": "ellipse" if kind in ("pawn", "marker", "resource") else "rectangle",
        })
    if not result.ok:
        w._set_status("；".join(map(str, result.diagnostics)), error=True)
        return False
    w.applied = result.package
    w._mark_unsaved()
    w._refresh_all()
    w.select_face("standard", "front")
    w._set_status("已创建外观，可以修改文字、颜色和图片。")
    return True
