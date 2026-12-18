"""M028 结果展示页（M028-UI-C442）。

C442：「在 `rules_result_dialog.py` 建 `RulesResultDialog(project, parent=None)`，
通过 `read_result_view` 回显 `compareResult` 配置。界面列出字段，可添加、移除、
排序并修改可见人。`score` 的来源从 `declared_scoring_regions` 选，玩家从
`declared_player_ids` 选。应用与清除调 `edit_result`，预览调 `project_result_view`。
身份使用**公共**、**显式作者**、**已声明玩家**。等待态显示等待结算，
有已提交的终局结果才显示数值。写出的是**作者配置**。配置冲突或无可选来源时
展示模型诊断，并保留编辑草稿。」

要点：

- 三列结构：**字段顺序**（上移/下移/添加/移除）、**来源**（`exit`/
  `sourceEventId`/`lifecycle`/`score`）、**可见人**（`public` 或已声明玩家）；
- `score` 必须选一个**已声明的计分区域**；
- 预览用 `project_result_view`：作者身份看**全部**行；玩家身份看
  `public` + 本人；**默认只看公共**；
- **等待态**：没有已提交的终局结果时显示「等待结算」，**不编造数值**；
- 写出的是**作者配置**（`resultViews`），不是运行结果。
"""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QGroupBox, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from . import material_document as md
from . import rules_result as rr

__all__ = ["RulesResultDialog"]

PUBLIC = rr.PUBLIC
AUTHOR = "（作者视角：看全部）"
WAITING = "等待结算：还没有已提交的终局结果，暂不显示数值。"
#: C445：**已结算**但没有本视角可见字段时显示这一句，与 `WAITING` 区分开。
SETTLED_NO_FIELDS = "已结算，本视角没有可见字段。"


