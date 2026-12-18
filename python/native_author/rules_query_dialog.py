"""M021 独立判定页控件：查询图与节点编辑对话框。

行文：「拟 `native/rules_query.py edit_query(...)` → `EditResult`；`draft` 由节点/出口控件
传入来源、字段、节点类型及有序链接」「**与独立判定页控件**」。
行内验收还要求「**未应用输入保留**」。

本模块是**独立 QDialog**（不依赖 `rules_window.py`，该文件当前由返修线持有）：
- 左：图列表；右：该图的节点与出口（按原顺序，带序号）；
- 操作：新建图 / 改名 / 删除图；加节点（常量 / 读取 / 逻辑）/ 删节点；
  加出口 / 删出口；
- 全部改动落在**候选工程**上，点「确定」才返回；取消不改传入工程；
- **切换图或关闭前若有未应用输入会先提示**，不清掉作者的输入。
"""
from __future__ import annotations

import json
from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from . import material_document as md
from . import rules_query as rq
from . import typed_expression as te
from .typed_expression_dialog import ExpressionNodeDialog, confirm, pick

def edit_fields(parent, title, fields, apply):
    """保留校验失败的输入，只有候选通过才关闭表单。"""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    form = QFormLayout(dialog)
    edits = {}
    for key, label, value in fields:
        editor = QLineEdit(value, dialog)
        editor.setObjectName(key)
        form.addRow(label, editor)
        edits[key] = editor
    hint = QLabel()
    hint.setStyleSheet("color:#b00020;")
    hint.setWordWrap(True)
    form.addRow(hint)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")

    def accept():
        try:
            apply({key: editor.text() for key, editor in edits.items()})
        except ValueError as error:
            hint.setText(str(error))
            return
        dialog.accept()

    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    return dialog.exec() == QDialog.DialogCode.Accepted


def edit_expression_node(parent, node, apply, *, project, graph, event_id=None):
    """在当前工程和图中用有类型表单编辑已有节点。"""
    dialog = ExpressionNodeDialog(project, graph, node["kind"], apply, parent,
                                  node=node, event_id=event_id)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    dialog.deleteLater()
    return accepted


