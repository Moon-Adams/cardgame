"""局部类型表单：给**一张卡**新建/修改/删除本批开放的类型化字段。

本批开放：`bool`、`bounded_set`（integer/bool/enum 成员）、`ref`（仅 refKind=match，
值只能是 `self`）及对应的 self 集合。

v2 返修（C355）：
- 枚举域改为**逐成员列表**，条目 UserRole 存**原字符串**；**禁止** join/split 序列化
  （`'a|b'` 这种合法成员不能被拆开）；
- `minCount`/`maxCount` 用可表达**安全整数原文**的 `QLineEdit` + 严格解析，
  不用会把 10000 夹成 9999 的 QSpinBox；
- 取消"至少"→ 产出 `declaration_remove_keys=("minCount",)`，**真正删键**；
- 「确定」先跑父层给的**局部校验回调**，有诊断就**不关闭**、保留全部输入。
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from . import material_document as md
from .card_ui import style_dialog

FIELD_TYPE_LABELS = (
    ("是或否", "bool"),
    ("可选多项", "bounded_set"),
    ("关联本局游戏", "ref"),
)
SET_ITEM_LABELS = (
    ("整数", "integer"),
    ("是或否", "bool"),
    ("从选项中挑一个", "enum"),
    ("关联本局游戏", "ref"),
)
READ_ONLY_KINDS = (
    "player", "region", "flow", "real_state", "card", "map", "pawn",
    "site_piece", "die", "marker", "resource", "location",
)


class TypedFieldDialog(QDialog):
    """编辑**一个字段**的本批类型声明与默认值。"""

    def __init__(self, existing: Mapping[str, Any] | None = None,
                 field_name: str = "",
                 parent: QWidget | None = None,
                 validate: Callable[[md.FieldChange], list] | None = None,
                 value_only: bool = False) -> None:
        """alue_only=True：**只输入成员值**，不产出任何声明补丁。

        多选"赋默认值"用它：各卡的域/容量/条目由父层按**每行真实声明**验证，
        绝不能用一个伪声明（例如 maxCount=0）去过完整声明校验（C356 ENTRY01）。
        """
        super().__init__(parent)
        self.setWindowTitle("类型化字段")
        self.setModal(True)
        self.resize(560, 590)
        self.setMinimumSize(360, 350)
        self.existing = dict(existing or {})
        self.result_change: md.FieldChange | None = None
        self.result_remove = False
        self.value_only = value_only
        self._validate = validate

        layout = QVBoxLayout(self)
        style_dialog(self, "卡牌属性", "例如，能否交易选「是或否」，可用花色选「可选多项」。")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(scroll, 1)
        self._scroll = scroll
        content = QWidget()
        scroll.setWidget(content)
        fields = QVBoxLayout(content)
        fields.setContentsMargins(0, 0, 4, 0)
        form = QFormLayout()

        self.name_edit = QLineEdit(field_name)
        self.name_edit.setPlaceholderText("英文代号，例如能否交易可填 trade")
        if existing is not None:
            self.name_edit.setEnabled(False)      # 已有字段不改名
        form.addRow("属性代号", self.name_edit)

        self.type_combo = QComboBox()
        for label, value in FIELD_TYPE_LABELS:
            self.type_combo.addItem(label, value)
        form.addRow("类型", self.type_combo)
        fields.addLayout(form)

        # ── bool ─────────────────────────────────────────────────────────
        self.bool_group = QGroupBox("是或否")
        bool_layout = QHBoxLayout(self.bool_group)
        self.true_radio = QCheckBox("是")
        self.false_radio = QCheckBox("否")
        bool_layout.addWidget(self.true_radio)
        bool_layout.addWidget(self.false_radio)
        bool_layout.addStretch(1)
        bool_layout.addWidget(QLabel("选一项作为初始值"))
        fields.addWidget(self.bool_group)

        # ── 集合 ─────────────────────────────────────────────────────────
        self.set_group = QGroupBox("可选多项")
        set_form = QFormLayout(self.set_group)
        self.item_combo = QComboBox()
        for label, value in SET_ITEM_LABELS:
            self.item_combo.addItem(label, value)
        set_form.addRow("每一项填什么", self.item_combo)

        self.max_edit = QLineEdit()
        self.max_edit.setPlaceholderText("请输入非负整数")
        set_form.addRow("最多选几项", self.max_edit)

        min_row = QHBoxLayout()
        self.min_check = QCheckBox("设置最少成员数")
        self.min_edit = QLineEdit()
        self.min_edit.setPlaceholderText("非负安全整数")
        self.min_edit.setEnabled(False)
        self.min_check.toggled.connect(self.min_edit.setEnabled)
        min_row.addWidget(self.min_check)
        min_row.addWidget(self.min_edit, 1)
        set_form.addRow("最少选几项", self._wrap(min_row))

        # 枚举域：**逐成员**列表（不用任何分隔符序列化）
        self.domain_group = QGroupBox("可选值")
        domain_layout = QVBoxLayout(self.domain_group)
        self.domain_edit = QLineEdit()
        self.domain_edit.setPlaceholderText("逐条输入可选值，空格会保留")
        add_domain = QPushButton("添加选项")
        domain_row = QHBoxLayout()
        domain_row.addWidget(self.domain_edit, 1)
        domain_row.addWidget(add_domain)
        domain_layout.addLayout(domain_row)
        self.domain_list = QListWidget()
        self.domain_list.setMinimumHeight(90)
        domain_layout.addWidget(self.domain_list)
        domain_buttons = QHBoxLayout()
        remove_domain = QPushButton("移除所选选项")
        domain_buttons.addWidget(remove_domain)
        domain_buttons.addStretch(1)
        domain_layout.addLayout(domain_buttons)
        set_form.addRow(self.domain_group)

        self.member_edit = QLineEdit()
        self.member_edit.setPlaceholderText("输入初始值，按 Enter 加入")
        add_member = QPushButton("选用这一项")
        member_row = QHBoxLayout()
        member_row.addWidget(self.member_edit, 1)
        member_row.addWidget(add_member)
        set_form.addRow("成员", self._wrap(member_row))

        self.members = QListWidget()
        self.members.setMinimumHeight(110)
        set_form.addRow("已选项", self.members)
        remove_member = QPushButton("移除选中项")
        clear_members = QPushButton("清空已选项")
        member_buttons = QHBoxLayout()
        member_buttons.addWidget(remove_member)
        member_buttons.addWidget(clear_members)
        member_buttons.addStretch(1)
        set_form.addRow("", self._wrap(member_buttons))

        fields.addWidget(self.set_group)

        # ── match 引用 ───────────────────────────────────────────────────
        self.ref_group = QGroupBox("关联本局游戏")
        ref_form = QFormLayout(self.ref_group)
        self.ref_combo = QComboBox()
        self.ref_combo.addItem("当前这局游戏", "self")
        ref_form.addRow("关联到", self.ref_combo)
        note = QLabel("目标指向本卡。要选用其他卡牌或位置，请在「编辑引用」中选择。")
        note.setWordWrap(True)
        ref_form.addRow(note)
        fields.addWidget(self.ref_group)
        fields.addStretch(1)

        self.hint_label = QLabel("")
        self.hint_label.setWordWrap(True)
        self.hint_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.hint_label)

        buttons = QDialogButtonBox()
        self.ok_button = buttons.addButton("确定", QDialogButtonBox.ButtonRole.AcceptRole)
        self.ok_button.setProperty("accent", True)
        cancel = buttons.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
        if existing is not None:
            self.remove_button = buttons.addButton(
                "删除该字段", QDialogButtonBox.ButtonRole.DestructiveRole)
            self.remove_button.clicked.connect(self._request_remove)
        self.ok_button.clicked.connect(self._commit)
        cancel.clicked.connect(self.reject)
        layout.addWidget(buttons)

        add_member.clicked.connect(self._add_member)
        remove_member.clicked.connect(self._remove_member)
        clear_members.clicked.connect(self.members.clear)
        add_domain.clicked.connect(self._add_domain)
        remove_domain.clicked.connect(self._remove_domain)
        for edit, add in ((self.domain_edit, self._add_domain), (self.member_edit, self._add_member)):
            for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                shortcut = QShortcut(QKeySequence(key), edit)
                shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
                shortcut.activated.connect(add)
        for values, remove in ((self.domain_list, self._remove_domain),
                               (self.members, self._remove_member)):
            shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), values)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(remove)
        self.true_radio.toggled.connect(
            lambda on: self.false_radio.setChecked(False) if on else None)
        self.false_radio.toggled.connect(
            lambda on: self.true_radio.setChecked(False) if on else None)
        self.type_combo.currentIndexChanged.connect(self._refresh_visibility)
        self.item_combo.currentIndexChanged.connect(self._refresh_visibility)

        self._load_existing()
        self._refresh_visibility()
        self._initial_draft = self._draft_snapshot()
        if self.name_edit.isEnabled():
            self.name_edit.setFocus()

    def _draft_snapshot(self) -> tuple:
        return (self.name_edit.text(), self.type_combo.currentData(),
                self.true_radio.isChecked(), self.false_radio.isChecked(),
                self.item_combo.currentData(), self.max_edit.text(), self.min_edit.text(),
                self.min_check.isChecked(), self._collect_domain(), self._collect_members(),
                self.domain_edit.text(), self.member_edit.text())

    def reject(self) -> None:
        if self.isVisible() and self._draft_snapshot() != self._initial_draft:
            buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            answer = QMessageBox.question(self, "放弃属性草稿？", "此次编辑还未提交。",
                                          buttons, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        super().reject()

    def _show_error(self, message: str, field: QWidget | None = None) -> None:
        self.hint_label.setText(message)
        self.hint_label.setStyleSheet("color:#9e2a39;")
        if field is not None:
            self._scroll.ensureWidgetVisible(field)
            field.setFocus()
            if isinstance(field, QLineEdit):
                field.selectAll()

    @staticmethod
    def _wrap(layout) -> QWidget:
        holder = QWidget()
        holder.setLayout(layout)
        return holder

    # ── 载入 ──────────────────────────────────────────────────────────────
    def _load_existing(self) -> None:
        if not self.existing:
            return
        field_type = str(self.existing.get("type") or "")
        index = self.type_combo.findData(field_type)
        if index >= 0:
            self.type_combo.setCurrentIndex(index)
            self.type_combo.setEnabled(False)   # 已有字段不改类型
        self._existing_type = field_type
        if field_type == "bool":
            default = self.existing.get("default")
            if default is True:
                self.true_radio.setChecked(True)
            elif default is False:
                self.false_radio.setChecked(True)
        if field_type == "bounded_set":
            item_type = str(self.existing.get("itemType") or "integer")
            index = self.item_combo.findData(item_type)
            if index >= 0:
                self.item_combo.setCurrentIndex(index)
                self.item_combo.setEnabled(False)
            maximum = self.existing.get("maxCount")
            if isinstance(maximum, int) and not isinstance(maximum, bool):
                self.max_edit.setText(str(maximum))      # 原样，不夹值
            minimum = self.existing.get("minCount")
            if isinstance(minimum, int) and not isinstance(minimum, bool):
                self.min_check.setChecked(True)
                self.min_edit.setText(str(minimum))
            domain = self.existing.get("enumValues")
            if isinstance(domain, list):
                for member in domain:
                    self._append_domain(str(member))     # **逐条**，不拆分
            default = self.existing.get("default")
            if isinstance(default, list):
                for item in default:
                    self._append_member(item)

    def _append_domain(self, text: str) -> None:
        item = QListWidgetItem(text)
        item.setData(Qt.ItemDataRole.UserRole, text)     # 原字符串
        self.domain_list.addItem(item)

    def _append_member(self, value: Any) -> None:
        item = QListWidgetItem(self._render_member(value))
        item.setData(Qt.ItemDataRole.UserRole, value)
        self.members.addItem(item)

    @staticmethod
    def _render_member(value: Any) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)

    # ── 显隐 ──────────────────────────────────────────────────────────────
    def _refresh_visibility(self) -> None:
        field_type = self.type_combo.currentData()
        item_type = self.item_combo.currentData()
        self.bool_group.setVisible(field_type == "bool")
        self.set_group.setVisible(field_type == "bounded_set")
        self.domain_group.setVisible(
            field_type == "bounded_set" and item_type == "enum")
        self.ref_group.setVisible(
            field_type == "ref"
            or (field_type == "bounded_set" and item_type == "ref"))
        self.member_edit.setEnabled(
            not (field_type == "bounded_set" and item_type == "ref"))
        if getattr(self, "value_only", False):
            # 只改**默认值**：类型/容量/域都不可编辑，也不显示成"假声明"。
            self.type_combo.setEnabled(False)
            self.item_combo.setEnabled(False)
            self.max_edit.setEnabled(False)
            self.max_edit.setPlaceholderText("沿用原有上限")
            self.min_check.setEnabled(False)
            self.min_edit.setEnabled(False)
            self.domain_group.setEnabled(False)
            self.domain_group.setVisible(
                field_type == "bounded_set" and item_type == "enum")
            self.hint_label.setText(
                "默认值需同时符合所选卡牌各自的属性限制。")
            return
        self._describe_read_only()

    def _describe_read_only(self) -> None:
        field_type = str(self.existing.get("type") or "")
        if not self.existing:
            self.hint_label.setText(
                "代号以英文字母开头，可包含数字和下划线。")
            return
        source = str(self.existing.get("source") or "")
        if field_type == "derived" or source == "derived":
            self.hint_label.setText("此属性由规则计算，仅供查看。")
        elif field_type == "ref" and str(self.existing.get("refKind")) in READ_ONLY_KINDS:
            self.hint_label.setText(
                f"该字段是 {self.existing.get('refKind')} 引用：本片只读（等上游生产者）。")
        elif "default" in self.existing and self.existing.get("default") is None:
            self.hint_label.setText("此属性当前为空，仅供查看。")

    # ── 域 / 成员 ─────────────────────────────────────────────────────────
    def _add_domain(self) -> None:
        text = self.domain_edit.text()
        if text == "":
            self._show_error("可选值不能为空。", self.domain_edit)
            return
        for row in range(self.domain_list.count()):
            if self.domain_list.item(row).data(Qt.ItemDataRole.UserRole) == text:
                self._show_error(f"已有这个可选值：{text!r}", self.domain_edit)
                return
        self._append_domain(text)
        self.domain_edit.clear()
        self.hint_label.setStyleSheet("")
        self.hint_label.setText(f"已加入选项（共 {self.domain_list.count()} 个）")

    def _remove_domain(self) -> None:
        row = self.domain_list.currentRow()
        if row < 0:
            self.hint_label.setText("请先选中要移除的选项")
            return
        self.domain_list.takeItem(row)

    def _collect_domain(self) -> list[str]:
        return [str(self.domain_list.item(row).data(Qt.ItemDataRole.UserRole))
                for row in range(self.domain_list.count())]

    def _parse_member(self, text: str) -> tuple[Any, list[str]]:
        item_type = self.item_combo.currentData()
        if item_type == "bool":
            lowered = text.strip().lower()
            if lowered in ("true", "1", "真", "是"):
                return True, []
            if lowered in ("false", "0", "假", "否"):
                return False, []
            return md._UNSET_VALUE, ["请填「是」或「否」"]
        if item_type == "integer":
            value, problems = md.parse_integer_text(text)
            if problems:
                return md._UNSET_VALUE, [str(one) for one in problems]
            return value, []
        if item_type == "ref":
            return "self", []
        return text, []      # enum：**原字符串**，不 trim

    def _add_member(self) -> None:
        value, problems = self._parse_member(self.member_edit.text())
        if problems:
            self._show_error("；".join(problems), self.member_edit)
            return
        self._append_member(value)
        self.member_edit.clear()
        self.hint_label.setStyleSheet("")
        self.hint_label.setText(f"已加入成员（当前 {self.members.count()} 个）")

    def _remove_member(self) -> None:
        row = self.members.currentRow()
        if row < 0:
            self.hint_label.setText("请选择要移除的项。")
            return
        self.members.takeItem(row)

    def _collect_members(self) -> list[Any]:
        values: list[Any] = []
        for row in range(self.members.count()):
            item = self.members.item(row)
            data = item.data(Qt.ItemDataRole.UserRole)
            values.append(data if data is not None else item.text())
        return values

    # ── 提交 ──────────────────────────────────────────────────────────────
    def _parse_count(self, text: str, label: str) -> tuple[int | None, list[str]]:
        stripped = (text or "").strip()
        if stripped == "":
            return None, [f"{label} 必填"]
        value, problems = md.parse_integer_text(stripped)
        if problems:
            return None, [f"{label}：{one}" for one in problems]
        if value < 0:
            return None, [f"{label} 不能为负"]
        return value, []

    def _commit(self) -> None:
        name = self.name_edit.text().strip()
        if name == "":
            self._show_error("请输入字段名。", self.name_edit)
            return
        field_type = self.type_combo.currentData()
        if field_type == "bounded_set":
            if self.domain_group.isVisible() and self.domain_group.isEnabled() and self.domain_edit.text():
                self._show_error("此可选值还未加入。按 Enter 加入后再确定。", self.domain_edit)
                return
            if self.member_edit.isEnabled() and self.member_edit.text():
                self._show_error("此成员还未加入。按 Enter 加入后再确定。", self.member_edit)
                return
        if getattr(self, "value_only", False):
            self._commit_value_only(name, field_type)
            return
        patch: dict[str, Any] = {}
        remove_keys: tuple[str, ...] = ()
        if field_type == "bool":
            if self.true_radio.isChecked():
                value: Any = True
            elif self.false_radio.isChecked():
                value = False
            else:
                self._show_error("请选择「是」或「否」。", self.true_radio)
                return
        elif field_type == "bounded_set":
            patch["itemType"] = self.item_combo.currentData()
            maximum, problems = self._parse_count(self.max_edit.text(), "最多成员数")
            if problems:
                self._show_error("；".join(problems), self.max_edit)
                return
            patch["maxCount"] = maximum
            if self.min_check.isChecked():
                minimum, problems = self._parse_count(self.min_edit.text(), "最少成员数")
                if problems:
                    self._show_error("；".join(problems), self.min_edit)
                    return
                patch["minCount"] = minimum
            elif self.existing and isinstance(self.existing.get("minCount"), int):
                # 取消"至少" = **明确删除**这个声明键（不是省略 patch）
                remove_keys = ("minCount",)
            if patch["itemType"] == "enum":
                domain = self._collect_domain()
                # **只在域真的变了**时才写补丁（不改就不重建）；
                # 但"明确删空成 []"也算变化 —— 必须交校验并拒绝，
                # 不能把空域当成"没编辑"静默沿旧域（C356 DECL01）。
                before_domain = self.existing.get("enumValues")
                before_list = (list(before_domain)
                               if isinstance(before_domain, list) else None)
                if domain != before_list:
                    patch["enumValues"] = domain
            if patch["itemType"] == "ref":
                patch["refKind"] = "match"
            value = self._collect_members()
            if patch["itemType"] == "ref":
                value = ["self" for _ in value]
        elif field_type == "ref":
            patch["refKind"] = "match"
            value = self.ref_combo.currentData()
        else:
            self.hint_label.setText(f"本片不开放的类型：{field_type!r}")
            return

        operation = "set" if self.existing else "add"
        change = md.FieldChange(operation, name, str(field_type),
                                typed_value=value, declaration_patch=patch,
                                declaration_remove_keys=remove_keys)

        # 本地预校验
        merged = dict(self.existing)
        merged.update(patch)
        for key in remove_keys:
            merged.pop(key, None)
        merged["type"] = field_type
        problems = md.validate_typed_default({**merged, "default": value}, value,
                                             f"$.{name}.default")
        if problems:
            self._show_error("；".join(str(one) for one in problems))
            return
        # 父层局部校验（能看见 resets 等只有父层知道的约束）
        if self._validate is not None:
            extra = self._validate(change)
            if extra:
                self._show_error("；".join(str(one) for one in extra))
                return
        self.result_change = change
        self.accept()

    def _commit_value_only(self, name: str, field_type: str) -> None:
        """只产出 	yped_value 的提交（多选赋默认值）。

        **不产生** declaration_patch / declaration_remove_keys；
        真实约束由父层按每行自己的声明逐行验证。
        """
        if field_type == "bool":
            if self.true_radio.isChecked():
                value: Any = True
            elif self.false_radio.isChecked():
                value = False
            else:
                self._show_error("请选择「是」或「否」。", self.true_radio)
                return
        elif field_type == "bounded_set":
            value = self._collect_members()
            if self.item_combo.currentData() == "ref":
                value = ["self" for _ in value]
        elif field_type == "ref":
            value = self.ref_combo.currentData()
        else:
            self.hint_label.setText(f"本片不开放的类型：{field_type!r}")
            return
        change = md.FieldChange("set", name, str(field_type), typed_value=value)
        if self._validate is not None:
            extra = self._validate(change)
            if extra:
                self._show_error("；".join(str(one) for one in extra))
                return
        self.result_change = change
        self.accept()

    def _request_remove(self) -> None:
        answer = QMessageBox.question(
            self, "删除字段",
            f"确定要删除字段 {self.name_edit.text()!r} 吗？（此属性及其值会一起移除）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.result_remove = True
        self.result_change = md.FieldChange("remove", self.name_edit.text().strip())
        self.accept()
