"""M005：卡牌引用与引用集合的编辑对话框（模态草稿）。

`MaterialReferenceDialog(package, material_id, candidate_index, parent=None)`

- 支持**新建字段**或选一个**已有** `ref` / `bounded_set` 属性来改；
- 单值与集合都从**真实候选**里选，地点同时显示 `mapId` 与 `locationId`，
  控件里存的是**实际对象**（地点是 `{"mapId","locationId"}`，其余是字符串 id）；
- 集合可增删、**保序**，并显示现行上下限；
- 提交走已签收的 `material_refs.edit_reference`：失败在对话框里显示**字段级诊断**
  并**保留草稿**；成功才把新包交给调用方；
- **取消不替换包**：`result_package` 保持 `None`。

明确**不开放**：`real_state`（运行态）、权限（`nullable`）编辑、派生（`derived`）
编辑。这些留后续分片，本对话框遇到就如实说"本片不开放"，不做半截支持。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QPushButton, QSpinBox, QVBoxLayout)

from . import material_document as md
from . import material_field_source as mfs
from . import material_ref_reset as mrreset
from . import material_ref_write as mrw
from . import material_refs as mr
from . import rules_reference_reset as rrr
from .card_ui import style_dialog

__all__ = ["MaterialReferenceDialog", "ReferenceDeclarationDialog",
           "ReferenceResetDialog", "NEW_FIELD"]

#: 新建字段时在"已有属性"下拉里的占位项。
NEW_FIELD = "（新增关联）"

#: 本对话框**不**开放的引用类型：运行态不落盘。
BLOCKED_KINDS = ("real_state",)


class MaterialReferenceDialog(QDialog):
    """编辑一张卡上的单值引用或引用集合。"""

    def __init__(self, package: Mapping[str, Any], material_id: str,
                 candidate_index: Mapping[str, Any], parent=None,
                 *, project: Mapping[str, Any] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("关联卡牌或地点")
        self.resize(610, 570)
        self.setMinimumSize(420, 390)
        self._package = package
        self._material_id = material_id
        self._index = candidate_index
        #: 规则工程（**只读**）：重置绑定要用它读调用候选与目标卡实例。
        #: `None` 表示调用方没给，那就只提示、不猜。
        self._project = project
        #: 成功提交后的**新包**；取消或失败时保持 `None`
        self.result_package: dict | None = None
        #: 本次草稿里"提交后把这个字段置空"的意图。**只对当前字段有效**：
        #: 切字段、重新选用候选都会撤销它，绝不带到别的字段上。
        self._clear_requested = False
        self._loaded_field = NEW_FIELD

        outer = QVBoxLayout(self)
        style_dialog(self, "选择关联对象", "例如，出发地可选一处，目的地可选多处。")
        form = QFormLayout()

        # ---- 目标字段 ----
        self.field_box = QComboBox()
        self.field_box.setObjectName("referenceFieldBox")
        self.field_box.addItem(NEW_FIELD)
        for name, declaration in self._existing_reference_fields().items():
            self.field_box.addItem(name)
        self.field_box.currentTextChanged.connect(self._on_field_changed)
        form.addRow("选择属性", self.field_box)

        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("referenceFieldName")
        self.name_edit.setPlaceholderText("英文代号，例如出发地可填 start")
        form.addRow("新属性代号", self.name_edit)

        # ---- 类型与引用种类 ----
        self.type_box = QComboBox()
        self.type_box.setObjectName("referenceTypeBox")
        self.type_box.addItem("只选一个", "ref")
        self.type_box.addItem("可选多个", "bounded_set")
        self.type_box.currentIndexChanged.connect(self._on_type_changed)
        form.addRow("类型", self.type_box)

        self.kind_box = QComboBox()
        self.kind_box.setObjectName("referenceKindBox")
        for kind in mr.SCALAR_REF_KINDS:
            if kind in BLOCKED_KINDS:
                continue
            self.kind_box.addItem({"card":"卡牌", "location":"地图上的地点", "player":"玩家",
                                   "region":"区域", "map":"地图", "pawn":"棋子", "flow":"流程",
                                   "site_piece":"旗帜或设施", "die":"骰子", "marker":"标记",
                                   "resource":"资源", "match":"本局游戏"}.get(kind, kind), kind)
        self.kind_box.currentIndexChanged.connect(self._on_kind_changed)
        form.addRow("要关联什么", self.kind_box)

        # ---- 集合容量 ----
        self.max_spin = QSpinBox()
        self.max_spin.setObjectName("referenceMaxCount")
        self.max_spin.setRange(0, 999)
        self.max_spin.setValue(3)
        form.addRow("最多选几个", self.max_spin)
        self.min_spin = QSpinBox()
        self.min_spin.setObjectName("referenceMinCount")
        self.min_spin.setRange(0, 999)
        self.min_spin.setValue(0)
        form.addRow("最少选几个", self.min_spin)
        self._form = form
        outer.addLayout(form)

        reference_lists = QHBoxLayout()
        available = QVBoxLayout()
        self.candidate_label = QLabel("候选")
        available.addWidget(self.candidate_label)
        self.candidate_list = QListWidget()
        self.candidate_list.setObjectName("referenceCandidateList")
        self.candidate_list.setAccessibleName("可选引用目标")
        self.candidate_list.setMinimumWidth(100)
        self.candidate_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.candidate_list.itemDoubleClicked.connect(lambda *_: self._add_selected())
        available.addWidget(self.candidate_list)
        self.add_button = QPushButton("加入所选")
        self.add_button.setObjectName("referenceAddButton")
        self.add_button.clicked.connect(self._add_selected)
        available.addWidget(self.add_button)
        reference_lists.addLayout(available, 1)

        chosen = QVBoxLayout()
        self.chosen_label = QLabel("已选")
        chosen.addWidget(self.chosen_label)
        self.chosen_list = QListWidget()
        self.chosen_list.setObjectName("referenceChosenList")
        self.chosen_list.setAccessibleName("已选引用目标")
        self.chosen_list.setMinimumWidth(100)
        chosen.addWidget(self.chosen_list)
        self.remove_button = QPushButton("移除选中")
        self.remove_button.setObjectName("referenceRemoveButton")
        self.remove_button.clicked.connect(self._remove_selected)
        chosen.addWidget(self.remove_button)
        reference_lists.addLayout(chosen, 1)
        outer.addLayout(reference_lists, 1)

        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self.candidate_list)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self._add_selected)
        shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.chosen_list)
        shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        shortcut.activated.connect(self._remove_selected)
        self.chosen_list.currentRowChanged.connect(self._sync_selection)
        self.chosen_list.model().rowsInserted.connect(self._sync_selection)
        self.chosen_list.model().rowsRemoved.connect(self._sync_selection)
        self.chosen_list.model().modelReset.connect(self._sync_selection)

        # M005-NULL-UI：已有可空单值的**显式清空**（C498 第 2 条）。
        # 只改当前草稿：点一下表示"提交后把这个字段置空"，取消不换包。
        clear_row = QHBoxLayout()
        self.clear_button = QPushButton("清空已选")
        self.clear_button.setObjectName("referenceClearButton")
        self.clear_button.clicked.connect(self.request_clear)
        clear_row.addWidget(self.clear_button)
        # M005-DECL-UI：改**声明**（来源固定/实例、单值的允许为空），与改值分开
        self.declaration_button = QPushButton("属性设置…")
        self.declaration_button.setObjectName("referenceDeclarationButton")
        self.declaration_button.setToolTip(
            "改这个引用字段的声明：来源用固定值还是实例值；单值还可设允许为空")
        self.declaration_button.clicked.connect(
            lambda: self.open_declaration_editor())
        clear_row.addWidget(self.declaration_button)
        # M005-RESET-UI：把该字段的重置绑到某个 H.WRITE reset 调用
        self.reset_button = QPushButton("重置设置…")
        self.reset_button.setObjectName("referenceResetButton")
        self.reset_button.setToolTip(
            "把这个引用字段的重置绑定到规则工程里的某个 H.WRITE reset 调用")
        self.reset_button.clicked.connect(
            lambda: self.open_reset_editor())
        clear_row.addWidget(self.reset_button)
        self.clear_state_label = QLabel("")
        self.clear_state_label.setObjectName("referenceClearState")
        self.clear_state_label.setWordWrap(True)
        clear_row.addStretch(1)
        outer.addLayout(clear_row)
        outer.addWidget(self.clear_state_label)
        self.clear_state_label.setTextFormat(Qt.TextFormat.PlainText)

        self.hint_label = QLabel("")
        self.hint_label.setWordWrap(True)
        outer.addWidget(self.hint_label)
        self.diagnostic_view = QPlainTextEdit()
        self.diagnostic_view.setObjectName("referenceDiagnosticView")
        self.diagnostic_view.setReadOnly(True)
        self.diagnostic_view.setMaximumHeight(74)
        self.diagnostic_view.hide()
        outer.addWidget(self.diagnostic_view)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        self.submit_button = buttons.button(
            QDialogButtonBox.StandardButton.Ok)
        self.submit_button.setText("确定")
        self.submit_button.setObjectName("referenceSubmitButton")
        self.submit_button.setProperty("accent", True)
        self.cancel_button = buttons.button(
            QDialogButtonBox.StandardButton.Cancel)
        self.cancel_button.setText("取消")
        buttons.accepted.connect(self.submit)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self._on_type_changed()
        # 初始是"新建字段"，清空按钮按不可用起步（提示也一并就位）
        self._sync_clear_button()
        self._sync_selection()

    def _sync_selection(self, *_args) -> None:
        is_set = self.type_box.currentData() == "bounded_set"
        self.chosen_label.setText(f"已选 {self.chosen_list.count()} 项")
        self.remove_button.setEnabled(is_set and self.chosen_list.currentRow() >= 0)

    def reject(self) -> None:
        if self.isVisible() and self.has_pending_draft():
            buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            answer = QMessageBox.question(self, "放弃引用草稿？", "此次引用编辑还未提交。",
                                          buttons, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        super().reject()

    # ---- 既有引用字段 ----

    def _existing_reference_fields(self) -> dict[str, dict]:
        """当前卡上**可改**的引用属性（ref / bounded_set 且 refKind 可写）。"""
        material = md.find_material(self._package, self._material_id) or {}
        attributes = (material.get("body") or {}).get("cardAttributes") or {}
        found: dict[str, dict] = {}
        for name, declaration in attributes.items():
            if not isinstance(declaration, Mapping):
                continue
            field_type = str(declaration.get("type") or "")
            if field_type not in mr.WRITABLE_TYPES:
                continue
            # 派生属性不开放
            if str(declaration.get("source") or "") == "derived":
                continue
            kind = str(declaration.get("refKind") or "")
            if kind in BLOCKED_KINDS or kind not in mr.SCALAR_REF_KINDS:
                continue
            found[name] = dict(declaration)
        return found

    # ---- 联动 ----

    def _on_field_changed(self, name: str) -> None:
        """选已有字段时，类型/种类/容量按**它的现行声明**回填。"""
        if self._loaded_field != name and self.isVisible() and self._has_draft_for(self._loaded_field):
            buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            answer = QMessageBox.question(
                self, "切换引用字段？", "当前字段还有草稿。放弃草稿并切换？",
                buttons, QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                with QSignalBlocker(self.field_box):
                    self.field_box.setCurrentText(self._loaded_field)
                return
            self.name_edit.clear()
        self._loaded_field = name
        # 换字段就撤销上一条字段的清空意图（不能带到别的字段上）
        self._reset_clear(silent=True)
        existing = self._existing_reference_fields().get(name)
        self.diagnostic_view.hide()
        self.hint_label.setStyleSheet("")
        self.name_edit.setEnabled(existing is None)
        if existing is None:
            self.chosen_list.clear()
            # 选到"新建字段"时清空按钮也要跟着变成不可用
            self._sync_clear_button()
            return
        field_type = str(existing.get("type") or "ref")
        position = self.type_box.findData(field_type)
        if position >= 0:
            self.type_box.setCurrentIndex(position)
        kind = str(existing.get("refKind") or "")
        kind_position = self.kind_box.findData(kind)
        if kind_position >= 0:
            self.kind_box.setCurrentIndex(kind_position)
        if field_type == "bounded_set":
            # C502：三处回填统一口径，0 是合法上限
            declared_max, declared_min = self._declared_capacity(existing)
            self.max_spin.setValue(declared_max)
            self.min_spin.setValue(declared_min)
        self._load_current_values(existing)
        # 换字段后按钮可用性/提示要跟着这个字段的声明走
        self._sync_clear_button()

    def _load_current_values(self, existing: Mapping[str, Any]) -> None:
        """把字段现值放进"已选"区（地点按对象回填）。"""
        self.chosen_list.clear()
        value = existing.get("default")
        if isinstance(value, list):
            for one in value:
                self._append_chosen(one)
        elif value is not None:
            self._append_chosen(value)

    def _on_type_changed(self, *_args) -> None:
        """C497：单值也要能选。

        旧实现把 `add_button` 与 `chosen_list` 和集合控件一起禁用，
        于是单值模式下**没有任何界面动作**能写入选中值，提交只能报
        「显式 null 的新建与清空留后片」。现在：

        - 单值：按钮叫「选用此项」，**可点**；`chosen_list` 保持可用（让选中结果可见）；
          只有集合专用的上下限与「移除」禁用；
        - 集合：按钮叫「加入所选」，可增删保序。

        C499：类型**真的变了**就撤销「置空」意图。旧实现在这里只调
        `_sync_clear_button()`，而它遇到旧声明可清空就早返回，把
        `_clear_requested` 留到切到集合之后，于是提交走进了 `clear_reference`。
        切回原类型**不会**自动恢复意图，作者要再点一次「清空引用」。
        """
        if self._clear_requested:
            self._reset_clear()
        is_set = self.type_box.currentData() == "bounded_set"
        # 集合专用控件
        for widget in (self.max_spin, self.min_spin):
            widget.setEnabled(is_set)
            self._form.setRowVisible(widget, is_set)
        self._sync_selection()
        # 选取动作与已选区在**两种类型下都可用**（单值靠替换语义保持只有一个）
        self.add_button.setEnabled(True)
        self.chosen_list.setEnabled(True)
        self.add_button.setText("加入所选" if is_set else "选用此项")
        self.add_button.setToolTip(
            "把候选加入引用集合（可增删、保序）" if is_set
            else "选用这一项作为单值引用的目标；再选一次会替换上一次")
        self._sync_clear_button()
        self._on_kind_changed()

    def _on_kind_changed(self, *_args) -> None:
        """C499：引用种类变了，原来的「置空」意图同样作废。

        种类不同意味着草稿声明的 `refKind` 变了，旧的清空请求不再对应同一个字段形态；
        撤销后由 `_sync_clear_button()` 重新判定按钮是否可用并刷新提示。
        """
        kind = self.kind_box.currentData()
        if self._clear_requested:
            changed_kind = str(kind or "")
            existing = self._existing_reference_fields().get(
                self.field_box.currentText()) or {}
            if changed_kind != str(existing.get("refKind") or ""):
                self._reset_clear()
        candidates = self._candidates(kind)
        self.candidate_list.clear()
        for one in candidates:
            item = QListWidgetItem(self._describe(one))
            item.setData(0x0100, one)          # Qt.UserRole：存**实际对象**
            self.candidate_list.addItem(item)
        self.candidate_label.setText(f"可选 {len(candidates)} 项")
        self.add_button.setEnabled(bool(candidates))
        if candidates:
            self.candidate_list.setCurrentRow(0)
            self.hint_label.clear()
        else:
            self.hint_label.setText(
                f"当前工程没有 {kind} 候选；换一份规则来源或改引用种类。")

    def _candidates(self, kind: str) -> list:
        found = self._index.get(kind)
        if not isinstance(found, list):
            return []
        return list(found)

    def _describe(self, one: Any) -> str:
        """地点的**两个键都要看得见**：`mapId/locationId`。"""
        if isinstance(one, Mapping):
            return f"{one.get('mapId')}/{one.get('locationId')}"
        if one == "self" and self.kind_box.currentData() == "match":
            return "当前这局游戏"
        return str(one)

    def _append_chosen(self, one: Any) -> None:
        item = QListWidgetItem(self._describe(one))
        item.setData(0x0100, one)
        self.chosen_list.addItem(item)

    def _add_selected(self) -> None:
        item = self.candidate_list.currentItem()
        if item is None:
            self.hint_label.setText("请选择一个对象")
            return
        one = item.data(0x0100)
        # 重新选用候选 = 撤销"置空"意图（作者改主意要填值了）
        self._reset_clear(silent=True)
        self.diagnostic_view.hide()
        self.hint_label.setStyleSheet("")
        if self.type_box.currentData() != "bounded_set":
            self.chosen_list.clear()
            self._append_chosen(one)
            self.chosen_list.setCurrentRow(0)
            self.hint_label.setText(f"已选 {self._describe(one)}")
            return
        # 集合：同一引用不重复加入（唯一性在提交时还会再核一次）
        for index in range(self.chosen_list.count()):
            if self.chosen_list.item(index).data(0x0100) == one:
                self.hint_label.setText(f"{self._describe(one)} 已经选过了")
                return
        self._append_chosen(one)
        self.chosen_list.setCurrentRow(self.chosen_list.count() - 1)
        self.hint_label.setText(f"已加入 {self._describe(one)}")

    def _remove_selected(self) -> None:
        if self.type_box.currentData() != "bounded_set":
            return
        row = self.chosen_list.currentRow()
        if row < 0:
            self.hint_label.setText("先在已选区选一项")
            return
        removed = self.chosen_list.takeItem(row)
        self.hint_label.setText(f"已移除 {removed.text()}")
        self._sync_selection()

    # ---- 显式清空（M005-NULL-UI）------------------------------------

    def _clearable_field(self) -> dict | None:
        """当前选中的字段**是否可清空**；可清空时返回它的声明。

        只有同时满足下面几条才算可清空（与 `material_refs.clear_reference`
        的接受面一致，避免界面给出一个提交必然被拒的按钮）：

        - 选的是**已有**字段（不是"新建字段"）；
        - 它是单值 `ref`（**集合不开放**：空数组与 null 含义不同）；
        - 不是派生；
        - `nullable` 是**布尔真**；
        - `refKind` 仍在现行限制内（`real_state` 等运行态不开放）；
        - C499：**草稿当前**仍是单值、且引用种类与旧声明一致 —— 只查包内旧声明
          的话，把类型切到集合后「旧声明仍是可清空的单值」，清空意图会被留下来。
        """
        name = self.field_box.currentText()
        if name == NEW_FIELD:
            return None
        existing = self._existing_reference_fields().get(name)
        if existing is None:
            return None
        if str(existing.get("type") or "") != "ref":
            return None
        if str(existing.get("source") or "") == "derived":
            return None
        if existing.get("nullable") is not True:
            return None
        if str(existing.get("refKind") or "") in mr.NON_PERSISTABLE_REF_KINDS:
            return None
        # --- C499：草稿当前必须仍在**单值 + 同一引用种类**上 ---
        if self.type_box.currentData() != "ref":
            return None
        if str(self.kind_box.currentData() or "") != str(
                existing.get("refKind") or ""):
            return None
        return existing

    def _sync_clear_button(self) -> None:
        """按钮只在可清空字段上可用，并就地说明为什么不可用。"""
        # 重置按钮跟着同一处刷新：只对可绑定重置的字段开放
        reset_button = getattr(self, "reset_button", None)
        if reset_button is not None:
            resettable = self._resettable_field()
            # 没有规则来源就没有候选与目标——按钮不假装能用
            reset_button.setEnabled(resettable is not None
                                    and self._project is not None)
            if resettable is not None and self._project is None:
                reset_button.setToolTip(
                    "先点「选择规则来源…」：调用候选与目标卡实例来自它")
            elif resettable is not None:
                reset_button.setToolTip(
                    "把这个引用字段的重置绑定到规则工程里的某个 "
                    "H.WRITE reset 调用")
            elif self.field_box.currentText() == NEW_FIELD:
                reset_button.setToolTip("新建字段还没有可绑定的重置")
            else:
                reset_button.setToolTip(
                    "只有实例来源的单值卡引用能绑定重置（集合/固定值/派生不开放）")
        # 声明按钮跟着同一处刷新：只对**已有可编辑声明**的字段开放
        declaration_button = getattr(self, "declaration_button", None)
        if declaration_button is not None:
            editable = self._declaration_editable_field()
            declaration_button.setEnabled(editable is not None)
            if editable is not None:
                declaration_button.setToolTip(
                    "改这个引用字段的声明：来源用固定值还是实例值；"
                    "单值还可设允许为空")
            elif self.field_box.currentText() == NEW_FIELD:
                declaration_button.setToolTip("新建字段还没有声明可改")
            else:
                declaration_button.setToolTip(
                    "派生字段与运行态引用的声明不开放")
        button = getattr(self, "clear_button", None)
        if button is None:
            return
        clearable = self._clearable_field()
        button.setEnabled(clearable is not None)
        if clearable is not None:
            button.setToolTip("清空关联，保留属性")
            return
        name = self.field_box.currentText()
        if name == NEW_FIELD:
            reason = "新建字段不能清空（还没有可空的既有声明）"
        else:
            existing = self._existing_reference_fields().get(name) or {}
            if str(existing.get("type") or "") == "bounded_set":
                reason = "集合不开放清空：空数组与 null 含义不同"
            elif self.type_box.currentData() != "ref":
                # C499：包内旧声明是单值，但**草稿当前**已切到集合
                reason = "当前选的是引用集合，集合模式不开放清空"
            elif str(self.kind_box.currentData() or "") != str(
                    existing.get("refKind") or ""):
                reason = (f"引用种类改成了 {self.kind_box.currentData()}，"
                          f"与字段原有的 {existing.get('refKind')} 不同，不能清空")
            elif existing.get("nullable") is not True:
                reason = "该字段未声明可空，不能清空"
            elif str(existing.get("source") or "") == "derived":
                reason = "派生字段只读，不能清空"
            else:
                reason = "当前字段不能清空"
        button.setToolTip(reason)
        if self._clear_requested:
            self._reset_clear(silent=True)

    def request_clear(self) -> bool:
        """点「清空引用」：只改**当前草稿**，提交后才落包。"""
        if self._clearable_field() is None:
            self.hint_label.setText("当前字段不能清空")
            return False
        self._clear_requested = True
        # 清空后已选区是空的：让"将置空"看得见
        self.chosen_list.clear()
        self.clear_state_label.setText("确认后清空关联，保留属性。")
        self.hint_label.setText("重新选择对象即可撤销清空。")
        return True

    def _reset_clear(self, silent: bool = False) -> None:
        """撤销"置空"意图（切字段、改类型、重新选用候选都会走到这里）。"""
        changed = self._clear_requested
        self._clear_requested = False
        label = getattr(self, "clear_state_label", None)
        if label is not None:
            label.setText("")
        if changed and not silent:
            self.hint_label.setText("已撤销清空")

    def clear_requested(self) -> bool:
        """当前草稿是否明确要求清空（供窗口与测试读）。"""
        return bool(self._clear_requested)

    # ---- 提交 ----

    def chosen_values(self) -> list:
        return [self.chosen_list.item(index).data(0x0100)
                for index in range(self.chosen_list.count())]

    def _declaration(self) -> dict:
        field_type = self.type_box.currentData()
        declaration: dict[str, Any] = {
            "type": field_type,
            "refKind": self.kind_box.currentData(),
        }
        values = self.chosen_values()
        if field_type == "bounded_set":
            declaration["itemType"] = "ref"
            declaration["maxCount"] = self.max_spin.value()
            declaration["minCount"] = self.min_spin.value()
            declaration["default"] = values
        else:
            declaration["default"] = values[0] if values else None
        return declaration

    def _candidate_package(self) -> tuple[dict | None, list]:
        """按当前草稿生成**候选物料包**，不关闭父窗（C501 第 2 条）。

        与 `submit` 用同一套已签接口：明确请求清空走 `clear_reference`，
        其余走 `edit_reference`。成功返回 `(包, [])`，失败返回 `(None, 诊断)`。
        这样「处理」和「提交」不会再各写一份判定。
        """
        name = (self.name_edit.text() if self.field_box.currentText() == NEW_FIELD
                else self.field_box.currentText())
        name = (name or "").strip()
        if name == "":
            return None, [("$.cardAttributes",
                           "字段名必填（或选一个已有引用字段）")]
        if self._clear_requested:
            # C499：下笔前再核一次当前草稿是否仍满足清空条件。
            if self._clearable_field() is None:
                self._reset_clear(silent=True)
                return None, [(
                    "$.cardAttributes",
                    "当前草稿已经不是可清空的单值引用（类型或引用种类改过了）；"
                    "已撤销置空意图，请重新选择或再点一次「清空引用」")]
            result = mr.clear_reference(self._package, self._material_id, name)
        else:
            result = mr.edit_reference(self._package, self._material_id, name,
                                       self._declaration(), self._index)
        if not result.ok:
            return None, [(one.path, one.message) for one in result.diagnostics]
        return result.package, []

    def submit(self) -> bool:
        """提交本次草稿。

        - 当前字段**明确请求清空** → 走已签收的 `material_refs.clear_reference`；
        - 其余情况 → 照旧走 `material_refs.edit_reference`。

        两条路径的拒绝都沿用**字段级诊断**并保留草稿。
        候选包的生成已抽到 `_candidate_package()`（C501），
        这样「处理」不会为了拿候选而先 `accept()` 父窗。
        """
        package, problems = self._candidate_package()
        if problems:
            self._show_diagnostics(problems)
            return False
        self.result_package = package
        self.accept()
        return True

    def _show_diagnostics(self, diagnostics) -> None:
        """把**字段级**诊断显示出来；草稿（已选、名称、容量）一概不动。"""
        self.diagnostic_view.setPlainText("\n".join(
            f"{path}：{message}" for path, message in diagnostics))
        self.diagnostic_view.show()
        self.hint_label.setText("请修改标出的问题。")
        self.hint_label.setStyleSheet("color:#9e2a39;")
        path = diagnostics[0][0]
        if path.endswith((".minCount", ".maxCount")):
            spin = self.min_spin if path.endswith(".minCount") else self.max_spin
            spin.setFocus()
            spin.selectAll()
        elif self.name_edit.isEnabled() and not self.name_edit.text().strip():
            self.name_edit.setFocus()

    # ---- 编辑已有引用声明（M005-DECL-UI）------------------------------

    def _declaration_editable_field(self) -> dict | None:
        """当前字段的**声明**是否可编辑；可编辑时返回它的声明。

        只对**已有**字段开放，且排除派生与运行态引用（`real_state`）——
        它们的来源不是作者能改的。
        """
        name = self.field_box.currentText()
        if name == NEW_FIELD:
            return None
        existing = self._existing_reference_fields().get(name)
        if existing is None:
            return None
        if str(existing.get("type") or "") == "derived":
            return None
        if str(existing.get("source") or "") == "derived":
            return None
        if str(existing.get("refKind") or "") in mr.NON_PERSISTABLE_REF_KINDS:
            return None
        return existing

    @staticmethod
    def _declared_capacity(existing: Mapping[str, Any]) -> tuple[int, int]:
        """已应用声明的集合容量 `(maxCount, minCount)` —— **三处回填的唯一口径**。

        C502：`0` 是**合法上限**（集合可以要求「一个都不能加」）。
        旧代码在比较时写 `int(existing.get("maxCount") or self.max_spin.value())`，
        `maxCount == 0` 是假值，于是把**正在编辑的值**当成了原值，
        比较恒等 → 0 改 2 不会被认成草稿，确认框也就不出现。
        这里统一成「缺省即 0」，绝不拿控件里的现值顶替。
        """
        maximum = existing.get("maxCount")
        minimum = existing.get("minCount")
        return (int(maximum) if isinstance(maximum, int) else 0,
                int(minimum) if isinstance(minimum, int) else 0)

    def has_pending_draft(self) -> bool:
        """本次草稿里是否有**未提交的值**、**清空意图**或**声明偏离**。

        C501：旧实现只比「已选成员」，于是只把集合上限从 3 改成 5 时
        认为「没有草稿」，直接开子窗，上限改动被悄悄丢掉。
        现在同时比上下限（按回填时的缺省口径）与类型/种类是否偏离原声明。
        """
        return self._has_draft_for(self.field_box.currentText())

    def _has_draft_for(self, name: str) -> bool:
        if self._clear_requested:
            return True
        existing = self._existing_reference_fields().get(name)
        if existing is None:
            # 新建字段：只要填了名字或选了候选，就算有未提交草稿
            return bool((self.name_edit.text() or "").strip()) or bool(
                self.chosen_values())

        # --- C501：类型 / 引用种类偏离原声明也算草稿 ---
        if str(self.type_box.currentData() or "") != str(
                existing.get("type") or ""):
            return True
        if str(self.kind_box.currentData() or "") != str(
                existing.get("refKind") or ""):
            return True

        applied = existing.get("default")
        chosen = self.chosen_values()
        if str(existing.get("type") or "") == "bounded_set":
            if chosen != (applied if isinstance(applied, list) else []):
                return True
            # --- C501：上下限改动同样要提示（口径与回填一致）---
            # C502：用 `_declared_capacity` 统一口径，0 是合法值。
            declared_max, declared_min = self._declared_capacity(existing)
            if self.max_spin.value() != declared_max:
                return True
            if self.min_spin.value() != declared_min:
                return True
            return False
        current = chosen[0] if chosen else None
        return current != applied

    def open_declaration_editor(self) -> bool:
        """「编辑声明…」：改**已有**引用字段的来源 / 允许为空。

        纪律（C500）：

        - **声明与改值分开**：这里只改声明，不动当前值；
        - 草稿里还有未提交的值或清空意图时**先提示处理**——既不能悄悄舍弃，
          也不能把清空意图带进声明提交；
        - 复用已签的 `set_field_source` / `set_reference_nullable`，按**实际改动**
          对同一候选依次应用；
        - 失败显示字段级诊断并保稿；**全部成功**才交窗口采纳；取消不改原包。
        """
        name = self.field_box.currentText()
        existing = self._declaration_editable_field()
        if existing is None:
            self._show_diagnostics([(
                f"$.cardAttributes.{name}",
                "只有**已有**的引用字段能编辑声明"
                "（新建字段、派生字段与运行态引用不开放）")])
            return False

        if self.has_pending_draft():
            choice = self._confirm_pending_before_declaration()
            if choice == "cancel":
                self.hint_label.setText("已取消，草稿保留。")
                return False
            if choice == "discard":
                self._discard_value_draft()
            else:
                # C501：选「处理」——把草稿**就地**落成候选包，但**不关父窗**。
                # 旧实现把 "apply" 当成没发生，子窗拿的还是旧包，
                # 于是刚选的地点/刚改的上限都被旧值顶掉。
                candidate, problems = self._candidate_package()
                if problems:
                    self._show_diagnostics(problems)
                    self.hint_label.setText("先处理草稿失败（草稿保留，未进声明编辑）")
                    return False
                # `_existing_reference_fields()` 每次按 `self._package` 现算，
                # 所以换掉 `_package` 之后子窗回填的就是这份候选。
                self._package = candidate

        dialog = ReferenceDeclarationDialog(
            self._package, self._material_id, name, self)
        if dialog.exec() != QDialog.DialogCode.Accepted \
                or dialog.result_package is None:
            # 子窗取消：**不改原包**，父窗草稿仍可继续处理
            self.hint_label.setText("已取消，草稿保留。")
            return False
        # 声明改完了：把新包交给窗口采纳（与改值走同一条采纳路径）
        self.result_package = dialog.result_package
        self.accept()
        return True

    # ---- 重置绑定（M005-RESET-UI）--------------------------------------

    def _resettable_field(self) -> dict | None:
        """当前字段能否绑定重置；能就返回它的声明。

        口径与 `material_ref_reset` 一致：**已有、非派生、实例来源、单值、
        `refKind=card`**。集合与其它种类留后续，这里如实不开放。
        """
        name = self.field_box.currentText()
        if name == NEW_FIELD:
            return None
        existing = self._existing_reference_fields().get(name)
        if existing is None:
            return None
        if str(existing.get("type") or "") != "ref":
            return None
        if str(existing.get("source") or "") == "derived":
            return None
        if str(existing.get("refKind") or "") != mrreset.SUPPORTED_REF_KIND:
            return None
        source = str(existing.get("source") or mrfs.DEFAULT_FIELD_SOURCE)
        if source != "instance":
            return None
        return existing

    def open_reset_editor(self) -> bool:
        """「重置绑定…」：把该字段的重置绑到一条 `H.WRITE` `reset` 调用。

        纪律（C505）：

        - 调用候选来自**只读规则工程**（`list_reset_candidates`），
          目标来自 `reference_candidates(project, "card")`，**不让作者手填 ID**；
        - 明示当前绑定与授权效果；解除后**保留**重置权限；
        - 沿用现有未提交草稿处理与采纳路径；取消、失败或返回继续修改时
          保留原输入；来源只读。
        """
        name = self.field_box.currentText()
        existing = self._resettable_field()
        if existing is None:
            self._show_diagnostics([(
                f"$.cardAttributes.{name}",
                "只有**已有、实例来源的单值卡引用**能绑定重置"
                "（集合、固定值、派生与其它引用种类暂不开放）")])
            return False
        if self._project is None:
            self._show_diagnostics([(
                "$.project",
                "没有规则来源：先点「选择规则来源…」，调用候选与目标卡实例来自它")])
            return False

        if self.has_pending_draft():
            choice = self._confirm_pending_before_declaration()
            if choice == "cancel":
                self.hint_label.setText("已取消，草稿保留。")
                return False
            if choice == "discard":
                self._discard_value_draft()
            else:
                # C507 第一例：选「处理」要把草稿**就地**落成候选包再开子窗，
                # 但不关父窗。旧实现只处理 cancel/discard，`apply` 等于没发生，
                # 子窗拿旧包，于是绑定写进去了、改的值却丢了。
                candidate, problems = self._candidate_package()
                if problems:
                    self._show_diagnostics(problems)
                    self.hint_label.setText(
                        "先处理草稿失败（草稿保留，未进重置绑定）")
                    return False
                self._package = candidate

        dialog = ReferenceResetDialog(
            self._package, self._material_id, name, self._project, self)
        if dialog.exec() != QDialog.DialogCode.Accepted \
                or dialog.result_package is None:
            self.hint_label.setText("已取消")
            return False
        self.result_package = dialog.result_package
        self.accept()
        return True

    def _confirm_pending_before_declaration(self) -> str:
        """草稿里还有未提交内容时的窄确认：处理 / 放弃 / 返回。"""
        box = QMessageBox(self)
        box.setWindowTitle("编辑声明前确认")
        box.setText("应用当前关联更改吗？")
        handle = box.addButton("应用", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("放弃", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("返回", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is handle:
            return "apply"
        if clicked is discard:
            return "discard"
        return "cancel"

    def _discard_value_draft(self) -> None:
        """丢掉改值草稿（回到已应用声明），但**不**动物料包。

        C501：还要把**类型、种类、容量**一起还原，并撤销清空意图 ——
        只回填成员的话，作者改过的上下限会留在控件里。
        """
        self._reset_clear(silent=True)
        name = self.field_box.currentText()
        existing = self._existing_reference_fields().get(name)
        if existing is None:
            self.chosen_list.clear()
            return
        # 类型与种类先回去（会按新类型刷新按钮/提示）
        self._restore_type_and_kind(existing)
        # 容量按**缺省口径**回填，与 has_pending_draft 的比较口径一致
        if str(existing.get("type") or "") == "bounded_set":
            # C502：与 has_pending_draft 用同一个口径
            declared_max, declared_min = self._declared_capacity(existing)
            self.max_spin.setValue(declared_max)
            self.min_spin.setValue(declared_min)
        self._load_current_values(existing)

    def _restore_type_and_kind(self, existing: Mapping[str, Any]) -> None:
        """把类型/种类下拉退回**已应用声明**，且不因此撤销别的草稿。"""
        wanted_type = str(existing.get("type") or "ref")
        index = self.type_box.findData(wanted_type)
        if index >= 0 and self.type_box.currentIndex() != index:
            self.type_box.setCurrentIndex(index)
        wanted_kind = str(existing.get("refKind") or "")
        index = self.kind_box.findData(wanted_kind)
        if index >= 0 and self.kind_box.currentIndex() != index:
            self.kind_box.setCurrentIndex(index)


class ReferenceDeclarationDialog(QDialog):
    """编辑**已有**引用字段的声明：来源固定/实例，单值的「允许为空」。

    只碰声明，不碰值。成功给出新包，取消或失败都不给。
    """

    def __init__(self, package: Mapping[str, Any], material_id: str,
                 field: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("关联属性设置")
        self.resize(460, 300)
        self._package = package
        self._material_id = material_id
        self._field = field
        #: 成功后的新包；取消或失败保持 `None`
        self.result_package: dict | None = None
        self._existing = self._read_declaration()

        outer = QVBoxLayout(self)
        style_dialog(self, "关联属性设置", "设置初始值的来源和修改权限。")
        form = QFormLayout()
        form.addRow("字段", QLabel(field))
        field_type = str(self._existing.get("type") or "")
        is_set = field_type == "bounded_set"
        form.addRow("类型", QLabel(
            "引用集合（bounded_set）" if is_set else "单值引用（ref）"))
        form.addRow("引用种类", QLabel(str(self._existing.get("refKind") or "")))

        # ---- 来源 ----
        self.source_box = QComboBox()
        self.source_box.setObjectName("declarationSourceBox")
        self.source_box.addItem("实例值（instance）", "instance")
        self.source_box.addItem("固定值（fixed）", "fixed")
        current_source = str(self._existing.get("source")
                             or mfs.DEFAULT_FIELD_SOURCE)
        position = self.source_box.findData(current_source)
        if position >= 0:
            self.source_box.setCurrentIndex(position)
        form.addRow("来源", self.source_box)
        form.addRow("", QLabel(
            "省略来源时按 instance 记（与编译器同口径）"))

        # ---- 允许为空（只对单值）----
        self.nullable_box = QCheckBox("允许为空（nullable）")
        self.nullable_box.setObjectName("declarationNullableBox")
        if is_set:
            # 集合不改成员可空性（C500 明确）
            self.nullable_box.setEnabled(False)
            self.nullable_box.setToolTip(
                "集合的 nullable 管的是成员，不归这里改")
            form.addRow("允许为空", QLabel("（集合不改成员可空性）"))
        else:
            self.nullable_box.setChecked(self._existing.get("nullable") is True)
            form.addRow("", self.nullable_box)

        # ---- 允许实例赋值（`H.WRITE` 的 `set` 授权，单值与集合都开放）----
        self.write_box = QCheckBox("允许实例赋值（H.WRITE 的 set）")
        self.write_box.setObjectName("declarationWriteBox")
        self.write_box.setChecked(self._current_write())
        self.write_box.setToolTip(
            "开启后实例可被 H.WRITE 的 set 改写；固定值不接受写入")
        self.write_box.toggled.connect(lambda *_: self._sync_write_hint())
        form.addRow("", self.write_box)
        outer.addLayout(form)

        self.hint_label = QLabel("")
        self.hint_label.setWordWrap(True)
        outer.addWidget(self.hint_label)
        self._sync_write_hint()
        self.diagnostic_view = QPlainTextEdit()
        self.diagnostic_view.setObjectName("declarationDiagnosticView")
        self.diagnostic_view.setReadOnly(True)
        self.diagnostic_view.setMaximumHeight(90)
        outer.addWidget(self.diagnostic_view)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        self.apply_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.apply_button.setText("应用")
        self.apply_button.setObjectName("declarationApplyButton")
        self.apply_button.setProperty("accent", True)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.submit)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    def _read_declaration(self) -> dict:
        material = md.find_material(self._package, self._material_id) or {}
        attributes = (material.get("body") or {}).get("cardAttributes") or {}
        return dict(attributes.get(self._field) or {})

    def wanted_source(self) -> str:
        return str(self.source_box.currentData())

    def wanted_nullable(self) -> bool:
        return bool(self.nullable_box.isChecked())

    def wanted_write(self) -> bool:
        """作者要的 `H.WRITE` `set` 授权状态。"""
        return bool(self.write_box.isChecked())

    def _current_write(self) -> bool:
        """当前声明里**已有**的 `set` 授权。"""
        granted = self._existing.get("writes")
        if not isinstance(granted, Mapping):
            return False
        operations = granted.get(mrw.WRITE_METHOD)
        return isinstance(operations, (list, tuple)) and mrw.WRITE_OPERATION in operations

    def _sync_write_hint(self) -> None:
        """固定值 + 勾着授权时先就地说明，别等提交才说。"""
        if not hasattr(self, "hint_label"):
            return
        if self.wanted_source() == "fixed" and self.wanted_write():
            self.hint_label.setText(
                "固定值不接受实例赋值：请先取消勾选「允许实例赋值」再应用")
        else:
            self.hint_label.setText("")

    def submit(self) -> bool:
        """按**实际改动**依次应用；全部成功才交新包。

        顺序有意如此：**先撤销授权，再改来源**。这样作者在一个候选里
        「撤掉 set 再转固定」能一次成功；而「留着 set 转固定」会在下面
        的预检里被拒并说明冲突，**不自动丢弃**授权。
        """
        candidate = self._package
        current_source = str(self._existing.get("source")
                             or mfs.DEFAULT_FIELD_SOURCE)
        current_nullable = self._existing.get("nullable") is True
        current_write = self._current_write()
        is_set = str(self._existing.get("type") or "") == "bounded_set"

        # ---- 预检：固定值与授权不能共存 ----
        if self.wanted_source() == "fixed" and self.wanted_write():
            if current_write:
                self._show([md.Diagnostic(
                    f"$.cardAttributes.{self._field}",
                    "该字段仍有 H.WRITE 的 set 授权，固定值不接受写入；"
                    "请先取消「允许实例赋值」再转固定（本入口不替你丢授权）")])
            else:
                self._show([md.Diagnostic(
                    f"$.cardAttributes.{self._field}",
                    "固定值不能新增实例赋值授权；要用实例值才能开启")])
            return False

        # ---- 顺序：先做**解锁另一项**的那步 ----
        # 走向 instance 时，加授权要求来源已是 instance → 先改来源；
        # 走向 fixed 时，改来源要求已无授权 → 先撤授权。
        source_changed = self.wanted_source() != current_source
        write_changed = self.wanted_write() != current_write
        source_first = source_changed and self.wanted_source() == "instance"

        steps: list[tuple[str, Any]] = []
        source_step = ("source", self.wanted_source())
        write_step = ("write", self.wanted_write())
        if source_first:
            steps.extend([source_step, write_step])
        else:
            steps.extend([write_step, source_step])
        steps.append(("nullable", self.wanted_nullable()))

        for kind, wanted in steps:
            if kind == "write":
                if not write_changed:
                    continue
                result = mrw.set_reference_write(candidate, self._material_id,
                                                 self._field, wanted)
            elif kind == "source":
                if not source_changed:
                    continue
                result = mfs.set_field_source(candidate, self._material_id,
                                              self._field, wanted)
            else:
                if is_set or self.wanted_nullable() == current_nullable:
                    continue
                result = mr.set_reference_nullable(
                    candidate, self._material_id, self._field, wanted)
            if not result.ok:
                self._show(result.diagnostics)
                return False
            candidate = result.package

        if candidate is self._package:
            self.hint_label.setText("设置未更改")
        self.result_package = candidate
        self.accept()
        return True

    def _show(self, diagnostics) -> None:
        self.diagnostic_view.setPlainText("\n".join(
            f"{one.path}：{one.message}" for one in diagnostics))
        self.hint_label.setText("声明未应用（草稿保留）")


class ReferenceResetDialog(QDialog):
    """把一个卡牌引用字段的重置绑到 `H.WRITE` `reset` 调用。

    - 调用候选来自**只读规则工程**（`list_reset_candidates`），显示事件、阶段、
      调用与实例；
    - 目标来自 `reference_candidates(project, "card")`，**不让作者手填 ID**；
    - 明示当前绑定与授权效果；解除后**保留**重置权限；
    - 成功给出新包，取消或失败都不给。
    """

    def __init__(self, package: Mapping[str, Any], material_id: str,
                 field: str, project: Mapping[str, Any],
                 parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("重置设置")
        self.resize(560, 420)
        self._package = package
        self._material_id = material_id
        self._field = field
        self._project = project
        self.result_package: dict | None = None
        self._existing = self._read_declaration()
        self._candidates = rrr.list_reset_candidates(
            project, material_id, field)
        self._targets = list(mr.reference_candidates(project, "card") or [])

        outer = QVBoxLayout(self)
        style_dialog(self, "重置设置", "选择重置规则和目标卡牌。")
        form = QFormLayout()
        form.addRow("字段", QLabel(field))
        form.addRow("类型", QLabel("单值卡引用（refKind=card）"))
        self.bound_label = QLabel("")
        self.bound_label.setObjectName("resetBoundLabel")
        self.bound_label.setWordWrap(True)
        form.addRow("当前绑定", self.bound_label)
        outer.addLayout(form)

        # ---- 调用候选 ----
        outer.addWidget(QLabel("可绑定的重置调用（来自规则来源）"))
        self.candidate_list = QListWidget()
        self.candidate_list.setObjectName("resetCandidateList")
        self.candidate_list.currentRowChanged.connect(
            lambda *_: self._sync_buttons())
        outer.addWidget(self.candidate_list)

        # ---- 目标卡实例 ----
        target_row = QHBoxLayout()
        target_row.addWidget(QLabel("重置目标"))
        self.target_box = QComboBox()
        self.target_box.setObjectName("resetTargetBox")
        for one in self._targets:
            self.target_box.addItem(str(one), str(one))
        target_row.addWidget(self.target_box)
        outer.addLayout(target_row)
        outer.addWidget(QLabel(
            "目标是开局里的卡实例，从来源工程的候选里选，不用手填 ID"))

        self.hint_label = QLabel("")
        self.hint_label.setWordWrap(True)
        outer.addWidget(self.hint_label)
        self.diagnostic_view = QPlainTextEdit()
        self.diagnostic_view.setObjectName("resetDiagnosticView")
        self.diagnostic_view.setReadOnly(True)
        self.diagnostic_view.setMaximumHeight(80)
        outer.addWidget(self.diagnostic_view)

        buttons = QHBoxLayout()
        self.bind_button = QPushButton("绑定")
        self.bind_button.setObjectName("resetBindButton")
        self.bind_button.setProperty("accent", True)
        self.bind_button.clicked.connect(self.submit_bind)
        buttons.addWidget(self.bind_button)
        self.unbind_button = QPushButton("解除绑定")
        self.unbind_button.setObjectName("resetUnbindButton")
        self.unbind_button.clicked.connect(self.submit_unbind)
        buttons.addWidget(self.unbind_button)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setObjectName("resetCancelButton")
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        outer.addLayout(buttons)

        # 候选行要等按钮与提示都建好再填充（其中会刷一次状态）
        self._refresh_candidate_rows()

    # ---- 状态 ----

    def _read_declaration(self) -> dict:
        material = md.find_material(self._package, self._material_id) or {}
        attributes = (material.get("body") or {}).get("cardAttributes") or {}
        return dict(attributes.get(self._field) or {})

    def stored_resets(self) -> dict:
        resets = self._existing.get("resets")
        return dict(resets) if isinstance(resets, Mapping) else {}

    def _describe(self, one: Mapping[str, Any]) -> str:
        return (f"{one.get('eventId')} · {one.get('segmentLabel')} · "
                f"{one.get('invocationId')}（实例 {one.get('instanceId')}，"
                f"流程 {one.get('flowId')}）")

    def _selected_candidate(self) -> dict | None:
        row = self.candidate_list.currentRow()
        if row < 0:
            return None
        item = self.candidate_list.item(row)
        data = item.data(Qt.ItemDataRole.UserRole)
        return dict(data) if isinstance(data, Mapping) else None

    def _refresh_candidate_rows(self) -> None:
        """重建候选列表：先真实候选，再补**失效的已存绑定**。

        C507 第二例：已存绑定若在当前来源里不再可解析（换了规则文件、
        或那一段被删掉），也要留一行**可识别**的失效项 —— 否则它既选不中
        也解除不了，作者被卡死在旧绑定上。失效项只用于解除，禁止新绑定。
        """
        self.candidate_list.clear()
        for one in self._candidates:
            item = QListWidgetItem(self._describe(one))
            item.setData(Qt.ItemDataRole.UserRole, one)
            self.candidate_list.addItem(item)
        known = {str(one.get("invocationId")) for one in self._candidates}
        for key in self.stored_resets():
            if str(key) in known:
                continue
            item = QListWidgetItem(
                f"{key} → （当前来源里已找不到这条调用，只能解除）")
            item.setData(Qt.ItemDataRole.UserRole,
                         {"invocationId": str(key), "stale": True})
            self.candidate_list.addItem(item)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        """按钮与提示跟着「当前绑定 + 选中项」走。

        C507：
        - 第三例 —— 只有 `set` 的字段**不能**说「当前已具备 reset 权限」；
          必须真的检查 `H.WRITE` 的操作里有没有 `reset`。
        - 第二例 —— 失效的已存项也能被选中来解除，但**禁止新绑定**。
        """
        stored = self.stored_resets()
        bound_label = getattr(self, "bound_label", None)
        if bound_label is not None:
            if stored:
                lines = [f"{key} → {value}" for key, value in stored.items()]
                bound_label.setText("；".join(lines))
            else:
                bound_label.setText("（还没有绑定）")
        granted = self._has_reset_grant()
        selected = self._selected_candidate()
        stale = bool(selected and selected.get("stale"))
        self.bind_button.setEnabled(
            selected is not None and not stale
            and self.target_box.count() > 0)
        # 解除按**已存键**：选中项若已不在来源工程里，仍可解除
        self.unbind_button.setEnabled(
            selected is not None
            and str(selected.get("invocationId")) in {
                str(key) for key in stored})
        notes = []
        if stale:
            notes.append("这条调用在当前来源里已经找不到，只能解除绑定。")
        else:
            notes.append("绑定会同时开启该字段的 H.WRITE reset 权限。")
        if stored:
            notes.append("解除只去掉这一条绑定，**保留** reset 权限。")
        if granted:
            notes.append("当前已具备 reset 权限。")
        else:
            notes.append("当前只有 set 权限，绑定后才会加上 reset。")
        hint = getattr(self, "hint_label", None)
        if hint is not None:
            hint.setText("".join(notes))

    def _has_reset_grant(self) -> bool:
        """C507 第三例：真的去查 `H.WRITE` 的操作表里有没有 `reset`。

        旧实现只看 `writes['H.WRITE']` 是否非空，于是 `['set']` 也会被说成
        「已具备 reset 权限」，把「绑定将授予」与「已经具备」混为一谈。
        """
        writes = self._existing.get("writes")
        if not isinstance(writes, Mapping):
            return False
        ops = writes.get(mrreset.RESET_METHOD)
        if not isinstance(ops, Sequence) or isinstance(ops, (str, bytes)):
            return False
        return any(str(one) == "reset" for one in ops)

    # ---- 应用 ----

    def submit_bind(self) -> bool:
        selected = self._selected_candidate()
        if selected is None:
            self._show([md.Diagnostic("$.invocationId", "先选一条重置调用")])
            return False
        target = str(self.target_box.currentData() or "")
        result = mrreset.set_reference_reset(
            self._package, self._material_id, self._field, self._project,
            str(selected.get("invocationId") or ""), target)
        if not result.ok:
            self._show(result.diagnostics)
            return False
        self.result_package = result.package
        self.accept()
        return True

    def submit_unbind(self) -> bool:
        selected = self._selected_candidate()
        if selected is None:
            self._show([md.Diagnostic("$.invocationId", "先选一条要解除的绑定")])
            return False
        result = mrreset.remove_reference_reset(
            self._package, self._material_id, self._field,
            str(selected.get("invocationId") or ""))
        if not result.ok:
            self._show(result.diagnostics)
            return False
        self.result_package = result.package
        self.accept()
        return True

    def _show(self, diagnostics) -> None:
        self.diagnostic_view.setPlainText("\n".join(
            f"{one.path}：{one.message}" for one in diagnostics))
        self.hint_label.setText("未应用（原输入保留）")