class RulesResultDialog(QDialog):
    """比点结果展示配置页。"""

    def __init__(self, project: Mapping[str, Any],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("结果展示")
        self.resize(780, 560)
        self._opened = md._deep_copy(dict(project))
        self._candidate = md._deep_copy(dict(project))
        self._changed = False
        self._adopted = False
        self._pending = False
        self._loading = False
        self._result = None
        self._build_ui()
        self._refresh()

    # ── 对外契约 ────────────────────────────────────────────────────────
    @property
    def project(self) -> dict:
        return self._candidate if self._adopted else self._opened

    @property
    def changed(self) -> bool:
        return bool(self._changed)

    def apply(self) -> bool:
        return bool(self._adopted and self._changed)

    def mark_pending(self) -> None:
        self._pending = True

    def has_pending_input(self) -> bool:
        return bool(self._pending)

    def clear_pending(self) -> None:
        self._pending = False

    def accept(self) -> None:            # noqa: N802 - Qt 接口
        if self._changed:
            self._adopted = True
        super().accept()

    def reject(self) -> None:            # noqa: N802 - Qt 接口
        self._candidate = md._deep_copy(dict(self._opened))
        self._changed = False
        self._adopted = False
        self._pending = False
        super().reject()

    # ── 界面 ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "字段顺序即显示顺序；「0 分」也会占一行。写出的是作者配置，"
            "不是运行结果。"))

        fields_group = QGroupBox("字段（自上而下即显示顺序）", self)
        fields_layout = QVBoxLayout(fields_group)
        self.field_list = QListWidget(fields_group)
        fields_layout.addWidget(self.field_list, 1)
        row = QHBoxLayout()
        self.add_button = QPushButton("添加字段")
        self.remove_button = QPushButton("移除")
        self.up_button = QPushButton("上移")
        self.down_button = QPushButton("下移")
        for one in (self.add_button, self.remove_button, self.up_button,
                    self.down_button):
            row.addWidget(one)
        row.addStretch(1)
        fields_layout.addLayout(row)

        edit_row = QHBoxLayout()
        edit_row.addWidget(QLabel("来源"))
        self.source_box = QComboBox(fields_group)
        for one in rr.RESULT_SOURCES:
            self.source_box.addItem(one, one)
        edit_row.addWidget(self.source_box)
        edit_row.addWidget(QLabel("计分区域"))
        self.region_box = QComboBox(fields_group)
        edit_row.addWidget(self.region_box)
        edit_row.addWidget(QLabel("可见人"))
        self.viewer_box = QComboBox(fields_group)
        edit_row.addWidget(self.viewer_box)
        self.set_field_button = QPushButton("改这一行")
        edit_row.addWidget(self.set_field_button)
        edit_row.addStretch(1)
        fields_layout.addLayout(edit_row)
        layout.addWidget(fields_group, 2)

        preview_group = QGroupBox("预览（作者身份写出配置，预览按身份投影）", self)
        preview_layout = QVBoxLayout(preview_group)
        prow = QHBoxLayout()
        prow.addWidget(QLabel("以谁的身份预览"))
        self.actor_box = QComboBox(preview_group)
        prow.addWidget(self.actor_box, 1)
        self.preview_button = QPushButton("刷新预览")
        prow.addWidget(self.preview_button)
        prow.addStretch(1)
        preview_layout.addLayout(prow)
        self.preview_list = QListWidget(preview_group)
        preview_layout.addWidget(self.preview_list, 1)
        layout.addWidget(preview_group, 1)

        actions = QHBoxLayout()
        self.commit_button = QPushButton("应用（只改草稿）")
        self.clear_button = QPushButton("清除配置")
        actions.addWidget(self.commit_button)
        actions.addWidget(self.clear_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)

        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, self)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

        self.field_list.itemSelectionChanged.connect(self._load_field)
        self.add_button.clicked.connect(self.add_field)
        self.remove_button.clicked.connect(self.remove_field)
        self.up_button.clicked.connect(lambda: self.move_field(-1))
        self.down_button.clicked.connect(lambda: self.move_field(1))
        self.set_field_button.clicked.connect(self.apply_field_change)
        self.commit_button.clicked.connect(self.apply_draft)
        self.clear_button.clicked.connect(self.clear_config)
        self.preview_button.clicked.connect(self.refresh_preview)
        self.actor_box.currentIndexChanged.connect(
            lambda _index: self.refresh_preview())
        # C445 `QA-M028-UI` 区域选择：来源一变就同步区域下拉的可用状态，
        # 与 `_load_field` **共用**同一个 `_sync_region_state`。
        self.source_box.currentIndexChanged.connect(
            lambda _index: self._sync_region_state())

    # ── 刷新 ────────────────────────────────────────────────────────────
    def _refresh(self, select_row: int | None = None) -> None:
        self._loading = True
        try:
            view = rr.read_result_view(self._candidate)
            self.field_list.clear()
            for one in view["fields"]:
                self.field_list.addItem(self._describe(one))
            if select_row is not None and 0 <= select_row < \
                    self.field_list.count():
                self.field_list.setCurrentRow(select_row)
            elif self.field_list.count():
                self.field_list.setCurrentRow(0)
            # 来源 / 区域 / 可见人候选
            self.region_box.clear()
            for one in rr.declared_scoring_regions(self._candidate):
                self.region_box.addItem(one, one)
            self.viewer_box.clear()
            self.viewer_box.addItem(PUBLIC, PUBLIC)
            for one in rr.declared_player_ids(self._candidate):
                self.viewer_box.addItem(one, one)
            # 预览身份：作者 + 公共 + 已声明玩家
            self.actor_box.clear()
            self.actor_box.addItem(AUTHOR, AUTHOR)
            self.actor_box.addItem(PUBLIC, PUBLIC)
            for one in rr.declared_player_ids(self._candidate):
                self.actor_box.addItem(one, one)
            if view["conflict"]:
                self._say("工程配置有问题：" + str(view["conflict"]), error=True)
        finally:
            self._loading = False
        self._load_field()
        self.refresh_preview()

    @staticmethod
    def _describe(field: Mapping[str, Any]) -> str:
        source = field.get("source")
        region = field.get("regionId")
        text = f"{source}"
        if region:
            text += f"（{region}）"
        text += f" → 可见：{field.get('visibleTo')}"
        return text

    def _sync_region_state(self) -> None:
        """按当前 `source_box` 的取值决定区域下拉是否可用。

        C445：只有 `score` 用得到区域。`_load_field` 与本函数**共用**这条规则，
        所以"作者直接把来源从 exit 改成 score"时区域也立即可选，
        切回其它来源时立即禁用——原来只在载入字段时设置一次，
        作者改来源后状态跟不上。
        """
        if getattr(self, "_loading", False):
            return
        source = self.source_box.currentData()
        self.region_box.setEnabled(source == "score")

    def _load_field(self) -> None:
        if self._loading:
            return
        row = self.field_list.currentRow()
        fields = rr.read_result_view(self._candidate)["fields"]
        if row < 0 or row >= len(fields):
            return
        field = fields[row]
        self._loading = True
        try:
            index = self.source_box.findData(field.get("source"))
            if index >= 0:
                self.source_box.setCurrentIndex(index)
            index = self.region_box.findData(field.get("regionId") or "")
            if index >= 0:
                self.region_box.setCurrentIndex(index)
            index = self.viewer_box.findData(field.get("visibleTo") or "")
            if index >= 0:
                self.viewer_box.setCurrentIndex(index)
            # 只有 score 才用得到区域（与 `_sync_region_state` 同一规则）
            self.region_box.setEnabled(field.get("source") == "score")
        finally:
            self._loading = False
        self._sync_region_state()

    # ── 字段编辑（都只改**草稿**）──────────────────────────────────────
    def _fields(self) -> list[dict]:
        return [dict(one) for one in
                rr.read_result_view(self._candidate)["fields"]]

    def _commit_fields(self, fields: list[dict]) -> bool:
        """把整份字段列表写进草稿（顺序就是显示顺序）。"""
        result = rr.edit_result(self._candidate, "apply",
                                display={"fields": fields})
        if not result.ok:
            detail = result.diagnostics[0] if result.diagnostics else {}
            self._say("被拒：" + str(detail.get("message") or detail),
                      error=True)
            return False
        self._candidate = result.package
        self._changed = True
        self._pending = False
        return True

    def add_field(self) -> bool:
        source = self.source_box.currentData() or "exit"
        field: dict = {"source": source,
                       "visibleTo": self.viewer_box.currentData() or PUBLIC}
        if source == "score":
            region = self.region_box.currentData()
            if not region:
                self._say("source=score 必须有一个已声明的计分区域", error=True)
                return False
            field["regionId"] = region
        fields = self._fields() + [field]
        if not self._commit_fields(fields):
            return False
        self._refresh(len(fields) - 1)
        self._say("已添加一个字段（草稿）")
        return True

    def remove_field(self) -> bool:
        row = self.field_list.currentRow()
        fields = self._fields()
        if row < 0 or row >= len(fields):
            self._say("先选中一个字段", error=True)
            return False
        if len(fields) - 1 == 0:
            self._say("至少要留一个字段；要全去掉请点「清除配置」", error=True)
            return False
        fields.pop(row)
        if not self._commit_fields(fields):
            return False
        self._refresh(min(row, len(fields) - 1))
        self._say("已移除该字段（草稿）")
        return True

    def move_field(self, delta: int) -> bool:
        row = self.field_list.currentRow()
        fields = self._fields()
        if row < 0 or row >= len(fields):
            self._say("先选中一个字段", error=True)
            return False
        target = row + delta
        if target < 0 or target >= len(fields):
            self._say("已经到边界")
            return False
        fields.insert(target, fields.pop(row))
        if not self._commit_fields(fields):
            return False
        self._refresh(target)
        self._say("已调整字段顺序（草稿）")
        return True

    def apply_field_change(self) -> bool:
        row = self.field_list.currentRow()
        fields = self._fields()
        if row < 0 or row >= len(fields):
            self._say("先选中一个字段", error=True)
            return False
        source = self.source_box.currentData()
        field: dict = {"source": source,
                       "visibleTo": self.viewer_box.currentData() or PUBLIC}
        if source == "score":
            region = self.region_box.currentData()
            if not region:
                self._say("source=score 必须有一个已声明的计分区域", error=True)
                return False
            field["regionId"] = region
        fields[row] = field
        if not self._commit_fields(fields):
            return False
        self._refresh(row)
        self._say("已改这一行（草稿）")
        return True

    def clear_config(self) -> bool:
        result = rr.edit_result(self._candidate, "remove")
        if not result.ok:
            detail = result.diagnostics[0] if result.diagnostics else {}
            self._say("被拒：" + str(detail.get("message") or detail),
                      error=True)
            return False
        self._candidate = result.package
        self._changed = True
        self._pending = False
        self._refresh()
        self._say("已清除展示配置（草稿）；要重新配置请添加字段")
        return True

    def apply_draft(self) -> bool:
        """「应用」= 把当前字段列表落进草稿（幂等）。"""
        fields = self._fields()
        if not fields:
            self._say("还没有字段；先添加一个，或保持清除状态直接确定", error=True)
            return False
        if not self._commit_fields(fields):
            return False
        self._refresh(self.field_list.currentRow())
        self._say("已应用当前字段列表（草稿）")
        return True

    # ── 预览 ────────────────────────────────────────────────────────────
    def set_result(self, result: Mapping[str, Any] | None) -> None:
        """给预览一个**已提交的终局结果**；`None` 回到等待态。

        C442：「等待态显示等待结算，**有已提交的终局结果才显示数值**」。
        本页自己不产生结果，只把外部给的那份交给模型投影。
        """
        self._result = md._deep_copy(dict(result)) if isinstance(
            result, Mapping) else None
        self.refresh_preview()

    def _identity(self) -> Any:
        """把下拉的取值翻成模型要的身份。

        契约（`project_result_view`，C438 `QA-M028-PROJECTION01`）：

        - `None` → **只看公共**（不是全部！）
        - `{"kind": "author"}` → 全部，另加仅作者可见的 `sourceEventId` 行
        - `{"kind": "player", "playerId": …}` → 公共 + 本人
        """
        actor = self.actor_box.currentData()
        if actor == AUTHOR:
            return {"kind": "author"}
        if actor == PUBLIC:
            return None
        if isinstance(actor, str) and actor:
            return {"kind": "player", "playerId": actor}
        return {"kind": "author"}

    def refresh_preview(self) -> None:
        """按所选身份**投影**；**等待态如实显示**，不编造数值。"""
        self.preview_list.clear()
        projection = rr.project_result_view(self._candidate, self._identity(),
                                              result=self._result)
        if not projection.get("settled"):
            # 未结算：模型给 `rows: []`，页面照实说「等待结算」
            self.preview_list.addItem(WAITING)
            return
        rows = projection.get("rows") or []
        if not rows:
            # C445 `QA-M028-UI-EMPTY01`：**已结算**但本视角没有可见字段，
            # 与"还没结算、在等"是两件事——原来两处都写 WAITING，
            # 作者会以为结果还没出来。
            self.preview_list.addItem(SETTLED_NO_FIELDS)
            return
        for one in rows:
            source = one.get("source")
            region = one.get("regionId")
            label = f"{source}" + (f"（{region}）" if region else "")
            value = one.get("value")
            # **零是值**：`0` 要显示成 `0`，不能当缺省吞掉
            shown = "—" if value is None else value
            self.preview_list.addItem(f"{label} → {shown}")

    def preview_projection(self) -> dict:
        """当前预览身份下的完整投影（供测试断言）。"""
        return rr.project_result_view(self._candidate, self._identity(),
                                          result=self._result)

    def preview_rows(self) -> list[dict]:
        """当前预览身份下的行（等待态为空列表）。"""
        return list(self.preview_projection().get("rows") or [])

    def set_actor(self, actor: str) -> None:
        index = self.actor_box.findData(actor)
        if index >= 0:
            self.actor_box.setCurrentIndex(index)

    def _say(self, message: str, error: bool = False) -> None:
        self.hint.setText(message)
        self.hint.setStyleSheet(
            "color:#b00020;" if error else "color:#1a6b1a;")
