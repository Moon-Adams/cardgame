"""M024 对象方法（调用）编辑对话框 —— 独立 Qt 控件。

C384 派工：**前向独写本文件**与对应测试；**规则主窗仍归返修**，所以在主窗交回前
本对话框是"可实际操作的独立控件"，**不得**被登记成"规则主窗口可达"。

行内要求：

- 输入当前规则工程与父窗口；
- 列出 `read_invocations` 的已有记录，以**稳定 ID** 选中；
- 用现有**方法目录**与**实际接收者**列选项，作者填写目录中**可配置参数**；
- 创建、修改、移除由 `edit_invocation(...)` 产生候选或诊断；
  **接受**对话框才交回候选，**取消**保留打开时的工程；
- 用 C378 已通过的 `qaFaceOp` 正例实际选 `Z.FACE` / `table` / `pawnA` / 朝向，
  确认与取消各走一次。

对外契约（与其它独立控件一致）：

- `dialog.project` —— 采用后的候选工程（未采用时等于打开时那份）；
- `dialog.changed` —— 是否真的改过（`apply()` 用它判断）；
- `dialog.apply()` —— 采用则返回 True，否则 False；
- `mark_pending()` / `has_pending_input()` / `clear_pending()` —— 给父窗口判断
  "有未应用的输入"，取消时据此确认。
"""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout,
    QWidget,
)

from . import material_document as md
from . import rules_invocation as ri

OPERATION_LABELS = {
    "create": "新建调用",
    "update": "修改所选调用",
    "remove": "移除所选调用",
}


def receiver_choices(project: Mapping[str, Any]) -> list[str]:
    """实际可当接收者的稳定 ID：开局实例 + 区域定义。

    只列**工程里真实存在**的 ID（不猜种类表）；具体方法配哪个种类由模型与编译期判。
    """
    found: list[str] = []
    document = project.get("document") or {}
    setup = document.get("initialSetup") or {}
    for one in setup.get("materials") or []:
        if isinstance(one, Mapping) and isinstance(one.get("id"), str):
            found.append(one["id"])
    for one in setup.get("cards") or []:
        if isinstance(one, Mapping) and isinstance(one.get("id"), str):
            found.append(one["id"])
    for one in document.get("definitions") or []:
        if isinstance(one, Mapping) and one.get("kind") == "region":
            identifier = one.get("id")
            if isinstance(identifier, str) and identifier:
                found.append(identifier)
    seen: set[str] = set()
    ordered: list[str] = []
    for one in found:
        if one not in seen:
            seen.add(one)
            ordered.append(one)
    return ordered


def _diagnostic_text(detail) -> str:
    """把一条诊断转成作者可读文字（**兼容 Mapping 与 Diagnostic 对象**）。

    C422 `QA-M020-DIAG01`：`rules_invocation.edit_invocation` 返回的
    `diagnostics` 是 `Diagnostic` 对象（有 `path` / `message` 属性），
    `rules_spatial.edit_move` 返回的是普通 dict。两种都要能读出**路径与消息**，
    不能假设是字典。
    """
    if detail is None:
        return "（没有诊断）"
    if isinstance(detail, Mapping):
        message = detail.get("message")
        path = detail.get("path")
        code = detail.get("code")
    else:
        message = getattr(detail, "message", None)
        path = getattr(detail, "path", None)
        code = getattr(detail, "code", None)
    if message is None and path is None:
        return str(detail)
    text = str(message or detail)
    if path:
        text = f"{text}（{path}）"
    return text


