"""Qt 物料窗口：工程选择、模板列表、整数属性、命名牌面与本地图片、应用/保存/重开。

状态模型（两态分离，避免"只比 dirty 布尔"丢原文）：

- `self.applied`  —— 已通过校验、可写盘的物料包（**只有它能保存**）；
- `self.draft_*`  —— 界面上尚未应用、或应用失败的输入（**原文不丢**）；
- `self.path`     —— 当前工程文件；打开失败/取消时保持不变。

任何一次"应用"都是：读全部当前控件 → 校验 → 成功才替换 `self.applied`；
失败则**保所有输入、选中与焦点**。
"""
from __future__ import annotations

import json
from pathlib import Path

from .card_ui import tone
from . import material_library as library
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QAction, QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSplitter,
    QVBoxLayout, QWidget,
)

from . import material_document as md
from .card_ui import NUMBER_NAMES
from . import material_refs as mr

IMAGE_FILTER = "图片 (*.png *.jpg *.jpeg);;所有文件 (*.*)"
NO_IMAGE_LABEL = "（无图片）"   # 素材下拉里代表"没有图片引用"的那一项
PACKAGE_FILTER = "物料工程 (*.json);;所有文件 (*.*)"
REFERENCE_FILTER = "规则工程 (*.json);;所有文件 (*.*)"


# ── 类别列表的身份与字段值解析（C368 `QA-NONCARD-ID01` / `QA-M012-JSON01`）──
def _add_identified_item(listbox: QListWidget, material_id: str,
                         shown: str) -> None:
    """加一行类别定义：**显示文字只供作者阅读**，完整 ID 存进 `UserRole`。

    v1 把显示文字按全角冒号切出 ID，`旗` 与 `旗：一` 这类合法 ID 会被切成
    同一个前缀，编辑静默写到另一条定义。现在选择、操作与刷新后恢复选中
    都读角色值并**精确相等**，文本不再参与判定。
    """
    item = QListWidgetItem(f"{material_id}：{shown}")
    item.setData(Qt.ItemDataRole.UserRole, material_id)
    listbox.addItem(item)


def _selected_definition_id(listbox: QListWidget) -> str | None:
    """当前选中定义的完整 ID（读角色值，不解析显示文字）。"""
    item = listbox.currentItem()
    if item is None:
        return None
    value = item.data(Qt.ItemDataRole.UserRole)
    return value if isinstance(value, str) and value else None


def _select_definition(listbox: QListWidget, material_id: str) -> None:
    """按完整 ID 精确恢复选中（不按显示前缀匹配）。"""
    for row in range(listbox.count()):
        if listbox.item(row).data(Qt.ItemDataRole.UserRole) == material_id:
            listbox.setCurrentRow(row)
            return


def _parse_field_value(raw: str) -> object:
    """字段值输入：合法 JSON 取原类型，其余（含 NaN/Infinity）保留原文。

    `json.loads` 默认接受 Python 的 `NaN`/`Infinity` 扩展，v1 因此把作者输入的
    三个字符 `NaN` 当成非法小数拒掉。按契约的严格常量口径拒绝它们，再落到
    原有的原文字符串分支（C368 `QA-M012-JSON01`）。
    """
    try:
        return json.loads(raw, parse_constant=md._reject_constant)
    except (ValueError, TypeError):
        return raw


