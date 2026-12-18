"""M026 事件页（M026-DIALOG-C425）。

C425：「新建 `rules_event_dialog.py` 和测试。`RulesEventDialog(project, parent=None)`
用**工程副本**，`project()` 返回**已采用**工程，`changed()` 表示已采用变化。
按 `read_events` 列出事件，选中按**稳定 ID**。新建、改名、删除调用
`rules_event.edit_event(...)`，参数按现有操作分支构造。提供查询和出口选择、
复制及清除条件，**支付和结果各自选择已有调用 ID，支持添加、移除、上移、下移并保留重复**。
失败显示模型诊断并**保留草稿**，采用后返回候选，取消保原件。」

要点：

- 声明、资格条件和方法段的修改由 `rules_event` 校验。
- 支付和结果段以有序 ID 列表交给模型，保留重复调用。
- `condition.graph` 是资格条件；`control.transition` 是事件的末尾状态。
- 样例预览按选中事件的真实资格条件求值，不创建会话。
"""
from __future__ import annotations

import json
from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from . import material_document as md
from . import rules_event as re_
from .rules_query_dialog import edit_expression_node, edit_fields

__all__ = ["RulesEventDialog"]


class RulesEventDialog(QDialog):
    """事件页：事件列表 + 条件 + 支付/结果两段顺序编排。"""

    def __init__(self, project: Mapping[str, Any],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("事件与段编排")
        self.resize(820, 620)
        self._opened = md._deep_copy(dict(project))
        self._candidate = md._deep_copy(dict(project))
        self._changed = False
        self._adopted = False
        self._pending = False
        self._draft: dict[str, list[str]] = {"payment": [], "result": []}
        self._preview_values = {}
        self._build_ui()
        self._refresh()

    # ── 对外契约 ────────────────────────────────────────────────────────
    @property
    def project(self) -> dict:
        """**已采用**的工程；未采用时等于打开时那份。"""
        return self._candidate if self._adopted else self._opened

    @property
    def changed(self) -> bool:
        """**已采用**状态：与 `apply()` 同一口径（C430 `QA-M026-CHANGED01`）。

        v1 直接返回内部 `_changed`（"候选被改过"），但候选在**确定之前不对外生效**，
        于是调用方在作者还没点时就读到 `changed=True`，与 `apply()` 矛盾。
        内部 `_changed` 仍保留给 `accept()` 判断要不要露候选。
        """
        return bool(self._adopted and self._changed)

    def apply(self) -> bool:
        return bool(self._adopted and self._changed)

    def mark_pending(self) -> None:
        self._pending = True

    def has_pending_input(self) -> bool:
        return bool(self._pending)

    def clear_pending(self) -> None:
        self._pending = False

    def accept(self) -> None:            # noqa: N802 - Qt 接口
        # C428 `QA-M026-SEGMENTUI01`：**有未写内容时，提交成功才关闭**。
        # 控件里有待写段就先 `commit_segments`；失败就地显示原因、不关闭，
        # 免得"确定"把作者的输入静默丢掉。
        if self.has_pending_input():
            if not self.commit_segments():
                return
            self.clear_pending()
        # 已采用过才把候选露出去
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
            "事件按稳定 ID 列出。支付段与结果段的顺序就是执行顺序；"
            "两段各自从已有调用里挑。"))

        body = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("事件"))
        self.event_list = QListWidget(self)
        left.addWidget(self.event_list, 1)
        bar = QHBoxLayout()
        self.add_button = QPushButton("新建…")
        self.rename_button = QPushButton("改名…")
        self.edit_definition_button = QPushButton("编辑声明…")
        self.remove_button = QPushButton("删除")
        for one in (self.add_button, self.rename_button, self.remove_button):
            bar.addWidget(one)
        bar.addStretch(1)
        left.addLayout(bar)
        left.addWidget(self.edit_definition_button)
        body.addLayout(left, 1)

        right = QVBoxLayout()
        right.addWidget(QLabel(
            "资格条件（condition.graph；末尾目标 control.transition 不在本区）"))
        self.condition_box = QComboBox(self)
        right.addWidget(self.condition_box)
        cond_bar = QHBoxLayout()
        self.copy_condition_button = QPushButton("从查询或牌型出口复制…")
        self.clear_condition_button = QPushButton("清除条件")
        cond_bar.addWidget(self.copy_condition_button)
        cond_bar.addWidget(self.clear_condition_button)
        cond_bar.addStretch(1)
        right.addLayout(cond_bar)

        self.condition_node = QComboBox(self)
        self.condition_node.setAccessibleName("资格条件节点")
        self.edit_condition_button = QPushButton("编辑节点…")
        self.preview_condition_button = QPushButton("预览资格样例…")
        self.clear_preview_button = QPushButton("清除预览")
        condition_actions = QHBoxLayout()
        for widget in (self.condition_node, self.edit_condition_button,
                       self.preview_condition_button, self.clear_preview_button):
            condition_actions.addWidget(widget)
        right.addLayout(condition_actions)
        self.condition_preview = QLabel()
        self.condition_preview.setWordWrap(True)
        right.addWidget(self.condition_preview)

        for key, label in (("payment", "支付段"), ("result", "结果段")):
            right.addWidget(QLabel(f"{label}（顺序即执行顺序）"))
            box = QListWidget(self)
            box.setProperty("segment", key)
            setattr(self, f"{key}_list", box)
            right.addWidget(box, 1)
            row = QHBoxLayout()
            pick = QComboBox(self)
            pick.setProperty("segment", key)
            setattr(self, f"{key}_pick", pick)
            row.addWidget(pick, 1)
            for text, handler in (
                    ("添加", lambda _=False, k=key: self.add_invocation(k)),
                    ("移除", lambda _=False, k=key: self.remove_invocation(k)),
                    ("上移", lambda _=False, k=key: self.move_invocation(k, -1)),
                    ("下移", lambda _=False, k=key: self.move_invocation(k, 1))):
                button = QPushButton(text)
                button.clicked.connect(handler)
                row.addWidget(button)
            right.addLayout(row)
        body.addLayout(right, 2)
        layout.addLayout(body, 1)

        self.hint = QLabel("")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.event_list.itemSelectionChanged.connect(self._load_event)
        self.add_button.clicked.connect(self.create_event)
        self.rename_button.clicked.connect(self.rename_event)
        self.remove_button.clicked.connect(self.remove_event)
        self.copy_condition_button.clicked.connect(self.copy_condition)
        self.clear_condition_button.clicked.connect(self.clear_condition)
        self.edit_definition_button.clicked.connect(self.edit_definition)
        self.edit_condition_button.clicked.connect(self.edit_condition_node)
        self.preview_condition_button.clicked.connect(self.preview_condition)
        self.clear_preview_button.clicked.connect(self.condition_preview.clear)

    # ── 刷新 ────────────────────────────────────────────────────────────
    def _refresh(self, select: str | None = None) -> None:
        self.event_list.blockSignals(True)
        self.event_list.clear()
        for one in re_.read_events(self._candidate):
            item = QListWidgetItem(
                f"{one['eventId']}｜{one['flowId']}/{one['state']}"
                f"｜出口 {one['condition'] or '（无）'}"
                f"｜支付 {len(one['payment'])} 结果 {len(one['result'])}")
            item.setData(Qt.ItemDataRole.UserRole, one["eventId"])
            self.event_list.addItem(item)
        self.event_list.blockSignals(False)
        if select is not None:
            self.select_event(select)
        elif self.event_list.count():
            self.event_list.setCurrentRow(0)
        self._load_event()

    def select_event(self, event_id: str) -> bool:
        for row in range(self.event_list.count()):
            item = self.event_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == event_id:
                self.event_list.setCurrentRow(row)
                return True
        return False

    def current_event(self) -> str | None:
        item = self.event_list.currentItem()
        return None if item is None else (
            item.data(Qt.ItemDataRole.UserRole) or None)

    def _current_row(self) -> dict | None:
        wanted = self.current_event()
        for one in re_.read_events(self._candidate):
            if one["eventId"] == wanted:
                return one
        return None

    def _fill_invocations(self) -> None:
        ids = [str(one.get("id"))
               for one in (self._candidate.get("document") or {}).get(
                   "invocations") or []
               if isinstance(one, dict) and one.get("id") and "expansionBinding" not in one]
        for key in ("payment", "result"):
            box = getattr(self, f"{key}_pick")
            box.clear()
            for one in ids:
                box.addItem(one, one)

    def _load_event(self) -> None:
        """选中事件 → 回填条件与两段（**草稿**从这里起）。"""
        self._fill_invocations()
        row = self._current_row()
        self.condition_box.clear()
        self.condition_node.clear()
        self.condition_preview.clear()
        current = (row or {}).get("condition")
        nodes = current.get("nodes", []) if isinstance(current, dict) else []
        for node in nodes:
            if not isinstance(node, Mapping):
                continue
            identity, kind = node.get("id"), node.get("kind")
            if isinstance(identity, str) and kind in ("constant", "read", "tool"):
                self.condition_node.addItem(f"{identity} · {kind}", identity)
        self.edit_condition_button.setEnabled(self.condition_node.count() > 0)
        self.preview_condition_button.setEnabled(bool(nodes))
        self.edit_definition_button.setEnabled(row is not None)
        if row is None:
            self._draft = {"payment": [], "result": []}
            for key in ("payment", "result"):
                getattr(self, f"{key}_list").clear()
            return
        # 条件候选：其它事件已采用的**条件图**，显示摘要、携带原文
        seen: list[tuple[str, dict]] = []
        for one in re_.read_events(self._candidate):
            graph = one["condition"]
            if not isinstance(graph, dict):
                continue
            label = self._graph_label(graph)
            if all(label != other[0] for other in seen):
                seen.append((label, graph))
        for label, graph in seen:
            self.condition_box.addItem(label, graph)
        if isinstance(current, dict):
            index = self.condition_box.findData(current)
            if index < 0:
                self.condition_box.insertItem(0, self._graph_label(current),
                                              current)
                index = 0
            self.condition_box.setCurrentIndex(index)
        self._draft = {"payment": list(row["payment"]),
                       "result": list(row["result"])}
        for key in ("payment", "result"):
            box = getattr(self, f"{key}_list")
            box.clear()
            for one in self._draft[key]:
                box.addItem(str(one))
        self._say(f"已载入事件 {row['eventId']} 的草稿。")

    def _read_lists(self) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for key in ("payment", "result"):
            box = getattr(self, f"{key}_list")
            out[key] = [box.item(index).text()
                        for index in range(box.count())]
        return out

    def _say(self, message: str, error: bool = False) -> None:
        self.hint.setText(message)
        self.hint.setStyleSheet(
            "color:#b00020;" if error else "color:#1a6b1a;")

    @staticmethod
    def _graph_label(graph: Mapping[str, Any]) -> str:
        """条件图的**摘要**（下拉框只显示摘要，不塞整张图）。"""
        if not isinstance(graph, Mapping):
            return "（无条件）"
        exits = graph.get("exits")
        first = (exits[0] if isinstance(exits, list) and exits
                 and isinstance(exits[0], Mapping) else {})
        return (f"条件图｜出口 {first.get('id')}→{first.get('target')}"
                f"｜节点 {len(graph.get('nodes') or [])}")

    # ── 段编辑（**保留重复**，按控件顺序）──────────────────────────────
    def _commit_after_change(self, segment: str, keep_row: int | None,
                             message: str) -> bool:
        """C428 `QA-M026-SEGMENTUI01`：控件变了就**立刻**走 `commit_segments`。

        v1 的三个操作只改控件 + `mark_pending()`，**从不调 `commit_segments`**，
        于是界面上加了两条、草稿却一条没变，点确定时"什么都没发生"。
        失败时保留控件当前内容与诊断（不静默丢待写内容）。
        """
        widget = getattr(self, f"{segment}_list")
        previous = widget.currentRow()
        adopted = self.commit_segments()
        if not adopted:
            # 失败：控件保持原样（不刷新、不回滚），诊断已在 `_say` 里
            return False
        row = keep_row if keep_row is not None else previous
        if 0 <= row < widget.count():
            widget.setCurrentRow(row)
        if message:
            self._say(message)
        return True

    def add_invocation(self, segment: str) -> bool:
        box = getattr(self, f"{segment}_pick")
        value = box.currentData()
        if not value:
            self._say("先选一条已有调用", error=True)
            return False
        widget = getattr(self, f"{segment}_list")
        widget.addItem(str(value))
        # 按**稳定 ID** 保持选中：新增那条就是最后一行
        return self._commit_after_change(
            segment, widget.count() - 1,
            f"已把 {value} 加到{self._segment_label(segment)}（草稿）")

    def remove_invocation(self, segment: str) -> bool:
        widget = getattr(self, f"{segment}_list")
        row = widget.currentRow()
        if row < 0:
            self._say("先选中段里的一条", error=True)
            return False
        took = widget.takeItem(row)
        # 删除后选中同一位置的下一项（越界则最后一项）
        return self._commit_after_change(
            segment, min(row, max(0, widget.count() - 1)),
            f"已从{self._segment_label(segment)}移除 {took.text()}（草稿）"
            if took is not None else "")

    def move_invocation(self, segment: str, delta: int) -> bool:
        widget = getattr(self, f"{segment}_list")
        row = widget.currentRow()
        if row < 0:
            self._say("先选中段里的一条", error=True)
            return False
        target = row + delta
        if target < 0 or target >= widget.count():
            self._say("已经到边界")
            return False
        item = widget.takeItem(row)
        widget.insertItem(target, item)
        widget.setCurrentRow(target)
        return self._commit_after_change(
            segment, target,
            f"已把 {item.text()} 移到第 {target + 1} 位（草稿）"
            if item is not None else "")

    @staticmethod
    def _segment_label(segment: str) -> str:
        return "支付段" if segment == "payment" else "结果段"

    # ── 事件动作 ────────────────────────────────────────────────────────
    def _adopt(self, result, message: str, select: str | None = None) -> bool:
        if not result.ok:
            detail = result.diagnostics[0] if result.diagnostics else {}
            # **失败保留草稿**：不碰 `_candidate`，控件内容原样
            self._say("被拒：" + str(detail.get("message") or detail),
                      error=True)
            return False
        self._candidate = result.package
        self._changed = True
        self._pending = False
        self._refresh(select)
        self._say(message)
        return True

    def edit_definition(self) -> bool:
        row = self._current_row()
        if row is None:
            return False
        event_id = row["eventId"]
        fields = [
            ("flowId", "所属流程", row["flowId"] or ""),
            ("state", "源状态", row["state"] or ""),
            ("transition", "末尾目标（无跳转可留空）", row["transition"] or ""),
            ("priority", "优先级（整数）",
             "" if row["priority"] is None else str(row["priority"])),
        ]

        def apply(values):
            priority = values["priority"].strip()
            if priority:
                try:
                    priority = int(priority)
                except ValueError as error:
                    raise ValueError("优先级必须为整数") from error
            spec = {"flowId": values["flowId"].strip(),
                    "binding": {"state": values["state"].strip()},
                    "control": {"transition": values["transition"].strip() or None},
                    "priority": priority if priority != "" else None}
            result = re_.edit_event(self._candidate, event_id, "update_definition", spec)
            if not self._adopt(result, f"已更新 {event_id} 的事件声明（草稿）", event_id):
                raise ValueError(self.hint.text())

        return edit_fields(self, "编辑事件声明", fields, apply)

    def edit_condition_node(self) -> bool:
        row = self._current_row()
        node_id = self.condition_node.currentData()
        if row is None or node_id is None:
            return False
        node = next(one for one in row["condition"]["nodes"] if one["id"] == node_id)
        event_id = row["eventId"]

        def apply(replacement):
            from .typed_expression import prepare_typed_node_project
            candidate = prepare_typed_node_project(self._candidate, replacement)
            result = re_.edit_event(candidate, event_id, "update_condition_node",
                                    {"nodeId": node_id, "node": replacement})
            if not self._adopt(result, f"已更新 {event_id} 的资格条件（草稿）", event_id):
                raise ValueError(self.hint.text())

        return edit_expression_node(self, node, apply, project=self._candidate,
                                    graph=row["condition"], event_id=event_id)

    def preview_condition(self) -> bool:
        from region_event_session import RegionEventSessionManager
        from .rules_assembly import assemble_project

        row = self._current_row()
        if row is None or row["condition"] is None:
            return False
        event_id = row["eventId"]

        def apply(values):
            raw = values["values"]
            sample = json.loads(raw or "{}", object_pairs_hook=md._strict_pairs,
                                parse_constant=md._reject_constant)
            if not isinstance(sample, dict):
                raise ValueError("样例值必须是对象")
            self._preview_values[event_id] = raw
            assembled = assemble_project(self._candidate)
            if not assembled.ok:
                raise ValueError("装配失败：" + "；".join(
                    str(one) for one in assembled.diagnostics[:3]))
            reply = RegionEventSessionManager().preview_condition(
                {"package": assembled.document, "eventId": event_id, "values": sample})
            outcome = reply.get("outcome") or {}
            problems = outcome.get("diagnostics") or reply.get("diagnostics") or []
            detail = "；".join(str(one.get("message", one)) if isinstance(one, dict)
                              else str(one) for one in problems[:3])
            kind = outcome.get("kind") or reply.get("stage") or "未知"
            reason = detail or outcome.get("reason") or reply.get("message") or ""
            self.condition_preview.setText(
                f"{event_id} 样例预览：{kind}" + (f"（{reason}）" if reason else ""))

        return edit_fields(self, "预览事件资格", [
            ("values", '样例字段值（例如 {"left":{"cost":5}}）',
             self._preview_values.get(event_id, "{}"))
        ], apply)

    def create_event(self) -> bool:
        event_id, ok = QInputDialog.getText(self, "新建事件", "事件 ID：")
        if not ok or not event_id.strip():
            self._say("已取消新建事件")
            return False
        flow_id, ok2 = QInputDialog.getText(self, "新建事件", "所属流程名称：")
        if not ok2 or not flow_id.strip():
            self._say("已取消新建事件")
            return False
        state, ok3 = QInputDialog.getText(self, "新建事件", "绑定状态：")
        if not ok3 or not state.strip():
            self._say("已取消新建事件")
            return False
        condition, ok4 = QInputDialog.getText(
            self, "新建事件", "执行后进入哪个状态？开局准备或入场事件请留空。")
        if not ok4:
            self._say("已取消新建事件")
            return False
        trigger: dict[str, Any] = {"flowId": flow_id.strip(),
                                   "binding": {"state": state.strip()}}
        if condition.strip():
            trigger["control"] = {"transition": condition.strip()}
        result = re_.edit_event(self._candidate, event_id.strip(), "create",
                                trigger)
        adopted = self._adopt(result, f"已新建事件 {event_id.strip()}（草稿）",
                              event_id.strip())
        if adopted:
            self._draft = {"payment": [], "result": []}
        return adopted

    def rename_event(self) -> bool:
        current = self.current_event()
        if current is None:
            self._say("先选一个事件", error=True)
            return False
        new_id, ok = QInputDialog.getText(self, "事件改名", "新 ID：",
                                          text=current)
        if not ok or not new_id.strip():
            self._say("已取消改名")
            return False
        result = re_.edit_event(self._candidate, current, "rename",
                                {"id": new_id.strip()})
        return self._adopt(result, f"已改名为 {new_id.strip()}（草稿）",
                           new_id.strip())

    def remove_event(self) -> bool:
        current = self.current_event()
        if current is None:
            self._say("先选一个事件", error=True)
            return False
        result = re_.edit_event(self._candidate, current, "remove")
        return self._adopt(result, f"已删除事件 {current}（草稿）")

    def copy_condition(self) -> bool:
        """从**查询或牌型**的出口复制资格条件图。

        C423：`copy_condition` 的 `spec` 是
        `{"collection", "queryId", "exitId"}`——出处是**图**（查询/牌型），
        不是另一个事件。我第一版按"从哪个事件复制"实现，模型正确拒绝了
        （`EVENT-022 queries 里没有 …`）。
        """
        current = self.current_event()
        if current is None:
            self._say("先选一个事件", error=True)
            return False
        sources = self._graph_sources()
        if not sources:
            self._say("工程里没有带出口的查询或牌型可复制", error=True)
            return False
        label, ok = QInputDialog.getItem(
            self, "复制资格条件", "从哪个查询或牌型的出口复制：",
            [one[0] for one in sources], 0, False)
        if not ok or not label:
            self._say("已取消复制条件")
            return False
        spec = next(one[1] for one in sources if one[0] == label)
        result = re_.edit_event(self._candidate, current, "copy_condition", spec)
        return self._adopt(result, f"已从 {label} 复制资格条件（草稿）", current)

    def _graph_sources(self) -> list[tuple[str, dict]]:
        """列出可复制的出处：`(显示名, spec)`，逐个列出普通出口，编号用来区分同名项。"""
        document = self._candidate.get("document") or {}
        found: list[tuple[str, dict]] = []
        for collection in ("queries", "patterns"):
            for holder in document.get(collection) or []:
                if not isinstance(holder, dict):
                    continue
                query_id = holder.get("id")
                expression = holder.get("expression")
                exits = [one for one in (expression.get("exits")
                                         if isinstance(expression, dict)
                                         else None) or []
                         if isinstance(one, dict)]
                ordinary = [one for one in exits if not one.get("isElse")]
                if not query_id:
                    continue
                for one in ordinary:
                    kind = "查询" if collection == "queries" else "牌型"
                    found.append((f"{len(found) + 1}. {kind} · {query_id}／出口 {one.get('id')}",
                                  {"collection": collection,
                                   "queryId": str(query_id),
                                   "exitId": str(one.get("id"))}))
        return found

    def clear_condition(self) -> bool:
        """清除**资格条件图**（`condition.graph`）。

        注意：`control.transition`（末尾目标）**不是**条件，本操作不动它。
        """
        current = self.current_event()
        if current is None:
            self._say("先选一个事件", error=True)
            return False
        result = re_.edit_event(self._candidate, current, "clear_condition")
        return self._adopt(result, f"已清除 {current} 的资格条件（草稿）",
                           current)

    # ── 段落盘（把控件里的两段写进事件）────────────────────────────────
    def commit_segments(self) -> bool:
        """把当前控件里的两段写回事件（**保留控件顺序与重复**）。

        用 `update_segments`——它是**独立**的段更新操作，只替换给出的段，
        不清条件、不动 `control`。以前"只改段"要借 `copy_condition` 当空操作，
        而它顺手改末尾目标，副作用说不清（C421 `QA-M026-ORDER01`）。
        """
        current = self.current_event()
        if current is None:
            self._say("先选一个事件", error=True)
            return False
        lists = self._read_lists()
        result = re_.edit_event(self._candidate, current, "update_segments",
                                payment=lists["payment"],
                                result=lists["result"])
        return self._adopt(result,
                           f"已写入 {current} 的支付段与结果段（草稿）",
                           current)