class QueryDialog(QDialog):
    """判定（查询图）编辑页。`apply()` 返回是否被采用。"""

    def __init__(self, project: Mapping[str, Any], parent: QWidget | None = None
                 ) -> None:
        super().__init__(parent)
        self.setWindowTitle("判定与查询图")
        self.resize(880, 620)
        self._project = md._deep_copy(dict(project))
        self._source_before = md._deep_copy(dict(project))
        self._changed = False
        self._pending = False          # 有未应用输入
        # C373 `QA-M021-DRAFT01`：多步表单里**已经输入但还没应用**的字段，
        # 校验失败后要能回填（v1 直接丢弃，作者得从头重打）。
        self._pending_inputs: dict[str, str] = {}
        # M023：样例预览的运行器（管主代与并发门）；作者改动时 bump() 让旧结果过期
        self._sample_runner = None
        self._build_ui()
        self._refresh_queries()

    # ── 结果 ────────────────────────────────────────────────────────────
    @property
    def project(self) -> dict:
        """被采用的候选工程（未被采用时等于输入）。"""
        return self._project

    @property
    def changed(self) -> bool:
        return self._changed

    def apply(self) -> bool:
        return self._changed

    # ── 界面 ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "按顺序添加来源和工具。工具引用前面的节点，出口使用布尔节点。"
            "点「确定」采用本次改动。"))

        body = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("条件图"))
        self.collection_box = QComboBox()
        self.collection_box.addItem("普通查询", "queries")
        self.collection_box.addItem("牌型字典", "patterns")
        self.collection_box.setAccessibleName("条件图集合")
        left.addWidget(self.collection_box)
        self.query_list = QListWidget()
        self.query_list.setMinimumWidth(240)
        left.addWidget(self.query_list, 1)
        query_buttons = QHBoxLayout()
        self.create_query_button = QPushButton("新建图…")
        self.rename_query_button = QPushButton("改名…")
        self.remove_query_button = QPushButton("删除图")
        for one in (self.create_query_button, self.rename_query_button,
                    self.remove_query_button):
            query_buttons.addWidget(one)
        left.addLayout(query_buttons)
        body.addLayout(left, 1)

        right = QVBoxLayout()
        self.summary_label = QLabel("选中一张图")
        self.summary_label.setWordWrap(True)
        right.addWidget(self.summary_label)
        self.basis_button = QPushButton("改读取阶段…")
        right.addWidget(self.basis_button)

        right.addWidget(QLabel("节点（按顺序）"))
        self.node_list = QListWidget()
        right.addWidget(self.node_list, 1)
        node_buttons = QHBoxLayout()
        self.add_constant_button = QPushButton("加常量…")
        self.add_read_button = QPushButton("加读取…")
        self.add_tool_button = QPushButton("加工具…")
        self.remove_node_button = QPushButton("删节点")
        self.edit_node_button = QPushButton("编辑节点…")
        for one in (self.add_constant_button, self.add_read_button,
                    self.add_tool_button, self.remove_node_button):
            node_buttons.addWidget(one)
        right.addLayout(node_buttons)

        author_buttons = QHBoxLayout()
        self.preview_sample_button = QPushButton("预览样例…")
        self.preview_sample_button.setToolTip("用实验值试算，不写入规则文件")
        author_buttons.addWidget(self.edit_node_button)
        author_buttons.addWidget(self.preview_sample_button)
        author_buttons.addStretch()
        right.addLayout(author_buttons)

        right.addWidget(QLabel("出口（按顺序）"))
        self.exit_list = QListWidget()
        right.addWidget(self.exit_list, 1)
        exit_buttons = QHBoxLayout()
        self.add_exit_button = QPushButton("加出口…")
        self.remove_exit_button = QPushButton("删出口")
        self.edit_exit_button = QPushButton("编辑出口…")
        exit_buttons.addWidget(self.add_exit_button)
        exit_buttons.addWidget(self.edit_exit_button)
        exit_buttons.addWidget(self.remove_exit_button)
        exit_buttons.addStretch(1)
        right.addLayout(exit_buttons)

        body.addLayout(right, 2)
        layout.addLayout(body, 1)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.query_list.itemSelectionChanged.connect(self._on_query_selected)
        self.create_query_button.clicked.connect(self.create_query)
        self.rename_query_button.clicked.connect(self.rename_query)
        self.remove_query_button.clicked.connect(self.remove_query)
        self.add_constant_button.clicked.connect(lambda: self.add_typed_node("constant"))
        self.add_read_button.clicked.connect(lambda: self.add_typed_node("read"))
        self.add_tool_button.clicked.connect(lambda: self.add_typed_node("tool"))
        self.preview_sample_button.clicked.connect(self.preview_sample)
        self.remove_node_button.clicked.connect(self.remove_node)
        self.add_exit_button.clicked.connect(self.add_typed_exit)
        self.remove_exit_button.clicked.connect(self.remove_exit)
        self.collection_box.currentIndexChanged.connect(self._change_collection)
        self.edit_node_button.clicked.connect(self.edit_node)
        self.node_list.itemDoubleClicked.connect(lambda _item: self.edit_node())
        self.edit_exit_button.clicked.connect(self.edit_exit)
        self.exit_list.itemDoubleClicked.connect(lambda _item: self.edit_exit())
        self.basis_button.clicked.connect(self.edit_basis)

    # ── 读取与刷新 ──────────────────────────────────────────────────────
    def _change_collection(self) -> None:
        if self._sample_runner is not None:
            self._sample_runner.bump()
        self._refresh_queries()

    def _read_query(self, query_id):
        return rq.read_query(self._project, query_id, self.collection_box.currentData())

    def _edit_query(self, query_id, operation, draft=None):
        return te.apply_typed_expression(self._project, te.ExpressionEdit(
            query_id, operation, draft, self.collection_box.currentData()))

    def _current_query_id(self) -> str | None:
        item = self.query_list.currentItem()
        if item is None:
            return None
        # 完整图 ID 存 UserRole：ID 可能含冒号等字符，不能靠切文本
        return item.data(Qt.ItemDataRole.UserRole)

    def _refresh_queries(self, select: str | None = None) -> None:
        self.query_list.blockSignals(True)
        self.query_list.clear()
        for one in rq.read_queries(self._project, self.collection_box.currentData()):
            item = QListWidgetItem(
                f"{one['queryId']}　{one['basis']}　"
                f"{one['nodeCount']} 节点 / {one['exitCount']} 出口")
            item.setData(Qt.ItemDataRole.UserRole, one["queryId"])
            self.query_list.addItem(item)
        self.query_list.blockSignals(False)
        wanted = select or self._current_query_id()
        if self.query_list.count():
            row = 0
            if wanted is not None:
                for index in range(self.query_list.count()):
                    if self.query_list.item(index).data(
                            Qt.ItemDataRole.UserRole) == wanted:
                        row = index
                        break
            self.query_list.setCurrentRow(row)
        self._refresh_detail()

    def _refresh_detail(self) -> None:
        self.node_list.clear()
        self.exit_list.clear()
        query_id = self._current_query_id()
        if query_id is None:
            self.summary_label.setText("还没有查询图；用「新建图…」建一张")
            return
        graph = self._read_query(query_id)
        if graph is None:
            self.summary_label.setText(f"读不到图 {query_id}")
            return
        self.summary_label.setText(
            f"{query_id}｜{te.READ_BASIS_LABELS.get(graph['basis'], graph['basis'])}"
            f"（{graph['basis']}）｜"
            f"{len(graph['nodes'])} 节点｜{len(graph['exits'])} 出口")
        for position, node in enumerate(graph["nodes"]):
            # 节点定位**携带图 ID**：不同图可以复用同样的节点 ID
            text = f"{position + 1}. {node.get('id')}　{node.get('kind')}"
            if node.get("kind") == "tool":
                params = ",".join(str(one.get("param"))
                                  for one in node.get("args") or [])
                text += f"　{node.get('tool')}({params})"
            elif node.get("kind") == "read":
                text += f"　{node.get('readFrom')}.{node.get('readField')}"
            elif node.get("kind") == "constant":
                literal = node.get("literal") or {}
                text += f"　= {literal.get('value')!r}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, node.get("id"))
            self.node_list.addItem(item)
        for position, exit_record in enumerate(graph["exits"]):
            item = QListWidgetItem(
                f"{position + 1}. {exit_record.get('id')}　"
                f"{exit_record.get('flow')}/{exit_record.get('state')} → "
                f"{exit_record.get('target')}　若 {exit_record.get('condition')}"
                + ("（else）" if exit_record.get("isElse") else ""))
            item.setData(Qt.ItemDataRole.UserRole, exit_record.get("id"))
            self.exit_list.addItem(item)

    def _say(self, message: str, error: bool = False) -> None:
        self.status_label.setText(message)
        self.status_label.setStyleSheet(
            "color:#b00020;" if error else "color:#1a6b1a;")

    def _adopt(self, result, message: str) -> bool:
        if not result.ok:
            self._say("被拒：" + "；".join(
                str(one) for one in result.diagnostics[:2]), error=True)
            return False
        self._project = result.package
        self._changed = True
        self._pending = False
        # M023：工程一改，之前那次预览的结果就**过期**了
        if self._sample_runner is not None:
            self._sample_runner.bump()
        self._refresh_queries((result.detail or {}).get("queryId"))
        # C405 `QA-M023-STALE01`：在**可见位置**提示上次预览已过期，
        # 否则作者只会看到"已加节点 …"，不知道预览结果不再对应现在的图。
        overdue = ("" if self._sample_runner is None
                   or self._sample_runner.last is None
                   else "　（上次预览已过期，请重新点「预览样例…」）")
        self._say(message + overdue)
        return True

    # ── 图的三个操作 ────────────────────────────────────────────────────
    def create_query(self) -> bool:
        new_id, ok = QInputDialog.getText(self, "新建查询图", "图 ID：")
        if not ok or not new_id.strip():
            self._say("已取消新建图")
            return False
        return self._adopt(self._edit_query(new_id.strip(), "create"),
                           f"已新建图 {new_id.strip()}")

    def rename_query(self) -> bool:
        query_id = self._current_query_id()
        if query_id is None:
            self._say("先选一张图", error=True)
            return False
        new_id, ok = QInputDialog.getText(self, "图改名", "新图 ID：",
                                          text=query_id)
        if not ok or not new_id.strip():
            self._say("已取消改名")
            return False
        return self._adopt(
            self._edit_query(query_id, "rename",
                          {"toId": new_id.strip()}),
            f"已把 {query_id} 改名为 {new_id.strip()}")

    def remove_query(self) -> bool:
        query_id = self._current_query_id()
        if query_id is None:
            self._say("先选一张图", error=True)
            return False
        return self._adopt(self._edit_query(query_id, "remove"),
                           f"已删除图 {query_id}")

    # ── 节点 ────────────────────────────────────────────────────────────
    def _current_node_id(self) -> str | None:
        item = self.node_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _add_node(self, node: dict) -> bool:
        query_id = self._current_query_id()
        if query_id is None:
            self._say("先选一张图", error=True)
            return False
        return self._adopt(
            self._edit_query(query_id, "add_node", {"node": node}),
            f"已加节点 {node.get('id')}")

    def add_constant_node(self) -> bool:
        # C373 `QA-M021-DRAFT01`：值非法时**缓存已输入的节点 ID 与原文**，
        # 下次打开该表单时回填，作者只需把 `2.5` 改成合法整数即可完成。
        # v1 直接返回且不留痕，再点「加常量」时 ID 框是空的，得从头重打。
        node_id, ok = QInputDialog.getText(self, "加常量节点", "节点 ID：",
                                          text=self._pending_inputs.get(
                                              "constant.id", ""))
        if not ok or not node_id.strip():
            self._say("已取消加节点")
            return False
        pending_id = node_id.strip()
        self._pending_inputs["constant.id"] = pending_id
        raw, ok2 = QInputDialog.getText(self, "加常量节点",
                                        f"节点 {pending_id} 的整数值"
                                        f"（只接受整数）：",
                                        text=self._pending_inputs.get(
                                            "constant.value", ""))
        if not ok2:
            self._say("已取消加节点（节点 ID 已保留，下次回填）")
            return False
        self._pending_inputs["constant.value"] = raw
        try:
            value = int(raw.strip())
        except ValueError:
            self._say("常量只接受整数文本；不猜小数或空值"
                      f"（已保留节点 ID {pending_id}，下次回填）", error=True)
            return False
        result = self._add_node({
            "id": pending_id, "kind": "constant",
            "type": {"type": "integer"},
            "literal": {"type": "integer", "value": value}})
        if result:
            self._pending_inputs.pop("constant.id", None)
            self._pending_inputs.pop("constant.value", None)
        return result

    def add_read_node(self) -> bool:
        node_id, ok = QInputDialog.getText(self, "加读取节点", "节点 ID：")
        if not ok or not node_id.strip():
            self._say("已取消加节点")
            return False
        source, ok2 = QInputDialog.getText(self, "加读取节点", "来源 readFrom：")
        if not ok2 or not source.strip():
            self._say("已取消加节点")
            return False
        field, ok3 = QInputDialog.getText(self, "加读取节点", "字段 readField：")
        if not ok3 or not field.strip():
            self._say("已取消加节点")
            return False
        return self._add_node({
            "id": node_id.strip(), "kind": "read",
            "type": {"type": "integer"},
            "readFrom": source.strip(), "readField": field.strip()})

    def add_tool_node(self) -> bool:
        query_id = self._current_query_id()
        if query_id is None:
            self._say("先选一张图", error=True)
            return False
        node_id, ok = QInputDialog.getText(self, "加逻辑节点", "节点 ID：")
        if not ok or not node_id.strip():
            self._say("已取消加节点")
            return False
        tool, ok2 = QInputDialog.getText(self, "加逻辑节点",
                                         "工具 tool（如 ge）：")
        if not ok2 or not tool.strip():
            self._say("已取消加节点")
            return False
        previous = [node.get("id") for node in
                    (self._read_query(query_id) or {}).get("nodes", [])]
        if not previous:
            self._say("逻辑节点的参数要指向前序节点，本图还没有节点", error=True)
            return False
        raw, ok3 = QInputDialog.getText(
            self, "加逻辑节点",
            "按顺序写参数来源，逗号分隔（引用本图已有节点："
            + "、".join(str(one) for one in previous) + "）：")
        if not ok3 or not raw.strip():
            self._say("已取消加节点")
            return False
        sources = [one.strip() for one in raw.replace("，", ",").split(",")
                   if one.strip()]
        args = [{"param": chr(ord("a") + index), "from": source}
                for index, source in enumerate(sources)]
        return self._add_node({
            "id": node_id.strip(), "kind": "tool", "type": {"type": "bool"},
            "tool": tool.strip(), "args": args})

    def preview_sample(self) -> bool:
        """M023：用实验值试算选中图的条件结果。

        **只读实验**：拼出的预览包是深拷贝，样例值不写回 `self._project`，也不落盘。
        结果带主代；作者改了工程就 `bump()`，旧结果立刻标过期。
        """
        from . import query_sample as qsn

        query_id = self._current_query_id()
        if query_id is None:
            self._say("先选一张图", error=True)
            return False
        events = [one.get("id") for one in
                  (self._project.get("document") or {}).get("events") or []
                  if isinstance(one, dict) and isinstance(one.get("id"), str)]
        if not events:
            self._say("工程没有可预览的事件（缺 id）", error=True)
            return False
        event_id, ok = QInputDialog.getItem(
            self, "预览样例", "预览事件：", events, 0, False)
        if not ok or not event_id:
            self._say("已取消预览")
            return False
        raw, ok2 = QInputDialog.getText(
            self, "预览样例",
            "实验值（JSON 对象，可留空；形如 {\"left\": {\"cost\": 5}}）：")
        if not ok2:
            self._say("已取消预览")
            return False
        values: dict = {}
        if raw.strip():
            try:
                values = json.loads(raw, object_pairs_hook=md._strict_pairs,
                                    parse_constant=md._reject_constant)
            except (ValueError, TypeError) as error:
                self._say(f"实验值不是合法 JSON：{error}", error=True)
                return False
            if not isinstance(values, dict):
                self._say("实验值必须是 JSON 对象（对象名 → 字段覆盖）",
                          error=True)
                return False
        if self._sample_runner is None:
            self._sample_runner = qsn.SampleRunner()
        project = self._project
        if self.collection_box.currentData() == "patterns":
            project = md._deep_copy(project)
            document = project["document"]
            graph = next(one for one in document["patterns"] if one["id"] == query_id)
            document["queries"] = [graph]
            document["patterns"] = [one for one in document["patterns"] if one is not graph]
        outcome = self._sample_runner.run(
            project, query_id, {"eventId": event_id, "values": values})
        if outcome.skipped:
            self._say("同一请求正在执行，未重复启动。", error=True)
            return False
        # C407 `QA-M023-STALE01`：过期后缀要在**错误分支之前**算好。
        # 错误分支提前 return 会漏掉 `outcome.stale`，作者看不到"这条是旧结果"。
        note = "" if not outcome.stale else "（本结果已过期）"
        # C406 `QA-M023-IDENTITY01`：显示结果前先读**内层**判定。
        # 外层 ok 只表示"服务完成了请求"；留空实验值时外层成功、内层
        # `kind=error`，真正的 `field not readable: left.cost` 在内层诊断里。
        if not outcome.ok or outcome.is_error:
            problems = outcome.field_problems
            if problems:
                detail = "；".join(
                    f"{one['field']}：{one['message']}" if one.get("field")
                    else str(one["message"]) for one in problems[:3])
            else:
                body = outcome.judged
                detail = str(body.get("reason") or "") or "（没有更具体的诊断）"
            self._say("预览失败（可以改完实验值再点一次预览）：" + detail + note,
                      error=True)
            return False
        body = outcome.judged
        kind = body.get("kind") or "未知"
        reason = body.get("reason") or ""
        self._say(f"预览结果：{kind}"
                  + (f"（{reason}）" if reason else "")
                  + f"　主代 {outcome.generation}{note}")
        return True

    def edit_node(self) -> bool:
        query_id = self._current_query_id()
        node_id = self._current_node_id()
        if not query_id or not node_id:
            self._say("先选一张图和一个节点", error=True)
            return False
        graph = self._read_query(query_id)
        node = next(one for one in graph["nodes"] if one["id"] == node_id)
        selected = self.node_list.currentRow()

        def apply(replacement):
            result = self._edit_query(query_id, "update_node",
                                      {"nodeId": node_id, "node": replacement})
            if not self._adopt(result, f"已更新节点 {replacement['id']}"):
                raise ValueError(self.status_label.text())
            self.node_list.setCurrentRow(selected)

        return edit_expression_node(self, node, apply, project=self._project, graph=graph)

    def add_typed_node(self, kind: str) -> bool:
        query_id = self._current_query_id()
        if not query_id:
            self._say("先选一张图", error=True)
            return False

        def apply(replacement):
            if not self._add_node(replacement):
                raise ValueError(self.status_label.text())

        dialog = ExpressionNodeDialog(self._project, self._read_query(query_id), kind, apply, self)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        return accepted

    def edit_basis(self) -> bool:
        query_id = self._current_query_id()
        if not query_id:
            self._say("先选一张图", error=True)
            return False
        current = self._read_query(query_id)["basis"]
        choices = {"已提交状态": "committed_state", "已锁定输入": "locked_input"}
        if rq._schema_version(self._project) in ("0.2.11", "0.2.12"):
            choices.update({"历史记录": "history", "段内工作区": "plan_state"})
        if current not in choices.values():
            choices[f"{te.READ_BASIS_LABELS.get(current, current)}（已有配置）"] = current
        labels = list(choices)
        label, accepted = QInputDialog.getItem(
            self, "读取阶段", "锁定输入读取本轮已确认的回答。历史记录和段内工作区请到「运行调试 → 判定试算」指定位置。", labels,
            list(choices.values()).index(current), False)
        if not accepted or choices[label] == current:
            return False
        stage = choices[label]
        return self._adopt(self._edit_query(query_id, "set_basis", {"basis": stage}),
                           f"已设置读取阶段 {te.READ_BASIS_LABELS[stage]}")

    def remove_node(self) -> bool:
        query_id = self._current_query_id()
        node_id = self._current_node_id()
        if query_id is None or node_id is None:
            self._say("先选一张图和一个节点", error=True)
            return False
        return self._adopt(
            self._edit_query(query_id, "remove_node",
                          {"nodeId": node_id}),
            f"已删节点 {node_id}")

    # ── 出口 ────────────────────────────────────────────────────────────
    def _current_exit_id(self) -> str | None:
        item = self.exit_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def add_exit(self) -> bool:
        query_id = self._current_query_id()
        if query_id is None:
            self._say("先选一张图", error=True)
            return False
        exit_id, ok = QInputDialog.getText(self, "加出口", "出口 ID：")
        if not ok or not exit_id.strip():
            self._say("已取消加出口")
            return False
        fields: dict[str, str] = {}
        for key, prompt in (("flow", "流程定义 flow："),
                            ("state", "判定所在状态 state："),
                            ("condition", "条件节点 condition（必须是布尔节点）："),
                            ("target", "目标状态 target：")):
            value, accepted = QInputDialog.getText(self, "加出口", prompt)
            if not accepted or not value.strip():
                self._say("已取消加出口")
                return False
            fields[key] = value.strip()
        exit_record = {"id": exit_id.strip(), **fields}
        return self._adopt(
            self._edit_query(query_id, "add_exit",
                          {"exit": exit_record}),
            f"已加出口 {exit_id.strip()}")

    def add_typed_exit(self) -> bool:
        return self._typed_exit()

    def edit_exit(self) -> bool:
        exit_id = self._current_exit_id()
        if not exit_id:
            self._say("先选一个出口", error=True)
            return False
        return self._typed_exit(exit_id)

    def _typed_exit(self, exit_id: str | None = None) -> bool:
        query_id = self._current_query_id()
        if not query_id:
            self._say("先选一张图", error=True)
            return False
        graph = self._read_query(query_id)
        old = next((one for one in graph["exits"] if one["id"] == exit_id), {})
        flows, bool_nodes = te.exit_choices(self._project, graph)
        dialog = QDialog(self)
        dialog.setWindowTitle("编辑出口" if old else "添加出口")
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        layout.addLayout(form)
        identity = QLineEdit(old.get("id", ""))
        identity.setObjectName("exitId")
        identity.setReadOnly(bool(old))
        form.addRow("出口 ID", identity)
        boxes = {name: QComboBox() for name in ("flow", "state", "condition", "target")}
        for name, label in (("flow", "流程"), ("state", "判定状态"),
                            ("condition", "布尔条件"), ("target", "目标状态")):
            boxes[name].setObjectName(name)
            form.addRow(label, boxes[name])

        def options(box, items, existing=None):
            box.clear()
            box.addItem("请选择", None)
            for item in items:
                box.addItem(item, item)
            if existing is not None and box.findData(existing) < 0:
                box.addItem(f"{existing}（已有配置）", existing)
            pick(box, existing)

        def update_states():
            states = flows.get(boxes["flow"].currentData(), [])
            for key in ("state", "target"):
                options(boxes[key], states, old.get(key)
                        if boxes["flow"].currentData() == old.get("flow") else None)

        options(boxes["flow"], flows, old.get("flow"))
        boxes["flow"].setEnabled(not old)
        options(boxes["condition"], bool_nodes, old.get("condition"))
        boxes["flow"].currentIndexChanged.connect(update_states)
        update_states()
        boxes["state"].setEnabled(not old)
        old_row = self.exit_list.currentRow()

        def apply():
            values = {key: box.currentData() for key, box in boxes.items()}
            if not identity.text().strip() or not all(values.values()):
                raise ValueError("请补齐出口 ID、流程、状态和布尔条件。")
            if old:
                result = self._edit_query(query_id, "update_exit", {
                    "exitId": exit_id,
                    "exit": {key: values[key] for key in ("condition", "target")},
                })
            else:
                result = self._edit_query(query_id, "add_exit", {
                    "exit": {"id": identity.text().strip(), **values},
                })
            if not self._adopt(result, f"已保存出口 {identity.text().strip()}"):
                raise ValueError(self.status_label.text())
            self.exit_list.setCurrentRow(old_row if old else self.exit_list.count() - 1)

        confirm(dialog, layout, apply)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        return accepted

    def remove_exit(self) -> bool:
        query_id = self._current_query_id()
        exit_id = self._current_exit_id()
        if query_id is None or exit_id is None:
            self._say("先选一张图和一个出口", error=True)
            return False
        return self._adopt(
            self._edit_query(query_id, "remove_exit",
                          {"exitId": exit_id}),
            f"已删出口 {exit_id}")

    # ── 未应用输入 ──────────────────────────────────────────────────────
    def mark_pending(self) -> None:
        """控件里还有没应用的内容（页内提示用）。"""
        self._pending = True
        self._say("有未应用的输入；先应用或放弃再切换")

    def has_pending_input(self) -> bool:
        return self._pending

    def clear_pending(self) -> None:
        self._pending = False

    def _on_query_selected(self) -> None:
        self._refresh_detail()

    def reject(self) -> None:      # noqa: D401 - Qt 回调
        """取消前若有未应用输入，先确认（不静默丢作者的输入）。"""
        if self._changed:
            answer = QMessageBox.question(
                self, "放弃判定改动",
                "本次对查询图的改动还没采用，确定放弃吗？",
                QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Discard:
                return
        self._project = md._deep_copy(self._source_before)
        self._changed = False
        super().reject()
