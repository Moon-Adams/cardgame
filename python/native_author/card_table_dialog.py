"""制牌表对话框：有限制牌工作区（模态草稿）。

v2 返修（C348 三项）：

- **EDIT01**：打开时从当前工程**加载已有卡**为 existing 行（ID 只读），
  字段按每张卡**实际** `cardAttributes` 生成，保各自枚举域与缺键；
  枚举字符串按**原值**保真（含中文、前后空格、逗号），**不** join 再 split 重建。
- **INPUT01**：不再提供"没有消费者的可编辑摘要"。行 ID 只读；
  整数/枚举用**真实值编辑控件**；应用的读当前聚焦编辑器原文（`commit_pending_editor`）。
- **DRAFT01**：Esc / 窗口 X / 放弃按钮走**同一个本地退门**；只有列也算草稿；
  纯加载已有行**不算**草稿；成功 accept 不再触发放弃提示。
"""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import card_table as ct
from . import material_document as md
from .card_ui import style_dialog

UNSET_LABEL = "（无此属性）"
_ASK_CANCELLED = object()   # 「赋默认值」里表示作者取消
EDITABLE_TYPES = ("integer", "enum")


class CardTableDialog(QDialog):
    """制牌表：已有卡 + 手填行 + 组合生成 + 逐卡增删属性。"""

    def __init__(self, package: Mapping[str, Any], parent: QWidget | None = None,
                 focus_material: str | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("制牌表（草稿）")
        self.resize(850, 570)
        self.setMinimumSize(510, 400)
        self.setModal(True)
        self.package = package                 # 打开时的基线（只读参考）
        self.draft_rows: list[ct.DraftRow] = []
        self.columns: list[ct.ColumnSpec] = []
        self.applied_candidate: dict[str, Any] | None = None
        self._accepted = False
        self._discard_confirmed = False        # 退门只问一次（closeEvent 与 reject 会同路径）
        self._dirty = False                    # 只有真正改过才算草稿
        # 作者**新增**的列名（从基线派生的列不算草稿；只有作者加的列才算）
        self._author_columns: set[str] = set()

        layout = QVBoxLayout(self)
        style_dialog(self, "制牌表",
                     "批量制牌时，先添加属性列，再选择「组合生成」。")

        column_bar = QGridLayout()
        self.add_integer_column_button = QPushButton("添加数值列…")
        self.add_enum_column_button = QPushButton("添加单选列…")
        self.combine_button = QPushButton("组合生成…")
        self.add_row_button = QPushButton("添加空白行…")
        self.remove_row_button = QPushButton("移除所选新行")
        for index, button in enumerate((
                self.add_row_button, self.add_integer_column_button, self.add_enum_column_button,
                self.combine_button, self.remove_row_button)):
            column_bar.addWidget(button, index // 3, index % 3)
        for column in range(3):
            column_bar.setColumnStretch(column, 1)
        layout.addLayout(column_bar)

        self.columns_label = QLabel("列：（还没有列）")
        self.columns_label.setWordWrap(True)
        layout.addWidget(self.columns_label)

        # ── 表格：牌名（只读） + 每卡自己的字段列 ────────────────────────
        self.table = QTableWidget(0, 1, self)
        self.table.setHorizontalHeaderLabels(["牌名（只读）"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.setAccessibleName("卡牌与属性")
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        layout.addWidget(self.table, 1)

        # ── 逐卡属性操作 ──────────────────────────────────────────────────
        self.selection_label = QLabel()
        self.selection_label.setObjectName("muted")
        self.selection_label.setWordWrap(True)
        layout.addWidget(self.selection_label)

        card_bar = QGridLayout()
        self.add_field_button = QPushButton("数字（如点数）…")
        self.add_enum_field_button = QPushButton("单选（如花色）…")
        self.remove_field_button = QPushButton("删除所选卡的属性…")
        self.typed_field_button = QPushButton("是或否、多选…")
        self.typed_field_button.setToolTip("给一张卡设置真假值（bool）、集合或本局引用。")
        self.assign_default_button = QPushButton("设置初始值…")
        self.assign_default_button.setToolTip("为多张卡的共同属性设置默认值。")
        for index, button in enumerate((
                self.add_field_button, self.add_enum_field_button, self.typed_field_button,
                self.remove_field_button, self.assign_default_button)):
            card_bar.addWidget(button, index // 3, index % 3)
        for column in range(3):
            card_bar.setColumnStretch(column, 1)
        layout.addLayout(card_bar)

        self.status_label = QLabel("就绪")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status_label)
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("应用后请在主窗口保存。"))
        bottom.addStretch(1)
        self.discard_button = QPushButton("放弃草稿")
        self.apply_button = QPushButton("应用到工程")
        self.apply_button.setProperty("accent", True)
        bottom.addWidget(self.discard_button)
        bottom.addWidget(self.apply_button)
        layout.addLayout(bottom)

        self.add_integer_column_button.clicked.connect(self.add_integer_column)
        self.add_enum_column_button.clicked.connect(self.add_enum_column)
        self.combine_button.clicked.connect(self.combine_dialog)
        self.add_row_button.clicked.connect(self.add_blank_row_dialog)
        self.remove_row_button.clicked.connect(self.remove_selected_new_rows)
        self.add_field_button.clicked.connect(self.add_integer_field_to_selected)
        self.add_enum_field_button.clicked.connect(self.add_enum_field_to_selected)
        self.remove_field_button.clicked.connect(self.remove_field_from_selected)
        self.typed_field_button.clicked.connect(self.edit_typed_field)
        self.assign_default_button.clicked.connect(self.assign_default_to_selected)
        self.apply_button.clicked.connect(self.apply_to_package)
        self.discard_button.clicked.connect(self.discard)
        self.table.itemSelectionChanged.connect(self._refresh_selection)
        self.table.cellDoubleClicked.connect(self._edit_cell)
        edit_cell = QShortcut(QKeySequence("F2"), self.table)
        edit_cell.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        edit_cell.activated.connect(
            lambda: self._edit_cell(self.table.currentRow(), self.table.currentColumn()))

        # **加载已有卡**（EDIT01）：ID 只读、字段按实际声明、枚举原值保真。
        self.load_existing_rows()
        # 从主窗进来时可**定位**到当前卡（只改选中，不复制旧草稿）
        if focus_material:
            self.focus_row(focus_material)

    # ── 基线加载（EDIT01）──────────────────────────────────────────────────
    def load_existing_rows(self) -> None:
        """把当前工程的**每一张卡**载入为 existing 行。

        纯加载**不算**草稿（`_dirty` 保持 False）。
        """
        self.draft_rows = []
        for material in self.package.get("materials", []) or []:
            row_id = material.get("id")
            if not isinstance(row_id, str):
                continue
            attributes = (material.get("body") or {}).get("cardAttributes") or {}
            row = ct.DraftRow(row_id=row_id, kind=ct.ROW_EXISTING, changes=[],
                              values={}, baseline=dict(attributes))
            self.draft_rows.append(row)
        self._rebuild_columns_from_rows()
        self._refresh_table()
        count = len(self.draft_rows)
        self._set_status(f"已载入 {count} 张已有卡。" if count else "还没有卡牌。")

    def _rebuild_columns_from_rows(self) -> None:
        """按各行**当前有效声明**汇总列（C349 INPUT01 核心修法）。

        - 用 `effective_attributes(row)` 而不是只读 `baseline`：
          组合生成的新行基线是空的，只看基线会让**新卡的字段列整体消失**；
        - 作者新增的列（`_author_columns`）**保留完整 ColumnSpec**（含成员与次序），
          不会被重绘抹掉；
        - 同名不同类型 → 该列记 `mixed`（不强行转成 enum 供组合）；
        - 枚举成员按**原值列表**保留，不做 join/split 往返。
        """
        names: list[str] = []
        declarations: dict[str, list[dict[str, Any]]] = {}
        for row in self.draft_rows:
            for name, declaration in self.effective_attributes(row).items():
                if not isinstance(declaration, Mapping):
                    continue
                if name not in declarations:
                    names.append(name)
                    declarations[name] = []
                declarations[name].append(dict(declaration))

        # 作者新增但还没有任何卡采用的列：保留原 ColumnSpec（不被抹掉）
        author_specs = {spec.name: spec for spec in self.columns
                        if spec.name in self._author_columns}
        for name in self._author_columns:
            if name in names:
                continue
            spec = author_specs.get(name)
            if spec is None:
                continue
            names.append(name)
            declarations[name] = [{"type": spec.type,
                                   "enumValues": list(spec.enum_values)}]

        self._column_declarations = declarations
        self._column_names = names
        new_columns: list[ct.ColumnSpec] = []
        for name in names:
            kind = self._column_type(name)
            if kind == "integer":
                new_columns.append(ct.ColumnSpec(name, "integer"))
            elif kind == "enum":
                new_columns.append(ct.ColumnSpec(name, "enum",
                                                 tuple(self._enum_values_for(name))))
            else:
                # mixed 或未开放类型：保留为"只读列"，不参与组合
                new_columns.append(ct.ColumnSpec(name, kind))
        self.columns = new_columns
        self._refresh_column_header()

    def _column_type(self, name: str) -> str:
        declarations = self._column_declarations.get(name, [])
        kinds = {str(one.get("type")) for one in declarations}
        return kinds.pop() if len(kinds) == 1 else "mixed"

    def _enum_values_for(self, name: str) -> list[str]:
        """该列出现过的枚举成员（**取第一个声明**，保原序原值）。"""
        for declaration in self._column_declarations.get(name, []):
            if declaration.get("type") == "enum":
                values = declaration.get("enumValues")
                if isinstance(values, list):
                    return [str(one) for one in values]
        return []

    def _column_type_label(self, name: str) -> str:
        """列头里显示**真实类型**（bool / 集合带 itemType / 引用带 refKind）。"""
        declarations = self._column_declarations.get(name, [])
        kinds = {str(one.get("type")) for one in declarations}
        if len(kinds) != 1:
            return "mixed"
        kind = kinds.pop()
        if kind == "bounded_set":
            items = {str(one.get("itemType")) for one in declarations
                     if one.get("itemType")}
            return "多选 · " + "/".join({"integer":"数字","bool":"是或否","enum":"单选","ref":"关联对象"}.get(k,k) for k in sorted(items)) if items else "多选"
        if kind == "ref":
            refs = {str(one.get("refKind")) for one in declarations if one.get("refKind")}
            return "关联本局" if refs == {"match"} else "关联对象"
        return kind

    @staticmethod
    def _render_cell(declaration: Mapping[str, Any] | None) -> str:
        """按真实类型展示值；缺键显式说明，不把 false/[]/0 显示成缺键。"""
        if declaration is None:
            return UNSET_LABEL
        kind = str(declaration.get("type"))
        if "default" not in declaration:
            return f"{kind}（无默认值）"
        value = declaration.get("default")
        if kind == "bool":
            if value is True:
                return "是"
            if value is False:
                return "否"
            return f"bool（非布尔：{value!r}）"
        if kind == "bounded_set":
            if not isinstance(value, list):
                return f"集合（不是数组：{value!r}）"
            if not value:
                return "未选任何项"
            rendered = []
            for item in value:
                if isinstance(item, bool):
                    rendered.append("是" if item else "否")
                elif item == md.MATCH_SELF:
                    rendered.append("本局游戏")
                else:
                    rendered.append(str(item))
            return "[" + ", ".join(rendered) + "]"
        if kind == "ref":
            if isinstance(value, Mapping) and {"mapId", "locationId"} <= value.keys():
                return f"{value['mapId']} / {value['locationId']}"
            if value is None:
                return "null（只读）"
            if value == md.MATCH_SELF:
                return "本局游戏"
            return f"引用 {value}"
        if kind == "derived":
            return "derived（只读）"
        return str(value)

    def focus_row(self, material_id: str) -> bool:
        """选中指定卡（主窗「编辑所选卡字段…」定位用）。"""
        for index, row in enumerate(self.draft_rows):
            if row.row_id == material_id:
                self.table.setCurrentCell(index, 0)
                self.table.selectRow(index)
                self.table.scrollToItem(self.table.item(index, 0))
                self._set_status(f"当前卡牌 · {material_id}")
                return True
        self._set_status(f"制牌表里没有 {material_id}", error=True)
        return False

    def _probe_change(self, row: "ct.DraftRow", change: md.FieldChange) -> list:
        """父层局部校验：在不改草稿的前提下试一次，返回诊断。

        能让编辑器看见只有父层知道的约束（例如原 `resets` 与收紧后的域不相容）。
        """
        proposal = self._replace_change(row, change)
        probe = md._deep_copy(self.package)
        for other in self.draft_rows:
            if other.row_id == row.row_id:
                continue
            probe = self._apply_row_to_probe(probe, other)
            if probe is None:
                return [md.Diagnostic("$", "其它行的草稿先过不了校验，暂时无法判断")]
        applied = self._apply_row_to_probe(probe, proposal)
        if applied is None:
            # 诊断已由 _apply_row_to_probe 写进状态栏；这里回传给表单显示
            return [md.Diagnostic("$", self.status_label.text())]
        return []

    def _row_declaration(self, row: "ct.DraftRow", name: str):
        """该行**当前有效**声明（原基线 + 本行变更）。"""
        return self.effective_attributes(row).get(name)

    def _probe_assign(self, rows: list, name: str,
                      typed_value) -> list:
        """按**每行自己的真实声明**验一个默认值；返回诊断（空 = 全部允许）。

        绝不用伪声明（例如 maxCount=0）去过完整声明校验 —— 那会把
        合法值全拒掉（C356 ENTRY01）。
        """
        problems = []
        for row in rows:
            declaration = self._row_declaration(row, name)
            if declaration is None:
                problems.append(md.Diagnostic(
                    "$", f"行 {row.row_id} 没有字段 {name}"))
                continue
            source = str(declaration.get("source") or "")
            if str(declaration.get("type")) == "derived" or source == "derived":
                problems.append(md.Diagnostic(
                    "$", f"行 {row.row_id} 的 {name} 是派生/只读字段"))
                continue
            for one in md.validate_typed_default(
                    declaration, typed_value, f"行 {row.row_id} 的 {name}"):
                problems.append(one)
        return problems

    def assign_default_to_selected(self) -> bool:
        """给**所选多张卡**的**共同字段**赋默认值（不改各自声明）。

        只构造 `typed_value`、**不带** `declaration_patch`；
        每行用自己的域/容量/只读门验证，任一行不允许就**整批拒**。
        """
        rows = self._selected_draft_rows()
        if len(rows) < 2:
            self._set_status(
                "这个入口用于**多张卡**批量设默认值：请在表里选两行以上。\n"
                "单张卡的字段声明请用「是或否、多选…」。", error=True)
            return False
        common: list[str] = []
        for row in rows:
            effective = self.effective_attributes(row)
            names = [name for name, declaration in effective.items()
                     if str((declaration or {}).get("type"))
                     in ("bool", "bounded_set", "ref")]
            common = names if row is rows[0] else [n for n in common if n in names]
        if not common:
            self._set_status(
                "所选卡之间没有**共同**的类型化字段；请先让它们都有同一个字段，"
                "或分行编辑。", error=True)
            return False
        from PySide6.QtWidgets import QInputDialog
        picked, ok = QInputDialog.getItem(
            self, "赋默认值", "选择共同字段：", sorted(common), 0, False)
        if not ok:
            return False
        name = str(picked)
        # 各行的**类型身份**必须一致（type/itemType/refKind），否则具名拒
        signatures = set()
        for row in rows:
            declaration = self._row_declaration(row, name) or {}
            signatures.add((str(declaration.get("type")),
                            str(declaration.get("itemType") or ""),
                            str(declaration.get("refKind") or "")))
        if len(signatures) != 1:
            self._set_status(
                f"所选卡里 {name} 的类型身份不一致（{sorted(signatures)}）："
                "不能一次赋同一个值，请分行编辑。", error=True)
            return False
        field_type, item_type, ref_kind = signatures.pop()

        # 给出各行域/容量的**提示**（只作提示，不做伪声明）
        hints = []
        for row in rows:
            declaration = self._row_declaration(row, name) or {}
            if field_type == "bounded_set":
                hints.append(
                    f"{row.row_id}: 域={declaration.get('enumValues') or '-'}"
                    f" 容量≤{declaration.get('maxCount')}")
        if field_type == "bool":
            value = self._ask_bool_default(name)
            if value is _ASK_CANCELLED:
                return False
        elif field_type == "ref":
            value = "self"
        else:
            from .typed_field_dialog import TypedFieldDialog
            # 用**该行真实声明**作为展示基线（不是伪 maxCount=0）
            template = dict(self._row_declaration(rows[0], name) or {})
            dialog = TypedFieldDialog(
                template, name, self,
                validate=lambda change: self._probe_assign(rows, name,
                                                           change.typed_value),
                value_only=True)
            if hints:
                dialog.hint_label.setText("\n".join(hints))
            if dialog.exec() != dialog.DialogCode.Accepted \
                    or dialog.result_change is None:
                # 表单被校验挡住时也会走到这里 —— 把原因带出来，别笼统说"已取消"
                detail = (dialog.hint_label.text() or "").strip()
                if detail and "已加入成员" not in detail:
                    self._set_status("未提交（表单未通过）：" + detail, error=True)
                else:
                    self._set_status("已取消（草稿未变）")
                return False
            value = dialog.result_change.typed_value

        # 真正提交前再按每行真实声明验一次（含 [] 与 minCount）
        problems = self._probe_assign(rows, name, value)
        if problems:
            self._set_status("整批拒（各行声明不允许）："
                             + "；".join(str(one) for one in problems[:3]),
                             error=True)
            return False
        proposals = [
            self._replace_change(row,
                                 md.FieldChange("set", name, field_type,
                                                typed_value=value))
            for row in rows
        ]
        return self._commit_proposals(proposals)

    def _ask_bool_default(self, name: str):
        from PySide6.QtWidgets import QInputDialog
        picked, ok = QInputDialog.getItem(
            self, "赋默认值", f"{name} 设为：", ["真 true", "假 false"], 0, False)
        if not ok:
            return _ASK_CANCELLED
        return str(picked).startswith("真")

    def edit_typed_field(self) -> bool:
        """给**所选卡**新建/改/删一个本批类型化字段（bool / 集合 / match self）。

        只产出 FieldChange，交给共用的 `_commit_proposals`（整批原子）——
        不另造一条提交路径，也不传播第一行的声明。
        """
        rows = self._selected_draft_rows()
        if not rows:
            self._set_status(
                "先在表里选中**一行**（这张卡的字段会出现在上方）。"
                "要一次给多张卡设同一个默认值，请用「设置初始值…」。",
                error=True)
            return False
        if len(rows) != 1:
            self._set_status(
                "字段的**声明**（类型/域/容量）只能按单卡编辑：请只选一行。\n"
                "多张卡要设同一个默认值，请用「设置初始值…」。",
                error=True)
            return False
        row = rows[0]
        effective = self.effective_attributes(row)
        typed_names = sorted(
            name for name, declaration in effective.items()
            if str((declaration or {}).get("type")) in ("bool", "bounded_set", "ref"))
        target_name, existing = "", None
        if typed_names:
            from PySide6.QtWidgets import QInputDialog
            choices = ["（新建一个字段）"] + typed_names
            picked, ok = QInputDialog.getItem(
                self, "编辑类型化字段", "选择字段（或新建）：", choices, 0, False)
            if not ok:
                return False
            if picked != choices[0]:
                target_name = str(picked)
                existing = dict(effective.get(target_name) or {})
        from .typed_field_dialog import TypedFieldDialog
        dialog = TypedFieldDialog(existing, target_name, self,
                                  validate=lambda change: self._probe_change(row, change))
        if dialog.exec() != dialog.DialogCode.Accepted or dialog.result_change is None:
            self._set_status("已取消（草稿未变）")
            return False
        change = dialog.result_change
        proposal = self._replace_change(row, change)
        return self._commit_proposals([proposal])

    def _refresh_column_header(self) -> None:
        names = getattr(self, "_column_names", [])
        if not names:
            self.columns_label.setText("暂无属性列")
            return
        self.columns_label.setText(f"{len(names)} 个属性列   ·   双击或按 F2 编辑")

    # ── 状态 ──────────────────────────────────────────────────────────────
    def _set_status(self, message: str, error: bool = False) -> None:
        self.status_label.setText(("错误：" if error else "") + message)
        self.status_label.setStyleSheet("color:#9e2a39;" if error else "color:#315a67;")

    def _mark_dirty(self) -> None:
        self._dirty = True

    def has_draft(self) -> bool:
        """有**真实改动**才算草稿。

        - 纯加载已有行（含从基线派生的列）**不算**；
        - 作者**新增的列**、新增行、改过值/删过属性都**算**。
        """
        return (self._dirty
                or bool(self._author_columns)
                or any(row.kind == ct.ROW_NEW for row in self.draft_rows))

    # ── 有效声明（EDIT01）─────────────────────────────────────────────────
    def effective_attributes(self, row: ct.DraftRow) -> dict[str, Any]:
        """`原 package 声明` + `本行当前变更` 的有效结果。

        - 基线里有、且未被 remove → 保留基线声明（可能被 set 覆盖）；
        - `add` 的新声明；
        - `remove` 的字段**不出现**（缺键，不写 null）。
        """
        baseline = dict(row.baseline or {})
        for change in row.changes:
            if change.operation == "remove":
                baseline.pop(change.name, None)
            elif change.operation == "add":
                baseline.pop(change.name, None)     # add 覆盖同名（add 已保证不重名，此处防御）
                baseline[change.name] = self._declaration_from_change(change)
            elif change.operation == "set":
                baseline[change.name] = self._declaration_from_change(
                    change, existing=baseline.get(change.name))
        return baseline

    @staticmethod
    def _declaration_from_change(change: md.FieldChange,
                                 existing: Mapping[str, Any] | None = None) -> dict[str, Any]:
        base = dict(existing or {})
        # 本批类型化字段：bool / bounded_set / ref(match) 直接用声明补丁 + 原生值
        if change.type in ("bool", "bounded_set", "ref"):
            declaration = {"type": change.type} if existing is None else dict(base)
            for key, value in (change.declaration_patch or {}).items():
                declaration[key] = value
            for key in (change.declaration_remove_keys or ()):
                declaration.pop(key, None)      # 显式删键要在草稿显示上生效
            if change.typed_value is not md._UNSET_VALUE:
                declaration["default"] = change.typed_value
            return declaration
        if change.type == "integer":
            value, problems = md.parse_integer_text(change.integer_text)
            if problems:
                return base
            if existing is None:
                return {"type": "integer", "default": value}
            return {**base, "default": value}
        if change.type == "enum":
            declaration, problems = md.parse_enum_field(
                list(change.enum_values), change.enum_value)
            if problems:
                return base
            return {**base, **declaration} if existing is not None else declaration
        return base

    # ── 列 ────────────────────────────────────────────────────────────────
    def add_integer_column(self) -> bool:
        name, ok = QInputDialog.getText(self, "加数字列", "英文代号，例如点数用 rank，花色用 suit。",
                                       text="rank")
        if not ok:
            return False
        name = (name or "").strip()
        if any(one.name == name for one in self.columns):
            self._set_status(f"列已存在：{name}", error=True)
            return False
        self.columns.append(ct.ColumnSpec(name, "integer"))
        self._author_columns.add(name)
        self._mark_dirty()
        self._refresh_column_header()
        self._set_status(f"已加数字列 {name}")
        return True

    def add_enum_column(self) -> bool:
        name, ok = QInputDialog.getText(self, "加单选列", "英文代号，例如点数用 rank，花色用 suit。",
                                       text="suit")
        if not ok:
            return False
        name = (name or "").strip()
        if any(one.name == name for one in self.columns):
            self._set_status(f"列已存在：{name}", error=True)
            return False
        members = self._ask_members(name)
        if members is None:
            return False
        self.columns.append(ct.ColumnSpec(name, "enum", tuple(members)))
        self._author_columns.add(name)
        self._mark_dirty()
        self._refresh_column_header()
        self._set_status(f"已加单选列 {name}（{len(members)} 个成员）")
        return True

    def _ask_members(self, name: str) -> list[str] | None:
        """逐成员输入（**不**用逗号切割，避免破坏含逗号/空格的成员）。"""
        members: list[str] = []
        while True:
            prompt = (f"给 {name} 加一个选项，例如红桃。每次填一个，留空结束。"
                      f"\n已有 {len(members)} 个：{members}")
            raw, ok = QInputDialog.getText(self, "添加选项", prompt,
                                           text="" if members else "")
            if not ok:
                return None
            text = "" if raw is None else str(raw)
            if text == "":
                break
            members.append(text)          # 原值保留（含前后空格/逗号）
        if not members:
            self._set_status("枚举至少需要一个成员", error=True)
            return None
        declaration, problems = md.parse_enum_field(members, members[0])
        if problems:
            self._set_status("；".join(str(one) for one in problems), error=True)
            return None
        return declaration["enumValues"]

    # ── 行 ────────────────────────────────────────────────────────────────
    def add_blank_row_dialog(self) -> bool:
        row_id, ok = QInputDialog.getText(self, "添加空白行", "给新牌起个不重复的名字，例如红桃三。")
        if not ok:
            return False
        row_id = (row_id or "").strip()
        if row_id == "":
            self._set_status("行 ID 不能为空", error=True)
            return False
        return self.add_row(ct.DraftRow(row_id=row_id, kind=ct.ROW_NEW))

    def add_row(self, row: ct.DraftRow) -> bool:
        if any(one.row_id == row.row_id for one in self.draft_rows):
            self._set_status(f"草稿里已有行 ID：{row.row_id}", error=True)
            return False
        self.draft_rows.append(row)
        self._mark_dirty()
        self._rebuild_columns_from_rows()
        self._refresh_table()
        self.focus_row(row.row_id)
        self.table.setFocus()
        self._set_status(f"已加入卡牌 {row.row_id}（共 {len(self.draft_rows)} 张）。")
        return True

    def choose_columns(self) -> list[ct.ColumnSpec] | None:
        """让作者**选**哪些列参与组合（只由作者选字段）。"""
        if not self.columns:
            self._set_status("先加至少一列", error=True)
            return None
        chooser = QDialog(self)
        chooser.setWindowTitle("选择参与组合的列")
        chooser.setModal(True)
        layout = QVBoxLayout(chooser)
        layout.addWidget(QLabel("勾选要参与组合的列（顺序即笛卡尔积的列顺序）："))
        listing = QListWidget(chooser)
        for column in self.columns:
            label = (f"{column.name}（enum: {'|'.join(column.enum_values)}）"
                     if column.type == "enum" else f"{column.name}（integer）")
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, column.name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            listing.addItem(item)
        layout.addWidget(listing)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(chooser.accept)
        buttons.rejected.connect(chooser.reject)
        layout.addWidget(buttons)
        if chooser.exec() != QDialog.DialogCode.Accepted:
            return None
        chosen: list[ct.ColumnSpec] = []
        for index in range(listing.count()):
            item = listing.item(index)
            if item.checkState() == Qt.CheckState.Checked:
                name = item.data(Qt.ItemDataRole.UserRole)
                chosen.append(next(one for one in self.columns if one.name == name))
        if not chosen:
            self._set_status("至少选一列才能组合", error=True)
            return None
        return chosen

    def combine_dialog(self) -> bool:
        columns = self.choose_columns()
        if columns is None:
            self._set_status("已取消组合生成（草稿未变）")
            return False
        value_lists: list[list[str]] = []
        for column in columns:
            if column.type == "enum" and column.enum_values:
                # 既有枚举：让作者从**成员里选**，不重新切割字符串
                picked = self._ask_subset(column)
                if picked is None:
                    self._set_status("已取消组合生成（草稿未变）")
                    return False
                value_lists.append(picked)
                continue
            raw, ok = QInputDialog.getText(
                self, "组合生成",
                f"列 {column.name} 的取值（用逗号分隔，保原序、不去重）：",
                text="1,2,3" if column.type == "integer" else "")
            if not ok:
                self._set_status("已取消组合生成（草稿未变）")
                return False
            value_lists.append(str(raw).split(",") if str(raw) != "" else [])
        prefix, ok = QInputDialog.getText(self, "组合生成", "新行 ID 前缀：", text="card_")
        if not ok:
            self._set_status("已取消组合生成（草稿未变）")
            return False
        start_text, ok = QInputDialog.getText(self, "组合生成", "起始序号（非负整数）：", text="1")
        if not ok:
            self._set_status("已取消组合生成（草稿未变）")
            return False
        if not str(start_text).strip().isdigit():
            self._set_status(f"起始序号必须是非负整数：{start_text!r}", error=True)
            return False
        draft = ct.build_combinations(columns, value_lists,
                                      str(prefix), int(str(start_text).strip()))
        if not draft.ok:
            self._set_status("；".join(str(one) for one in draft.diagnostics), error=True)
            return False
        # **展示全部候选 ID 与各字段值**（细则：不能只报数量）
        if not self.show_combination_preview(draft, columns):
            self._set_status("已取消组合追加（草稿未变）")
            return False
        existing = {one.row_id for one in self.draft_rows}
        collisions = [one.row_id for one in draft.rows if one.row_id in existing]
        if collisions:
            self._set_status(f"草稿里已有这些 ID，未追加：{collisions[:5]}", error=True)
            return False
        self.draft_rows.extend(draft.rows)
        self._mark_dirty()
        self._rebuild_columns_from_rows()
        self._refresh_table()
        self._set_status(f"已追加 {draft.total} 行（草稿共 {len(self.draft_rows)} 行）")
        return True

    def _ask_subset(self, column: ct.ColumnSpec) -> list[str] | None:
        """从既有枚举成员里**勾选**参与组合的子集（保原字符串与顺序）。"""
        picker = QDialog(self)
        picker.setWindowTitle(f"选择 {column.name} 的取值")
        picker.setModal(True)
        layout = QVBoxLayout(picker)
        layout.addWidget(QLabel("勾选参与组合的取值（保原字符串与顺序）："))
        listing = QListWidget(picker)
        for value in column.enum_values:
            item = QListWidgetItem(value)
            item.setData(Qt.ItemDataRole.UserRole, value)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            listing.addItem(item)
        layout.addWidget(listing)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(picker.accept)
        buttons.rejected.connect(picker.reject)
        layout.addWidget(buttons)
        if picker.exec() != QDialog.DialogCode.Accepted:
            return None
        chosen = [listing.item(index).data(Qt.ItemDataRole.UserRole)
                  for index in range(listing.count())
                  if listing.item(index).checkState() == Qt.CheckState.Checked]
        return chosen or None

    def show_combination_preview(self, draft: ct.DraftResult,
                                 columns: list[ct.ColumnSpec]) -> bool:
        """只读可滚动表：**每行 ID + 各字段值**；确认才追加。"""
        preview = QDialog(self)
        preview.setWindowTitle(f"组合预览（共 {draft.total} 行）")
        preview.setModal(True)
        preview.resize(720, 480)
        layout = QVBoxLayout(preview)
        layout.addWidget(QLabel(f"共 {draft.total} 行（滚动查看全部 ID 与取值）："))
        listing = QTableWidget(len(draft.rows), 1 + len(columns), preview)
        headers = ["行 ID"] + [one.name for one in columns]
        listing.setHorizontalHeaderLabels(headers)
        listing.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)   # 只读
        for index, row in enumerate(draft.rows):
            listing.setItem(index, 0, QTableWidgetItem(row.row_id))
            for column_index, column in enumerate(columns, start=1):
                listing.setItem(index, column_index,
                                QTableWidgetItem(row.values.get(column.name, "")))
        listing.resizeColumnsToContents()
        layout.addWidget(listing, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.No)
        buttons.button(QDialogButtonBox.StandardButton.Yes).setText("追加到草稿")
        buttons.button(QDialogButtonBox.StandardButton.No).setText("取消")
        buttons.accepted.connect(preview.accept)
        buttons.rejected.connect(preview.reject)
        layout.addWidget(buttons)
        return preview.exec() == QDialog.DialogCode.Accepted

    def remove_selected_new_rows(self) -> bool:
        rows = self._selected_row_indexes()
        if not rows:
            self._set_status("先选择要移除的行", error=True)
            return False
        existing = [self.draft_rows[index] for index in rows
                    if self.draft_rows[index].kind == ct.ROW_EXISTING]
        if existing:
            self._set_status("已有卡定义不能在本片删除（只可改/增/删属性）", error=True)
            return False
        for index in sorted(rows, reverse=True):
            del self.draft_rows[index]
        self._mark_dirty()
        self._rebuild_columns_from_rows()
        self._refresh_table()
        self._set_status(f"已移除 {len(rows)} 个新行")
        return True

    def _refresh_selection(self) -> None:
        rows = self._selected_draft_rows()
        self.remove_row_button.setEnabled(bool(rows) and all(row.kind == ct.ROW_NEW for row in rows))
        if not rows:
            self.selection_label.setText("选中一张卡可编辑属性，按住 Ctrl 或 Shift 可多选。")
        elif len(rows) == 1:
            self.selection_label.setText(f"「{rows[0].row_id}」的属性")
        else:
            self.selection_label.setText(f"已选 {len(rows)} 张卡")

    def _edit_cell(self, index: int, column: int) -> None:
        if not 0 <= index < len(self.draft_rows) or column <= 0:
            return
        row = self.draft_rows[index]
        name = self._column_names[column - 1]
        field = self.effective_attributes(row).get(name) or {}
        kind = field.get("type")
        current = str(field.get("default", ""))
        if kind == "integer":
            text, confirmed = QInputDialog.getText(self, "整数属性", f"{name} 的值：", text=current)
            if confirmed:
                self._set_field_on_rows([row], name, "integer", integer_text=text)
        elif kind == "enum" and field.get("enumValues"):
            picked = self._pick_one(f"选择 {name} 的值", field["enumValues"], current)
            if picked is not None:
                self._set_field_on_rows([row], name, "enum", enum_value=picked)
        else:
            self._set_status("请用表格下方的属性按钮编辑这个字段。")

    def _selected_row_indexes(self) -> list[int]:
        return sorted({index.row() for index in self.table.selectedIndexes()})

    def _selected_draft_rows(self) -> list[ct.DraftRow]:
        return [self.draft_rows[index] for index in self._selected_row_indexes()
                if 0 <= index < len(self.draft_rows)]

    # ── 逐卡属性（INPUT01：真实值编辑）────────────────────────────────────
    def add_integer_field_to_selected(self) -> bool:
        rows = self._selected_draft_rows()
        if not rows:
            self._set_status("先选择一行", error=True)
            return False
        name, ok = QInputDialog.getText(self, "整数属性", "英文代号，例如费用可用 cost。", text="cost")
        if not ok:
            return False
        name = (name or "").strip()
        current = self.effective_attributes(rows[0]).get(name) or {}
        text, ok = QInputDialog.getText(
            self, "整数属性", f"字段 {name} 的值（整数）：",
            text=str(current.get("default", "")))
        if not ok:
            return False
        return self._set_field_on_rows(rows, name, "integer", integer_text=str(text))

    def add_enum_field_to_selected(self) -> bool:
        """增/改枚举属性。

        区分两种意图（C349 第 3 条）：
        - 所选行**已有**该属性 → 只**选一个值**写进各行自己的域；
        - 所选行**缺**该属性 → 由作者给出**新成员**（逐成员输入），不猜第一行的域。
        """
        rows = self._selected_draft_rows()
        if not rows:
            self._set_status("先选择一行", error=True)
            return False
        name, ok = QInputDialog.getText(self, "枚举属性", "英文代号，例如花色可用 suit。", text="suit")
        if not ok:
            return False
        name = (name or "").strip()
        existing_declarations = [self.effective_attributes(one).get(name) for one in rows]
        all_exist = all(isinstance(one, Mapping) for one in existing_declarations)
        if all_exist:
            # 已有属性：选一个值；候选是**所选行各自域**的并集，逐行核是否在域内
            members: list[str] = []
            for declaration in existing_declarations:
                for value in (declaration or {}).get("enumValues") or []:
                    if str(value) not in members:
                        members.append(str(value))
            if not members:
                self._set_status(f"{name} 的行内没有可用成员", error=True)
                return False
            current = str((existing_declarations[0] or {}).get("default", ""))
            picked = self._pick_one(f"选择 {name} 的值", members, current)
            if picked is None:
                return False
            return self._set_field_on_rows(rows, name, "enum", enum_value=picked)
        if any(isinstance(one, Mapping) for one in existing_declarations):
            self._set_status(
                f"所选行里只有部分有 {name}：请分行操作（新增与改值的域规则不同）", error=True)
            return False
        # 全部缺该属性：作者明确给出新域
        fresh = self._ask_members(name)
        if fresh is None:
            return False
        picked = self._pick_one(f"选择 {name} 的值", fresh, fresh[0])
        if picked is None:
            return False
        return self._set_field_on_rows(rows, name, "enum",
                                       enum_values=tuple(fresh), enum_value=picked)

    def _pick_one(self, title: str, options: list[str], current: str) -> str | None:
        index = options.index(current) if current in options else 0
        value, ok = QInputDialog.getItem(self, title, "取值：", options, index, False)
        if not ok:
            return None
        return str(value)

    def remove_field_from_selected(self) -> bool:
        rows = self._selected_draft_rows()
        if not rows:
            self._set_status("先选择一行", error=True)
            return False
        # 候选来自**有效声明**，不是只看 changes
        names: list[str] = []
        for row in rows:
            for name in self.effective_attributes(row):
                if name not in names:
                    names.append(name)
        if not names:
            self._set_status("所选行还没有属性可删", error=True)
            return False
        name, ok = QInputDialog.getItem(self, "删除属性", "选择要删除的属性：", names, 0, False)
        if not ok:
            return False
        return self._delete_field_on_rows(rows, str(name))

    def _set_field_on_rows(self, rows: list[ct.DraftRow], name: str, type_: str,
                           integer_text: str = "",
                           enum_values: tuple[str, ...] = (),
                           enum_value: str = "") -> bool:
        """对所选行做 add/set，并整体预校验。

        **枚举的关键纪律（C349 第 3 条 / B 的 b-enum-results.json）**：
        每张卡保留**自己**的 `enumValues`；批量赋值只把**所选值**写进各行的**原域**，
        绝不把第一行的域传播给其它卡。某行的域里没有该值 → **具名整批拒**（不静默扩域/换域）。
        缺该属性的行：使用作者**明确给定**的新域；没给就提示先新增，不猜第一行。
        """
        proposals: list[ct.DraftRow] = []
        for row in rows:
            effective = self.effective_attributes(row)
            existing = effective.get(name)
            if existing is None:
                if type_ == "enum" and not enum_values:
                    self._set_status(
                        f"行 {row.row_id} 没有属性 {name}；给它新增枚举请先给出成员", error=True)
                    return False
                change = md.FieldChange("add", name, type_,
                                        integer_text=integer_text,
                                        enum_values=enum_values, enum_value=enum_value)
            else:
                if str(existing.get("type")) != type_:
                    self._set_status(
                        f"行 {row.row_id} 的 {name} 类型是 {existing.get('type')!r}，"
                        f"不能改成 {type_!r}（本片不支持类型变更）", error=True)
                    return False
                if type_ == "enum":
                    # **保留该行自己的域**，只把所选值写进去
                    own_values = existing.get("enumValues")
                    if isinstance(own_values, list) and own_values:
                        if enum_value not in own_values:
                            self._set_status(
                                f"行 {row.row_id} 的 {name} 域是 {own_values!r}，"
                                f"不含 {enum_value!r}（不静默扩域）", error=True)
                            return False
                        change = md.FieldChange(
                            "set", name, "enum",
                            enum_values=tuple(str(one) for one in own_values),
                            enum_value=enum_value)
                    else:
                        change = md.FieldChange("set", name, "enum",
                                                enum_values=enum_values,
                                                enum_value=enum_value)
                else:
                    change = md.FieldChange("set", name, type_,
                                            integer_text=integer_text,
                                            enum_values=enum_values,
                                            enum_value=enum_value)
            proposals.append(self._replace_change(row, change))
        return self._commit_proposals(proposals)

    def _delete_field_on_rows(self, rows: list[ct.DraftRow], name: str) -> bool:
        proposals: list[ct.DraftRow] = []
        for row in rows:
            effective = self.effective_attributes(row)
            if name not in effective:
                self._set_status(f"行 {row.row_id} 没有属性 {name}", error=True)
                return False
            declaration = effective.get(name) or {}
            if str(declaration.get("type")) not in EDITABLE_TYPES:
                self._set_status(
                    f"行 {row.row_id} 的 {name} 是 {declaration.get('type')!r}，"
                    "本片只允许删除 integer/enum 属性", error=True)
                return False
            proposals.append(self._replace_change(row,
                                                  md.FieldChange("remove", name)))
        return self._commit_proposals(proposals)

    @staticmethod
    def _replace_change(row: ct.DraftRow, change: md.FieldChange) -> ct.DraftRow:
        """把这次操作归一到"**相对原基线**"的最终变更（C349 EDIT01 核心修法）。

        判据只看**基线有没有这个字段**，不看 `row.kind`：

        - 基线**有**键：最终设置 → `set`；最终删除 → `remove`（真实删除，重放时字段原本就在）；
        - 基线**无**键：最终设置 → 始终 `add`（不管改第几次）；最终删除 → **抵消**（什么都不留）。

        这样"新行 add 3 → 再改 7"仍是 `add 7`（重放空基线能加上），
        "已有卡临时新增再删"是**抵消**（重放不会去删一个不存在的字段）。
        """
        previous = next((one for one in row.changes if one.name == change.name), None)
        kept: list[md.FieldChange] = [one for one in row.changes if one.name != change.name]
        # **合并此前同字段的声明意图**：作者可能先改域/删 minCount，再只改默认值；
        # 直接丢掉旧 change 会让前面的域编辑消失（C356 DECL01 实证）。
        merged_patch: dict[str, object] = {}
        merged_remove: list[str] = []
        if previous is not None and previous.operation != "remove":
            for key, value in (previous.declaration_patch or {}).items():
                merged_patch[key] = value
            merged_remove.extend(previous.declaration_remove_keys or ())
        for key, value in (change.declaration_patch or {}).items():
            merged_patch[key] = value          # 本次覆盖同键
            if key in merged_remove:
                merged_remove.remove(key)      # 显式设置撤销同键删除
        for key in (change.declaration_remove_keys or ()):
            if key not in merged_remove:
                merged_remove.append(key)
            merged_patch.pop(key, None)        # 删除压过设置
        baseline_has = change.name in (row.baseline or {})
        values = dict(row.values)
        unset = list(row.unset)
        baseline = dict(row.baseline or {})

        if change.operation == "remove":
            if baseline_has:
                kept.append(md.FieldChange("remove", change.name))
            # 基线无键 → 新增后又删除 = 什么都没发生（不留变更）
            return ct.DraftRow(row.row_id, row.kind, kept, values, unset, baseline)

        # add / set：按基线归一；两者对"最终要不要新建字段"的效果相同
        operation = "set" if baseline_has else "add"
        # **必须带上** typed_value / 合并后的声明补丁与删除意图，
        # 否则本批类型化字段会在归一时被丢掉（实测踩过）。
        kept.append(md.FieldChange(operation, change.name, change.type,
                                   change.integer_text, change.enum_values,
                                   change.enum_value,
                                   change.typed_value,
                                   merged_patch or None,
                                   tuple(merged_remove)))
        return ct.DraftRow(row.row_id, row.kind, kept, values, unset, baseline)

    def _commit_proposals(self, proposals: list[ct.DraftRow]) -> bool:
        """先在一个探针包上整体校验，通过才落到草稿（失败保原文与选行）。"""
        probe = md._deep_copy(self.package)
        touched_ids = {one.row_id for one in proposals}
        for row in self.draft_rows:
            if row.row_id in touched_ids:
                continue
            probe = self._apply_row_to_probe(probe, row)
            if probe is None:
                return False
        for row in proposals:
            probe = self._apply_row_to_probe(probe, row)
            if probe is None:
                return False
        for row in proposals:
            for index, current in enumerate(self.draft_rows):
                if current.row_id == row.row_id:
                    self.draft_rows[index] = row
                    break
        self._mark_dirty()
        self._rebuild_columns_from_rows()
        self._refresh_table()
        self._set_status(f"已更新 {len(proposals)} 行（草稿，未应用）")
        return True

    def _apply_row_to_probe(self, probe: dict | None, row: ct.DraftRow):
        if probe is None:
            return None
        if row.kind == ct.ROW_NEW and md.find_material(probe, row.row_id) is None:
            created = md.add_card_material(probe, row.row_id)
            if not created.ok:
                self._set_status("；".join(str(one) for one in created.diagnostics), error=True)
                return None
            probe = created.package
        if row.changes:
            changed = md.apply_card_field_changes(probe, row.row_id, row.changes)
            if not changed.ok:
                self._set_status("；".join(str(one) for one in changed.diagnostics), error=True)
                return None
            probe = changed.package
        return probe

    # ── 表格渲染（INPUT01：ID 只读；字段列）───────────────────────────────
    def _refresh_table(self) -> None:
        names = getattr(self, "_column_names", [])
        selected = {self.table.item(row, 0).text() for row in self._selected_row_indexes()
                    if self.table.item(row, 0) is not None}
        self.table.clearSelection()
        self.table.setRowCount(len(self.draft_rows))
        self.table.setColumnCount(1 + len(names))
        from .card_ui import NUMBER_NAMES
        headers = ["牌名（只读）"]
        for name in names:
            kind = self._column_type_label(name)
            caption = NUMBER_NAMES.get(name, name) if kind == "integer" else name
            label = {"integer": "数字", "enum": "单选", "bool": "是或否", "mixed": "多种类型",
                     "ref": "关联对象", "bounded_set": "多选"}.get(kind, kind)
            headers.append(f"{caption}（{label}）")
        self.table.setHorizontalHeaderLabels(headers)
        for index, name in enumerate(names, 1):
            self.table.horizontalHeaderItem(index).setToolTip(f"规则里使用的代号为 {name}")
        for index, row in enumerate(self.draft_rows):
            id_item = QTableWidgetItem(row.row_id)
            id_item.setFlags(id_item.flags() & ~Qt.ItemFlag.ItemIsEditable)   # ID 只读
            id_item.setToolTip("牌名（只读）")
            if row.kind == ct.ROW_NEW:
                id_item.setBackground(Qt.GlobalColor.lightGray)
                id_item.setToolTip("本次新建的行")
            self.table.setItem(index, 0, id_item)
            effective = self.effective_attributes(row)
            for column_index, name in enumerate(names, start=1):
                declaration = effective.get(name)
                label = self._render_cell(declaration)
                item = QTableWidgetItem(label)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)   # 摘要只读
                editable = declaration and declaration.get("type") in EDITABLE_TYPES
                action = "双击或按 F2 改值" if editable else "用表格下方的按钮编辑"
                source = declaration.get("default") if declaration else None
                full_value = repr(source) if isinstance(source, Mapping) else label
                item.setToolTip(f"{full_value}\n{action}")
                if declaration is None:
                    item.setForeground(Qt.GlobalColor.darkGray)
                self.table.setItem(index, column_index, item)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        self.table.resizeColumnsToContents()
        for column in range(self.table.columnCount()):
            self.table.setColumnWidth(column, min(260, max(112, self.table.columnWidth(column))))
        header.setStretchLastSection(True)
        selection = self.table.selectionModel()
        for index, row in enumerate(self.draft_rows):
            if row.row_id in selected:
                selection.select(self.table.model().index(index, 0),
                                 QItemSelectionModel.SelectionFlag.Select
                                 | QItemSelectionModel.SelectionFlag.Rows)
        self._refresh_selection()

    # ── 应用 / 放弃（DRAFT01：统一本地退门）───────────────────────────────
    def commit_pending_editor(self) -> bool:
        """把当前**聚焦编辑器**的原文收进草稿（本片摘要只读，所以没有单元格编辑器）。

        保留这个入口是为了将来接真实单元格编辑器时，应用前必须调用它。
        当前实现恒为 True（没有未提交的编辑器原文）。
        """
        return True

    def apply_to_package(self) -> bool:
        if not self.draft_rows:
            self._set_status("草稿是空的，没有可应用的内容", error=True)
            return False
        if not self.commit_pending_editor():
            self._set_status("提交当前编辑器原文失败（草稿与选行保留）", error=True)
            return False
        result = ct.apply_card_rows(self.package, self.draft_rows)
        if not result.ok:
            self._set_status("应用失败（草稿与选行保留）："
                             + "；".join(str(one) for one in result.diagnostics[:4]),
                             error=True)
            return False
        self.applied_candidate = result.package
        self._accepted = True
        self._set_status(f"已生成候选：{len(self.draft_rows)} 行（尚未写盘）")
        self.accept()
        return True

    def ask_discard_or_stay(self) -> bool:
        """本地退门：有草稿就问「放弃 / 留此处」。返回 True = 可以关闭。

        **只问一次**：Qt 关闭窗口时 `closeEvent` 与 `reject()` 可能先后触发，
        不记状态的话作者会被连问两遍（已实测确认会双问）。
        """
        if self._accepted or self._discard_confirmed:
            return True
        if not self.has_draft():
            self._discard_confirmed = True
            return True
        choice = QMessageBox.question(
            self, "还有草稿",
            "制牌表里还有未应用的草稿。\n「是」= 放弃草稿并关闭；「否」= 留在此处继续编辑。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if choice == QMessageBox.StandardButton.Yes:
            self._discard_confirmed = True
            return True
        return False

    def discard(self) -> None:
        """放弃草稿并关闭（同样过退门）。"""
        if not self.ask_discard_or_stay():
            return
        self.draft_rows = []
        self.applied_candidate = None
        self._accepted = False
        self.reject()

    # Esc 与窗口 X 都走 reject()，所以在这里统一拦
    def reject(self) -> None:
        if not self.ask_discard_or_stay():
            return
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        if self.ask_discard_or_stay():
            event.accept()
        else:
            event.ignore()