class MaterialWindow(QMainWindow):
    """单窗口物料编辑器。"""

    def __init__(self, package_path: str | None = None) -> None:
        super().__init__()
        self.setWindowTitle("卡牌与物料编辑器")
        self.resize(1280, 720)

        self.applied: dict | None = None
        self.path: Path | None = None
        self.current_material_id: str | None = None
        # 形态/牌面下拉上一次绑定的物料（判断"同一物料"以恢复目标选择）
        self._faces_bound_material: str | None = None
        # 牌面草稿的绑定目标与基线样式（载入表单时固定；切换下拉不改它）
        self._face_bound_target: tuple[str, str, str] | None = None
        self._face_bound_style: dict[str, object] = {}
        self._draft_material_id: str | None = None
        self._unsaved_changes = False
        # M005-SOURCE：作者显式选取的**已保存规则工程**（只读来源）。
        # 只放在本窗内存里：不写进物料包、不影响保存状态与卡牌草稿。
        self._reference_path: Path | None = None
        self._reference_project: dict | None = None
        self._reference_diagnostics: list = []

        self._build_ui()
        self._refresh_all()
        if package_path:
            self.open_project(package_path)

    # ── 界面 ──────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        from PySide6.QtWidgets import QTabWidget, QGridLayout
        from PySide6.QtGui import QShortcut, QKeySequence
        from .card_ui import label as heading
        central.setObjectName("workbench")
        outer = QVBoxLayout(central)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(12)

        # 顶部：工程操作
        top = QHBoxLayout()
        top.addWidget(heading("物料编辑器", "title"))
        top.setSpacing(4)
        self.new_button = QPushButton("新建物料包…")
        self.new_button.setToolTip("新建空白物料包  Ctrl+N")
        self.open_button = QPushButton("打开…")
        self.open_button.setToolTip("打开物料包  Ctrl+O")
        self.save_button = QPushButton("保存")
        self.export_button = QPushButton("导出…")
        self.export_button.setShortcut("Alt+E")
        self.export_button.setToolTip("导出完整物料包  Alt+E")
        self.next_revision_button = QPushButton("另存下一版…")
        self.next_revision_button.setToolTip(
            "另存为新文件，版本号加 1")
        # M029：**唯一**能把文件升到 native-author/1.1.0 的入口
        self.new_version_button = QPushButton("另存为 1.1.0…")
        self.new_version_button.setToolTip(
            "另存为支持小数字号的物料包")
        self.card_table_button = QPushButton("批量制牌…")
        for button, key in ((self.new_button, "N"), (self.open_button, "O"),
                            (self.save_button, "S"), (self.card_table_button, "T")):
            button.setShortcut("Alt+" + key)
        for button in (self.new_button, self.open_button, self.save_button,
                       self.export_button,
                       self.card_table_button):
            button.setMinimumHeight(32)
            button.setProperty("toolbar", True)
            top.addWidget(button)

        self.path_label = QLabel("未打开工程")
        self.path_label.setMinimumWidth(0)
        self.path_label.setSizePolicy(QSizePolicy.Policy.Ignored,
                                      QSizePolicy.Policy.Preferred)
        self.draft_badge = heading("未打开工程", "badge")
        top.addStretch()
        top.addWidget(self.path_label, 10)
        top.addWidget(self.draft_badge)
        self.save_button.setProperty("accent", True)
        self.save_button.setToolTip("校验并保存当前输入与所有已应用改动  Ctrl+S")
        self.card_table_button.setToolTip("自定义列与组合，批量生成卡牌，也可批量赋值  Ctrl+T")
        outer.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal, central)

        # 左：模板列表
        left = QWidget(splitter)
        left_layout = QVBoxLayout(left)
        left.setObjectName("library")
        self.library = left
        self.library_layout = left_layout
        left_layout.setContentsMargins(12, 10, 12, 9)
        left_layout.setSpacing(5)
        self.list_title = heading("物料模板", "section")
        library_head = QHBoxLayout()
        library_head.addWidget(self.list_title, 1)
        self.gallery_button = QPushButton("总览与复制…")
        self.gallery_button.setProperty("toolbar", True)
        self.gallery_button.clicked.connect(lambda: self.open_card_gallery())
        library_head.addWidget(self.gallery_button)
        left_layout.addLayout(library_head)
        self.find_card = QLineEdit()
        self.find_card.setPlaceholderText("按名称查找   Ctrl+F")
        self.find_card.setClearButtonEnabled(True)
        self.categories = QComboBox()
        self.categories.setAccessibleName("物料分类")
        self.categories.setToolTip("按类别浏览，选择空类别可新建物料")
        self.categories.currentIndexChanged.connect(lambda: library.select_category(self))
        left_layout.addWidget(self.categories)
        left_layout.addWidget(self.find_card)
        self.template_list = QListWidget(left)
        self.template_list.setMinimumWidth(158)
        self.template_list.setMinimumHeight(42)
        self.template_list.setObjectName("templates")
        self.template_list.setAlternatingRowColors(False)
        self.find_card.textChanged.connect(self._filter_templates)
        self.find_card.returnPressed.connect(self._choose_match)
        self.empty_list = heading("新建或打开物料工程", "muted")
        self.empty_list.setWordWrap(True)
        left_layout.addWidget(self.empty_list)
        left_layout.addWidget(self.template_list, 1)
        left_buttons = QHBoxLayout()
        self.quick_card_button = QPushButton("新建卡牌…")
        self.quick_card_button.setProperty("accent", True)
        self.quick_card_button.setToolTip("按牌名生成正面，可选填点数")
        self.quick_card_button.clicked.connect(self.make_card)
        self.kind_create_button = QPushButton()
        self.kind_create_button.setProperty("accent", True)
        self.kind_create_button.clicked.connect(lambda: library.open_kind(self, library.current_kind(self)))
        left_layout.addWidget(self.kind_create_button)
        left_layout.addWidget(self.quick_card_button)
        self.add_template_button = QPushButton("新建空白卡…")
        self.add_template_button.setMinimumHeight(30)
        self.add_template_button.setProperty("accent", False)
        self.add_template_button.setToolTip("从空白开始，自己添加正面、背面和属性  Ctrl+Shift+N")
        left_buttons.addWidget(self.add_template_button)
        left_layout.addLayout(left_buttons)
        splitter.addWidget(left)

        # 右：详情（可滚动，保证 720 高度下按钮可达）
        self.sections = QTabWidget(splitter)
        self.sections.setDocumentMode(True)
        scroll = QScrollArea()
        self.sections.addTab(scroll, "卡牌属性")
        self.form_scroll = scroll
        scroll.setWidgetResizable(True)
        detail = QWidget(scroll)
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(0, 8, 0, 0)
        self.basic_group = QGroupBox("当前物料")
        self.basic_form = QFormLayout(self.basic_group)
        self.material_id_label = QLabel("—")
        self.material_id_label.setObjectName("section")
        self.material_id_label.setWordWrap(True)
        self.basic_form.addRow("名称", self.material_id_label)
        self.material_id_label.setTextFormat(Qt.TextFormat.PlainText)
        detail_layout.addWidget(self.basic_group)
        detail_layout.addWidget(library.build_details(self))

        # ══ 属性区 ════════════════════════════════════════════════════════
        # 作者在此区**逐项**看到卡牌属性的全部类型入口：已实现的整数可直接编辑，
        # 其余类型就地具名、禁用、并写明条款与去向（v4：不再塞进统一"后续能力"面板）。
        # C510：标题不能还写着「其余待实现」——布尔、枚举与引用入口都已接通，
        # 过时的指引会让作者找不到能用的入口。保留「属性」字样。
        self.integer_group = QGroupBox("游戏属性")
        integer_outer = QVBoxLayout(self.integer_group)
        self.integer_form = QFormLayout()
        integer_outer.addLayout(self.integer_form)
        add_row = QGridLayout()
        self.add_integer_field_button = QPushButton("添加数值…")
        self.add_integer_field_button.setMinimumHeight(30)
        self.add_integer_field_button.setObjectName("addIntegerFieldButton")
        add_row.addWidget(self.add_integer_field_button, 0, 0)
        add_row.addWidget(heading("点数、费用、攻击力等", "muted"), 0, 1)
        # N2b：独立规则工程窗口。**必须 addWidget**，否则只建了对象、作者看不见
        # （我在本轮就犯过这个错：属性存在、click 也生效，但 parent 是 None）。
        self.rules_window_button = QPushButton("规则编辑器…")
        self.rules_window_button.setMinimumHeight(30)
        self.rules_window_button.setObjectName("rulesWindowButton")
        self.rules_window_button.clicked.connect(self.open_rules_window)
        self.rules_window_button.setProperty("toolbar", True)
        self.rules_window_button.setToolTip("设置开局、出牌和计分规则")
        top.insertWidget(top.indexOf(self.draft_badge), self.rules_window_button)
        # 本批类型化字段的入口：打开同一制牌表并定位当前卡
        self.typed_field_button = QPushButton("编辑属性表…")
        self.typed_field_button.setMinimumHeight(30)
        self.typed_field_button.setObjectName("typedFieldButton")
        self.typed_field_button.setToolTip(
            "在制牌表编辑数字（整数）、是或否（布尔）、从选项中挑一个（枚举），也能多选。")
        add_row.addWidget(self.typed_field_button, 1, 0)
        add_row.addWidget(heading("花色、能否交易、多选项等", "muted"), 1, 1)
        add_row.setColumnStretch(1, 1)
        for hint in self.integer_group.findChildren(QLabel):
            hint.setWordWrap(True)
        integer_outer.addLayout(add_row)
        references = QGroupBox("关联属性")
        reference_layout = QVBoxLayout(references)
        example = heading("从规则文件中选择卡牌、地点或其他对象。", "muted")
        example.setWordWrap(True)
        reference_layout.addWidget(example)

        # ── M005-SOURCE：规则来源选择（只读预览）───────────────────────
        # 作者**显式**选一份已保存的规则工程，本窗只读它给出的地点候选，
        # 用来确认"要引用的地点到底属于哪张地图"。来源不进物料包。
        source_row = QHBoxLayout()
        self.reference_source_button = QPushButton("选择规则文件…")
        self.reference_source_button.setMinimumHeight(30)
        self.reference_source_button.setObjectName("referenceSourceButton")
        self.reference_source_button.setToolTip(
            "从规则文件读取可选对象")
        self.reference_source_button.clicked.connect(
            self.choose_reference_source)
        source_row.addWidget(self.reference_source_button)
        self.reference_source_label = QLabel("规则来源：未选择")
        self.reference_source_label.setWordWrap(True)
        self.reference_source_label.setObjectName("referenceSourceLabel")
        source_row.addWidget(self.reference_source_label, 1)
        reference_layout.addLayout(source_row)
        self.reference_source_view = QPlainTextEdit()
        self.reference_source_view.setReadOnly(True)
        self.reference_source_view.setMaximumHeight(110)
        self.reference_source_view.setObjectName("referenceSourceView")
        self.reference_source_view.setPlaceholderText(
            "选一份规则工程后，这里按地图实例列出可引用的地点"
            "（同名地点会分属不同地图）。")
        self.reference_source_view.hide()
        reference_layout.addWidget(self.reference_source_view)
        # M005-REF-UI：引用与引用集合**已接通**——真正可用的入口取代原来的两项占位
        # （「引用字段（ref）」「集合字段（bounded_set）」）。同一个能力不能既留
        # 禁用占位又给可用入口，所以那两项从这里删掉，不是"消失"。
        ref_row = QHBoxLayout()
        self.reference_editor_button = QPushButton("选择关联对象…")
        self.reference_editor_button.setMinimumHeight(30)
        self.reference_editor_button.setObjectName("referenceEditorButton")
        self.reference_editor_button.setToolTip(
            "编辑当前卡的引用或引用集合：先选规则来源，再从真实候选里挑目标；"
            "地点会连所属地图一起显示")
        self.reference_editor_button.clicked.connect(
            lambda: self.open_reference_editor())
        ref_row.addWidget(self.reference_editor_button)
        ref_row.addStretch(1)
        reference_layout.addLayout(ref_row)
        # 属性区待实现项（**就地**说明：条款 / 已有 / 待接）。
        # 条款：native-author/1.0.0 的 cardAttributes 允许 bool/enum/ref/bounded_set/
        #       derived 等 type。
        # 已接的真实入口（**每类一个按钮，不再放重复占位**）：
        #   整数 / 布尔 / 枚举 —— 「编辑属性表…」（typedFieldButton）；
        #   引用与引用集合   —— 「选择关联对象…」（referenceEditorButton），
        #                       单值卡引用还可在选好规则来源后配置重置绑定。
        # 仍不可用的占位（见下）：派生来源、通用重置时点。
        self.attribute_pending_buttons: list[QPushButton] = []
        # General rule-derived values and lifecycle triggers belong to E05a.
        pending = QGridLayout()
        for index, (key, caption, reason) in enumerate((
            ("派生来源", "自动计算属性", "用表达式计算属性值，如基础点数加上奖励。"),
            ("重置时点", "重置时机", "通用重置时机尚未开放。单张关联卡的重置可在「选择关联对象」中设置。"),
        )):
            button = QPushButton(caption)
            button.setEnabled(False)
            button.setToolTip(reason)
            button.setObjectName("pending__" + key)
            self.attribute_pending_buttons.append(button)
            pending.addWidget(button, 0, index)

        self.rename_material_button = QPushButton("更改物料标识…")
        self.rename_material_button.clicked.connect(lambda: self.rename_definition(False))
        self.basic_form.addRow(self.rename_material_button)
        self.rename_field_button = QPushButton("重命名属性…")
        self.rename_field_button.clicked.connect(lambda: self.rename_definition(True))
        add_row.addWidget(self.rename_field_button, 2, 0)

        detail_layout.addWidget(self.integer_group)
        self.reference_group = references
        detail_layout.addWidget(references)

        self.readonly_group = QGroupBox("其他属性（只读）")
        self.readonly_form = QFormLayout(self.readonly_group)
        detail_layout.addWidget(self.readonly_group)
        future = QGroupBox("物料与属性  ·  开发中")
        QVBoxLayout(future).addLayout(pending)
        # 高级项只在设置页展示，第一次制牌不需要展开。

        # ══ 牌面区 ════════════════════════════════════════════════════════
        self.face_group = QGroupBox("形态与牌面")
        face_layout = QVBoxLayout(self.face_group)
        tip = heading("同一形态可包含正面（front）和背面（back）。", "muted")
        tip.setWordWrap(True)
        face_layout.addWidget(tip)
        row = QHBoxLayout()
        row.addWidget(QLabel("形态"))
        self.form_combo = QComboBox()
        self.form_combo.setMinimumWidth(96)
        row.addWidget(self.form_combo)
        self.add_form_button = QPushButton("新增形态…")
        row.addWidget(self.add_form_button)
        row.addSpacing(12)
        row.addWidget(QLabel("牌面"))
        self.face_combo = QComboBox()
        self.face_combo.setMinimumWidth(96)
        row.addWidget(self.face_combo)
        self.add_face_button = QPushButton("新增牌面…")
        row.addWidget(self.add_face_button)
        row.addStretch(1)
        face_layout.addLayout(row)

        image_row = QHBoxLayout()
        self.import_image_button = QPushButton("添加图片…")
        self.import_image_button.setMinimumHeight(30)
        self.import_image_button.setToolTip("从电脑选择图片，用于当前牌面")
        image_row.addWidget(self.import_image_button)
        # M007：素材页（列出/导入/补交/删除），与上面"绑定到当前面"分开
        self.asset_library_button = QPushButton("素材库…")
        self.asset_library_button.setMinimumHeight(30)
        self.asset_library_button.setToolTip(
            "查看工程里的全部图片素材：导入、补交字节、删除；正被使用的素材不能删")
        self.asset_library_button.setProperty("toolbar", True)
        top.insertWidget(top.indexOf(self.path_label), self.asset_library_button)
        # M011：地图定义（新建地图 / 地点增删改），与素材库分开
        self.map_editor_button = QPushButton("地图定义…")
        self.map_editor_button.setMinimumHeight(30)
        self.map_editor_button.setToolTip(
            "新建地图、输入地点、追加/重命名/删除地点；改动先作草稿，保存才落盘")
        image_row.addWidget(self.map_editor_button)
        # M012：棋子定义（新建 / 改字段）。外观沿用本窗口已有的形态/牌面/面样式编辑
        self.pawn_editor_button = QPushButton("棋子定义…")
        self.pawn_editor_button.setMinimumHeight(30)
        self.pawn_editor_button.setToolTip(
            "新建棋子、给棋子加/改扩展字段；外观请用上面的形态/牌面与面样式编辑")
        image_row.addWidget(self.pawn_editor_button)
        # M013：旗帜/设施定义（同为 site_piece），与棋子分开
        self.site_editor_button = QPushButton("旗帜/设施定义…")
        self.site_editor_button.setMinimumHeight(30)
        self.site_editor_button.setToolTip(
            "新建旗帜或设施、加/改扩展字段；外观请用上面的形态/牌面与面样式编辑")
        image_row.addWidget(self.site_editor_button)
        # M014：资源 / 骰子 / 状态标记（一个入口，按类别切换）
        self.family_editor_button = QPushButton("资源/骰子/标记…")
        self.family_editor_button.setMinimumHeight(30)
        self.family_editor_button.setToolTip(
            "新建或编辑资源、骰子、状态标记；外观请用上面的形态/牌面与面样式编辑")
        image_row.addWidget(self.family_editor_button)
        self.image_info_label = QLabel("还没有放图片")
        self.image_info_label.setWordWrap(True)
        image_row.addWidget(self.image_info_label, 1)
        face_layout.addLayout(image_row)
        self.image_preview = QLabel("（无图片）")
        self.image_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_preview.setMinimumHeight(84)
        self.image_preview.setObjectName("muted")
        self._build_face_style_form(face_layout)
        face_layout.addWidget(heading("原图", "muted"))
        face_layout.addWidget(self.image_preview)
        # M029 已提供显示名、复制和删除单面。更改稳定标识仍需同步布局引用。
        # 旧网页 maDeleteForm 删除整套形态，maRebuild 清空外观草稿，均与删除单面分开。
        face_future = QGroupBox("牌面管理")
        upcoming = QHBoxLayout(face_future)
        self.face_pending_buttons = []
        self.face_management_buttons = []
        for key, caption in (("rename", "更改牌面标识…"), ("remove", "删除形态…"), ("reset", "重建牌面…")):
            button = QPushButton(caption)
            button.clicked.connect(lambda checked=False, op=key: self.manage_appearance(op))
            upcoming.addWidget(button)
            self.face_management_buttons.append(button)
        # M030-MATERIAL-ENTRY-C450：这一项**已接**——位置属于规则工程的布局，
        # 所以按钮只是把作者带去布局工作台，物料文件一字不动。
        self.layout_position_button = QPushButton("牌面布局位置…")
        self.layout_position_button.setObjectName("materialLayoutEntry")
        self.layout_position_button.setToolTip(
            "在规则编辑器中调整牌面位置")
        self.layout_position_button.clicked.connect(
            self.open_layout_position)
        face_layout.addWidget(self.layout_position_button)
        face_layout.addWidget(face_future)
        self.face_scroll = QScrollArea()
        self.face_scroll.setWidgetResizable(True)
        self.face_scroll.setWidget(self.face_group)
        self.sections.addTab(self.face_scroll, "牌面设计")
        other = QWidget()
        other_layout = QVBoxLayout(other)
        other_layout.addWidget(heading("其他物料", "section"))
        self.other_editors = QGridLayout()
        for i, button in enumerate((self.map_editor_button, self.pawn_editor_button,
                                    self.site_editor_button, self.family_editor_button)):
            image_row.removeWidget(button)
            self.other_editors.addWidget(button, i // 2, i % 2)
        other_layout.addLayout(self.other_editors)
        other_scroll = QScrollArea()
        other_scroll.setWidgetResizable(True)
        other_scroll.setWidget(other)
        self.sections.addTab(other_scroll, "其他物料与设置")

        # ══ 能力区（有可见标题，独立分组）════════════════════════════════
        # 条款：模板能力（methods/markers/events）是卡牌可被调用/触发的能力声明。
        # 已有：物料文件里只保留依赖清单，不解析执行。
        # 待接：能力绑定编辑器，随能力编辑工单；N4/N5 负责消费者。
        self.capability_group = QGroupBox("物料能力")
        capability_layout = QVBoxLayout(self.capability_group)
        self.bind_capability_button = QPushButton("绑定模板能力（开发中）")
        self.bind_capability_button.setEnabled(False)
        self.bind_capability_button.setToolTip("为模板关联动作、标记和事件。")
        self.bind_capability_button.setObjectName("pending__能力绑定")
        capability_layout.addWidget(self.bind_capability_button)
        self.capability_pending_buttons = [self.bind_capability_button]
        # M024（C383 派给前向）：形态变换方法 T.FORM 对已声明字段的 set 写权限。
        # 这是当前**已支持**的唯一能力类型（0.2.9 有编译与运行消费）。
        self.form_write_button = QPushButton("形态写权限…")
        self.form_write_button.setToolTip("选择切换形态时允许修改的属性")
        self.form_write_button.clicked.connect(
            lambda: self.edit_form_write_dialog())
        capability_layout.addWidget(self.form_write_button)
        self.transitions_button = QPushButton("初始形态与转换…")
        self.transitions_button.clicked.connect(self.edit_transitions)
        capability_layout.addWidget(self.transitions_button)
        other_layout.addWidget(self.capability_group)
        other_layout.addWidget(heading("工程版本", "section"))
        other_layout.addWidget(self.next_revision_button)
        other_layout.addWidget(self.new_version_button)
        other_layout.addWidget(future)
        for note in self.capability_group.findChildren(QLabel):
            note.setWordWrap(True)
        other_layout.addStretch(1)
        detail_layout.addStretch(1)
        scroll.setWidget(detail)
        self.proof = QWidget(splitter)
        self.proof.setObjectName("proof")
        proof_layout = QVBoxLayout(self.proof)
        proof_layout.setContentsMargins(12, 14, 12, 12)
        self.proof_title = heading("牌面预览", "section")
        proof_layout.addWidget(self.proof_title)
        self.preview_hint = heading("请选择一张卡", "muted")
        self.preview_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.preview_hint.setWordWrap(True)
        self.preview_hint.setMaximumHeight(40)
        proof_layout.addWidget(self.preview_hint)
        self.face_preview.setFixedSize(208, 278)
        proof_layout.addWidget(self.face_preview, 0, Qt.AlignmentFlag.AlignHCenter)
        proof_layout.addWidget(self.face_preview_state_label)
        self.design_button = QPushButton("编辑牌面…")
        self.design_button.clicked.connect(self.design_appearance)
        preview_actions = QHBoxLayout()
        self.zoom_button = QPushButton("放大")
        self.zoom_button.clicked.connect(lambda: self.open_card_gallery(zoom=True))
        self.face_preview.enlarge.connect(self.zoom_button.click)
        preview_actions.addWidget(self.design_button)
        preview_actions.addWidget(self.zoom_button)
        proof_layout.addLayout(preview_actions)
        proof_layout.addStretch(1)
        self.proof.setMaximumWidth(265)
        self.panes = splitter
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(10)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([218, 680, 250])
        self.welcome = QWidget()
        self.welcome.setObjectName("sheet")
        start = QHBoxLayout(self.welcome)
        start.setContentsMargins(36, 28, 36, 28)
        start.addStretch()
        panel = QWidget()
        panel.setMaximumWidth(740)
        choices = QVBoxLayout(panel)
        choices.setSpacing(14)
        choices.addWidget(heading("新建卡牌", "hero"))
        cards = QHBoxLayout()
        self.first_card_button = QPushButton("单张制牌…")
        self.first_card_button.setProperty("accent", True)
        self.first_card_button.clicked.connect(self.make_card)
        self.start_batch_button = QPushButton("批量制牌…")
        self.start_batch_button.clicked.connect(lambda: self._open_in_package(self.open_card_table))
        for button in (self.first_card_button, self.start_batch_button):
            button.setMinimumHeight(44)
            cards.addWidget(button)
        choices.addLayout(cards)
        choices.addSpacing(12)
        choices.addWidget(heading("其他物料", "section"))
        self.start_editors = QGridLayout()
        self.start_editors.setSpacing(10)
        choices.addLayout(self.start_editors)
        start.addWidget(panel, 6, Qt.AlignmentFlag.AlignVCenter)
        start.addStretch()
        outer.addWidget(self.welcome, 1)
        outer.addWidget(splitter, 1)

        # 底部：应用/放弃 + 状态
        bottom = QHBoxLayout()
        self.apply_button = QPushButton("应用到草稿")
        self.apply_button.setShortcut("Alt+A")
        self.discard_button = QPushButton("放弃修改")
        self.discard_button.setShortcut("Alt+D")
        for button in (self.apply_button, self.discard_button):
            button.setMinimumHeight(34)
            bottom.addWidget(button)
        bottom.addSpacing(8)
        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setMinimumWidth(120)
        self.status_label.setWordWrap(True)
        self.status_label.hide()
        bottom.addWidget(self.status_label, 2)
        self.apply_button.setToolTip("应用当前更改  Ctrl+Enter")
        self.discard_button.setToolTip("恢复当前卡上次应用的值，保留其他已应用修改。")
        for key, slot in (("Ctrl+S", self.save_button.click), ("Ctrl+T", self.card_table_button.click),
                          ("Ctrl+F", self.find_card.setFocus), ("Ctrl+O", self.open_button.click),
                          ("Ctrl+N", self.new_button.click), ("Ctrl+Shift+N", self.add_template_button.click),
                          ("Ctrl+Return", self._apply_from_keyboard)):
            QShortcut(QKeySequence(key), self).activated.connect(slot)
        outer.addLayout(bottom)

        # 信号
        self.new_button.clicked.connect(self.new_project)
        self.open_button.clicked.connect(lambda: self.open_project_dialog())
        self.save_button.clicked.connect(self.save_project)
        self.export_button.clicked.connect(lambda: self.export_package_dialog())
        self.next_revision_button.clicked.connect(
            lambda: self.save_next_revision_dialog())
        self.new_version_button.clicked.connect(
            lambda: self.save_as_new_version_dialog())
        self.card_table_button.clicked.connect(lambda: self.open_card_table())
        self.add_template_button.clicked.connect(self.add_template_dialog)
        self.add_integer_field_button.clicked.connect(self.add_integer_field_dialog)
        self.typed_field_button.clicked.connect(self.open_typed_field_editor)
        self.add_form_button.clicked.connect(self.add_form_dialog)
        self.add_face_button.clicked.connect(self.add_face_dialog)
        self.import_image_button.clicked.connect(self.import_image_dialog)
        self.asset_library_button.clicked.connect(
            lambda: self._open_in_package(self.open_asset_library))
        # 启动页与已打开物料包共用同一组按钮和处理函数。
        self.material_actions = (
            (self.map_editor_button, "open_map_editor"),
            (self.pawn_editor_button, "open_pawn_editor"),
            (self.site_editor_button, "open_site_editor"),
            (self.family_editor_button, "open_family_editor"),
        )
        for button, action in self.material_actions:
            button.clicked.connect(lambda _checked=False, name=action:
                                   self._open_in_package(getattr(self, name)))
        self.apply_button.clicked.connect(self.apply_current)
        self.discard_button.clicked.connect(self.reload_current)
        self.template_list.currentItemChanged.connect(self._on_template_changed)
        self.form_combo.currentTextChanged.connect(self._on_form_changed)
        self.face_combo.currentTextChanged.connect(self._on_face_changed)

        from .assistant_sidebar import EditorSurface
        self.surface = EditorSurface(self, top, self._assistant_context, on_width=self._fit_material_panels)
        self.assistant = self.surface.panel
        self.sections.currentChanged.connect(self.assistant.sync)
        from .feature_directory import show_directory
        self.home_action = self.menuBar().addAction("返回首页")
        self.home_action.setToolTip("关闭当前物料包，返回首页")
        self.home_action.triggered.connect(self.return_home)
        self.directory_action = self.menuBar().addAction("功能导航…")
        self.directory_action.triggered.connect(lambda: show_directory(self))
        self.trial_action = self.menuBar().addAction("试用物料…")
        self.trial_action.triggered.connect(self.open_material_trial)
        from .exchange_files import recover
        self.restore_asset_action = self.menuBar().addAction("修复缺图物料包…")
        self.restore_asset_action.triggered.connect(lambda: recover(self))

    def open_material_trial(self):
        from .material_trial import MaterialTrial
        if self.applied is None:
            path = Path(__file__).with_name("examples") / "island-trial.json"
            try:
                sample = md.read_material_package(path.read_text(encoding="utf-8"))
            except OSError as error:
                self._set_status(f"示例读取失败：{error}", error=True)
                return
            if not sample.ok:
                self._set_status("；".join(map(str, sample.diagnostics)), error=True)
                return
            trial = MaterialTrial(sample.package, parent=self, source="海岛旅行棋示例", allow_copy=True)
            if trial.exec() and self.applied is None:
                self.assistant.new_document()
                self.applied, self.path, self.current_material_id = sample.package, None, "行进骰"
                self._reset_face_editor_binding()
                self.clear_reference_source()
                self._mark_unsaved()
                self._refresh_all()
                self.sections.setCurrentIndex(0)
                self._set_status("已从示例新建物料包，点「保存」选择自己的文件。")
            trial.deleteLater()
            return
        candidate = self.prepare_current_candidate()
        # Draft errors should not prevent trying unrelated items or force an apply.
        source = "物料草稿" if candidate.ok else "已应用版本（当前输入有误）"
        trial = MaterialTrial(candidate.package if candidate.ok else self.applied,
                              self.current_material_id, self, source=source)
        trial.exec()
        trial.deleteLater()

    def return_home(self):
        if self.applied is None or self.confirm_leave_pending("返回首页") == "cancel":
            return
        self.assistant.new_document()
        self.applied = self.path = self.current_material_id = None
        self._reset_face_editor_binding()
        self._mark_saved()
        self.clear_reference_source()
        self.sections.setCurrentIndex(0)
        self._refresh_all()

    def _apply_from_keyboard(self):
        if not self.assistant.request.hasFocus():
            self.apply_button.click()

    def _assistant_context(self):
        from .assistant_sidebar import EditorContext
        name = self.path.name if self.path else str((self.applied or {}).get("packageId", ""))
        identity = self.current_material_id
        target = self._bound_face_target()
        selected = identity or ""
        if target and target[0] == identity:
            selected = self.preview_hint.text()
        return EditorContext(name, selected, self.sections.tabText(self.sections.currentIndex())
                             if self.applied is not None else "物料编辑器",
                             self.draft_badge.text() if self.applied is not None else "",
                             target if target and target[0] == identity else (identity,),
                             self.applied is not None)

    # ── 状态与刷新 ────────────────────────────────────────────────────────
    def _fit_material_panels(self, width):
        compact = width < 1080
        if compact == getattr(self, "_compact", None):
            return
        self._compact = compact
        if compact:
            self.library_layout.addWidget(self.proof)
            self.face_preview.setFixedSize(90, 120)
            self.proof.layout().setContentsMargins(0, 2, 0, 2)
        else:
            self.panes.addWidget(self.proof)
            self.proof.layout().setContentsMargins(12, 14, 12, 12)
            self.face_preview.setFixedSize(208, 278)
        self.proof.show()
        self.panes.setSizes([214, max(400, width - (260 if compact else 515)), 250])

    def _filter_templates(self):
        needle = self.find_card.text().strip().casefold()
        count = 0
        for i in range(self.template_list.count()):
            item = self.template_list.item(i)
            kind = self.categories.currentData()
            matched = (not kind or kind == item.data(library.KIND_ROLE)) and needle in item.text().casefold()
            item.setHidden(not matched)
            count += int(matched)
        self.list_title.setText(f"物料 {count}/{self.template_list.count()}")
        self.empty_list.setVisible(count == 0)
        self.empty_list.setText("没有匹配的模板" if needle else
                                "暂无物料" if self.applied
                                else "先新建或打开物料工程。")

    def _choose_match(self):
        for i in range(self.template_list.count()):
            if not self.template_list.item(i).isHidden():
                self.template_list.setCurrentRow(i)
                self.find_card.clear()
                self.template_list.setFocus()
                break

    def _show_draft_state(self):
        if not hasattr(self, "face_preview"):
            return
        if self.applied is None:
            text = "未打开工程"
        elif self.pending_state()["unapplied"]:
            text = "输入待应用"
        elif self._unsaved_changes or self.path is None:
            text = "尚未保存"
        else:
            text = "已保存"
        self.draft_badge.setText(text)
        tone(self.draft_badge, "pending" if text in ("尚未保存", "输入待应用") else "")

        if hasattr(self, "assistant"):
            self.assistant.sync()

    def _locate_invalid_input(self):
        for name, edit in self.integer_edits.items():
            if not md.set_integer_default(self.applied, self.current_material_id, name, edit.text()).ok:
                self.sections.setCurrentIndex(0)
                self.form_scroll.ensureWidgetVisible(edit)
                edit.setFocus()
                edit.selectAll()
                return
        _, _, problems = self.collect_face_style_edits()
        if problems:
            self.sections.setCurrentIndex(1)
            message = str(problems[0])
            for key, widget in (("fontSize", self.face_font_size_edit),
                                ("backgroundColor", self.face_background_edit),
                                ("color", self.face_color_edit), ("text", self.face_text_edit)):
                if key in message:
                    self.face_scroll.ensureWidgetVisible(widget)
                    widget.setFocus()
                    widget.selectAll()
                    break

    def _set_status(self, message: str, error: bool = False) -> None:
        prefix = "错误：" if error else ""
        tone(self.status_label, "error" if error else "")
        self.status_label.setText(prefix + message)
        self.status_label.setVisible(bool(message))
        self._show_draft_state()

    # ── M005-SOURCE：规则来源选择与只读地点预览 ────────────────────────
    def choose_reference_source(self) -> bool:
        """「选择规则文件…」：让作者挑一份已保存的规则工程。

        取消时给一句简短说明并**保留**原来源（不清空、不报错）。
        """
        path, _selected = QFileDialog.getOpenFileName(
            self, "选择规则来源（已保存的规则工程）", "", REFERENCE_FILTER)
        if not path:
            self._set_status("未选择规则来源（原来源保持不变）")
            return False
        return self.load_reference_source(path)

    def load_reference_source(self, path: str | Path) -> bool:
        """读一份已保存的规则工程作**只读来源**；失败保留原来源。

        只走已签收的 `material_refs.read_reference_source`：
        成功才替换本窗内存里的来源路径与解析结果；取消、诊断或读失败都
        **保留原来源**，并在状态区指出原因。
        """
        target = Path(path)
        try:
            text = target.read_text(encoding="utf-8")
        except OSError as error:
            self._set_status(f"读不到规则来源：{error}（原来源保持不变）",
                             error=True)
            return False
        result = mr.read_reference_source(text)
        if not result.ok:
            reasons = "；".join(
                f"{one.path} {one.message}" for one in result.diagnostics[:3])
            self._reference_diagnostics = list(result.diagnostics)
            self._set_status(
                f"规则来源不可用（原来源保持不变）：{reasons}", error=True)
            return False
        self._reference_path = target
        self._reference_project = result.package
        self._reference_diagnostics = []
        self._refresh_reference_preview()
        maps = len({one["mapId"] for one in self._reference_location_candidates()})
        self._set_status(
            f"已选择规则来源 {target.name}（{maps} 张地图的地点候选，只读）")
        return True

    def clear_reference_source(self) -> None:
        """丢掉本次来源（换物料工程时用；取消切换**不**走这里）。"""
        self._reference_path = None
        self._reference_project = None
        self._reference_diagnostics = []
        self._refresh_reference_preview()

    def reference_source_path(self) -> Path | None:
        """当前来源路径；没有就是 `None`（供窗口与测试读）。"""
        return self._reference_path

    def _reference_location_candidates(self) -> list[dict]:
        """当前来源的地点候选；没有来源时是空列表。"""
        if self._reference_project is None:
            return []
        found = mr.reference_candidates(self._reference_project, "location")
        return [one for one in found if isinstance(one, dict)]

    def _refresh_reference_preview(self) -> None:
        """把来源与**按地图实例分组**的地点候选画到只读区。

        分组是刻意的：`boardA/port` 与 `boardB/port` 地名相同，
        只有连同所属地图一起看，作者才分得清自己要引用哪一张。
        """
        view = getattr(self, "reference_source_view", None)
        label = getattr(self, "reference_source_label", None)
        if view is None or label is None:
            return
        if self._reference_project is None or self._reference_path is None:
            view.hide()
            label.setText("规则来源：未选择")
            view.setPlainText("")
            return
        candidates = self._reference_location_candidates()
        view.show()
        label.setText(f"规则来源：{self._reference_path.name}")
        if not candidates:
            view.setPlainText(
                f"来源 {self._reference_path.name} 没有地点候选"
                "（工程里没有地图实例，或地图定义没有地点）")
            return
        grouped: dict[str, list[str]] = {}
        for one in candidates:
            grouped.setdefault(str(one.get("mapId")), []).append(
                str(one.get("locationId")))
        lines = [f"来源：{self._reference_path.name}",
                 f"地点候选 {len(candidates)} 项，分属 {len(grouped)} 张地图："]
        for map_id, names in grouped.items():
            lines.append(f"  {map_id}：{'、'.join(names)}")
        view.setPlainText("\n".join(lines))


    def _mark_unsaved(self) -> None:
        self._unsaved_changes = True
        name = self.path.name if self.path else "（未保存）"
        self.path_label.setText(self.path.name if self.path else str((self.applied or {}).get("packageId", "新工程")))
        self.setWindowTitle(f"物料工程 — {name} *")

    def _mark_saved(self) -> None:
        self._unsaved_changes = False
        name = self.path.name if self.path else "（未保存）"
        self.path_label.setText(self.path.name if self.path else str((self.applied or {}).get("packageId", "未打开工程")))
        self.path_label.setToolTip(str(self.path) if self.path else "")
        self.setWindowTitle(f"物料工程 — {name}")

    def _current_format_version(self) -> str:
        """当前已应用文件/草稿的 `formatVersion`（没有就是 1.0.0 的语义）。"""
        surface = self.applied if isinstance(self.applied, dict) else None
        if not surface:
            return "1.0.0"
        return str(surface.get("formatVersion") or "1.0.0")

    # ── M029 第 3 项：命名面的改显示名 / 复制 / 删除 ───────────────────
    def _face_operation_target(self):
        """取当前目标的 (物料 id, formId, faceId)；取不到就报原因。

        注意 `_face_style_target()` 返回的是**三元组**，不是字典（我第一版当成字典，实测炸掉）。
        """
        target = self._face_style_target()
        if not isinstance(target, tuple) or len(target) != 3:
            return None, "先在上表选一个物料与面"
        material_id, form_id, face_id = target
        if not all(isinstance(one, str) and one
                   for one in (material_id, form_id, face_id)):
            return None, "当前目标缺少完整的面身份（物料 / 形态 / 面）"
        return (material_id, form_id, face_id), ""

    def _run_face_operation(self, operation: str, value: str | None,
                            what: str) -> bool:
        """执行一次命名面操作：先守草稿，再改候选，最后按原流程采用。"""
        target, reason = self._face_operation_target()
        if target is None:
            self.face_operations_label.setText(f"{what}：{reason}")
            return False
        # C373 `QA-M029-DRAFT01`：`_guard_face_draft` 返回**字符串**
        # （"proceed"/"applied"/"discarded"/"cancelled"），`"cancelled"` 是真值，
        # 原来用 `if not ...` 判断会把它当成"可以继续"，于是作者选「取消」后
        # 仍然改名并把字号框还原。这里显式比较返回值。
        verdict = self._guard_face_draft(what)
        if verdict == "cancelled":
            self.face_operations_label.setText(f"{what}：已取消（草稿与目标都保留）")
            return False
        from . import layout_assets
        result = layout_assets.change_named_face(
            self.applied, target[0], target[1], target[2], operation, value,
            project=self.applied)
        if not result.ok:
            self.face_operations_label.setText(
                f"{what}被拒：" + "；".join(
                    str(one) for one in result.diagnostics[:2]))
            self._set_status(f"{what}被拒（工程未变）", error=True)
            return False
        # `_adopt_candidate` 是**无返回值**方法（返回 None），不能当开关用
        self._adopt_candidate(result.package)
        self.face_operations_label.setText(f"{what}完成 · {value if operation == 'copy' else target[2]}")
        return True

    def rename_current_face(self) -> bool:
        """改显示名：写 `face.displayName`，三个稳定 ID 与样式都不动。"""
        text = self.face_display_name_edit.text()
        return self._run_face_operation("rename", text, "改显示名")

    def copy_current_face(self) -> bool:
        """复制面：value 是新的 faceId，整面深拷贝、共用同一个图片 ID。"""
        from PySide6.QtWidgets import QInputDialog
        new_id, ok = QInputDialog.getText(
            self, "复制牌面", "新牌面标识")
        if not ok or not new_id.strip():
            self.face_operations_label.setText("复制面：已取消")
            return False
        return self._run_face_operation("copy", new_id.strip(), "复制面")

    def remove_current_face(self) -> bool:
        """删除面：被布局元素引用或这是最后一个面时拒绝并说明。"""
        return self._run_face_operation("remove", None, "删除面")

    def _parse_font_size_text(self, text: str):
        """把字号输入解析成要写进样式的值；返回 `(值, 诊断或 None)`。

        - **1.1.0**：接收 `12.5` 这类小数——按 1.1.0 的十进制约定核对
          （`>0`、`<=9007199254740991`、可经浏览器最短往返），作者数值原样保留；
          只在绘制时才换算成像素。
        - **1.0.0**：仍只接受正安全整数；输入小数时**不取整**，而是提示
          走显式「另存为 1.1.0…」再写小数（细则的升级次序）。
        """
        stripped = text.strip()
        if not stripped:
            return None, md.Diagnostic("$.style.fontSize", "字号不能是空的")
        if self._current_format_version() == md.NEW_FORMAT_VERSION:
            from decimal import Decimal, InvalidOperation
            try:
                number = Decimal(stripped)
            except (InvalidOperation, ValueError):
                return None, md.Diagnostic(
                    "$.style.fontSize", f"字号不是合法的数字：{stripped}")
            from . import decimal_numbers
            try:
                token = decimal_numbers.font_number(number, "$.style.fontSize")
            except decimal_numbers.DecimalLexemeError as error:
                return None, md.Diagnostic("$.style.fontSize", error.message)
            return float(token), None
        try:
            return int(stripped), None
        except ValueError:
            return None, md.Diagnostic(
                "$.style.fontSize",
                "native-author/1.0.0 只接受正安全整数；"
                "要写字号 12.5 请先显式「另存为 1.1.0…」再输入")

    def _refresh_all(self) -> None:
        self._refresh_templates()
        self._refresh_detail()
        # 换工程/换模板后必须重新绑定牌面草稿身份（否则 collect 找不到目标）
        if hasattr(self, "face_text_edit"):
            self._refresh_face_style_form()
        opened = self.applied is not None
        self.home_action.setVisible(opened)
        self.trial_action.setText("试用物料…" if opened else "试用海岛旅行棋示例…")
        self.welcome.setVisible(not opened)
        if opened != getattr(self, "_package_open", None):
            self._package_open = opened
            grid = self.other_editors if opened else self.start_editors
            for index, (button, _) in enumerate(self.material_actions):
                grid.addWidget(button, index // 2, index % 2)
                button.show()
        self.path_label.setVisible(opened)
        self.draft_badge.setVisible(opened)
        self.panes.setVisible(opened)
        for control in (self.apply_button, self.discard_button, self.save_button,
                        self.export_button, self.card_table_button):
            control.setVisible(opened)
        if not opened:
            self.first_card_button.setFocus()
            self.status_label.clear()
        self.add_template_button.setEnabled(opened)
        self.card_table_button.setEnabled(self.applied is not None)
        self._show_draft_state()
        self.save_button.setEnabled(self.applied is not None)
        self.export_button.setEnabled(self.applied is not None)
        self.next_revision_button.setEnabled(self.applied is not None)
        # 已经是 1.1.0 就没有可升级的
        self.new_version_button.setEnabled(
            self.applied is not None
            and self._current_format_version() != md.NEW_FORMAT_VERSION)

    def _refresh_templates(self) -> None:
        current = self.current_material_id
        self.template_list.blockSignals(True)
        self.template_list.clear()
        library.populate(self)
        self.template_list.blockSignals(False)
        self.find_card.clear()
        self._filter_templates()
        if current is not None:
            for row in range(self.template_list.count()):
                item = self.template_list.item(row)
                if item.data(Qt.ItemDataRole.UserRole) == current:
                    self.template_list.setCurrentItem(item)
                    break
        if self.template_list.count() == 0:
            self.current_material_id = None
        elif self.template_list.currentItem() is None:
            self.template_list.setCurrentRow(0)

    def _clear_form(self, form: QFormLayout) -> None:
        while form.rowCount() > 0:
            form.removeRow(0)

    # ── 程序性重绘：屏蔽切换信号（C352 第 3 步）────────────────────────────
    def _block_face_switches(self) -> None:
        """程序性重绘前后屏蔽 form/face 下拉的信号（**可嵌套计数**）。

        重绘会清空并重填下拉、再恢复索引；这些都会发 currentTextChanged，
        被"有草稿要确认"的门捕获，于是作者点一次应用却看到多出来的切换确认。
        真实作者切换不经过这里，确认逻辑本身没被削弱。

        用计数而不是直接 blockSignals(True/False)：`_refresh_faces` 与
        `_refresh_face_combo` 内部也各自配对调用 blockSignals，
        内层的 False 会把外层屏蔽冲掉（实测：总放弃仍弹一次确认）。
        """
        self._face_switch_block_depth = getattr(self, "_face_switch_block_depth", 0) + 1
        if self._face_switch_block_depth == 1:
            self.form_combo.blockSignals(True)
            self.face_combo.blockSignals(True)

    def _unblock_face_switches(self) -> None:
        depth = getattr(self, "_face_switch_block_depth", 0)
        if depth <= 0:
            return
        self._face_switch_block_depth = depth - 1
        if self._face_switch_block_depth == 0:
            self.form_combo.blockSignals(False)
            self.face_combo.blockSignals(False)

    def _refresh_detail(self) -> None:
        self._refresh_readonly_and_integer()
        self._refresh_faces()
        self._refresh_image_preview()

    def _refresh_readonly_and_integer(self) -> None:
        library.show_details(self)
        self._clear_form(self.integer_form)
        self._clear_form(self.readonly_form)
        material_id = self.current_material_id
        self.integer_edits: dict[str, QLineEdit] = {}
        if self.applied is None or material_id is None:
            self.material_id_label.setText("—")
            self.integer_form.addRow(QLabel("（先新建或打开物料工程）"))
            self.readonly_form.addRow(QLabel("—"))
            return
        self.material_id_label.setText(material_id)
        if library.current_kind(self) != "card":
            return
        material = md.find_material(self.applied, material_id) or {}
        attributes = (material.get("body") or {}).get("cardAttributes") or {}
        integers = md.integer_fields(self.applied, material_id)
        if not integers:
            self.integer_form.addRow(QLabel("暂无数值属性"))
        for name in integers:
            declaration = attributes.get(name) or {}
            default = declaration.get("default", 0)
            edit = QLineEdit(str(default))
            edit.setMinimumHeight(28)
            edit.setObjectName(f"integer__{name}")
            edit.textChanged.connect(self._show_draft_state)
            self.integer_edits[name] = edit
            caption = NUMBER_NAMES.get(name)
            edit.setToolTip(f"规则里使用的代号为 {name}")
            self.integer_form.addRow(caption if caption and caption not in integers else name, edit)
        readonly = md.readonly_fields(self.applied, material_id)
        self.readonly_group.setVisible(bool(readonly))
        if not readonly:
            self.readonly_form.addRow(QLabel("暂时没有其他属性。"))
        for name, kind in readonly:
            declaration = attributes.get(name) or {}
            detail = json.dumps(declaration, ensure_ascii=False, sort_keys=True)
            default = declaration.get("default")
            def display(value):
                if isinstance(value, dict) and "locationId" in value:
                    return f"{value.get('mapId', '')} / {value['locationId']}"
                if isinstance(value, list):
                    return "、".join(display(entry) for entry in value) or "尚未选择"
                if isinstance(value, bool):
                    return "是" if value else "否"
                return "未设置" if value is None else str(value)
            title = {"ref": "关联对象", "bounded_set": "多选", "bool": "是或否",
                     "enum": "单选", "integer": "整数"}.get(kind, kind)
            if declaration.get("source") == "derived" or kind == "derived":
                title = "自动计算"
            label = QLabel(f"{title}  ·  {display(default)}")
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setToolTip(detail)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.readonly_form.addRow(name, label)

    def _current_selection(self) -> tuple[str, str]:
        """当前的 (formId, faceId) —— 用于重绘后**恢复同身份目标**。"""
        return self.form_combo.currentText(), self.face_combo.currentText()

    def _face_exists(self, material_id: str | None, form_id: str, face_id: str) -> bool:
        if self.applied is None or material_id is None or not form_id:
            return False
        material = md.find_material(self.applied, material_id) or {}
        forms = ((material.get("body") or {}).get("appearance") or {}).get("forms") or []
        form = next((one for one in forms if str(one.get("formId")) == form_id), None)
        if form is None:
            return False
        if not face_id:
            return True
        return any(str(one.get("faceId")) == face_id for one in (form.get("faces") or []))

    def _refresh_faces(self) -> None:
        """刷新形态/牌面下拉，并**恢复同身份目标**（C347 `QA-N2A-FACE-SELECTION01`）。

        规则（细则第 3 步）：
        - 同一工程、同一物料、且原 formId/faceId 仍合法 → **恢复原选择**；
        - 新增形态/牌面成功后由调用方显式 `select_face()` 选新目标；
        - 导图/应用/保存后的重绘**保原目标**，不回首项；
        - 真实换物料/换工程 → 按新入口走，**不借旧身份的首项**来掩盖"该物料没有面"；
        - 没有合法目标时禁编辑并说明，不默认编辑另一面。
        """
        previous_form, previous_face = self._current_selection()
        previous_material = getattr(self, "_faces_bound_material", None)
        # 首次进入（还没有绑定记录）也按"同一物料"处理：
        # 否则第一次 refresh 就会把刚选中的目标丢掉。
        same_material = (previous_material is None
                         or previous_material == self.current_material_id)

        self._block_face_switches()
        self.form_combo.clear()
        self.face_combo.clear()
        material_id = self.current_material_id
        form_ids: list[str] = []
        if self.applied is not None and material_id is not None:
            material = md.find_material(self.applied, material_id) or {}
            forms = ((material.get("body") or {}).get("appearance") or {}).get("forms") or []
            for form in forms:
                form_ids.append(str(form.get("formId")))
                self.form_combo.addItem(str(form.get("formId")))
        self._unblock_face_switches()

        restore_form = previous_form if same_material and previous_form in form_ids else ""
        if restore_form:
            self.form_combo.setCurrentIndex(form_ids.index(restore_form))
        self._face_bound_material = material_id

        self._refresh_face_combo(restore_face=previous_face if same_material else "")

    def _refresh_face_combo(self, restore_face: str = "") -> None:
        """按当前形态填充牌面下拉；`restore_face` 仍合法时恢复它。"""
        self._block_face_switches()
        self.face_combo.clear()
        material_id = self.current_material_id
        form_id = self.form_combo.currentText()
        face_ids: list[str] = []
        if self.applied is not None and material_id is not None and form_id:
            material = md.find_material(self.applied, material_id) or {}
            forms = ((material.get("body") or {}).get("appearance") or {}).get("forms") or []
            form = next((one for one in forms if str(one.get("formId")) == form_id), None)
            for face in (form or {}).get("faces") or []:
                face_ids.append(str(face.get("faceId")))
                self.face_combo.addItem(str(face.get("faceId")))
        self._unblock_face_switches()
        if restore_face and restore_face in face_ids:
            self.face_combo.setCurrentIndex(face_ids.index(restore_face))

    def select_face(self, form_id: str, face_id: str) -> bool:
        """显式选中某个目标（新增形态/牌面、导入图片后用）。

        **必须同时重绑牌面草稿**：否则后续输入仍然算在旧目标上
        （实测：程序化切到 A 面后编辑，结果写进了上一次绑定的 B 面）。
        调用方负责在切换**之前**过 `_guard_face_draft`。
        """
        index = self.form_combo.findText(form_id)
        if index >= 0:
            self.form_combo.setCurrentIndex(index)
        self._refresh_face_combo(restore_face=face_id)
        selected = (self.form_combo.currentText(), self.face_combo.currentText())
        if self.current_material_id is not None and selected[1]:
            target = (self.current_material_id, selected[0], selected[1])
            if self._bound_face_target() != target and hasattr(self, "face_text_edit"):
                self._refresh_face_style_form(force_reload=True)
        return (self.form_combo.currentText() == form_id
                and self.face_combo.currentText() == face_id)

    def _on_form_changed(self, _text: str) -> None:
        """作者手动换形态：先过**牌面草稿**局部退门，再做切换。"""
        if self._guard_face_draft("切换形态") == "cancelled":
            self._restore_bound_selection()
            self._set_status("已留在原目标，牌面原文未丢")
            return
        self._refresh_face_combo()
        self._refresh_image_preview()
        self._refresh_face_style_form(force_reload=True)

    def _on_face_changed(self, _text: str) -> None:
        """作者手动换牌面：同上，先过局部退门。"""
        if self._guard_face_draft("切换牌面") == "cancelled":
            self._restore_bound_selection()
            self._set_status("已留在原目标，牌面原文未丢")
            return
        self._refresh_image_preview()
        self._refresh_face_style_form(force_reload=True)

    # ── 牌面样式表单（六字段）──────────────────────────────────────────────
    # 草稿模型（C351 返修的核心）：
    #   草稿 = 表单控件里的**原文** + **绑定身份**(material/form/face) + 每个字段的**意图**。
    #   - 绑定身份在"载入表单时"固定；切换下拉**不改变**绑定，直到作者确认切换。
    #   - 因此 collect/预览/应用都以绑定为目标，不会把旧原文错算到新面。
    #   - 每字段意图：自动（与绑定原值比较）/ 写入（强制写该字段）/ 清除（删键）。
    #     这样"缺 text 时写入空串"、"缺 shape 时显式 rectangle"才可表达。

    FACE_INTENT_OPTIONS = (("自动", "auto"), ("写入", "set"), ("清除", "clear"))

    def _face_field_specs(self) -> tuple[tuple[str, str], ...]:
        return (("text", "文字"), ("color", "文字颜色"),
                ("backgroundColor", "背景颜色"),
                ("fontSize", "字号"), ("shape", "轮廓"),
                ("imageAssetId", "图片"))

    def _build_face_style_form(self, face_layout: "QVBoxLayout") -> None:
        """在牌面区追加：文字 / 两色 / 字号 / 形状 / 图片 + 意图 + 预览。"""
        self.face_style_group = QGroupBox("牌面样式")
        form = QFormLayout(self.face_style_group)
        self.face_intent_widgets: dict[str, QComboBox] = {}

        def intent_row(key: str, widget: QWidget) -> QWidget:
            """一行 = 值控件 + 「意图」下拉（自动 / 写入 / 清除）。"""
            intent = QComboBox()
            for label, value in self.FACE_INTENT_OPTIONS:
                intent.addItem(label, value)
            intent.setToolTip(
                "自动只保留你修改过的内容。写入会保留当前设置，哪怕文字为空。清除会移除此项设置。")
            self.face_intent_widgets[key] = intent
            holder = QHBoxLayout()
            holder.addWidget(widget, 1)
            holder.addWidget(QLabel("方式"))
            holder.addWidget(intent)
            return self._wrap(holder)

        self.face_text_edit = QPlainTextEdit()
        self.face_text_edit.setPlaceholderText("牌面上的文字（可多行，可留空）")
        self.face_text_edit.setFixedHeight(76)
        self.face_text_edit.setTabChangesFocus(True)
        form.addRow("文字", intent_row("text", self.face_text_edit))

        self.face_color_edit = QLineEdit()
        self.face_color_edit.setPlaceholderText("点右侧选颜色")
        self.face_color_button = QPushButton("选颜色…")
        color_holder = QHBoxLayout()
        color_holder.setContentsMargins(0, 0, 0, 0)
        color_holder.addWidget(self.face_color_edit, 1)
        color_holder.addWidget(self.face_color_button)
        color_box = QWidget()
        color_box.setLayout(color_holder)
        form.addRow("文字颜色", intent_row("color", color_box))

        self.face_background_edit = QLineEdit()
        self.face_background_edit.setPlaceholderText("点右侧选颜色")
        self.face_background_button = QPushButton("选颜色…")
        background_holder = QHBoxLayout()
        background_holder.setContentsMargins(0, 0, 0, 0)
        background_holder.addWidget(self.face_background_edit, 1)
        background_holder.addWidget(self.face_background_button)
        background_box = QWidget()
        background_box.setLayout(background_holder)
        form.addRow("背景颜色",
                    intent_row("backgroundColor", background_box))

        self.face_font_size_edit = QLineEdit()
        self.face_font_size_edit.setPlaceholderText("正整数（逻辑像素）")
        form.addRow("字号", intent_row("fontSize", self.face_font_size_edit))

        self.face_shape_combo = QComboBox()
        self.face_shape_combo.addItem("长方形", "rectangle")
        self.face_shape_combo.addItem("椭圆形", "ellipse")
        form.addRow("轮廓", intent_row("shape", self.face_shape_combo))

        self.face_asset_combo = QComboBox()
        self.face_asset_combo.setMinimumWidth(76)
        self.face_asset_pick_button = QPushButton("用这张图")
        self.face_asset_clear_button = QPushButton("清除图片")
        asset_holder = QHBoxLayout()
        asset_holder.setContentsMargins(0, 0, 0, 0)
        asset_holder.addWidget(self.face_asset_combo, 1)
        asset_holder.addWidget(self.face_asset_pick_button)
        asset_holder.addWidget(self.face_asset_clear_button)
        asset_box = QWidget()
        asset_box.setLayout(asset_holder)
        form.addRow("图片", intent_row("imageAssetId", asset_box))

        self.face_target_label = QLabel("目标：—")
        self.face_target_label.setWordWrap(True)
        form.addRow("", self.face_target_label)

        self.face_preview_state_label = QLabel("预览：—")
        self.face_preview_state_label.setWordWrap(False)
        # Displayed next to the live preview, outside the scrolling editor.

        button_row = QHBoxLayout()
        self.face_apply_button = QPushButton("应用牌面样式")
        self.face_apply_button.setProperty("accent", True)
        self.face_revert_button = QPushButton("放弃牌面修改")
        button_row.addWidget(self.face_apply_button)
        button_row.addWidget(self.face_revert_button)
        button_row.addStretch(1)
        form.addRow("", self._wrap(button_row))

        # M029 第 3 项：命名面的改显示名 / 复制 / 删除（三个稳定 ID 不变）
        name_row = QHBoxLayout()
        self.face_display_name_edit = QLineEdit()
        self.face_display_name_edit.setPlaceholderText(
            "显示名称")
        self.face_rename_button = QPushButton("改显示名")
        self.face_rename_button.setToolTip("清空后应用可恢复默认名称")
        self.face_copy_button = QPushButton("复制面…")
        self.face_remove_button = QPushButton("删除面")
        for one in (self.face_display_name_edit,):
            name_row.addWidget(one, 1)
        name_row.addWidget(self.face_rename_button)
        name_row.addWidget(self.face_copy_button)
        name_row.addWidget(self.face_remove_button)
        form.addRow("牌面名称", self._wrap(name_row))

        self.face_operations_label = QLabel()
        self.face_operations_label.setWordWrap(True)
        form.addRow("", self.face_operations_label)

        face_layout.addWidget(self.face_style_group)

        from .face_preview import FacePreview
        self.face_preview = FacePreview()
        self.face_preview.setMinimumHeight(200)
        # The workspace keeps this preview beside the editor.

        self.face_color_button.clicked.connect(
            lambda: self._pick_color(self.face_color_edit))
        self.face_background_button.clicked.connect(
            lambda: self._pick_color(self.face_background_edit))
        self.face_asset_pick_button.clicked.connect(self._use_selected_asset)
        self.face_asset_clear_button.clicked.connect(self._clear_face_image)
        self.face_apply_button.clicked.connect(self.apply_face_style)
        # **只放弃牌面草稿**，不吞整数原文（C351 指出原按钮会连带放弃整数）
        self.face_revert_button.clicked.connect(self._discard_face_draft)
        # M029 第 3 项：命名面操作（改显示名 / 复制 / 删除）
        self.face_rename_button.clicked.connect(self.rename_current_face)
        self.face_copy_button.clicked.connect(self.copy_current_face)
        self.face_remove_button.clicked.connect(self.remove_current_face)

        # 表单任一变化 → 只读候选预览（不改 applied / dirty）
        self.face_text_edit.textChanged.connect(self._update_face_candidate_preview)
        for edit in (self.face_color_edit, self.face_background_edit,
                     self.face_font_size_edit):
            edit.textChanged.connect(self._update_face_candidate_preview)
        self.face_shape_combo.currentIndexChanged.connect(
            self._update_face_candidate_preview)
        self.face_asset_combo.currentIndexChanged.connect(
            self._update_face_candidate_preview)
        for widget in self.face_intent_widgets.values():
            widget.currentIndexChanged.connect(self._update_face_candidate_preview)

    def set_face_field_intent(self, key: str, intent: str) -> bool:
        """给测试/脚本用的显式意图设置入口（作者用下拉本身）。"""
        widget = getattr(self, "face_intent_widgets", {}).get(key)
        if widget is None:
            return False
        for index in range(widget.count()):
            if widget.itemData(index) == intent:
                widget.setCurrentIndex(index)
                return True
        return False

    def _face_field_intent(self, key: str) -> str:
        widget = getattr(self, "face_intent_widgets", {}).get(key)
        return str(widget.currentData()) if widget is not None else "auto"

    @staticmethod
    def _wrap(layout) -> QWidget:
        holder = QWidget()
        layout.setContentsMargins(0, 0, 0, 0)
        holder.setLayout(layout)
        return holder

    def _pick_color(self, target: "QLineEdit") -> None:
        """颜色选择：取消**不改原文**。"""
        from PySide6.QtWidgets import QColorDialog
        current = QColor(target.text() or "#000000")
        if not current.isValid():
            current = QColor("#000000")
        chosen = QColorDialog.getColor(current, self, "选择颜色")
        if chosen.isValid():
            target.setText(chosen.name().upper())

    # ── 绑定身份 ──────────────────────────────────────────────────────────
    def _bound_face_target(self) -> tuple[str, str, str] | None:
        """**草稿所属**的目标（载入表单时固定，切换下拉不改它）。"""
        return getattr(self, "_face_bound_target", None)

    def _face_style_target(self) -> tuple[str, str, str] | None:
        """下拉**当前显示**的目标（载入表单时用）。"""
        selected = self._selected_face()
        if selected is None or self.current_material_id is None:
            return None
        return self.current_material_id, selected[0], selected[1]

    def _face_target_label_text(self, target: tuple[str, str, str]) -> str:
        return "目标：" + " / ".join(target)

    # ── 载入 / 绑定 ───────────────────────────────────────────────────────
    def _refresh_face_asset_combo(self) -> None:
        """素材下拉：首项「（无图片）」代表"没有图片引用"这一态。"""
        previous = self.face_asset_combo.currentText()
        self.face_asset_combo.blockSignals(True)
        self.face_asset_combo.clear()
        self.face_asset_combo.addItem(NO_IMAGE_LABEL)
        if self.applied is not None:
            for asset in self.applied.get("assets", []) or []:
                self.face_asset_combo.addItem(str(asset.get("assetId")))
        self.face_asset_combo.blockSignals(False)
        if previous:
            index = self.face_asset_combo.findText(previous)
            if index >= 0:
                self.face_asset_combo.setCurrentIndex(index)

    def _set_face_widgets_enabled(self, enabled: bool) -> None:
        widgets = [self.face_text_edit, self.face_color_edit,
                   self.face_background_edit, self.face_font_size_edit,
                   self.face_shape_combo, self.face_asset_combo,
                   self.face_apply_button, self.face_revert_button,
                   self.face_asset_pick_button, self.face_asset_clear_button,
                   self.face_display_name_edit, self.face_rename_button, self.face_copy_button,
                   self.face_remove_button, self.face_color_button, self.face_background_button]
        widgets.extend(self.face_intent_widgets.values())
        for widget in widgets:
            widget.setEnabled(enabled)

    def _clear_face_widgets(self) -> None:
        self.face_display_name_edit.clear()
        self.face_operations_label.clear()
        self._face_display_name = ""
        for widget in (self.face_text_edit, self.face_color_edit,
                       self.face_background_edit, self.face_font_size_edit):
            widget.blockSignals(True)
            widget.clear()
            widget.blockSignals(False)
        for key in ("text", "color", "backgroundColor", "fontSize", "shape",
                    "imageAssetId"):
            self.set_face_field_intent(key, "auto")

    def _bind_face_style(self, target: tuple[str, str, str],
                         style: Mapping[str, Any] | None) -> None:
        """把 `style` 作为草稿基线绑定到 `target`，并填表单。"""
        from .layout_assets import read_named_faces
        saved_name = next((item["displayName"] or ""
                           for item in read_named_faces(self.applied, target[0])
                           if (item["formId"], item["faceId"]) == target[1:]), "")
        if self._face_bound_target != target or getattr(self, "_face_display_name", None) != saved_name:
            self.face_display_name_edit.setText(saved_name)
            self.face_operations_label.clear()
        self._face_display_name = saved_name
        self._face_bound_target = target
        self._face_bound_style = dict(style or {})
        material_id, form_id, face_id = target
        self.face_target_label.setText(self._face_target_label_text(target))
        self._refresh_face_asset_combo()
        baseline = self._face_bound_style
        self.face_text_edit.blockSignals(True)
        self.face_color_edit.blockSignals(True)
        self.face_background_edit.blockSignals(True)
        self.face_font_size_edit.blockSignals(True)
        self.face_shape_combo.blockSignals(True)
        self.face_asset_combo.blockSignals(True)
        self.face_text_edit.setPlainText(str(baseline.get("text", "")))
        self.face_color_edit.setText(str(baseline.get("color", "")))
        self.face_background_edit.setText(str(baseline.get("backgroundColor", "")))
        font_size = baseline.get("fontSize")
        self.face_font_size_edit.setText("" if font_size is None else str(font_size))
        shape = str(baseline.get("shape") or "rectangle")
        self.face_shape_combo.setCurrentIndex(
            max(0, self.face_shape_combo.findData(shape)))
        asset_id = baseline.get("imageAssetId")
        if isinstance(asset_id, str):
            index = self.face_asset_combo.findText(asset_id)
            if index >= 0:
                self.face_asset_combo.setCurrentIndex(index)
        else:
            no_image = self.face_asset_combo.findText(NO_IMAGE_LABEL)
            if no_image >= 0:
                self.face_asset_combo.setCurrentIndex(no_image)
        for key in ("text", "color", "backgroundColor", "fontSize", "shape",
                    "imageAssetId"):
            self.set_face_field_intent(key, "auto")
        self.face_text_edit.blockSignals(False)
        self.face_color_edit.blockSignals(False)
        self.face_background_edit.blockSignals(False)
        self.face_font_size_edit.blockSignals(False)
        self.face_shape_combo.blockSignals(False)
        self.face_asset_combo.blockSignals(False)
        self._update_face_candidate_preview()

    def _refresh_face_style_form(self, force_reload: bool = False) -> None:
        """按下拉当前目标载入表单；**同目标且已有草稿时不覆盖原文**。"""
        if not hasattr(self, "face_text_edit"):
            return
        self._refresh_face_asset_combo()
        target = self._face_style_target()
        if target is None or self.applied is None:
            self._face_bound_target = None
            self._face_bound_style = {}
            noncard = library.current_kind(self) not in ("card", "other")
            self.zoom_button.setEnabled(False)
            self.design_button.setText("创建外观…" if noncard and not self.form_combo.count() else
                                       "编辑外观…" if noncard else "编辑牌面…")
            self.preview_hint.setText("可用物料名称生成外观。" if noncard and not self.form_combo.count()
                                      else "请先新增形态，再新增牌面。" if self.current_material_id else "请选择一张卡")
            self.face_preview.hide()
            self.face_target_label.setText("目标：—（先在牌面区选择形态与牌面）")
            self._clear_face_widgets()
            self._set_face_widgets_enabled(False)
            if hasattr(self, "face_preview"):
                self.face_preview.clear()
            self.face_preview_state_label.setToolTip("")
            self.face_preview_state_label.setText("预览：—")
            return
        material_id, form_id, face_id = target
        style, problems = md.read_face_style(self.applied, material_id, form_id, face_id)
        self._set_face_widgets_enabled(not problems)
        if problems:
            self._set_status("；".join(str(one) for one in problems[:2]), error=True)
            self._face_bound_target = None
            self._face_bound_style = {}
            self._clear_face_widgets()
            return
        # 同目标且作者已经动过表单 → 保留原文，只更新预览（不重填覆盖）
        if (not force_reload and self._bound_face_target() == target
                and self._has_unapplied_face_style()):
            self.face_target_label.setText(self._face_target_label_text(target))
            self._update_face_candidate_preview()
            return
        self._bind_face_style(target, style)

    # ── 候选预览（只读，不改 applied / dirty）──────────────────────────────
    def _update_face_candidate_preview(self) -> None:
        if not hasattr(self, "face_preview"):
            return
        target = self._bound_face_target()
        self.face_preview.setVisible(target is not None)
        if hasattr(self, "zoom_button"):
            self.zoom_button.setEnabled(target is not None)
        self.face_preview_state_label.setToolTip("")
        self.face_preview.setToolTip("双击放大牌面")
        display_parts = None
        if target:
            card, form, face = target
            side = getattr(self, "_face_display_name", "") or {"front": "正面", "back": "背面"}.get(face, face)
            display_parts = (card, side) if form == "standard" else (card, form, side)
        self.preview_hint.setText("  /  ".join(display_parts) if display_parts else
                                  "在牌面设计中新增形态和牌面" if self.current_material_id else "请选择一张卡")
        self._show_draft_state()
        if target is None or self.applied is None:
            self.face_preview.clear()
            self.face_preview_state_label.setToolTip("")
            self.face_preview_state_label.setText("预览：—")
            return
        material_id, form_id, face_id = target
        label = f"{form_id} / {face_id}"
        patch, remove_keys, diagnostics = self.collect_face_style_edits()
        if not diagnostics:
            probe = md.set_face_style(self.applied, material_id, form_id, face_id,
                                      patch, remove_keys)
            if not probe.ok:
                diagnostics = probe.diagnostics
        if diagnostics:
            reasons = [str(one) for one in diagnostics]
            self.face_preview.set_invalid(reasons, label)
            self.face_preview.setToolTip("；".join(reasons))
            self.face_preview_state_label.setToolTip("；".join(reasons))
            self.face_preview_state_label.setText("预览：当前输入无效")
            return
        style, _ = md.read_face_style(probe.package, material_id, form_id, face_id)
        asset_id = (style or {}).get("imageAssetId")
        raw = md.image_bytes_of(probe.package, str(asset_id)) if asset_id else None
        self.face_preview.set_style(style, raw, label=label)
        if patch or remove_keys:
            self.face_preview_state_label.setText("预览更改")
            self.face_preview_state_label.setToolTip(
                f"{len(patch)} 项设置、{len(remove_keys)} 项清除")
        else:
            self.face_preview_state_label.setText("")

    def _refresh_face_style_preview(self, style: Mapping[str, Any] | None = None) -> None:
        self._update_face_candidate_preview()

    # ── 收集草稿 ──────────────────────────────────────────────────────────
    def collect_face_style_edits(
            self) -> tuple[dict[str, Any], list[str], list[md.Diagnostic]]:
        """读**绑定目标**上的表单原文，按字段意图算出 patch / remove_keys。

        与"切换后的下拉"无关：切换前必须先过 `_guard_face_draft`。
        """
        target = self._bound_face_target()
        if target is None or self.applied is None:
            return {}, [], []
        baseline = dict(getattr(self, "_face_bound_style", {}) or {})
        patch: dict[str, Any] = {}
        remove_keys: list[str] = []
        diagnostics: list[md.Diagnostic] = []

        text = self.face_text_edit.toPlainText()
        intent = self._face_field_intent("text")
        if intent == "clear":
            if "text" in baseline:
                remove_keys.append("text")
        elif intent == "set" or text != str(baseline.get("text", "")):
            patch["text"] = text            # 空串是合法"空文字"

        for key, edit in (("color", self.face_color_edit),
                          ("backgroundColor", self.face_background_edit)):
            value = edit.text().strip()
            intent = self._face_field_intent(key)
            if intent == "clear":
                if key in baseline:
                    remove_keys.append(key)
                continue
            if intent == "set":
                if value == "":
                    diagnostics.append(md.Diagnostic(
                        f"$.style.{key}", "意图是“写入”，但值还是空的"))
                else:
                    patch[key] = value
                continue
            if value == "":
                if key in baseline:
                    remove_keys.append(key)
            elif value != str(baseline.get(key, "")):
                patch[key] = value

        font_text = self.face_font_size_edit.text().strip()
        intent = self._face_field_intent("fontSize")
        if intent == "clear":
            if "fontSize" in baseline:
                remove_keys.append("fontSize")
        else:
            existing = baseline.get("fontSize")
            changed = font_text != ("" if existing is None else str(existing))
            if intent == "set" or changed:
                if font_text == "":
                    if intent == "set":
                        diagnostics.append(md.Diagnostic(
                            "$.style.fontSize", "意图是“写入”，但字号还是空的"))
                    elif "fontSize" in baseline:
                        remove_keys.append("fontSize")
                else:
                    value, problem = self._parse_font_size_text(font_text)
                    if problem is not None:
                        diagnostics.append(problem)
                    else:
                        patch["fontSize"] = value

        shape = self.face_shape_combo.currentData()
        intent = self._face_field_intent("shape")
        if intent == "clear":
            if "shape" in baseline:
                remove_keys.append("shape")
        elif intent == "set":
            if shape:
                patch["shape"] = shape
        elif "shape" in baseline:
            # 基线有这个键 → 值变了才算改动
            if shape and shape != str(baseline.get("shape")):
                patch["shape"] = shape
        else:
            # 基线**没有** shape：下拉显示的 rectangle 只是**显示默认**，
            # 打开看一眼不能变成"写入 rectangle"（B 的字段存在性反例）。
            # 只有作者明确选了非默认值才算显式改动。
            if shape and shape != "rectangle":
                patch["shape"] = shape

        asset_id = self.face_asset_combo.currentText()
        intent = self._face_field_intent("imageAssetId")
        if intent == "clear" or asset_id == NO_IMAGE_LABEL or asset_id == "":
            if "imageAssetId" in baseline:
                remove_keys.append("imageAssetId")
        elif intent == "set" or asset_id != str(baseline.get("imageAssetId") or ""):
            patch["imageAssetId"] = asset_id

        # 同一字段既设置又清除 → 明确报错，不让调用方猜
        both = sorted(set(patch) & set(remove_keys))
        if both:
            diagnostics.append(md.Diagnostic(
                "$.style", "同一字段既设置又清除：" + ", ".join(both)))
        return patch, remove_keys, diagnostics

    def _has_unapplied_face_style(self) -> bool:
        patch, remove_keys, diagnostics = self.collect_face_style_edits()
        return bool(patch or remove_keys or diagnostics)

    # ── 应用 / 放弃 ───────────────────────────────────────────────────────
    def apply_face_style(self) -> bool:
        """把**绑定目标**上的草稿写进 applied（只进内存，不写盘）。"""
        target = self._bound_face_target()
        if target is None or self.applied is None:
            self._set_status("先选择形态与牌面", error=True)
            return False
        material_id, form_id, face_id = target
        patch, remove_keys, diagnostics = self.collect_face_style_edits()
        if diagnostics:
            self._set_status("；".join(str(one) for one in diagnostics), error=True)
            return False
        if not patch and not remove_keys:
            self._set_status("牌面样式没有改动")
            return False
        result = md.set_face_style(self.applied, material_id, form_id, face_id,
                                   patch, remove_keys)
        if not result.ok:
            self._set_status("；".join(str(one) for one in result.diagnostics), error=True)
            return False
        self.applied = result.package
        self._mark_unsaved()
        # **先把基线同步到新样式**（草稿清空、意图复位），再重绘主窗：
        # 顺序反了时重绘仍带着旧草稿，旧草稿门会把程序重绘当成作者切换，
        # 于是一次"应用牌面样式"弹出多余的切换确认（C352 实证）。
        style, _ = md.read_face_style(self.applied, material_id, form_id, face_id)
        self._bind_face_style(target, style)
        self._refresh_detail_keeping_draft()
        self._set_status(
            f"已应用牌面样式 {form_id}/{face_id}"
            f"（{len(patch)} 项设置、{len(remove_keys)} 项清除；尚未写盘）")
        return True

    def _discard_face_draft(self, silent: bool = False) -> bool:
        """**只放弃牌面草稿**（整数原文保留）。"""
        target = self._bound_face_target()
        if target is None or self.applied is None:
            if not silent:
                self._set_status("没有可放弃的牌面修改")
            return False
        style, problems = md.read_face_style(self.applied, *target)
        if problems:
            if not silent:
                self._set_status("；".join(str(one) for one in problems), error=True)
            return False
        self._bind_face_style(target, style)
        if not silent:
            self._set_status("已放弃牌面修改")
        return True

    # ── 局部退门（切换目标前）─────────────────────────────────────────────
    def _guard_face_draft(self, action: str) -> str:
        """牌面草稿的**局部**离开门。

        返回 "proceed"（没有草稿）/ "applied" / "discarded" / "cancelled"。
        注意：只问**牌面**草稿；整数草稿由 `_on_template_changed` 的老门负责。
        """
        if not self._has_unapplied_face_style():
            return "proceed"
        target = self._bound_face_target()
        label = " / ".join(target) if target else "当前牌面"
        choice = QMessageBox.question(
            self, f"{action}前确认",
            f"应用对牌面「{label}」的更改吗？选择「否」将放弃更改。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel)
        if choice == QMessageBox.StandardButton.Cancel:
            return "cancelled"
        if choice == QMessageBox.StandardButton.Yes:
            return "applied" if self.apply_face_style() else "cancelled"
        self._discard_face_draft(silent=True)
        return "discarded"

    def _restore_bound_selection(self) -> None:
        """把下拉恢复到**绑定目标**（作者选了"取消"）。"""
        target = self._bound_face_target()
        if target is None:
            return
        material_id, form_id, face_id = target
        self.form_combo.blockSignals(True)
        form_index = self.form_combo.findText(form_id)
        if form_index >= 0:
            self.form_combo.setCurrentIndex(form_index)
        self.form_combo.blockSignals(False)
        self.face_combo.blockSignals(True)
        index = self.face_combo.findText(face_id)
        if index >= 0:
            self.face_combo.setCurrentIndex(index)
        self.face_combo.blockSignals(False)
        self.face_target_label.setText(self._face_target_label_text(target))

    # ── 图片草稿（不立即改模型）────────────────────────────────────────────
    def _use_selected_asset(self) -> None:
        asset_id = self.face_asset_combo.currentText()
        if not asset_id or asset_id == NO_IMAGE_LABEL:
            self._set_status("先从列表选一张图片，或点「添加图片…」。",
                             error=True)
            return
        self.set_face_field_intent("imageAssetId", "set")
        self._update_face_candidate_preview()
        self._set_status(f"已选择图片「{asset_id}」")

    def _clear_face_image(self) -> None:
        """清除图片引用**只是草稿意图**；随统一应用提交，素材本身不删。"""
        target = self._bound_face_target()
        if target is None or self.applied is None:
            self._set_status("先选择形态与牌面", error=True)
            return
        baseline_has = "imageAssetId" in (getattr(self, "_face_bound_style", {}) or {})
        current = self.face_asset_combo.currentText()
        if not baseline_has and (current == NO_IMAGE_LABEL or current == ""):
            self._set_status("该牌面没有图片引用可清除")
            return
        self.face_asset_combo.blockSignals(True)
        index = self.face_asset_combo.findText(NO_IMAGE_LABEL)
        if index >= 0:
            self.face_asset_combo.setCurrentIndex(index)
        self.face_asset_combo.blockSignals(False)
        self.set_face_field_intent("imageAssetId", "clear")
        self._update_face_candidate_preview()
        self._set_status("已从牌面移除图片")


    def _selected_face(self) -> tuple[str, str] | None:
        form_id = self.form_combo.currentText()
        face_id = self.face_combo.currentText()
        if not form_id or not face_id:
            return None
        return form_id, face_id

    def _face_asset_id(self) -> str | None:
        selected = self._selected_face()
        material_id = self.current_material_id
        if selected is None or self.applied is None or material_id is None:
            return None
        form_id, face_id = selected
        material = md.find_material(self.applied, material_id) or {}
        forms = ((material.get("body") or {}).get("appearance") or {}).get("forms") or []
        form = next((one for one in forms if str(one.get("formId")) == form_id), None)
        face = next((one for one in (form or {}).get("faces") or []
                     if str(one.get("faceId")) == face_id), None)
        asset_id = ((face or {}).get("style") or {}).get("imageAssetId")
        return str(asset_id) if asset_id else None

    def _refresh_image_preview(self) -> None:
        asset_id = self._face_asset_id()
        if self.applied is None or asset_id is None:
            self.image_info_label.setText("还没有放图片")
            self.image_preview.setPixmap(QPixmap())
            self.image_preview.setText("（该牌面还没有图片）")
            return
        raw = md.image_bytes_of(self.applied, asset_id)
        if raw is None:
            self.image_info_label.setText(f"素材 {asset_id} 的内容缺失")
            self.image_preview.setText("（读不到图片字节）")
            return
        image = QImage.fromData(raw)
        if image.isNull():
            self.image_info_label.setText(f"素材 {asset_id} 无法显示")
            self.image_preview.setText("（图片无法解码）")
            return
        self.image_info_label.setText(
            f"当前图片  {asset_id} · {image.width()}×{image.height()}")
        pixmap = QPixmap.fromImage(image).scaled(
            QSize(520, 260), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation)
        self.image_preview.setPixmap(pixmap)

    def _on_template_changed(self, _current, _previous) -> None:
        item = self.template_list.currentItem()
        if item is None:
            self.current_material_id = None
            self._refresh_detail()
            return
        target = str(item.data(Qt.ItemDataRole.UserRole))
        if target == self.current_material_id:
            return
        # 有未应用原文（整数**或**牌面样式）→ 让作者决定（应用 / 放弃 / 留此处）
        if self.pending_state()["unapplied"]:
            choice = QMessageBox.question(
                self, "还有未应用的修改",
                f"切换前应用对「{self.current_material_id}」的更改吗？选择「否」将放弃更改。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel)
            if choice == QMessageBox.StandardButton.Cancel:
                self.template_list.blockSignals(True)
                for row in range(self.template_list.count()):
                    one = self.template_list.item(row)
                    if one.data(Qt.ItemDataRole.UserRole) == self.current_material_id:
                        self.template_list.setCurrentItem(one)
                        break
                self.template_list.blockSignals(False)
                self._set_status("已留在当前模板，修改未丢")
                return
            if choice == QMessageBox.StandardButton.Yes:
                if not self.apply_current(silent=True):
                    self.template_list.blockSignals(True)
                    for row in range(self.template_list.count()):
                        one = self.template_list.item(row)
                        if one.data(Qt.ItemDataRole.UserRole) == self.current_material_id:
                            self.template_list.setCurrentItem(one)
                            break
                    self.template_list.blockSignals(False)
                    self._set_status("应用失败，已留在当前模板（输入未丢）", error=True)
                    return
        self.current_material_id = target
        self._refresh_detail()
        self._refresh_face_style_form(force_reload=True)
        self._show_draft_state()

    def _has_unapplied_input(self) -> bool:
        """当前控件里的整数是否与已应用值不同（含未失焦内容）。

        这是**纯输入**（还没点"应用"）的唯一判据；`_unsaved_changes` 只表示
        "已应用但还没写盘"。两者必须分开问，不能用一个布尔短路。
        """
        if self.applied is None or self.current_material_id is None:
            return False
        material = md.find_material(self.applied, self.current_material_id) or {}
        attributes = (material.get("body") or {}).get("cardAttributes") or {}
        for name, edit in getattr(self, "integer_edits", {}).items():
            applied = (attributes.get(name) or {}).get("default")
            if str(edit.text()).strip() != str(applied):
                return True
        return False

    def pending_state(self) -> dict[str, bool]:
        """给"要不要提示作者"用的统一状态（供关闭/打开/新建/保存/导出共用）。

        牌面样式草稿与整数原文**同样**算"未应用输入"。
        """
        unapplied = self._has_unapplied_input() or self._has_unapplied_face_style()
        return {
            "unapplied": unapplied,
            "applied_unsaved": self._unsaved_changes,
            "any": unapplied or self._unsaved_changes,
        }

    # ── 草稿保真：重绘前后保住整数原文 ────────────────────────────────────
    def _capture_integer_texts(self) -> dict[str, str]:
        """把当前整数控件里的**原文**取出来（包括未应用/未失焦的）。"""
        return {name: edit.text() for name, edit in getattr(self, "integer_edits", {}).items()}

    def _restore_integer_texts(self, saved: dict[str, str]) -> None:
        """重绘后把还能对上的字段原文写回，避免"新增形态/面/图"吞掉草稿。"""
        for name, text in saved.items():
            edit = getattr(self, "integer_edits", {}).get(name)
            if edit is None:
                continue
            if edit.text() != text:
                edit.setText(text)

    def _refresh_detail_keeping_draft(self) -> None:
        """同模板内的局部更新（形态/牌面/图片）：整数与牌面原文都不吞。

        牌面表单**不重建**，所以原文本来就在控件里；这里只补刷只读候选预览，
        避免"清图/导图后预览仍显示旧样式"。
        """
        saved = self._capture_integer_texts()
        # 重绘全程屏蔽切换信号：恢复下拉索引不能被旧草稿门当成作者切换，
        # 否则一次应用会弹出多余的"切换形态/牌面前确认"（C352 实证）。
        self._block_face_switches()
        try:
            self._refresh_detail()
        finally:
            self._unblock_face_switches()
        self._restore_integer_texts(saved)
        if hasattr(self, "face_preview"):
            self._update_face_candidate_preview()

    # ── 候选准备（无副作用）────────────────────────────────────────────────
    def prepare_current_candidate(self) -> md.EditResult:
        """读**全部**当前控件，在**副本**上校验，返回候选。

        **不改** `self.applied` / `self.path` / dirty / 控件 / 焦点。
        这是 save/export 唯一允许的"先把输入变成候选"的方式 ——
        以前直接调 `apply_current()` 会在拿到文件路径**之前**就把应用基线改掉，
        所以"取消保存"也会留下一次隐式应用（C344/B 实证）。
        """
        if self.applied is None:
            return md.EditResult(None, [md.Diagnostic("$", "没有可保存的工程")])
        if self.current_material_id is None:
            # 合法空工程：没有控件可读，候选就是当前已应用模型
            return md.EditResult(self.applied, [])
        candidate = self.applied
        changed = False
        for name, edit in getattr(self, "integer_edits", {}).items():
            text = edit.text()
            material = md.find_material(candidate, self.current_material_id) or {}
            applied_value = (((material.get("body") or {}).get("cardAttributes")
                              or {}).get(name) or {}).get("default")
            if str(text).strip() == str(applied_value):
                continue
            result = md.set_integer_default(candidate, self.current_material_id, name, text)
            if not result.ok:
                return md.EditResult(None, result.diagnostics)
            candidate = result.package
            changed = True
        # 牌面样式草稿也进同一候选（六字段 patch + 明确清除键）
        face_patch, face_remove, face_diagnostics = self.collect_face_style_edits()
        if face_diagnostics:
            return md.EditResult(None, face_diagnostics)
        if face_patch or face_remove:
            target = self._face_style_target()
            if target is not None:
                material_id, form_id, face_id = target
                styled = md.set_face_style(candidate, material_id, form_id, face_id,
                                           face_patch, face_remove)
                if not styled.ok:
                    return md.EditResult(None, styled.diagnostics)
                candidate = styled.package
                changed = True
        if not changed:
            return md.EditResult(candidate, [])
        # 候选最终还要过硬校验（避免"只改了一个字段就跳过整体检查"）
        problems = md.validate_material_package(candidate)
        if problems:
            return md.EditResult(None, problems)
        return md.EditResult(candidate, [])

    # ── 成功提交后的牌面基线同步（C352 第 1、2 步）──────────────────────
    def _accept_face_baseline(self, target: tuple[str, str, str] | None = None) -> None:
        """候选**已经**成为 `self.applied` 之后，把牌面基线同步到新值。

        只有真实成功提交点（apply_current / save / export / 制牌表返回 /
        apply_face_style）才允许调用；失败与取消**不得**提前重绑，
        否则作者会以为提交过了。

        目标非法（不在当前包里 / 面被删）→ 清绑定并诊断，**不偷选另一面**。
        """
        if not hasattr(self, "face_text_edit"):
            return
        if target is None:
            target = self._bound_face_target()
        if target is None:
            self._reset_face_editor_binding()
            return
        material_id, form_id, face_id = target
        if self.applied is None:
            self._reset_face_editor_binding()
            return
        style, problems = md.read_face_style(self.applied, material_id, form_id, face_id)
        if problems or style is None:
            self._reset_face_editor_binding()
            if problems:
                self._set_status("牌面基线未同步：" +
                                 "；".join(str(one) for one in problems[:2]), error=True)
            return
        self._bind_face_style(target, style)

    def _reset_face_editor_binding(self) -> None:
        """清掉牌面编辑器的全部残留：绑定、基线、意图、素材选择缓存。

        只在**明确成功换工程**与**明确总放弃**分支调用；
        **不要**加到 `_refresh_all`，否则正常局部刷新会把草稿一起清掉。
        """
        self._face_bound_target = None
        self._face_bound_style = {}
        self._faces_bound_material = None
        if not hasattr(self, "face_text_edit"):
            return
        self.face_text_edit.blockSignals(True)
        self.face_text_edit.clear()
        self.face_text_edit.blockSignals(False)
        for edit in (self.face_color_edit, self.face_background_edit,
                     self.face_font_size_edit):
            edit.blockSignals(True)
            edit.clear()
            edit.blockSignals(False)
        for key in ("text", "color", "backgroundColor", "fontSize", "shape",
                    "imageAssetId"):
            self.set_face_field_intent(key, "auto")
        self.face_target_label.setText("目标：—")
        if hasattr(self, "face_preview"):
            self.face_preview.clear()
            self.face_preview_state_label.setToolTip("")
            self.face_preview_state_label.setText("预览：—")

    def _adopt_candidate(self, candidate: dict) -> None:
        """把候选正式接受为"已应用"（成功保存/显式应用后才调用）。"""
        self.applied = candidate
        self._mark_unsaved()
        # 候选里可能含牌面提交 -> 基线必须跟着前进，
        # 否则"改回原值"会被误判成无改动（C352/B 的保存回改实证）
        self._accept_face_baseline()
        # C373 `QA-M029-FACEUI01`：复制出的新面要**立刻**可选，删除后下拉不能
        # 停在已经不存在的面上。`_refresh_face_combo` 内部自带 blockSignals，
        # 不会触发离开确认；旧选择仍合法时保持，否则退到第一项。
        self._refresh_face_combo(restore_face=self._current_selection()[1])
        # C379：删面后下拉是**静默**刷新的，`_on_face_changed` 不会跑，于是编辑目标
        # 与预览仍绑在已删面上（再输 14.25 会落到不存在的目标）。这里显式把当前
        # 有效面同步给表单与预览。
        self._refresh_face_style_form(force_reload=True)
        self._refresh_image_preview()

    # ── 编辑操作 ──────────────────────────────────────────────────────────
    def apply_current(self, silent: bool = False) -> bool:
        """显式"应用"按钮：先备候选，成功才采用并重绘。

        失败时**不动**已应用模型、也不改控件（输入与焦点保留）。
        """
        prepared = self.prepare_current_candidate()
        if not prepared.ok:
            if not silent:
                message = "；".join(str(one) for one in prepared.diagnostics)
                self._set_status(message or "没有可应用的模板", error=True)
                self._locate_invalid_input()
            return False
        if prepared.package is self.applied or prepared.package == self.applied:
            if not silent:
                self._set_status("没有需要应用的修改")
            return True
        self.applied = prepared.package
        self._mark_unsaved()
        # 先同步牌面基线再重绘：重绘会恢复下拉，旧草稿门会把程序动作当成作者切换
        self._accept_face_baseline()
        self._refresh_detail_keeping_draft()
        if not silent:
            self._set_status("已应用到草稿")
        return True

    def reload_current(self) -> None:
        """**总放弃**：整数与牌面草稿都回到已应用模型。

        必须 force_reload：不带它时 _refresh_face_style_form 会因为
        "同目标仍有草稿"而早退，牌面其实没被放弃（C352 实证）。
        只放弃牌面请用 _discard_face_draft()。
        """
        if self.applied is None or self.current_material_id is None:
            self._refresh_detail()
            self._reset_face_editor_binding()
            self._set_status("没有可放弃的修改")
            return
        # 整个放弃过程屏蔽切换信号：恢复下拉索引不能弹出"切换形态前确认"。
        # 真实作者切换不经过这里，确认逻辑本身没被削弱（C353 原例三）。
        self._block_face_switches()
        try:
            # 总放弃就是**要**让整数也回到已应用值，所以这里不恢复原文
            self._refresh_detail()
            if hasattr(self, "face_text_edit"):
                self._refresh_face_style_form(force_reload=True)
        finally:
            self._unblock_face_switches()
        self._set_status("已放弃修改")

    # ── 工程操作 ──────────────────────────────────────────────────────────
    def make_card(self) -> None:
        """Create a normal editable front. Preserve pending inputs using the usual guard."""
        from .first_card import FirstCardDialog
        if self.applied is not None and self.pending_state()["unapplied"]:
            if self.confirm_leave_pending("制作新牌") == "cancel":
                return
        dialog = FirstCardDialog(self, self.applied)
        if not dialog.exec():
            return
        if self.applied is None:
            self.assistant.new_document()
            self.path = None
            self.clear_reference_source()
        self.applied = dialog.package
        self.current_material_id = dialog.card_name
        self._reset_face_editor_binding()
        self._mark_unsaved()
        self._refresh_all()
        self.sections.setCurrentIndex(0)
        self.form_scroll.verticalScrollBar().setValue(0)
        self._set_status(f"已创建「{self.current_material_id}」")

    def _open_in_package(self, action):
        """启动页选物料时先新建包，取消后留在启动页。"""
        if self.applied is None:
            self.new_project()
        if self.applied is not None:
            return action()
        return False

    def new_project(self) -> None:
        if self.confirm_leave_pending("新建") == "cancel":
            return
        from PySide6.QtWidgets import QInputDialog
        package_id, ok = QInputDialog.getText(self, "新建物料包", "物料包名称")
        if not ok:
            return
        package_id = (package_id or "").strip()
        if package_id == "":
            self._set_status("工程 ID 不能为空", error=True)
            return
        try:
            package = md.empty_material_package(package_id)
        except ValueError as error:
            self._set_status(str(error), error=True)
            return
        problems = md.read_material_package(json.dumps(package))
        if not problems.ok:
            self._set_status("新建的工程不合法：" +
                             "；".join(str(one) for one in problems.diagnostics), error=True)
            return
        self.assistant.new_document()
        self.applied = package
        self.path = None
        self.current_material_id = None
        self._mark_saved()
        self._reset_face_editor_binding()
        # M005-SOURCE：换了物料工程，旧的规则来源不能串用
        self.clear_reference_source()
        self._refresh_all()
        self.sections.setCurrentIndex(0)
        self.quick_card_button.setFocus()
        self._set_status(f"已新建「{package_id}」")

    def confirm_leave_pending(self, action: str) -> str:
        """离开当前工程前的统一门。

        返回 **"proceed" / "saved" / "discard" / "cancel"** ——
        调用方不许靠 dirty 猜"刚才有没有真的保存过"（B/C 实证的覆盘就出在猜这一下）。
        - `proceed`：本来就没有待处理内容
        - `saved`  ：作者选了保存，**并且真的写盘成功**
        - `discard`：作者选择放弃
        - `cancel` ：作者取消（调用方必须原地不动）
        """
        state = self.pending_state()
        if not state["any"]:
            return "proceed"
        text = "保存对当前物料包的更改吗？选择「否」将放弃更改。"
        choice = QMessageBox.question(
            self, f"{action}前确认", text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel)
        if choice == QMessageBox.StandardButton.Cancel:
            return "cancel"
        if choice == QMessageBox.StandardButton.No:
            return "discard"
        return "saved" if self.save_project() else "cancel"

    # ── 资源 / 骰子 / 标记（M014）────────────────────────────────────
    def rename_definition(self, field):
        from .material_rename import MaterialRenameDialog
        if not self.current_material_id:
            self._set_status("请先选择物料。", error=True)
            return False
        if self.pending_state()["unapplied"]:
            self._set_status("请先应用当前修改，再改名。", error=True)
            return False
        dialog = MaterialRenameDialog(self.applied, self.current_material_id, self, field=field)
        if not dialog.exec() or dialog.result_package is None or dialog.result_package == self.applied:
            return False
        self.assistant.rename_material(self.current_material_id, dialog.selected_id)
        self.current_material_id = dialog.selected_id
        self.applied = dialog.result_package
        self._reset_face_editor_binding()
        self._mark_unsaved()
        self._refresh_all()
        self._set_status("已改名。已导入的规则工程仍保留原快照。")
        return True

    def manage_appearance(self, operation):
        from .appearance_actions import revise_appearance
        from PySide6.QtWidgets import QInputDialog
        form, face = self._current_selection()
        identity = self.current_material_id
        if not identity or not form:
            self._set_status("请先选择形态。", error=True)
            return False
        if self.pending_state()["unapplied"]:
            self._set_status("请先应用当前修改。", error=True)
            return False
        name = ""
        if operation == "rename":
            name, ok = QInputDialog.getText(self, "更改牌面标识", f"「{face}」的新标识")
            if not ok:
                return False
        else:
            text = (f"清空「{identity}」的全部形态和牌面，重新设计？"
                    if operation == "reset" else f"删除「{form}」及其中的所有牌面？")
            if QMessageBox.question(self, "牌面管理", text, QMessageBox.StandardButton.Yes
                                    | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return False
        try:
            candidate = revise_appearance(
                self.applied, identity, form, face, operation, name,
                linked=(self._reference_project, getattr(getattr(self, "_rules_window", None), "applied", None)))
        except ValueError as error:
            self._set_status(str(error), error=True)
            return False
        self.assistant.revise_faces(identity, operation, form, face, name.strip())
        self.applied = candidate
        self._reset_face_editor_binding()
        self._mark_unsaved()
        self._refresh_all()
        if operation == "rename":
            self.select_face(form, name.strip())
        self._set_status("外观已更新，保存后写入文件。")
        return True

    def edit_transitions(self):
        from .card_transitions import CardTransitionsDialog
        if not self.current_material_id or library.current_kind(self) != "card":
            self._set_status("请先选择一张卡牌。", error=True)
            return False
        if self.pending_state()["unapplied"]:
            self._set_status("请先应用这张卡的修改。", error=True)
            return False
        dialog = CardTransitionsDialog(self.applied, self.current_material_id, self)
        if not dialog.exec() or dialog.result_package is None or dialog.result_package == self.applied:
            return False
        self._adopt_candidate(dialog.result_package)
        self._refresh_detail()
        self._set_status("形态转换已应用到草稿")
        return True

    def design_appearance(self):
        kind = library.current_kind(self)
        if kind not in ("other", "card") and not self.form_combo.count():
            if not library.create_appearance(self, kind):
                return
        self.sections.setCurrentIndex(1)

    def edit_material_profile(self):
        if self.applied is None or library.current_kind(self) in ("card", "other"):
            return False
        if self.pending_state()["unapplied"]:
            self._set_status("请先应用当前外观修改，再设置物料。", error=True)
            return False
        from .material_profile import MaterialProfileDialog
        dialog = MaterialProfileDialog(self.applied, self.current_material_id, self)
        if not dialog.exec() or dialog.result_package is None:
            return False
        if dialog.result_package != self.applied:
            self.applied = dialog.result_package
            self._mark_unsaved()
            self._refresh_all()
            self._set_status("物料设置已应用到草稿")
        return True

    def open_family_editor(self, initial_kind=None) -> bool:
        """资源、骰子、状态标记的新建与字段编辑（一个对话框按类别切换）。

        三者契约上同为 `kind="material"` + 不同 `body.materialKind`，
        且 1.0.0 的 `body` 只有 `{"type": "object"}` —— **没有**按类别的字段白名单，
        所以只做**按键合并**，不发明字段。

        行内明确不在本项：完整库存（E06a）、骰权重与掷骰（E06c）、标记到期（E05c）。
        """
        from PySide6.QtWidgets import (
            QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog,
            QLabel, QListWidget, QPushButton, QVBoxLayout,
        )

        from . import material_families as mf

        if self.applied is None:
            self._set_status("先新建或打开一个物料工程。", error=True)
            return False
        if self.pending_state().get("unapplied"):
            self._set_status(
                "有未应用的更改。请先选择「应用到草稿」或「放弃修改」，"
                "再打开资源/骰子/标记。", error=True)
            return False

        kind_labels = {"resource": "资源", "die": "骰子", "marker": "状态标记"}
        working: dict = {"package": md._deep_copy(self.applied),
                         "changed": False}
        dialog = QDialog(self)
        dialog.setWindowTitle("资源 / 骰子 / 状态标记")
        dialog.resize(580, 420)
        layout = QVBoxLayout(dialog)
        kind_row = QHBoxLayout()
        kind_row.addWidget(QLabel("类别："))
        kind_box = QComboBox(dialog)
        for key in mf.FAMILY_KINDS:
            kind_box.addItem(kind_labels[key], key)
        target_kind = initial_kind or library.current_kind(self)
        if target_kind in mf.FAMILY_KINDS:
            kind_box.setCurrentIndex(kind_box.findData(target_kind))
        kind_row.addWidget(kind_box)
        kind_row.addStretch(1)
        layout.addLayout(kind_row)

        listbox = QListWidget(dialog)
        layout.addWidget(listbox, 1)

        bar = QHBoxLayout()
        create_button = QPushButton("新建所选类别…")
        field_button = QPushButton("编辑属性…")
        for one in (create_button, field_button):
            bar.addWidget(one)
        bar.addStretch(1)
        layout.addLayout(bar)

        status = QLabel("")
        status.setWordWrap(True)
        layout.addWidget(status)

        def say(message: str, error: bool = False) -> None:
            status.setText(message)
            tone(status, "error" if error else "ok")

        def current_kind() -> str:
            return kind_box.currentData() or "resource"

        def current_id() -> str | None:
            return _selected_definition_id(listbox)

        def refresh(select: str | None = None) -> None:
            listbox.clear()
            for one in mf.read_families(working["package"], current_kind()):
                shown = ", ".join(f"{key}={value!r}"
                                  for key, value in one["fields"].items()
                                  if key != "appearance")
                _add_identified_item(listbox, one["materialId"],
                                     shown or "（暂无属性）")
            if select is not None:
                _select_definition(listbox, select)
            if listbox.currentRow() < 0 and listbox.count() > 0:
                listbox.setCurrentRow(0)

        def adopt(result) -> bool:
            if not result.ok:
                say("被拒：" + "；".join(
                    str(one) for one in result.diagnostics[:3]), error=True)
                return False
            working["package"] = result.package
            working["changed"] = True
            refresh((result.detail or {}).get("materialId"))
            return True

        def do_create() -> None:
            kind = current_kind()
            material_id, ok = QInputDialog.getText(
                dialog, f"新建{kind_labels[kind]}", "名称")
            if not ok or not material_id.strip():
                say("已取消新建")
                return
            if adopt(mf.edit_family(working["package"], material_id.strip(),
                                    kind, {}, operation="create")):
                say(f"已新建{kind_labels[kind]} {material_id.strip()}")

        def do_field() -> None:
            wanted = current_id()
            if wanted is None:
                say("先在上表选一个定义", error=True)
                return
            key, ok = QInputDialog.getText(
                dialog, "编辑属性", "属性名称")
            if not ok or not key.strip():
                say("已取消")
                return
            raw, ok2 = QInputDialog.getText(
                dialog, "编辑属性",
                f"{key.strip()} 的值（例如 2 或红色）")
            if not ok2:
                say("已取消")
                return
            value: object = _parse_field_value(raw)
            if adopt(mf.edit_family(working["package"], wanted,
                                    current_kind(), {key.strip(): value},
                                    operation="update")):
                say(f"已设置 {key.strip()}")

        create_button.clicked.connect(lambda: do_create())
        field_button.clicked.connect(lambda: do_field())
        kind_box.currentIndexChanged.connect(lambda _index: refresh())

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        refresh(self.current_material_id)
        if dialog.exec() != 1:
            self._set_status("已关闭资源/骰子/标记（未改动）")
            return False
        if not working["changed"]:
            self._set_status("资源/骰子/标记未做改动")
            return False
        problems = md.validate_material_package(working["package"])
        if problems:
            self._set_status(
                "资源/骰子/标记返回的物料包不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = working["package"]
        selected = _selected_definition_id(listbox)
        if selected and selected != self.current_material_id:
            self.current_material_id = selected
            self._reset_face_editor_binding()
            self.sections.setCurrentIndex(0)
        self._mark_unsaved()
        self._refresh_all()
        self._set_status("资源/骰子/标记已更新")
        return True

    # ── 旗帜/设施定义（M013）─────────────────────────────────────────
    def open_site_editor(self) -> bool:
        """旗帜/设施（同为 `materialKind="site_piece"`）的新建与字段编辑。

        契约层面**没有**按类别给的字段白名单（1.0.0 的 `materials[].body` 只是
        `{"type": "object"}`），所以这里只做**按键合并**，不发明子类别字段。
        外观沿用本窗口已有的形态/牌面与面样式编辑。
        """
        from PySide6.QtWidgets import (
            QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel,
            QListWidget, QPushButton, QVBoxLayout,
        )

        from . import material_sites as ms

        if self.applied is None:
            self._set_status("先新建或打开一个物料工程。", error=True)
            return False
        if self.pending_state().get("unapplied"):
            self._set_status(
                "有未应用的更改。请先选择「应用到草稿」或「放弃修改」，"
                "再打开旗帜/设施定义。", error=True)
            return False

        working: dict = {"package": md._deep_copy(self.applied),
                         "changed": False}
        dialog = QDialog(self)
        dialog.setWindowTitle("旗帜/设施定义")
        dialog.resize(560, 380)
        layout = QVBoxLayout(dialog)
        listbox = QListWidget(dialog)
        layout.addWidget(listbox, 1)

        bar = QHBoxLayout()
        create_button = QPushButton("新建旗帜/设施…")
        field_button = QPushButton("编辑属性…")
        for one in (create_button, field_button):
            bar.addWidget(one)
        bar.addStretch(1)
        layout.addLayout(bar)

        status = QLabel("")
        status.setWordWrap(True)
        layout.addWidget(status)

        def say(message: str, error: bool = False) -> None:
            status.setText(message)
            tone(status, "error" if error else "ok")

        def current_site() -> str | None:
            return _selected_definition_id(listbox)

        def refresh(select: str | None = None) -> None:
            listbox.clear()
            for one in ms.read_sites(working["package"]):
                shown = ", ".join(f"{key}={value!r}"
                                  for key, value in one["fields"].items()
                                  if key != "appearance")
                _add_identified_item(listbox, one["materialId"],
                                     shown or "（暂无属性）")
            if select is not None:
                _select_definition(listbox, select)
            if listbox.currentRow() < 0 and listbox.count() > 0:
                listbox.setCurrentRow(0)

        def adopt(result) -> bool:
            if not result.ok:
                say("被拒：" + "；".join(
                    str(one) for one in result.diagnostics[:3]), error=True)
                return False
            working["package"] = result.package
            working["changed"] = True
            refresh((result.detail or {}).get("materialId"))
            return True

        def do_create() -> None:
            material_id, ok = QInputDialog.getText(
                dialog, "新建旗帜/设施", "名称")
            if not ok or not material_id.strip():
                say("已取消新建")
                return
            if adopt(ms.edit_site(working["package"], material_id.strip(),
                                  {}, operation="create")):
                say(f"已新建 {material_id.strip()}")

        def do_field() -> None:
            wanted = current_site()
            if wanted is None:
                say("先在上表选一个定义", error=True)
                return
            key, ok = QInputDialog.getText(
                dialog, "编辑属性", "字段名（例如 kind）：")
            if not ok or not key.strip():
                say("已取消")
                return
            raw, ok2 = QInputDialog.getText(
                dialog, "编辑属性",
                f"{key.strip()} 的值（例如 2 或红色）")
            if not ok2:
                say("已取消")
                return
            value: object = _parse_field_value(raw)
            if adopt(ms.edit_site(working["package"], wanted,
                                  {key.strip(): value}, operation="update")):
                say(f"已设置 {key.strip()}")

        create_button.clicked.connect(lambda: do_create())
        field_button.clicked.connect(lambda: do_field())

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        refresh(self.current_material_id)
        if dialog.exec() != 1:
            self._set_status("已关闭旗帜/设施定义（未改动）")
            return False
        if not working["changed"]:
            self._set_status("旗帜/设施定义未做改动")
            return False
        problems = md.validate_material_package(working["package"])
        if problems:
            self._set_status(
                "旗帜/设施定义返回的物料包不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = working["package"]
        selected = _selected_definition_id(listbox)
        if selected and selected != self.current_material_id:
            self.current_material_id = selected
            self._reset_face_editor_binding()
            self.sections.setCurrentIndex(0)
        self._mark_unsaved()
        self._refresh_all()
        self._set_status("旗帜/设施定义已更新")
        return True

    # ── 棋子定义（M012）──────────────────────────────────────────────
    def open_pawn_editor(self) -> bool:
        """棋子定义编辑：新建棋子、加/改扩展字段。改动只作**草稿**。

        外观**不在这里做**：本窗口已有形态/牌面与面样式编辑，棋子同样适用
        （命名面机制与类别无关）。
        """
        from PySide6.QtWidgets import (
            QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel,
            QListWidget, QPushButton, QVBoxLayout,
        )

        from . import material_pawns as mp

        if self.applied is None:
            self._set_status("先新建或打开一个物料工程。", error=True)
            return False
        if self.pending_state().get("unapplied"):
            self._set_status(
                "有未应用的更改。请先选择「应用到草稿」或「放弃修改」，"
                "再打开棋子定义。", error=True)
            return False

        working: dict = {"package": md._deep_copy(self.applied),
                         "changed": False}
        dialog = QDialog(self)
        dialog.setWindowTitle("棋子定义")
        dialog.resize(560, 380)
        layout = QVBoxLayout(dialog)
        listbox = QListWidget(dialog)
        layout.addWidget(listbox, 1)

        bar = QHBoxLayout()
        create_button = QPushButton("新建棋子…")
        field_button = QPushButton("编辑属性…")
        for one in (create_button, field_button):
            bar.addWidget(one)
        bar.addStretch(1)
        layout.addLayout(bar)

        status = QLabel("")
        status.setWordWrap(True)
        layout.addWidget(status)

        def say(message: str, error: bool = False) -> None:
            status.setText(message)
            tone(status, "error" if error else "ok")

        def current_pawn() -> str | None:
            return _selected_definition_id(listbox)

        def refresh(select: str | None = None) -> None:
            listbox.clear()
            for one in mp.read_pawns(working["package"]):
                shown = ", ".join(f"{key}={value!r}"
                                  for key, value in one["fields"].items()
                                  if key != "appearance")
                _add_identified_item(listbox, one["materialId"],
                                     shown or "（暂无属性）")
            if select is not None:
                _select_definition(listbox, select)
            if listbox.currentRow() < 0 and listbox.count() > 0:
                listbox.setCurrentRow(0)

        def adopt(result) -> bool:
            if not result.ok:
                say("被拒：" + "；".join(
                    str(one) for one in result.diagnostics[:3]), error=True)
                return False
            working["package"] = result.package
            working["changed"] = True
            refresh((result.detail or {}).get("materialId"))
            return True

        def do_create() -> None:
            material_id, ok = QInputDialog.getText(
                dialog, "新建棋子", "棋子名称")
            if not ok or not material_id.strip():
                say("已取消新建棋子")
                return
            if adopt(mp.edit_pawn(working["package"], material_id.strip(),
                                  {}, operation="create")):
                say(f"已新建棋子 {material_id.strip()}")

        def do_field() -> None:
            wanted = current_pawn()
            if wanted is None:
                say("先在上表选一个棋子", error=True)
                return
            key, ok = QInputDialog.getText(
                dialog, "编辑属性", "字段名（例如 movement）：")
            if not ok or not key.strip():
                say("已取消")
                return
            raw, ok2 = QInputDialog.getText(
                dialog, "编辑属性",
                f"{key.strip()} 的值（例如 2 或红色）")
            if not ok2:
                say("已取消")
                return
            # 不是 JSON（含 NaN/Infinity 这类非标准常量）就按**字符串**存，不擅自转换
            value: object = _parse_field_value(raw)
            if adopt(mp.edit_pawn(working["package"], wanted,
                                  {key.strip(): value}, operation="update")):
                say(f"已设置 {key.strip()}")

        create_button.clicked.connect(lambda: do_create())
        field_button.clicked.connect(lambda: do_field())

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        refresh(self.current_material_id)
        if dialog.exec() != 1:
            self._set_status("已关闭棋子定义（未改动）")
            return False
        if not working["changed"]:
            self._set_status("棋子定义未做改动")
            return False
        problems = md.validate_material_package(working["package"])
        if problems:
            self._set_status(
                "棋子定义返回的物料包不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = working["package"]
        selected = _selected_definition_id(listbox)
        if selected and selected != self.current_material_id:
            self.current_material_id = selected
            self._reset_face_editor_binding()
            self.sections.setCurrentIndex(0)
        self._mark_unsaved()
        self._refresh_all()
        self._set_status("棋子定义已更新")
        return True

    # ── 地图定义（M011）──────────────────────────────────────────────
    def open_map_editor(self) -> bool:
        """地图定义编辑：新建地图、地点增删改。改动只作**草稿**，保存才落盘。

        与素材库同一套门：没工程拒、有未应用输入拒、取消不变、
        采用前自校验（不盲信对话框返回值）。
        """
        from PySide6.QtWidgets import (
            QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel,
            QListWidget, QPushButton, QVBoxLayout,
        )

        from . import material_maps as mm

        if self.applied is None:
            self._set_status("先新建或打开一个物料工程。", error=True)
            return False
        if self.pending_state().get("unapplied"):
            self._set_status(
                "有未应用的更改。请先选择「应用到草稿」或「放弃修改」，"
                "再打开地图定义。", error=True)
            return False

        working: dict = {"package": md._deep_copy(self.applied),
                         "changed": False}
        dialog = QDialog(self)
        dialog.setWindowTitle("地图定义")
        dialog.resize(560, 420)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("每张地图至少保留一个地点。"))
        listbox = QListWidget(dialog)
        layout.addWidget(listbox, 1)
        location_view = QListWidget(dialog)
        layout.addWidget(QLabel("所选地图的地点（按顺序）："))
        layout.addWidget(location_view, 1)

        bar = QHBoxLayout()
        create_button = QPushButton("新建地图…")
        append_button = QPushButton("追加地点…")
        rename_button = QPushButton("重命名地点…")
        remove_button = QPushButton("删除地点")
        for one in (create_button, append_button, rename_button, remove_button):
            bar.addWidget(one)
        bar.addStretch(1)
        layout.addLayout(bar)

        status = QLabel("")
        status.setWordWrap(True)
        layout.addWidget(status)

        def say(message: str, error: bool = False) -> None:
            status.setText(message)
            tone(status, "error" if error else "ok")

        def current_map() -> str | None:
            return _selected_definition_id(listbox)

        def refresh(select: str | None = None) -> None:
            listbox.clear()
            for one in mm.read_maps(working["package"]):
                _add_identified_item(listbox, one["materialId"],
                                     "、".join(one["locations"]))
            if select is not None:
                _select_definition(listbox, select)
            # 打开时默认选中第一张地图：否则作者看不到地点、按钮也无目标
            if listbox.currentRow() < 0 and listbox.count() > 0:
                listbox.setCurrentRow(0)
            show_locations()

        def show_locations() -> None:
            location_view.clear()
            wanted = current_map()
            if wanted is None:
                return
            for one in mm.read_maps(working["package"]):
                if one["materialId"] == wanted:
                    for location in one["locations"]:
                        location_view.addItem(location)
                    return

        def adopt(result) -> bool:
            if not result.ok:
                say("被拒：" + "；".join(
                    str(one) for one in result.diagnostics[:3]), error=True)
                return False
            working["package"] = result.package
            working["changed"] = True
            refresh((result.detail or {}).get("materialId"))
            return True

        def do_create() -> None:
            material_id, ok = QInputDialog.getText(
                dialog, "新建地图", "地图名称")
            if not ok or not material_id.strip():
                say("已取消新建地图")
                return
            first, ok2 = QInputDialog.getText(
                dialog, "新建地图", "第一个地点名称")
            if not ok2 or not first.strip():
                say("已取消新建地图")
                return
            if adopt(mm.edit_map(working["package"], material_id.strip(),
                                 [first.strip()], "create")):
                say(f"已新建地图 {material_id.strip()}")

        def do_append() -> None:
            wanted = current_map()
            if wanted is None:
                say("先在上表选一个地图", error=True)
                return
            location, ok = QInputDialog.getText(
                dialog, "追加地点", f"「{wanted}」的新地点名称")
            if not ok or not location.strip():
                say("已取消追加")
                return
            if adopt(mm.edit_map(working["package"], wanted,
                                 [location.strip()], "append")):
                say(f"已追加地点 {location.strip()}")

        def do_rename() -> None:
            wanted = current_map()
            item = location_view.currentItem()
            if wanted is None or item is None:
                say("先选地图再选一个地点", error=True)
                return
            old = item.text()
            new, ok = QInputDialog.getText(
                dialog, "重命名地点", f"把 {old} 改名成：", text=old)
            if not ok or not new.strip():
                say("已取消重命名")
                return
            if adopt(mm.rename_location(working["package"], wanted, old,
                                        new.strip())):
                say(f"已把 {old} 改名为 {new.strip()}（位置不变）")

        def do_remove() -> None:
            wanted = current_map()
            item = location_view.currentItem()
            if wanted is None or item is None:
                say("先选地图再选一个地点", error=True)
                return
            target = item.text()
            if adopt(mm.edit_map(working["package"], wanted, [target],
                                 "remove")):
                say(f"已删除地点 {target}")

        create_button.clicked.connect(lambda: do_create())
        append_button.clicked.connect(lambda: do_append())
        rename_button.clicked.connect(lambda: do_rename())
        remove_button.clicked.connect(lambda: do_remove())
        listbox.itemSelectionChanged.connect(show_locations)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        refresh(self.current_material_id)
        accepted = dialog.exec() == 1
        if not accepted:
            self._set_status("已关闭地图定义（未改动）")
            return False
        if not working["changed"]:
            self._set_status("地图定义未做改动")
            return False
        problems = md.validate_material_package(working["package"])
        if problems:
            self._set_status(
                "地图定义返回的物料包不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = working["package"]
        selected = _selected_definition_id(listbox)
        if selected and selected != self.current_material_id:
            self.current_material_id = selected
            self._reset_face_editor_binding()
            self.sections.setCurrentIndex(0)
        self._mark_unsaved()
        self._refresh_all()
        self._set_status("地图定义已更新")
        return True

    # ── 素材库（M007）────────────────────────────────────────────────
    def open_asset_library(self) -> bool:
        """打开素材页；作者点「确定」后把结果当**草稿**，仍需保存才落盘。

        有未应用的控件输入时先拦一下：素材页会把整份模型换成新副本，
        控件里的草稿会失去依据（先应用或放弃，作者自己选）。
        """
        from .asset_library_dialog import AssetLibraryDialog
        if self.applied is None:
            self._set_status("先新建或打开一个物料工程。", error=True)
            return False
        state = self.pending_state()
        if state.get("unapplied"):
            self._set_status(
                "有未应用的更改。请先选择「应用到草稿」或「放弃修改」，"
                "再打开素材库。", error=True)
            return False
        dialog = AssetLibraryDialog(self.applied, self)
        # exec() 返回 1 表示 Accepted（不在本模块导入 QDialog，避免多余依赖）
        accepted = dialog.exec() == 1
        if not accepted:
            self._set_status("已关闭素材库（未改动）")
            return False
        if not dialog.changed:
            self._set_status("素材库未做改动")
            return False
        # 不盲信对话框返回值：采用前自己再验一次，坏包不许进当前工程
        problems = md.validate_material_package(dialog.package)
        if problems:
            self._set_status(
                "素材库返回的物料包不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = dialog.package
        self._mark_unsaved()
        self._refresh_all()
        self._set_status("素材库已更新")
        return True

    # 兼容旧调用名（布尔语义：只要不是 cancel 就继续）
    def open_layout_position(self) -> bool:
        """「牌面布局位置…」：把作者带到**规则工程**的布局工作台。

        M030-MATERIAL-ENTRY-C450：位置属于规则工程的布局，**不写物料文件**。
        复用已有的 `open_rules_window()` 取得规则窗，再走它已签的
        `open_layout_dialog()`；尚未选规则工程时先调它的 `open_project_dialog()`，
        取消就收住（不硬塞一个空工程）。

        物料工程的 applied / path / 未保存编辑**全部留在本窗**——
        这里既不读也不写物料草稿。
        """
        window = self._rules_window_or_open()
        if window is None:
            if not self.open_rules_window():
                self._set_status("规则工程窗口没能打开，布局位置未改动。",
                                 error=True)
                return False
            window = self._rules_window_or_open()
        if window is None:
            self._set_status("规则工程窗口没能打开，布局位置未改动。",
                             error=True)
            return False
        if window.applied is None:
            # 还没有规则工程：借它原有的打开工程对话框，取消就收住
            if not window.open_project_dialog():
                self._set_status(
                    "已取消：没有选择规则工程，布局位置未改动。")
                return False
        if window.applied is None:      # 对话框返回真但没落工程（防御）
            self._set_status("规则工程还没有打开，布局位置未改动。", error=True)
            return False
        where = str(window.path) if window.path is not None else "（尚未保存）"
        self._set_status(
            f"布局位置属于规则工程 {where}；在规则窗的布局草稿里调整，"
            f"保存也保存在那里（物料文件不受影响）。")
        return window.open_layout_dialog()

    def _rules_window_or_open(self):
        """取得（必要时创建）独立规则窗；沿 `open_rules_window` 的强引用做法。"""
        existing = getattr(self, "_rules_window", None)
        if existing is not None:
            try:
                existing.show()
                existing.raise_()
                existing.activateWindow()
            except Exception:            # noqa: BLE001 - 无显示环境时不影响返回
                pass
            return existing
        return None

    def open_rules_window(self) -> bool:
        """打开**独立**规则工程窗口；两个窗口的 applied/path/dirty 完全分开。"""
        from .rules_window import RulesWindow
        existing = getattr(self, "_rules_window", None)
        if existing is not None:
            from .feature_directory import activate
            activate(existing)
            return True
        window = RulesWindow()
        window._material_window = self
        window.show()
        # 强引用挂在本窗上，避免被 Python GC 立刻回收
        self._rules_window = window
        self._set_status("已打开规则编辑器")
        return True

    # ── 引用与引用集合编辑（M005-REF-UI）──────────────────────────────────
    def open_reference_editor(self) -> bool:
        """「选择关联对象…」：编辑当前卡的引用或引用集合。

        复用既有门与采纳路径（`pending_state` 的应用/放弃/取消、`_adopt_candidate`），
        只多"这次要写哪张卡的引用"。**不写盘**：成功只进内存，等作者照常保存。

        - 无当前卡 → 提示先选卡；
        - 没有规则来源 → 提示先选来源（候选来自来源，不是猜的）；
        - 候选索引**每次调用重新算**（`reference_index`），换工程后不会串用；
        - 规则文件只读：本方法不改它、也不把它写进物料包。
        """
        if self.applied is None:
            self._set_status("先新建或打开物料工程，再关联其他对象", error=True)
            return False
        if self.current_material_id is None:
            self._set_status("先在左侧选一张卡，再关联其他对象", error=True)
            return False
        if self._reference_project is None:
            self._set_status("先点「选择规则文件」选择规则来源，才能挑选已有的卡牌或地点。", error=True)
            return False

        if self.pending_state()["unapplied"]:
            choice = QMessageBox.question(
                self, "打开引用编辑前确认",
                "应用当前更改吗？选择「否」将放弃更改。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel)
            if choice == QMessageBox.StandardButton.Cancel:
                self._set_status("已取消打开引用编辑（原文保留）")
                return False
            if choice == QMessageBox.StandardButton.Yes:
                prepared = self.prepare_current_candidate()
                if not prepared.ok:
                    self._set_status(
                        "应用失败，未打开引用编辑（输入保留）："
                        + "；".join(str(one) for one in prepared.diagnostics),
                        error=True)
                    return False
                self.applied = prepared.package     # 只进内存，**不写盘**
                self._mark_unsaved()
                self._accept_face_baseline()
                self._refresh_detail_keeping_draft()
            else:
                self.reload_current()               # 放弃：回到已应用声明

        # 每次调用按**当前来源**重算索引（不同工程重新计算，不复用旧索引）
        index = mr.reference_index(self._reference_project)

        from .material_reference_dialog import MaterialReferenceDialog

        dialog = MaterialReferenceDialog(self.applied, self.current_material_id,
                                         index, self,
                                         project=self._reference_project)
        accepted = dialog.exec()
        if not accepted or dialog.result_package is None:
            self._set_status("已取消关联（物料包未改变）")
            return False
        self._adopt_candidate(dialog.result_package)
        self._refresh_all()
        self._set_status(
            f"已更新 {self.current_material_id} 的引用（内存已应用，记得保存）")
        return True

    def open_typed_field_editor(self) -> bool:
        """「编辑属性表…」：打开同一制牌表并**定位当前卡**。

        复用既有入口与门（应用/放弃/返回、_adopt_candidate），
        只多一个"定位到哪张卡"的参数；不复制旧草稿、不写盘。
        """
        if self.current_material_id is None:
            self._set_status("先在左侧选一张卡", error=True)
            return False
        return self.open_card_table(focus_material=self.current_material_id)

    # ── 制牌表（自定义制牌）────────────────────────────────────────────────
    def open_card_gallery(self, *, zoom=False) -> bool:
        from .card_gallery import CardGallery
        if self.applied is None:
            return False
        prepared = self.prepare_current_candidate()
        # Invalid draft fields must not prevent browsing the last applied faces.
        source = prepared.package if prepared.ok else self.applied
        single = zoom and library.current_kind(self) != "card"
        dialog = CardGallery(source, self.current_material_id, self, single=single, read_only=not prepared.ok,
                             zoom=zoom, target=self._bound_face_target())
        if not dialog.exec() or not prepared.ok or not dialog.selected_id:
            return False
        if dialog.result_package is None and dialog.selected_id == self.current_material_id:
            return True
        candidate = dialog.result_package or prepared.package
        if candidate != self.applied:
            self._adopt_candidate(candidate)
        self.current_material_id = dialog.selected_id
        self.find_card.clear()
        self._reset_face_editor_binding()
        self._refresh_all()
        self._select_template(dialog.selected_id)
        self._set_status(("已创建副本，当前编辑 " if dialog.result_package else "当前编辑 ") + dialog.selected_id)
        return True

    def open_card_table(self, focus_material: str | None = None) -> bool:
        """打开制牌表：**模态草稿**，进入前**只应用主窗草稿，不写盘**。

        纪律（v2 细则第 2 步，C348 `QA-N2-CARD-DRAFT01` 原例二）：
        - 主窗有未应用原文时，用**窄确认**（应用 / 放弃 / 返回），
          「应用」走 `prepare_current_candidate` + `_adopt_candidate`：**只进内存**；
        - **绝不**调用 `save_project()` —— 打开制牌表不是写盘时机；
        - 表内编辑只持本次候选；应用成功才经 `_adopt_candidate` 回到主窗。
        """
        if self.applied is None:
            self._set_status("先新建或打开物料工程，再开制牌表", error=True)
            return False
        if self.pending_state()["unapplied"]:
            choice = QMessageBox.question(
                self, "打开制牌表前确认",
                "应用当前更改吗？选择「否」将放弃更改。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel)
            if choice == QMessageBox.StandardButton.Cancel:
                self._set_status("已取消打开制牌表（原文保留）")
                return False
            if choice == QMessageBox.StandardButton.Yes:
                prepared = self.prepare_current_candidate()
                if not prepared.ok:
                    self._set_status("应用失败，未打开制牌表（输入保留）："
                                     + "；".join(str(one) for one in prepared.diagnostics),
                                     error=True)
                    return False
                # 进入制牌表前的"应用"**也是一次真实提交**：
                # 必须当场同步牌面基线，否则随后关闭表会留下"已采用 B 但绑定 A"，
                # 再改回 A 就会重现"无 patch"（C353 第 2 条）。
                self.applied = prepared.package     # 只进内存，**不写盘**
                self._mark_unsaved()
                self._accept_face_baseline()
                self._refresh_detail_keeping_draft()
            else:
                self.reload_current()               # 放弃：回到已应用声明

        from .card_table_dialog import CardTableDialog

        dialog = CardTableDialog(self.applied, self, focus_material=focus_material)
        accepted = dialog.exec()
        if not accepted or dialog.applied_candidate is None:
            self._set_status("制牌表已关闭，工程未改动")
            return False
        self._adopt_candidate(dialog.applied_candidate)
        rows = len(dialog.draft_rows)
        self._refresh_all()
        if self.current_material_id is not None:
            self._select_template(self.current_material_id)
        self._set_status(f"已应用 {rows} 行")
        return True

    def _confirm_discard_unsaved(self) -> bool:
        return self.confirm_leave_pending("继续") != "cancel"

    # ── M024：形态写权限（T.FORM 的 set）────────────────────────────────
    def card_template_choices(self) -> list[tuple[str, str]]:
        """可授权形态写权限的卡模板：`(id, 标签)`。

        带 cardAttributes 的卡牌可以省略 materialKind。明确声明的非卡排除。
        判据与 `material_form_write.form_write_grants` 同一处，窗口不自建。
        """
        from . import material_form_write as mfw

        if self.applied is None:
            return []
        found: list[tuple[str, str]] = []
        for one in self.applied.get("materials") or []:
            if not isinstance(one, dict):
                continue
            body = one.get("body")
            if not isinstance(body, dict):
                continue
            if not mfw.is_card_template(body):
                continue
            identifier = one.get("id")
            if isinstance(identifier, str) and identifier:
                fields = "、".join(str(key) for key in body["cardAttributes"])
                found.append((identifier, f"{identifier}（字段：{fields}）"))
        return found

    def edit_form_write_dialog(self) -> bool:
        """按已选模板与字段显示/切换 `T.FORM` 的 set 授权。

        改动**只作草稿**（`_adopt_candidate`），保存才落盘；
        取消、被拒或未改动时 `applied` 与磁盘都不变。
        """
        from PySide6.QtWidgets import (
            QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog,
        )

        from . import material_form_write as mfw

        if self.applied is None:
            self._set_status("先打开或新建一个物料工程。", error=True)
            return False
        choices = self.card_template_choices()
        if not choices:
            self._set_status(
                "请先新建一张带属性的卡牌。", error=True)
            return False
        labels = [label for _ident, label in choices]
        picked, ok = QInputDialog.getItem(
            self, "形态写权限", "卡模板：", labels, 0, False)
        if not ok or not picked:
            self._set_status("已取消形态写权限")
            return False
        definition_id = choices[labels.index(picked)][0]
        grants = mfw.form_write_grants(self.applied, definition_id)
        fields = grants.get("fields") or {}
        if not fields:
            self._set_status(
                "请先为这张卡添加属性。" + "；".join(
                    str(one) for one in (grants.get("diagnostics") or [])[:2]),
                error=True)
            return False
        field_labels = [f"{name}（切换形态时可修改：{'开' if one['enabled'] else '关'}）"
                        for name, one in fields.items()]
        picked_field, ok2 = QInputDialog.getItem(
            self, "形态写权限", "字段：", field_labels, 0, False)
        if not ok2 or not picked_field:
            self._set_status("已取消形态写权限")
            return False
        field_id = list(fields)[field_labels.index(picked_field)]
        state = fields[field_id]

        dialog = QDialog(self)
        dialog.setWindowTitle(f"形态写权限 · {definition_id}.{field_id}")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(
            f"卡牌 {definition_id} · 属性 {field_id}"))
        box = QCheckBox("切换形态时允许修改这项属性")
        box.setChecked(bool(state["enabled"]))
        layout.addWidget(box)
        if state["transitions"]:
            layout.addWidget(QLabel(
                "该字段仍被这些形态变换消费（取消授权前要先改它们）：\n"
                + "\n".join(state["transitions"])))
        else:
            layout.addWidget(QLabel("当前没有使用这项属性的形态转换。"))
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != 1:
            self._set_status("已取消形态写权限（草稿未变）")
            return False
        wanted = bool(box.isChecked())
        if wanted == bool(state["enabled"]):
            self._set_status("形态写权限未改动")
            return False
        result = mfw.set_form_write(self.applied, definition_id, field_id,
                                    wanted)
        if not result.ok:
            self._set_status(
                "被拒：" + "；".join(str(one) for one in result.diagnostics[:3]),
                error=True)
            return False
        # `_adopt_candidate` 是 **void**（只收候选、返回 None），别拿它的返回值判成败
        self._adopt_candidate(result.package)
        self._set_status(
            f"{definition_id}.{field_id} 的 T.FORM set 已{'开启' if wanted else '关闭'}"
            "（草稿，保存后写盘）")
        return True

    def open_project_dialog(self) -> str | None:
        path, _ = QFileDialog.getOpenFileName(self, "打开物料工程", "", PACKAGE_FILTER)
        if not path:
            return None
        self.open_project(path)
        return path

    @staticmethod
    def _same_file(left: Path | None, right: Path | None) -> bool:
        """判断两个路径是否指向**同一个实际文件**。

        优先 `Path.samefile`（真实 inode/句柄）；文件还不存在时退回
        规范化绝对路径比较（Windows 下大小写不敏感）。
        """
        if left is None or right is None:
            return False
        try:
            return left.samefile(right)
        except OSError:
            return str(left.resolve()).casefold() == str(right.resolve()).casefold()

    def open_project(self, path: str | Path) -> bool:
        """打开文件。**同文件保存后必须重读新字节**，不能激活保存前的候选。

        B/C 实证的覆盘：已打开同一文件 → 改 3→7 未应用 → 选"保存并继续打开"
        → 旧实现激活的是**保存前**读到的候选（3），还把状态标成 clean，
        于是下一次普通保存把磁盘上的 7 覆盖回 3。
        """
        target = Path(path)
        result = None
        try:
            text = target.read_text(encoding="utf-8")
            result = md.read_material_package(text)
        except FileNotFoundError:
            # 文件还不存在：可能是"首次保存的目标就是随后要打开的文件"。
            # 早期错误门对**已存在但内容坏**的文件保留；不存在则交给确认门（保存可能创建它）。
            result = None
        except OSError as error:
            self._set_status(f"读不到文件：{error}", error=True)
            return False
        if result is not None and not result.ok:
            self._set_status("打开失败（旧工程保持不变）："
                             + "；".join(str(one) for one in result.diagnostics[:3]),
                             error=True)
            return False
        same_as_current = self._same_file(self.path, target)
        decision = self.confirm_leave_pending("打开")
        if decision == "cancel":
            return False
        if decision == "saved":
            # 刚才可能**刚写过目标文件**（同一文件或首次保存到它）：
            # 一律重读，绝不激活保存前读到的候选。
            try:
                fresh_text = target.read_text(encoding="utf-8")
            except OSError as error:
                # 重读失败：保住刚保存成功的工程，不回退到旧候选
                self._set_status(f"已保存，但重读文件失败（保留当前工程）：{error}",
                                 error=True)
                return False
            fresh = md.read_material_package(fresh_text)
            if not fresh.ok:
                self._set_status("已保存，但重读校验失败（保留当前工程）："
                                 + "；".join(str(one) for one in fresh.diagnostics[:3]),
                                 error=True)
                return False
            self.assistant.new_document()
            self.applied = fresh.package
            self.path = target
            self._mark_saved()
            # 新包 = 新导入寿命（同 ID/同内容也算）；旧牌面草稿与素材选择全部作废
            self._reset_face_editor_binding()
            # M005-SOURCE：换物料工程后旧规则来源不能串用
            self.clear_reference_source()
            self._refresh_all()
            if self.current_material_id is not None:
                self._select_template(self.current_material_id)
            self._set_status(f"已保存「{target.name}」")
            return True
        # proceed / discard：直接用先前读到的候选（没有保存动作，内容不会变）
        if result is None:
            self._set_status(f"文件不存在，无法打开：{target}", error=True)
            return False
        self.assistant.new_document()
        self.applied = result.package
        self.path = target
        self.current_material_id = None
        self._mark_saved()
        # proceed/discard 也是换工程：明确清掉旧草稿，不靠"缺目标"偶然清空
        self._reset_face_editor_binding()
        # M005-SOURCE：换物料工程后旧规则来源不能串用
        self.clear_reference_source()
        self._refresh_all()
        count = len(self.applied.get("materials") or [])
        self._set_status(f"已打开 {target.name}（{count} 个物料）")
        return True

    def _select_template(self, material_id: str) -> None:
        """在模板列表里按 id 选中（用于重读后保持选中）。"""
        for row in range(self.template_list.count()):
            item = self.template_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == material_id:
                self.template_list.setCurrentItem(item)
                self.current_material_id = material_id
                self._refresh_detail()
                return

    def save_project(self) -> bool:
        """保存：**先备候选 → 拿目标 → 写盘 → 成功才提交**内存基线。

        取消/校验失败/写盘失败都保原文、已应用值、选择/焦点与旧 path，
        也不会因为"取消过保存"而留下一次隐式应用。
        """
        if self.applied is None:
            self._set_status("没有可保存的工程", error=True)
            return False
        prepared = self.prepare_current_candidate()
        if not prepared.ok:
            self._locate_invalid_input()
            self._set_status("无法保存，请检查输入。"
                             + "；".join(str(one) for one in prepared.diagnostics),
                             error=True)
            return False
        candidate = prepared.package
        target = self.path
        if target is None:
            chosen, _ = QFileDialog.getSaveFileName(self, "保存物料工程", "", PACKAGE_FILTER)
            if not chosen:
                self._set_status("已取消保存")
                return False
            target = Path(chosen)
        result = md.save_material_package(candidate, target)
        if not result.ok:
            self._set_status("；".join(str(one) for one in result.diagnostics), error=True)
            return False
        # 写盘成功：此时才同步内存基线、path 与磁盘状态，并重绘以对齐控件
        self.applied = candidate
        self.path = target
        self._mark_saved()
        # 保存成功 = 一次真实提交：牌面基线必须前进到刚写盘的值，
        # 否则"保存 B 之后改回 A"会被判成无改动、磁盘仍是 B（C352/B 实证）
        self._accept_face_baseline()
        self._refresh_detail_keeping_draft()
        self._set_status(f"已保存到 {self.path}")
        return True

    @staticmethod
    def _same_target(first: Path, second: Path) -> bool:
        """判断两个路径是否指向**同一个文件**（存在时用 samefile 证同）。"""
        try:
            if first.resolve() == second.resolve():
                return True
        except OSError:
            if str(first).lower() == str(second).lower():
                return True
        try:
            if first.exists() and second.exists() and first.samefile(second):
                return True
        except OSError:
            pass
        return False

    def save_as_new_version_dialog(self) -> bool:
        """显式「另存为 1.1.0…」：**只有这条路**能把文件升到 1.1.0。

        次序按细则（C369 的升级次序）：
        ① 收当前控件草稿（不先 apply）→
        ② 在**候选**上把 `formatVersion` 改成 1.1.0 →
        ③ 用**已发布的 1.1.0 校验器**核整份包（含字号往返与摘要）→
        ④ 选目标、拒与源同路径 → ⑤ 原子写 → **写成功才**切换 applied/path/基线。

        取消、校验失败、同路径、写失败：applied、path、dirty、未应用草稿与磁盘**全部不变**。
        """
        if self.applied is None:
            self._set_status("先打开或新建一个物料工程。", error=True)
            return False
        if self._current_format_version() == md.NEW_FORMAT_VERSION:
            self._set_status("当前工程已经是 1.1.0，不需要再升级。")
            return False
        # ① 先收草稿（不 apply_current，避免改变既有语义）
        collected = self.prepare_current_candidate()
        if not collected.ok or collected.package is None:
            self._set_status(
                "当前输入有误，未升级（草稿与旧文件都未变）："
                + "；".join(str(one) for one in collected.diagnostics[:3]),
                error=True)
            return False
        # ② 只在**这一份候选**上升版
        upgraded = md._deep_copy(dict(collected.package))
        upgraded["formatVersion"] = md.NEW_FORMAT_VERSION
        # ③ 按 1.1.0 校验（旧草稿里若已输入未通过旧版校验的小数，这里会具名拒绝）
        problem = md._new_version_problem(upgraded)
        if problem is not None:
            self._set_status(
                "这份内容还不能升到 1.1.0（工程与磁盘都未变）：" + problem,
                error=True)
            return False
        # ④ 选目标；不许和当前文件同路径（那会覆盖原 1.0.0 文件）
        suggested = (str(self.path.with_name(self.path.stem + "-1.1.0"
                                             + self.path.suffix))
                     if self.path is not None else "物料工程-1.1.0.json")
        chosen, _ = QFileDialog.getSaveFileName(
            self, "另存为 native-author/1.1.0", suggested, PACKAGE_FILTER)
        if not chosen:
            self._set_status("已取消升级（原工程、原路径与磁盘都未变）")
            return False
        target = Path(chosen)
        if self.path is not None and self._same_target(target, self.path):
            self._set_status(
                "不能把 1.1.0 直接写到原文件上；请另选一个新路径（原文件保持不变）。",
                error=True)
            return False
        # ⑤ 原子写；成功才切换
        result = md.save_material_package(upgraded, target)
        if not result.ok:
            self._set_status(
                "升级写盘失败（原工程与旧文件都未变）："
                + "；".join(str(one) for one in result.diagnostics[:3]),
                error=True)
            return False
        self.applied = upgraded
        self.path = target
        self._mark_saved()
        self._accept_face_baseline()
        self._refresh_all()
        self._set_status(
            f"已另存为 native-author/1.1.0：{target.name}；"
            f"现在可以在字号里写 12.5 这类小数")
        return True

    def save_next_revision_dialog(self) -> bool:
        """把当前内容**另存为 revision+1 的新文件**；原文件与基线都不动。

        次序按细则：收全部当前控件草稿（**不**先 apply）→ prepare_next_revision →
        显示 packageId 与 r→r+1 并说明"另存保旧" → 选目标 → 拒同一文件 →
        原子写 → **写成功才**切换 applied/path/clean/基线。
        取消、无效输入、与源同路径、写失败：applied、path、dirty、未应用的
        整数/牌面原文与基线**全部不变**。
        """
        if self.applied is None:
            self._set_status("先打开或新建一个物料工程。", error=True)
            return False
        # ① 先收当前控件草稿（不 apply_current，免得改变既有语义）
        # 注意：prepare_current_candidate() 返回 **EditResult**（.ok/.package/.diagnostics），
        # 不是裸 dict —— 我一开始按 dict 用，直接 AttributeError（实测踩过）。
        collected = self.prepare_current_candidate()
        if not collected.ok or collected.package is None:
            self._set_status(
                "当前输入有误，未增版（草稿与旧文件都未变）："
                + "；".join(str(one) for one in collected.diagnostics[:3]),
                error=True)
            return False
        candidate_package = collected.package
        # ② 只在**这一份候选**上增版
        prepared = md.prepare_next_revision(candidate_package)
        if not prepared.ok:
            self._set_status(
                "无法增版：" + "；".join(str(one) for one in prepared.diagnostics[:3]),
                error=True)
            return False
        new_package = prepared.package
        old_revision = candidate_package.get("revision")
        new_revision = new_package.get("revision")

        # ③ 一次清楚的确认：显示 packageId 与 r→r+1，并说明另存保旧
        answer = QMessageBox.question(
            self, "另存为下一版物料包",
            f"将「{new_package.get('packageId')}」另存为新文件？\n"
            f"版本号  {old_revision} → {new_revision}",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Ok:
            self._set_status("已取消增版（草稿与旧文件都未变）")
            return False

        # ④ 选目标
        suggested = ""
        if self.path is not None:
            suggested = str(self.path.with_name(
                f"{self.path.stem}-r{new_revision}{self.path.suffix}"))
        picked, _ = QFileDialog.getSaveFileName(
            self, "另存为下一版物料包", suggested,
            "物料包 (*.json);;所有文件 (*)")
        if not picked:
            self._set_status("已取消增版（草稿与旧文件都未变）")
            return False
        target = Path(picked)

        # ⑤ 拒同一文件：不许借"另存"覆盖当前源文件
        if self.path is not None and self._same_target(target, Path(self.path)):
            self._set_status(
                "目标与当前文件是同一个文件，已拒绝（原文件保持不变）。"
                "请另选一个不同的文件名。", error=True)
            return False

        # ⑥ 原子写；失败一律保全部状态
        saved = md.save_material_package(new_package, target)
        if not saved.ok:
            self._set_status(
                "增版保存失败（草稿与旧文件都未变）："
                + "；".join(str(one) for one in saved.diagnostics[:3]), error=True)
            return False

        # ⑦ **写成功才**切换
        self.applied = new_package
        self.path = target
        self._mark_saved()
        self._accept_face_baseline(None)
        self._refresh_detail_keeping_draft()
        self._set_status(
            f"已另存为下一版：revision {old_revision} → {new_revision}（新文件 "
            f"{target.name}）；原文件未改动。")
        return True

    def export_package_dialog(self) -> str | None:
        """导出完整物料包：同样用候选，取消/失败**不**改动内存应用基线。

        成功导出按既定"先应用再导出"语义：把候选同步为已应用，
        但**不清**当前工程的未保存标记（导出≠保存到工程文件）。
        """
        if self.applied is None:
            self._set_status("没有可导出的工程", error=True)
            return None
        prepared = self.prepare_current_candidate()
        if not prepared.ok:
            self._set_status("导出前校验失败（输入保留）："
                             + "；".join(str(one) for one in prepared.diagnostics),
                             error=True)
            return None
        candidate = prepared.package
        path, _ = QFileDialog.getSaveFileName(self, "导出完整物料包", "", PACKAGE_FILTER)
        if not path:
            self._set_status("已取消导出（原状态不变）")
            return None
        result = md.save_material_package(candidate, path)
        if not result.ok:
            self._set_status("；".join(str(one) for one in result.diagnostics), error=True)
            return None
        # 导出成功：采用的候选成为已应用（既有语义），但工程文件仍未保存
        became_dirty = self.pending_state()["any"]
        self.applied = candidate
        if became_dirty:
            self._mark_unsaved()
        # 导出成功 = 候选已成为已应用：牌面基线同样要前进
        self._accept_face_baseline()
        self._refresh_detail_keeping_draft()
        self._set_status(f"已导出完整物料包到 {path}")
        return path

    # ── 模板 / 牌面 / 图片 ────────────────────────────────────────────────
    def add_template_dialog(self) -> None:
        if self.applied is None:
            self._set_status("先新建或打开物料工程", error=True)
            return
        # 新增模板会**换掉编辑身份**：先把当前草稿按作者选择处理，
        # 不能静默把旧输入丢掉、也不能静默提交。
        if self.pending_state()["unapplied"]:
            if self.confirm_leave_pending("新增模板") == "cancel":
                self._set_status("已取消新增模板（原状态不变）")
                return
        from PySide6.QtWidgets import QInputDialog
        material_id, ok = QInputDialog.getText(self, "新建空白卡", "牌名")
        if not ok:
            return
        result = md.add_card_material(self.applied, material_id)
        if not result.ok:
            self._set_status("；".join(str(one) for one in result.diagnostics), error=True)
            return
        self.applied = result.package
        self.current_material_id = (material_id or "").strip()
        self._mark_unsaved()
        self._refresh_all()
        self.sections.setCurrentIndex(0)
        self._set_status(f"已新建空白卡「{self.current_material_id}」")

    def add_integer_field_dialog(self) -> bool:
        """**真实新增整数字段**：读字段名与默认值，严格校验后并入当前卡模板。

        失败保旧模型与已填输入（不重绘、不清空）；成功只更新属性视图，
        并**保住**其他整数控件里未应用的原文。
        """
        if self.applied is None or self.current_material_id is None:
            self._set_status("先选中一个卡模板", error=True)
            return False
        from PySide6.QtWidgets import QInputDialog
        common = {caption: key for key, caption in NUMBER_NAMES.items()}
        field_name, ok = QInputDialog.getText(
            self, "添加数值", "可填点数、费用、攻击力、生命值或防御力。\n自取名称请用英文开头，可加数字和下划线。",
            text=next((k for k, v in common.items() if v not in self.integer_edits), ""))
        if not ok:
            self._set_status("已取消新增字段")
            return False
        default_text, ok = QInputDialog.getText(
            self, "设置数字", f"这张牌的 {field_name} 起初是多少？填没有小数点的数字。", text="0")
        if not ok:
            self._set_status("已取消新增字段")
            return False
        field_name = common.get(field_name.strip(), field_name)
        result = md.add_integer_field(self.applied, self.current_material_id,
                                      field_name, default_text)
        if not result.ok:
            self._set_status("；".join(str(one) for one in result.diagnostics), error=True)
            return False
        self.applied = result.package
        self._mark_unsaved()
        self._refresh_detail_keeping_draft()   # 不吞其他整数原文
        self._set_status(f"已添加 {NUMBER_NAMES.get(field_name, field_name)}"
                         f" = {result.detail['value']}（请点上方保存）")
        return True

    def add_form_dialog(self) -> None:
        if self.applied is None or self.current_material_id is None:
            self._set_status("先选中一个模板", error=True)
            return
        from PySide6.QtWidgets import QInputDialog
        form_id, ok = QInputDialog.getText(self, "新增形态", "形态名称", text="standard")
        if not ok:
            return
        material_id = self.current_material_id
        new_form = (form_id or "").strip()
        # ① 先用**临时候选**验证 ID（不改模型），避免非法 ID 触发无谓确认
        trial = md.add_form(self.applied, material_id, new_form)
        if not trial.ok:
            self._set_status("；".join(str(one) for one in trial.diagnostics), error=True)
            return
        # ② 再问旧草稿怎么处理；取消时**一步模型都没动**
        if self._guard_face_draft("新增形态") == "cancelled":
            self._restore_bound_selection()
            self._set_status("已取消新增形态（工程未改动，牌面原文未丢）")
            return
        # ③ 退门可能**已经把旧面的新文字应用进 applied**，所以旧 trial 里的旧面
        #    仍是确认前的值 —— 必须基于**此刻**的 applied 重建候选，
        #    否则会用过期包把刚确认的文字覆盖回去（C353 原例一）。
        fresh = md.add_form(self.applied, material_id, new_form)
        if not fresh.ok:
            self._set_status("新增形态失败（已应用的牌面修改保留）："
                             + "；".join(str(one) for one in fresh.diagnostics),
                             error=True)
            self._restore_bound_selection()
            return
        self.applied = fresh.package
        self._mark_unsaved()
        self._accept_face_baseline()
        self._refresh_detail_keeping_draft()   # 不吞当前整数原文
        self.select_face(new_form, "")          # 显式选中新形态（不回顶项）
        self._set_status(f"已新增形态 {new_form}")

    def add_face_dialog(self) -> None:
        if self.applied is None or self.current_material_id is None:
            self._set_status("先选中一个模板", error=True)
            return
        form_id = self.form_combo.currentText()
        if not form_id:
            self._set_status("先新增或选择一个形态", error=True)
            return
        from PySide6.QtWidgets import QInputDialog
        face_id, ok = QInputDialog.getText(self, "新增牌面", "牌面标识，例如 front 或 back", text="front")
        if not ok:
            return
        material_id = self.current_material_id
        new_face = (face_id or "").strip()
        # ① 临时候选验证 ID（不改模型）
        trial = md.add_face(self.applied, material_id, form_id, new_face)
        if not trial.ok:
            self._set_status("；".join(str(one) for one in trial.diagnostics), error=True)
            return
        # ② 再问旧草稿；取消时工程里**不会**多出一个面
        if self._guard_face_draft("新增牌面") == "cancelled":
            self._restore_bound_selection()
            self._set_status("已取消新增牌面（工程未改动，牌面原文未丢）")
            return
        # ③ 退门可能已把旧面新文字应用进 applied → 基于**此刻**的包重建
        fresh = md.add_face(self.applied, material_id, form_id, new_face)
        if not fresh.ok:
            self._set_status("新增牌面失败（已应用的牌面修改保留）："
                             + "；".join(str(one) for one in fresh.diagnostics),
                             error=True)
            self._restore_bound_selection()
            return
        self.applied = fresh.package
        self._mark_unsaved()
        self._accept_face_baseline()
        self._refresh_detail_keeping_draft()   # 不吞当前整数原文
        self.select_face(form_id, new_face)    # 显式选中新牌面
        self._set_status(f"已新增牌面 {form_id}/{new_face}")

    # ── 导入图片（含 assetId 冲突时另取）──────────────────────────────────
    def _suggest_asset_id(self, material_id: str, form_id: str, face_id: str) -> str:
        """建议的素材 ID；已被占用时给一个带后缀的建议（仍需作者确认）。"""
        base = f"{material_id}-{form_id}-{face_id}"
        existing = {str(one.get("assetId"))
                    for one in (self.applied or {}).get("assets", []) or []}
        if base not in existing:
            return base
        suffix = 2
        while f"{base}-{suffix}" in existing:
            suffix += 1
        return f"{base}-{suffix}"

    def import_image_dialog(self) -> bool:
        """导入本地图片到**当前绑定目标**；assetId 冲突时让作者另取。

        - 取消选文件 / 取消取名 / 解码失败 → 旧引用、素材与其他草稿都不动；
        - 重名**不覆盖**共享素材：给建议后缀，但由作者确认（可见）；
        - 成功后把新素材放进图片草稿并预览，随统一应用提交。
        """
        from PySide6.QtWidgets import QInputDialog
        if self.applied is None or self.current_material_id is None:
            self._set_status("先选中一个模板", error=True)
            return False
        target = self._bound_face_target() or self._face_style_target()
        if target is None:
            self._set_status("先选择形态与牌面", error=True)
            return False
        material_id, form_id, face_id = target
        # **同目标导图不是"离开牌面"**：不需要先应用当前文字才能选文件。
        # 先选文件，任何一步取消都不动 applied / dirty / 绑定 / 原文（C353 原例二）。
        path, _ = QFileDialog.getOpenFileName(self, "导入本地图片", "", IMAGE_FILTER)
        if not path:
            self._set_status("已取消导入（模型与草稿未变）")
            return False
        suggestion = self._suggest_asset_id(material_id, form_id, face_id)
        existing = {str(one.get("assetId"))
                    for one in (self.applied or {}).get("assets", []) or []}
        asset_id = suggestion
        while True:
            asset_id, ok = QInputDialog.getText(
                self, "给图片起名",
                "素材名称",
                text=asset_id)
            if not ok:
                self._set_status("已取消导入（模型与草稿未变）")
                return False
            asset_id = (asset_id or "").strip()
            if asset_id == "":
                self._set_status("素材 ID 不能为空", error=True)
                continue
            if asset_id in existing:
                self._set_status(f"素材 ID 已存在：{asset_id}（不覆盖共享素材，请换一个）",
                                 error=True)
                continue
            break
        return self.import_image(material_id, form_id, face_id, path, asset_id=asset_id)

    def import_image(self, material_id: str, form_id: str, face_id: str,
                     path: str, asset_id: str | None = None) -> bool:
        """导入图片：**原字节**入库 → 声明 assetId → 放进该面的图片草稿。"""
        if self.applied is None:
            return False
        if asset_id is None:
            asset_id = self._suggest_asset_id(material_id, form_id, face_id)
        result = md.import_image(self.applied, asset_id, path)
        if not result.ok:
            self._set_status("导入失败（旧模型与字节不变）："
                             + "；".join(str(one) for one in result.diagnostics),
                             error=True)
            return False
        # 素材入库是真实的模型变更（字节已进包），但**牌面引用**仍留在草稿里，
        # 由作者点「应用牌面样式」时才写进 style —— 这样连续导图不会互相覆盖。
        #
        # 关键：这里**不能** select_face(force_reload) 或 _accept_face_baseline，
        # 那会把尚未提交的文字/颜色假记成"已应用"并吞掉原文（C353 原例二）。
        # 只把新 assetId 放进图片草稿，其余原文与意图原样保留。
        self.applied = result.package
        self._mark_unsaved()
        # 素材下拉需要能看到新 ID；保持同一 material/form/face 绑定
        self._refresh_face_asset_combo()
        index = self.face_asset_combo.findText(asset_id)
        if index >= 0:
            self.face_asset_combo.setCurrentIndex(index)
        self.set_face_field_intent("imageAssetId", "set")
        self._refresh_image_preview()
        self._refresh_detail_keeping_draft()
        self._update_face_candidate_preview()
        self._set_status("已添加图片")
        return True

    # ── 关闭 ──────────────────────────────────────────────────────────────
    def closeEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        """保存并关闭 / 放弃并关闭 / 取消。

        判据与打开、新建、切换模板**同一个** `pending_state()`：
        纯整数输入（还没点应用）也算草稿，不能因为 `_unsaved_changes` 是 False 就静默关掉。
        """
        if self.confirm_leave_pending("关闭") != "cancel":
            peer = getattr(self, "_rules_window", None)
            if peer is not None:
                peer._material_window = self._rules_window = None
            event.accept()
            return
        # 作者选了取消，或保存没成功：留在窗口，原文/焦点都不动
        event.ignore()
        if self.pending_state()["any"]:
            self._set_status("未关闭：请先保存或放弃当前修改")