class InvocationDialog(QDialog):
    """对象方法编辑对话框（独立控件）。"""

    def __init__(self, project: Mapping[str, Any],
                 parent: QWidget | None = None,
                 catalog: Mapping[str, Any] | None = None,
                 executable: list[str] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("对象方法（调用）")
        self.resize(660, 520)
        self._opened = md._deep_copy(dict(project))
        # `_opened` 是**打开时**那份（取消要回滚到它）；`_candidate` 是暂存候选，
        # 只在 `accept()` 之后才由 `project` 露出（C384 ACCEPT01）。
        self._candidate = md._deep_copy(dict(project))
        self._loading = False
        if catalog is None:
            from .rules_assembly import catalog_for_version
            catalog, _ = catalog_for_version(project["document"]["schemaVersion"])
        doc = project["document"]
        self.modern = doc.get("schemaVersion") == doc.get("semanticVersion") in ("0.2.11", "0.2.12")
        if self.modern:
            from rules_v1.domain.relation_actions import extend_catalog
            catalog = extend_catalog(catalog, removal=True)
        self._catalog = dict(catalog)
        self._executable = executable
        self._changed = False
        self._pending = False
        self._last_error = ""

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "选择对象和动作，指定所属事件。再到「事件」里安排动作的执行顺序。"))

        self.listbox = QListWidget(self)
        layout.addWidget(self.listbox, 1)

        form = QFormLayout()
        self.operation_box = QComboBox(self)
        for key, label in OPERATION_LABELS.items():
            self.operation_box.addItem(label, key)
        form.addRow("操作", self.operation_box)
        self.id_edit = QLineEdit(self)
        self.id_edit.setPlaceholderText("调用 ID（稳定 ID，必填）")
        form.addRow("调用 ID", self.id_edit)
        self.receiver_box = QComboBox(self)
        self.receiver_box.setEditable(True)
        form.addRow("作用对象", self.receiver_box)
        self.method_box = QComboBox(self)
        self.method_box.setEditable(False)
        form.addRow("动作", self.method_box)
        self.event_box = QComboBox(self)
        self.event_box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.event_box.setToolTip("选择事件。移动牌时点「登记移动」，再到「事件」安排支付或结果的执行顺序。")
        form.addRow("所属事件", self.event_box)
        self.event_box.activated.connect(lambda _: self.mark_pending())
        self.param_edits: dict[str, QLineEdit] = {}
        self.param_host = QWidget(self)
        self.param_form = QFormLayout(self.param_host)
        form.addRow("参数", self.param_host)
        layout.addLayout(form)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)

        row = QWidget(self)
        from PySide6.QtWidgets import QHBoxLayout
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        self.create_button = QPushButton("登记为新建…", row)
        self.apply_edit_button = QPushButton("按所选内容修改", row)
        self.remove_button = QPushButton("移除所选", row)
        for one in (self.create_button, self.apply_edit_button,
                    self.remove_button):
            row_layout.addWidget(one)
        layout.addWidget(row)

        # ── M020 首次接线（C419 第 2 项 / C421）：区域移动 ──────────────
        #
        # 口径：**地图实例与地点分开选**、**源区域与目标区域分开选**；
        # 实例一换就重取 `location_choices` 并**清掉不属于当前实例的选择**；
        # 区域只从 `region_ids` 取（**地点 ID 不写成区域**）；
        # 无执行处理器的方法按 `move_method_status` 给说明；
        # 取消不采用（`reject` 回滚到 `_opened`）。
        from PySide6.QtWidgets import QGroupBox
        self.move_group = QGroupBox("区域移动（Z.TRANSFER）", self)
        move_form = QFormLayout(self.move_group)
        self.map_box = QComboBox(self.move_group)
        move_form.addRow("地图实例", self.map_box)
        self.location_box = QComboBox(self.move_group)
        move_form.addRow("地点（只读参考）", self.location_box)
        self.member_box = QComboBox(self.move_group)
        self.member_box.setEditable(True)
        move_form.addRow("成员", self.member_box)
        self.source_box = QComboBox(self.move_group)
        move_form.addRow("源区域", self.source_box)
        self.target_box = QComboBox(self.move_group)
        move_form.addRow("目标区域", self.target_box)
        # C427 `QA-M020-LABEL01`：按钮登记的是**草稿**，真正执行在运行入口——
        # 原来写"执行移动…"，会让作者以为点一下就把牌挪走了。
        self.move_button = QPushButton("登记移动（草稿）", self.move_group)
        self.move_button.setToolTip(
            "把这条区域移动登记为草稿调用；采用并保存后，在运行入口执行")
        move_form.addRow("", self.move_button)
        self.move_hint = QLabel("", self.move_group)
        self.move_hint.setWordWrap(True)
        move_form.addRow("", self.move_hint)
        layout.addWidget(self.move_group)
        self.move_button.clicked.connect(self._do_move)
        self.map_box.currentIndexChanged.connect(self._on_map_changed)
        try:
            self._fill_spatial()
        except Exception as error:      # noqa: BLE001 - 模型不可用时只读关闭
            self.move_group.setEnabled(False)
            self.move_hint.setText(f"空间移动模型未就绪：{error}")



        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, self)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.create_button.clicked.connect(self._do_create)
        self.apply_edit_button.clicked.connect(self._do_update)
        self.remove_button.clicked.connect(self._do_remove)
        self.listbox.currentRowChanged.connect(self._load_row)
        self.operation_box.currentIndexChanged.connect(lambda _index: None)
        self.method_box.currentIndexChanged.connect(self._rebuild_params)
        self.id_edit.textEdited.connect(lambda _text: self.mark_pending())
        # C384 `QA-M024-INV-DIALOG-DRAFT01`：作者改**接收者**（可编辑框）与**方法**
        # 也是未应用输入，v1 只接了 ID 与参数，于是只改接收者再点取消时直接关窗、
        # 不提示放弃。这里把它们纳入草稿标记；加载已有记录时的程序化赋值走
        # `_loading` 开关，不算作者改动。
        self.receiver_box.editTextChanged.connect(
            lambda _text: self._note_author_edit())
        self.receiver_box.currentTextChanged.connect(
            lambda _text: self._note_author_edit())
        self.method_box.currentIndexChanged.connect(
            lambda _index: self._note_author_edit())
        # C422 `QA-M020-STATUSUI01`：方法选择一变就把运行端可执行性写进
        # **作者可见**的提示区。`T.MOVE`/`T.RELOCATE`/`Z.QUANTITY` 要看见
        # "没接处理器"的具体原因；`Z.TRANSFER` 保持可用不报错。
        self.method_box.currentIndexChanged.connect(self._say_method_status)

        # 初次填充是**程序化**的（`clear()` 也会发 currentTextChanged），
        # 用 `_loading` 关掉待处理标记，避免一打开对话框就"有未应用输入"。
        self._loading = True
        try:
            self._fill_receivers()
            self._fill_methods()
            self._refresh_list()
        finally:
            self._loading = False

    # ── 对外契约 ──────────────────────────────────────────────────────
    @property
    def project(self) -> dict:
        """**已接受**的候选工程；未接受时等于打开时那份。

        C384 `QA-M024-INV-DIALOG-ACCEPT01`：v1 只要点过「按所选内容修改」就把候选
        暴露出来（`apply()` 也立刻返回 True），而 `dialog.result()` 还是 0。
        派工要求"接受才交回候选"，所以暂存候选只在 Accepted 之后才从这里露出。
        """
        if self.result() == QDialog.DialogCode.Accepted:
            return self._candidate
        return self._opened

    @property
    def changed(self) -> bool:
        return bool(self._changed)

    def apply(self) -> bool:
        """是否有一份**已被接受**的候选可交回。"""
        return self.result() == QDialog.DialogCode.Accepted and bool(self._changed)

    def mark_pending(self) -> None:
        self._pending = True

    def _note_author_edit(self) -> None:
        """作者的接收者/方法改动记成待处理输入（程序化加载不算）。"""
        if self._loading:
            return
        self.mark_pending()

    def has_pending_input(self) -> bool:
        return bool(self._pending)

    def clear_pending(self) -> None:
        self._pending = False

    def reject(self) -> None:                        # noqa: N802 - Qt 接口
        if self._pending and not self._confirm_discard():
            return
        # 取消 = **保留打开时那份工程**：把候选丢掉、改动标记清掉
        self._candidate = md._deep_copy(dict(self._opened))
        self._changed = False
        self._pending = False
        super().reject()

    def accept(self) -> None:                        # noqa: N802 - Qt 接口
        """确认：暂存候选转为**可交回**的结果（C384 ACCEPT01）。

        C388 `QA-M024-INV-DIALOG-OK-DRAFT01`：还有**未应用**的输入时不能静默确认。
        v1 直接把 `_pending` 清掉再 `accept()`，于是"先暂存 face_up、再改成
        face_down 后直接点确定"会悄悄交回**旧**的 face_up，作者的改动消失。
        这里改成：有待应用输入就**留在对话框**、提示先点对应的新建/修改动作暂存；
        要放弃请走取消（已有放弃提示）。
        """
        if self._pending:
            self.hint.setText(
                "还有未应用的输入：先点「按所选内容修改」或「新建」把它暂存，"
                "再点确定；要放弃这些输入请点取消。")
            return
        super().accept()

    def _confirm_discard(self) -> bool:
        answer = QMessageBox.question(
            self, "放弃输入",
            "表单里有未应用的输入，确定放弃并关闭？",
            QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        return answer == QMessageBox.StandardButton.Discard

    # ── 选项 ──────────────────────────────────────────────────────────
    def _fill_receivers(self) -> None:
        current = self.receiver_box.currentText()
        self.receiver_box.clear()
        for one in receiver_choices(self._candidate):
            self.receiver_box.addItem(one)
        if self.modern:
            self.receiver_box.addItem("$flow")
            self.receiver_box.addItem("$match")
            for key, kind in ri._definition_kinds(self._candidate["document"]).items():
                if kind == "player":
                    self.receiver_box.addItem(key)
        if current:
            self.receiver_box.setCurrentText(current)

    def _fill_methods(self) -> None:
        self.method_box.clear()
        for one in ri.editable_methods(self._catalog, self._executable):
            identifier = one.get("methodId")
            if isinstance(identifier, str):
                if not self.modern:
                    from rules_v1.runtime.wiring import OPENING_METHODS
                    if identifier in OPENING_METHODS and identifier != "Z.QUANTITY":
                        continue
                if identifier == "T.DESTROY" and not (self.modern and self._candidate["document"]["schemaVersion"] == "0.2.12"):
                    continue
                self.method_box.addItem(identifier)
                self.method_box.setItemData(self.method_box.count() - 1,
                                            (one.get("presentation") or {}).get("label", identifier),
                                            Qt.ItemDataRole.ToolTipRole)
        self._rebuild_params()

    def _current_method(self) -> str:
        return self.method_box.currentText().strip()

    def _rebuild_params(self) -> None:
        while self.param_form.rowCount():
            self.param_form.removeRow(0)
        self.param_edits.clear()
        method = ri.find_method(self._catalog, self._current_method())
        if method is None:
            self.hint.setText("目录里没有这个方法。")
            return
        names = ri.author_params(method)
        action = self._current_method()
        if action in ("O.OWNER", "O.CONTROL") and self.modern:
            names = [key for key in names if key != "target"]
        if action in ("F.FINISH", "F.ENTER", "F.TRANSITION", "F.START_CHILD") and not self._loading:
            self.receiver_box.setCurrentText("$flow")
        if action == "Z.REMOVE" and self.modern:
            names = []
        if action in ("M.SEAT", "M.CREATE_Z", "M.CREATE_T") and not self._loading:
            self.receiver_box.setCurrentText("$match")
        kinds = {}
        for one in method.get("parameters") or []:
            if isinstance(one, Mapping) and one.get("name"):
                kinds[str(one["name"])] = str(one.get("type") or "")
        if not names:
            self.hint.setText((method.get("presentation") or {}).get("label", action) + " · 无需填写参数")
        else:
            label = (method.get("presentation") or {}).get("label", action)
            self.hint.setText({
                "M.SEAT": "安排席位 · 交换两人的位置时，请同时填写两人的新席位。",
                "P.PARTICIPATE": "改变参与状态 · 选择玩家，再填写其参与状态。",
                "O.OWNER": "改变归属 · 选择物件或区域，再指定新的所有者。",
                "O.CONTROL": "改变控制权 · 填写所有可控制该对象的玩家。",
                "F.START_CHILD": "进入子流程 · 子流程结束后，回到当前状态。",
                "F.TRANSITION": "切换状态 · 在事件结果的最后一步执行。",
                "F.ENTER": "进入状态 · 在事件结果的最后一步执行。",
            }.get(action, label))
        for name in names:
            edit = QLineEdit(self.param_host)
            hint = {"capacities": "留空沿用定义，例如 members=3", "regionId": "区域名称，或填写「暂不放入」",
                    "definitionId": "选择本局已有定义的名称", "childFlow": "子流程名称", "params": "选填，例如 难度=2，方向=东",
                    "stateId": "进入的状态", "targetState": "跳转到的状态",
                    "owner": "玩家名称，输入「清除」取消归属",
                    "controllers": "多名玩家用逗号分隔，输入「清除」收回控制",
                    "assignments": "每位玩家一个席位，例如 p1=东，p2=西",
                    "participation": "准备、进行中或离开",
                    "facing": "正面 face_up，背面 face_down",
                    "target": "目标区域名称", "kind": "余额 balance，库存 stock",
                    "spaceRef": "地图 / 地点，例如 boardA / port，输入「清除」解除映射",
                    "fieldPath": "属性名", "members": "多个物件用逗号分隔",
                    "order": "按新顺序填写，名称用逗号分隔",
                    "operation": "增加 add、减少 subtract、设置 set 或重置 reset"}
            edit.setPlaceholderText(hint.get(name, kinds.get(name, "")))
            edit.textEdited.connect(lambda _text: self.mark_pending())
            label = {"capacities": "容量", "regionId": "放入区域", "definitionId": "采用定义",
                     "childFlow": "子流程", "params": "子流程参数", "stateId": "进入状态",
                     "targetState": "跳转到", "assignments": "安排席位", "owner": "新所有者", "controllers": "控制者",
                     "participation": "参与状态", "target": "目标区域", "members": "物件",
                     "member": "物件", "facing": "朝向", "fieldPath": "属性", "value": "值",
                     "operation": "改动方式", "peerMembers": "交换物件", "peerRegion": "交换区域",
                     "spaceRef": "地图位置", "delta": "增减量", "order": "排列顺序"}
            self.param_form.addRow(label.get(name, name), edit)
            self.param_edits[name] = edit

    def _refresh_list(self) -> None:
        self.listbox.clear()
        for one in ri.read_invocations(self._candidate):
            parameters = ",".join(one.get("parameterNames") or []) or "—"
            item = QListWidgetItem(
                f"{one.get('invocationId')}  ← {one.get('receiverId')}"
                f" · {one.get('methodId')} 〔{parameters}〕")
            # C384 `QA-M024-INV-DIALOG-TARGET01`：稳定调用 ID 单独存进 UserRole，
            # 更新/移除只认这个身份，不再从可编辑的 ID 框或显示文本里猜。
            item.setData(Qt.ItemDataRole.UserRole,
                         str(one.get("invocationId") or ""))
            self.listbox.addItem(item)

    # ── 表单 ↔ 记录 ───────────────────────────────────────────────────
    def _load_row(self, row: int) -> None:
        records = ri.read_invocations(self._candidate)
        if row < 0 or row >= len(records):
            return
        record = records[row]
        # 程序化装载不算作者改动：用 `_loading` 关掉待处理标记（C384 DRAFT01）
        self._loading = True
        try:
            self.id_edit.setText(str(record.get("invocationId") or ""))
            self.receiver_box.setCurrentText(str(record.get("receiverId") or ""))
            method_id = str(record.get("methodId") or "")
            index = self.method_box.findText(method_id)
            if index >= 0:
                self.method_box.setCurrentIndex(index)
            self._rebuild_params()
            stored = ri.read_invocation(self._candidate,
                                        str(record.get("invocationId")))
            bindings = self._bindings_of(stored)
            for name, edit in self.param_edits.items():
                value = bindings.get(name, "")
                if isinstance(value, Mapping) and "$source" in value:
                    edit.setPlaceholderText("在「动作参数来源」中设置")
                    edit.setReadOnly(True)
                elif name == "regionId" and value is None:
                    edit.setText("暂不放入")
                elif name == "capacities" and isinstance(value, Mapping):
                    edit.setText("，".join(f"{k}={v}" for k, v in value.items()))
                elif name == "params" and isinstance(value, Mapping):
                    import json
                    edit.setText(json.dumps(value, ensure_ascii=False) if value else "")
                elif name == "assignments" and isinstance(value, Mapping):
                    edit.setText("，".join(f"{p}={seat}" for p, seat in value.items()))
                elif name == "participation":
                    edit.setText({"ready": "准备", "playing": "进行中", "left": "离开"}.get(value, str(value)))
                elif name == "target" and isinstance(value, Mapping) and "region" in value:
                    edit.setText(value["region"])
                elif name == "controllers" and value == []:
                    edit.setText("清除")
                elif name == "value" and isinstance(value, bool):
                    edit.setText("true" if value else "false")
                elif isinstance(value, (list, tuple)):
                    edit.setText(", ".join(str(one) for one in value))
                elif name == "spaceRef" and isinstance(value, Mapping):
                    edit.setText(f"{value['mapId']} / {value['locationId']}")
                elif value is None:
                    edit.setText("清除" if name in ("spaceRef", "owner") else "null")
                else:
                    edit.setText(str(value))
            # C450 `QA-M020-OWNER-READ01`：**已有归属要回显**。
            # 原来 `_select_event` 早已写好却没在这里接线，于是保存重开、
            # 点回这条记录时归属下拉仍停在「暂不归属」——磁盘上其实是有归属的。
            # 切到没有归属的记录时，`_select_event(None)` 会把上一条的选择清掉。
            self._select_event(stored.get("eventId")
                               if isinstance(stored, Mapping) else None)
        finally:
            self._loading = False

    @staticmethod
    def _bindings_of(record: Mapping[str, Any] | None) -> dict:
        """把记录的 `parameters`（对象或单键对象数组）读成扁平字典。"""
        if not isinstance(record, Mapping):
            return {}
        parameters = record.get("parameters")
        if isinstance(parameters, Mapping):
            return dict(parameters)
        if isinstance(parameters, list):
            flat: dict = {}
            for one in parameters:
                if isinstance(one, Mapping):
                    flat.update(one)
            return flat
        return {}

    def _collect_bindings(self) -> dict:
        method = ri.find_method(self._catalog, self._current_method())
        bindings: dict = {}
        if method is None:
            return bindings
        kinds = {}
        for one in method.get("parameters") or []:
            if isinstance(one, Mapping) and one.get("name"):
                kinds[str(one["name"])] = str(one.get("type") or "")
        for name in ri.author_params(method):
            edit = self.param_edits.get(name)
            if edit is None:
                continue
            text = edit.text().strip()
            if not text:
                continue
            kind = kinds.get(name, "")
            if name == "regionId" and self._current_method() == "M.CREATE_T":
                bindings[name] = None if text == "暂不放入" else text
            elif name == "capacities":
                pairs = [p.partition("=") for p in text.replace("，", ",").split(",")]
                values = {key.strip(): int(v.strip()) for key, _, v in pairs if key.strip() and v.strip().isdecimal()}
                bindings[name] = values if len(values) == len(pairs) else None
            elif name == "params" and self._current_method() == "F.START_CHILD":
                import json
                try:
                    values = json.loads(text)
                except ValueError:
                    records = [pair.partition("=") for pair in text.replace("，", ",").split(",")]
                    values = {key.strip(): int(v) if v.isdecimal() else v.strip()
                              for key, _, v in records if key.strip() and v.strip()}
                    if len(values) != len(records):
                        values = None
                bindings[name] = values
            elif name == "assignments":
                pairs = [part.partition("=") for part in text.replace("，", ",").split(",")]
                seats = {key.strip(): value.strip() for key, _, value in pairs}
                bindings[name] = seats if len(pairs) == len(seats) else {}
            elif name == "participation":
                bindings[name] = {"准备": "ready", "进行中": "playing", "离开": "left"}.get(text, text)
            elif name in ("owner", "controllers") and text == "清除":
                bindings[name] = None if name == "owner" else []
            elif name == "target" and self._current_method() in ("Z.TRANSFER", "Z.QUANTITY", "Z.STOCK"):
                bindings[name] = {"region": text}
            elif kind.startswith(("bounded_set", "list", "array<")):
                bindings[name] = [part.strip() for part in text.replace("，", ",").split(",")
                                  if part.strip()]
            elif kind == "locationRef|null":
                map_id, _, location_id = text.partition("/")
                bindings[name] = None if text in ("清除", "null") else {
                    "mapId": map_id.strip(), "locationId": location_id.strip()}
            elif kind == "typedValue" and self._current_method() == "H.WRITE":
                document = self._candidate["document"]
                template = ri._card_instances(document).get(self.receiver_box.currentText())
                definition = next((item for item in document.get("definitions", [])
                                   if item.get("id") == template), {})
                fields = (definition.get("body") or {}).get("cardAttributes") or {}
                field = fields.get(bindings.get("fieldPath"), {})
                if field.get("type") == "integer" and text.lstrip("-").isdecimal() and text.count("-") <= 1:
                    bindings[name] = int(text)
                elif field.get("type") == "bool" and text.lower() in ("true", "false"):
                    bindings[name] = text.lower() == "true"
                else:
                    bindings[name] = text
            elif kind in ("integer", "int"):
                try:
                    bindings[name] = int(text, 10)
                except ValueError:
                    bindings[name] = text
            else:
                bindings[name] = text
        return bindings

    # ── 三个动作 ──────────────────────────────────────────────────────
    def _adopt(self, result, message: str) -> bool:
        if not result.ok:
            self._last_error = "；".join(
                str(one) for one in result.diagnostics[:3])
            self.hint.setText("被拒：" + self._last_error)
            return False
        # 暂存候选：只在 accept() 之后才由 `project` 露出
        self._candidate = result.package
        self._changed = True
        # 内部刷新控件会触发接收者/方法信号；那是**程序化**回填，不是作者输入，
        # 不能把待处理标记又设回来（否则刚应用完再取消会莫名弹放弃提示）。
        self._loading = True
        try:
            self._refresh_list()
            self._fill_receivers()
        finally:
            self._loading = False
        self._pending = False
        self.hint.setText(message)
        return True
    # ── M020：区域移动（C419 第 2 项 / C421）────────────────────────
    def _fill_spatial(self) -> None:
        """填地图实例、区域、成员与**归属事件**；`rules_spatial` 只读引用。"""
        from . import rules_spatial as rs
        self.map_box.blockSignals(True)
        self.map_box.clear()
        for one in rs._map_instances(self._candidate):
            self.map_box.addItem(str(one), str(one))
        self.map_box.blockSignals(False)
        for box in (self.source_box, self.target_box):
            box.clear()
            for one in rs.region_ids(self._candidate):
                box.addItem(str(one), str(one))
        self._fill_members()
        self._fill_events()
        self._on_map_changed()

    def _project_events(self) -> list[dict]:
        """工程里的事件：`{id, flowId}`（按数组顺序）。"""
        document = self._candidate.get("document") or {}
        found: list[dict] = []
        for one in document.get("events") or []:
            if not isinstance(one, dict) or not one.get("id"):
                continue
            found.append({"id": str(one["id"]),
                          "flowId": one.get("flowId")})
        return found

    def _fill_events(self) -> None:
        """**归属事件**下拉：列出事件 ID 并显示所属流程。

        C443：新建 `Z.TRANSFER` 时要能选归属事件，把 `eventId` 与该事件的
        `flowId` 一起交给 `edit_move`——否则调用挂不进事件段。
        """
        previous = self.event_box.currentData()
        self.event_box.blockSignals(True)
        self.event_box.clear()
        # C450 `QA-M020-DEFER-HINT01`：这一项写清**可执行顺序**——
        # 原来只说"稍后在事件页加"，照做会得到一条缺 eventId 的调用，
        # 装配时 COMPILE-004 才报错。
        self.event_box.addItem(
            "（暂不归属——须先回本页补归属并重新登记，再去「事件…」入段）", "")
        for one in self._project_events():
            flow = one["flowId"]
            label = f"{one['id']}" + (f"（流程 {flow}）" if flow
                                      else "（未声明流程）")
            self.event_box.addItem(label, one["id"])
        index = self.event_box.findData(previous) if previous else 0
        self.event_box.setCurrentIndex(index if index >= 0 else 0)
        self.event_box.blockSignals(False)

    def current_event(self) -> str | None:
        """当前选中的归属事件（未选返回 `None`）。"""
        value = self.event_box.currentData()
        return str(value) if value else None

    def _flow_of(self, event_id: str | None) -> str | None:
        if not event_id:
            return None
        for one in self._project_events():
            if one["id"] == event_id:
                return one["flowId"] if one["flowId"] else None
        return None

    def _select_event(self, event_id: str | None) -> None:
        """把归属下拉切到指定事件；**没有归属时归零**（C450 `OWNER-READ01`）。

        原来只在 `findData` 命中时才设，没命中就原样留着——
        于是从"已绑定"切到"未绑定"时，上一条的归属会残留。
        """
        index = self.event_box.findData(event_id or "")
        self.event_box.blockSignals(True)
        try:
            self.event_box.setCurrentIndex(index if index >= 0 else 0)
        finally:
            self.event_box.blockSignals(False)

    def _fill_members(self) -> None:
        """成员取**当前实例**上的成员（实例切换后要重取）。"""
        self.member_box.clear()
        for one in self._members_on_current_map():
            self.member_box.addItem(str(one), str(one))

    def _members_on_current_map(self) -> list[str]:
        document = self._candidate.get("document") or {}
        placements = ((document.get("initialSetup") or {})
                      .get("placements") or [])
        return [str(one.get("member")) for one in placements
                if isinstance(one, dict) and one.get("member")]

    def _on_map_changed(self) -> None:
        """**实例一换就重取地点并清掉不属于当前实例的旧选择。**"""
        from . import rules_spatial as rs
        map_id = self.map_box.currentData()
        previous = self.location_box.currentData()
        self.location_box.clear()
        self._fill_members()
        if not map_id:
            return
        for one in rs.location_choices(self._candidate, str(map_id)):
            self.location_box.addItem(
                f"{one['locationId']}（{one['mapId']}）",
                f"{one['mapId']}/{one['locationId']}")
        if previous is not None:
            kept = [self.location_box.itemData(index)
                    for index in range(self.location_box.count())]
            if previous not in kept:
                self.location_box.setCurrentIndex(
                    0 if self.location_box.count() else -1)
                self._say_move(
                    f"已切换地图实例：原来的地点选择不属于 {map_id}，已清除。")

    def _do_move(self) -> bool:
        """确认后才采用；失败/取消都保留原工程。"""
        from . import rules_spatial as rs
        invocation_id = self.id_edit.text().strip()
        source = self.source_box.currentData()
        target = self.target_box.currentData()
        member = self.member_box.currentText().strip()
        if not invocation_id:
            self._say_move("先填调用 ID（这条移动挂在哪条调用上）", error=True)
            return False
        if not member:
            self._say_move("先选成员", error=True)
            return False
        if source and target and source == target:
            self._say_move("源区域与目标区域不能是同一个", error=True)
            return False

        # C443：把选中的**归属事件**与该事件的 `flowId` 一起交给模型。
        # 若作者没选，但这是一条**已有**调用，沿用它的原归属（不悄悄丢）。
        parameters: dict = {"source": str(source or "")}
        chosen = self.current_event()
        existing = self._existing_invocation(invocation_id)
        if chosen:
            parameters["eventId"] = chosen
            flow = self._flow_of(chosen)
            if flow:
                parameters["flowId"] = flow
        elif isinstance(existing, dict) and existing.get("eventId"):
            parameters["eventId"] = str(existing["eventId"])
            if existing.get("flowId"):
                parameters["flowId"] = str(existing["flowId"])

        result = rs.edit_move(
            self._candidate, invocation_id, "Z.TRANSFER", member,
            str(target or ""), parameters)
        if not result.ok:
            # C422 `QA-M020-DIAG01`：`diagnostics` 里可能是 **Diagnostic 对象**
            # 也可能是普通 dict。修前直接 `detail.get("message")`，遇到
            # Diagnostic 就抛 `AttributeError`（`.get` 不存在），把"在用保护"的
            # 拒绝变成崩溃。这里先分辨 Mapping 与对象，后者保留**字段路径与消息**。
            detail = result.diagnostics[0] if result.diagnostics else None
            self._say_move("被拒：" + _diagnostic_text(detail), error=True)
            return False
        # 老路径：模型已按 parameters 写好的，`_carry_event_binding` 只补它没带的
        bound = parameters.get("eventId") or (
            self._carry_event_binding(result, invocation_id) and
            self.current_event())
        adopted = self._adopt(
            result, f"已登记区域移动 {invocation_id}（草稿）")
        if adopted:
            if bound:
                event = parameters.get("eventId") or self._event_of_new(
                    result, invocation_id)
                note = (f"；归属事件 {event}。接下来去「事件…」页把它加入"
                        f"支付段或结果段，否则它不会被执行。")
            else:
                note = ("；注意：这条调用还没有绑定事件。**可执行顺序**是："
                        "先在本页选「归属事件」并重新点「登记移动」，"
                        "再去「事件…」页把它加入支付段或结果段；"
                        "顺序反了会在装配时报 COMPILE-004（调用缺事件归属）")
            self._say_move(f"已把 {member} 从 {source} 移到 {target}"
                           f"（草稿，保存才落盘）{note}")
        return adopted

    def _existing_invocation(self, invocation_id: str) -> dict | None:
        for one in (self._candidate.get("document") or {}).get(
                "invocations") or []:
            if isinstance(one, dict) and one.get("id") == invocation_id:
                return one
        return None

    def _event_of_new(self, result, invocation_id: str) -> str | None:
        for one in (result.package.get("document") or {}).get(
                "invocations") or []:
            if isinstance(one, dict) and one.get("id") == invocation_id:
                return one.get("eventId")
        return None

    def _carry_event_binding(self, result, invocation_id: str) -> bool:
        """把已有调用的 `eventId`/`flowId` 带到新记录上；返回是否已绑定。"""
        for one in (self._candidate.get("document") or {}).get(
                "invocations") or []:
            if not isinstance(one, dict) or one.get("id") != invocation_id:
                continue
            event_id = one.get("eventId")
            if not event_id:
                continue
            for target in (result.package.get("document") or {}).get(
                    "invocations") or []:
                if isinstance(target, dict) and target.get("id") == invocation_id:
                    target["eventId"] = event_id
                    if one.get("flowId"):
                        target["flowId"] = one["flowId"]
                    return True
        return False

    def move_method_reason(self, method_id: str) -> str:
        """某区域方法的可用状态与原因（不可执行时**给说明**）。"""
        from . import rules_spatial as rs
        for one in rs.move_method_status(self._candidate):
            if one["methodId"] == method_id:
                return one["reason"] or "运行端已接入"
        return f"{method_id} 不是区域方法"

    def _say_method_status(self, _index: int = -1) -> None:
        """C422 `QA-M020-STATUSUI01`：把所选方法的可执行状态写进可见提示区。

        - `ok`：清掉旧提示（不报错），`Z.TRANSFER` 就是这一类；
        - `not_executable`：显示**具体原因**（没接运行处理器）；
        - 不在移动方法清单里：清空提示，不误报。
        """
        from . import rules_spatial as rs
        method_id = self.method_box.currentText().strip()
        if not method_id:
            self._clear_move_hint()
            return
        if method_id == "T.DESTROY":
            self._clear_move_hint()
            self.move_hint.setText("选择开局时登记的卡牌。销毁后，附在这张牌上的标记也会结束。")
            return
        status = next((one for one in rs.move_method_status(self._candidate)
                       if one["methodId"] == method_id), None)
        if status is None:
            self._clear_move_hint()
            return
        if status.get("status") == "ok":
            if method_id in ("T.MOVE", "T.RELOCATE"):
                self.move_hint.setText("请在「地图与走棋」选择棋子与路线。")
                return
            self._clear_move_hint()
            return
        self._say_move(
            f"{method_id} 不可执行：{status.get('reason') or '运行端没接执行处理器'}",
            error=True)

    def _clear_move_hint(self) -> None:
        """清掉**旧**提示，避免上一次的方法说明留在界面上。"""
        self.move_hint.setText("")
        self.move_hint.setStyleSheet("")

    def _say_move(self, message: str, error: bool = False) -> None:
        self.move_hint.setText(message)
        self.move_hint.setStyleSheet(
            "color:#b00020;" if error else "color:#1a6b1a;")

    def _do_create(self) -> None:
        invocation_id = self.id_edit.text().strip()
        if not invocation_id:
            self.hint.setText("调用 ID 必填。")
            return
        self._adopt(
            ri.edit_invocation(
                self._candidate, invocation_id,
                self.receiver_box.currentText().strip(),
                self._current_method(), self._collect_bindings(),
                operation="create", event_id=self.current_event(), catalog=self._catalog,
                executable=self._executable),
            f"已登记调用 {invocation_id}（尚未交回）")

    def _selected_invocation_id(self) -> str:
        """**选中行**的稳定调用 ID；没有选中时返回空串。

        C384 `QA-M024-INV-DIALOG-TARGET01`：更新/移除必须作用于**选中的那一条**。
        v1 从 `id_edit` 取目标，于是"选中 A、把 ID 框改成 B、点移除"会把没被选中的
        B 删掉。ID 框只用于**新建**。
        """
        item = self.listbox.currentItem()
        if item is None:
            return ""
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, str) and data:
            return data
        return item.text().split("（")[0].strip()

    def _target_or_complain(self, action: str) -> str:
        """更新/移除的公共取目标逻辑；ID 框与选中行冲突时明确拒绝。"""
        selected = self._selected_invocation_id()
        if not selected:
            self.hint.setText("先在列表里选一条调用。")
            return ""
        typed = self.id_edit.text().strip()
        if typed and typed != selected:
            self.hint.setText(
                f"「调用 ID」框里是 {typed}，但列表选中的是 {selected}；"
                f"{action}只作用于选中的那一条。要改 ID 请用新建，或先把框改回 {selected}。")
            return ""
        return selected

    def _do_update(self) -> None:
        invocation_id = self._target_or_complain("修改")
        if not invocation_id:
            return
        current = self._bindings_of(ri.read_invocation(self._candidate, invocation_id))
        if any(isinstance(value, Mapping) and "$source" in value for value in current.values()):
            self.hint.setText("请先在「动作参数来源」改回固定值，再修改这条调用。")
            return
        self._adopt(
            ri.edit_invocation(
                self._candidate, invocation_id,
                self.receiver_box.currentText().strip(),
                self._current_method(), self._collect_bindings(),
                operation="update", event_id=self.current_event(), catalog=self._catalog,
                executable=self._executable),
            f"已修改调用 {invocation_id}（尚未交回）")

    def _do_remove(self) -> None:
        invocation_id = self._target_or_complain("移除")
        if not invocation_id:
            return
        self._adopt(
            ri.edit_invocation(self._candidate, invocation_id, "", "",
                               operation="remove"),
            f"已移除调用 {invocation_id}（尚未交回）")
