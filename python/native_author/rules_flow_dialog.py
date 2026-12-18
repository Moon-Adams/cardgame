"""M025：流程与状态编辑页（独立 Qt 控件）。

契约与其它独立页一致：`project` / `changed` / `apply()` / `mark_pending()` /
`has_pending_input()` / `clear_pending()`；取消保留打开时那份工程。

模型全走 `rules_flow`（`read_flows` / `edit_flow` / `state_references`），
本控件不另写校验。**出口不在本页编辑**：出口写在查询图的 `expression.exits` 里
（归 `rules_query` / 判定页），本页只显示"某状态被哪些位置引用"。
「等待输入」在 0.2.9 不是作者字段，本页不给它做假控件。
"""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from . import material_document as md
from . import rules_flow as rf
from . import rules_flow_authoring as rfa


class FlowDialog(QDialog):
    """流程页：流程列表 + 状态列表 + 状态引用提示。"""

    def __init__(self, project: Mapping[str, Any],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("流程与状态")
        self.resize(720, 520)
        self._opened = md._deep_copy(dict(project))
        self._project = md._deep_copy(dict(project))
        self._changed = False
        self._pending = False
        self._build_ui()
        self._refresh_flows()

    # ── 对外契约 ────────────────────────────────────────────────────────
    @property
    def project(self) -> dict:
        return self._project

    @property
    def changed(self) -> bool:
        return bool(self._changed)

    def apply(self) -> bool:
        return bool(self._changed)

    def mark_pending(self) -> None:
        self._pending = True

    def has_pending_input(self) -> bool:
        return bool(self._pending)

    def clear_pending(self) -> None:
        self._pending = False

    def reject(self) -> None:            # noqa: N802 - Qt 接口
        if self._pending and not self._confirm_discard():
            return
        self._project = md._deep_copy(dict(self._opened))
        self._changed = False
        self._pending = False
        super().reject()

    def accept(self) -> None:            # noqa: N802 - Qt 接口
        if self._pending:
            self.hint.setText("还有未应用的输入：先点具体动作，再点确定。")
            return
        super().accept()

    def _confirm_discard(self) -> bool:
        from PySide6.QtWidgets import QMessageBox
        answer = QMessageBox.question(
            self, "放弃输入", "表单里有未应用的输入，确定放弃并关闭？",
            QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        return answer == QMessageBox.StandardButton.Discard

    # ── 界面 ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "流程的首个状态就是入口状态。删除仍在用的状态前，先解除事件与查询出口的引用。"
            "出口在判定页的查询图里编辑；「等待输入」由运行期报出，本页不配置。"))

        body = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("流程"))
        self.flow_list = QListWidget(self)
        left.addWidget(self.flow_list, 1)
        flow_bar = QHBoxLayout()
        self.create_flow_button = QPushButton("新建流程…")
        self.remove_flow_button = QPushButton("删流程")
        flow_bar.addWidget(self.create_flow_button)
        flow_bar.addWidget(self.remove_flow_button)
        flow_bar.addStretch(1)
        left.addLayout(flow_bar)
        body.addLayout(left, 1)

        right = QVBoxLayout()
        right.addWidget(QLabel("状态（顺序即入口先后）"))
        self.state_list = QListWidget(self)
        right.addWidget(self.state_list, 1)
        state_bar = QHBoxLayout()
        self.add_state_button = QPushButton("加状态…")
        self.remove_state_button = QPushButton("删状态")
        self.up_button = QPushButton("上移")
        self.down_button = QPushButton("下移")
        for one in (self.add_state_button, self.remove_state_button,
                    self.up_button, self.down_button):
            state_bar.addWidget(one)
        state_bar.addStretch(1)
        right.addLayout(state_bar)

        # M025 首次接线（C417 第 1、2 项）：状态改名与从状态建图。
        # 这两颗按钮只调已签模型（`rules_flow_authoring` 由返修持有，只读引用）。
        entry_bar = QHBoxLayout()
        self.rename_state_button = QPushButton("状态改名…")
        self.rename_state_button.setToolTip(
            "只改没有引用的状态；在用状态会保留原名并列出引用位置")
        self.build_query_button = QPushButton("从状态建图…")
        self.build_query_button.setToolTip(
            "先定位该状态已有的查询或牌型；没有图才新建，已有则显示集合与 ID")
        entry_bar.addWidget(self.rename_state_button)
        self.query_collection_box = QComboBox(self)
        self.query_collection_box.addItem("普通查询", "queries")
        self.query_collection_box.addItem("牌型字典", "patterns")
        self.query_collection_box.setAccessibleName("新条件图的集合")
        entry_bar.addWidget(self.query_collection_box)
        entry_bar.addWidget(self.build_query_button)
        entry_bar.addStretch(1)
        right.addLayout(entry_bar)

        self.reference_label = QLabel("")
        self.reference_label.setWordWrap(True)
        right.addWidget(self.reference_label)

        # M025 续作（C411-F 第 1 项）：选牌输入轮。声明挂在**流程**上：
        # `flows[].inputRounds[]`，不是事件字段，也不是作者包顶层。
        right.addWidget(QLabel("选牌输入轮（谁在哪个状态等待选牌）"))
        self.round_list = QListWidget(self)
        right.addWidget(self.round_list, 1)
        round_bar = QHBoxLayout()
        self.add_round_button = QPushButton("加/改输入轮…")
        self.drop_round_choice_button = QPushButton("清除选牌配置")
        round_bar.addWidget(self.add_round_button)
        round_bar.addWidget(self.drop_round_choice_button)
        round_bar.addStretch(1)
        right.addLayout(round_bar)
        right.addWidget(QLabel(
            "「等待输入」是运行期报出的；这里配的是作者声明：轮 ID、状态、参与者、"
            "选牌字段与各人取牌区（mode 固定 all）。"))
        body.addLayout(right, 1)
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

        self.flow_list.itemSelectionChanged.connect(self._refresh_states)
        self.state_list.itemSelectionChanged.connect(self._refresh_reference)
        self.create_flow_button.clicked.connect(self.create_flow)
        self.remove_flow_button.clicked.connect(self.remove_flow)
        self.add_state_button.clicked.connect(self.add_state)
        self.remove_state_button.clicked.connect(self.remove_state)
        self.up_button.clicked.connect(lambda: self.move_state(-1))
        self.down_button.clicked.connect(lambda: self.move_state(1))
        self.rename_state_button.clicked.connect(self.rename_state)
        self.build_query_button.clicked.connect(self.build_state_query)
        self.add_round_button.clicked.connect(self.edit_round)
        self.drop_round_choice_button.clicked.connect(self.drop_round_choice)
        self.round_list.itemSelectionChanged.connect(self._refresh_round)

    # ── 刷新 ────────────────────────────────────────────────────────────
    def _refresh_flows(self, select: str | None = None) -> None:
        self.flow_list.blockSignals(True)
        self.flow_list.clear()
        for one in rf.read_flows(self._project):
            item = QListWidgetItem(
                f"{one['flowId']}（{len(one['states'])} 个状态，"
                f"入口 {one['entry']}，事件 {', '.join(one['events']) or '无'}）")
            item.setData(Qt.ItemDataRole.UserRole, one["flowId"])
            self.flow_list.addItem(item)
        self.flow_list.blockSignals(False)
        if select is not None:
            for row in range(self.flow_list.count()):
                if self.flow_list.item(row).data(
                        Qt.ItemDataRole.UserRole) == select:
                    self.flow_list.setCurrentRow(row)
                    break
        if self.flow_list.currentRow() < 0 and self.flow_list.count() > 0:
            self.flow_list.setCurrentRow(0)
        self._refresh_states()

    def _current_flow(self) -> str | None:
        item = self.flow_list.currentItem()
        return None if item is None else (
            item.data(Qt.ItemDataRole.UserRole) or None)

    def _refresh_states(self) -> None:
        flow_id = self._current_flow()
        self.state_list.clear()
        if flow_id is None:
            self._refresh_reference()
            return
        for one in rf.read_flows(self._project):
            if one["flowId"] != flow_id:
                continue
            for index, state in enumerate(one["states"]):
                label = f"{index + 1}. {state}"
                if state == one["entry"]:
                    label += "（入口）"
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, state)
                self.state_list.addItem(item)
            break
        self._refresh_reference()
        self._refresh_rounds()

    def _refresh_rounds(self) -> None:
        """列出选中流程的输入轮（顺序即文档顺序）。"""
        flow_id = self._current_flow()
        self.round_list.blockSignals(True)
        self.round_list.clear()
        if flow_id is not None:
            for one in rfa.read_input_rounds(self._project, flow_id):
                people = "、".join(str(x) for x in
                                   one.get("participantRefs") or []) or "（无）"
                choice = one.get("cardChoice")
                label = (f"{one.get('id')} → 状态 {one.get('stateId')}"
                         f"｜参与者 {people}")
                if isinstance(choice, dict):
                    regions = "、".join(
                        f"{k}→{v}" for k, v in
                        (choice.get("regionByPlayer") or {}).items())
                    label += f"｜{choice.get('inputField')}（{regions}）"
                else:
                    label += "｜未配选牌字段"
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, one.get("id"))
                self.round_list.addItem(item)
        self.round_list.blockSignals(False)
        self._refresh_round()

    def _current_round(self) -> str | None:
        item = self.round_list.currentItem()
        return None if item is None else (
            item.data(Qt.ItemDataRole.UserRole) or None)

    def _refresh_round(self) -> None:
        round_id = self._current_round()
        if round_id is None:
            return
        flow_id = self._current_flow()
        if flow_id is None:
            return
        one = rfa.read_input_round(self._project, flow_id, round_id)
        if one is None:
            return
        self.hint.setText(
            f"选中的轮 {round_id} 声明在状态 {one.get('stateId')} 上；"
            f"该状态在改动前会先解除这一轮的引用。")
        self.hint.setStyleSheet("color:#333;")
        # 选中该轮对应的状态，作者能直接看到它在流程里的位置
        if one.get("stateId"):
            self.select_state(one["stateId"])

    def select_state(self, state_id: str) -> None:
        for row in range(self.state_list.count()):
            item = self.state_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == state_id:
                self.state_list.setCurrentRow(row)
                return

    def _current_state(self) -> str | None:
        item = self.state_list.currentItem()
        return None if item is None else (
            item.data(Qt.ItemDataRole.UserRole) or None)

    def _refresh_reference(self) -> None:
        flow_id = self._current_flow()
        state_id = self._current_state()
        if flow_id is None or state_id is None:
            self.reference_label.setText("")
            return
        refs = rf.state_references(self._project, flow_id, state_id)
        if not refs:
            self.reference_label.setText(f"{state_id}：没有被引用，可以删除。")
            self.reference_label.setStyleSheet("color:#1a6b1a;")
            return
        self.reference_label.setText(
            f"{state_id} 仍在用（{len(refs)} 处）：" + "；".join(refs[:4]))
        self.reference_label.setStyleSheet("color:#b00020;")

    # ── 动作 ────────────────────────────────────────────────────────────
    def _adopt(self, result, select: str | None = None) -> bool:
        if not result.ok:
            self.hint.setText("被拒：" + "；".join(
                str(one) for one in result.diagnostics[:2]))
            self.hint.setStyleSheet("color:#b00020;")
            return False
        self._project = result.package
        self._changed = True
        self._pending = False
        self._refresh_flows(select)
        self.hint.setText("已应用为草稿；保存才落盘。")
        self.hint.setStyleSheet("color:#1a6b1a;")
        return True

    def create_flow(self) -> bool:
        flow_id, ok = QInputDialog.getText(self, "新建流程", "流程 id：")
        if not ok or not flow_id.strip():
            self.hint.setText("已取消新建流程")
            return False
        states, ok2 = QInputDialog.getText(
            self, "新建流程",
            "状态顺序（逗号分隔，首项为入口）：")
        if not ok2 or not states.strip():
            self.hint.setText("已取消新建流程")
            return False
        ordered = [one.strip() for one in states.split(",") if one.strip()]
        return self._adopt(rf.edit_flow(self._project, flow_id.strip(), "create",
                                        states=ordered), flow_id.strip())

    def remove_flow(self) -> bool:
        flow_id = self._current_flow()
        if flow_id is None:
            self.hint.setText("先选一个流程")
            return False
        return self._adopt(rf.edit_flow(self._project, flow_id, "remove"))

    def add_state(self) -> bool:
        flow_id = self._current_flow()
        if flow_id is None:
            self.hint.setText("先选一个流程")
            return False
        state, ok = QInputDialog.getText(self, "加状态", "状态 id：")
        if not ok or not state.strip():
            self.hint.setText("已取消加状态")
            return False
        return self._adopt(rf.edit_flow(self._project, flow_id, "add_state",
                                        states=[state.strip()]), flow_id)

    def remove_state(self) -> bool:
        flow_id = self._current_flow()
        state_id = self._current_state()
        if flow_id is None or state_id is None:
            self.hint.setText("先选一个状态")
            return False
        return self._adopt(rf.edit_flow(self._project, flow_id, "remove_state",
                                        states=[state_id]), flow_id)

    def move_state(self, delta: int) -> bool:
        flow_id = self._current_flow()
        state_id = self._current_state()
        if flow_id is None or state_id is None:
            self.hint.setText("先选一个状态")
            return False
        current = next((one["states"] for one in rf.read_flows(self._project)
                        if one["flowId"] == flow_id), [])
        if state_id not in current:
            self.hint.setText("状态不在当前流程里")
            return False
        index = current.index(state_id)
        target = index + delta
        if target < 0 or target >= len(current):
            self.hint.setText("已经到边界，不能继续移动")
            return False
        ordered = list(current)
        ordered[index], ordered[target] = ordered[target], ordered[index]
        return self._adopt(rf.edit_flow(self._project, flow_id,
                                        "reorder_states", states=ordered),
                           flow_id)

    # ── 状态改名与从状态建图（M025 首次接线 / C417 第 1、2 项）──────────
    def rename_state(self) -> bool:
        """改名一个**没有引用**的状态。

        成功后仍选中**同位置的新名**（作者不用再找回原处）；在用状态**保留原名**
        并显示引用位置——这是 C417 明确要求的两条。
        """
        flow_id = self._current_flow()
        state_id = self._current_state()
        if flow_id is None or state_id is None:
            self.hint.setText("先选一个状态")
            self.hint.setStyleSheet("color:#b00020;")
            return False
        states = next((one["states"] for one in rf.read_flows(self._project)
                       if one["flowId"] == flow_id), [])
        position = states.index(state_id) if state_id in states else -1
        new_name, ok = QInputDialog.getText(
            self, "状态改名", f"把 {state_id} 改名为：", text=state_id)
        if not ok or not new_name.strip():
            self.hint.setText("已取消改名")
            return False
        result = rfa.rename_state(self._project, flow_id, state_id,
                                  new_name.strip())
        if not result.ok:
            detail = result.diagnostics[0] if result.diagnostics else {}
            self.hint.setText("被拒：" + str(detail.get("message") or detail))
            self.hint.setStyleSheet("color:#b00020;")
            if detail.get("code") == "RENAME-006":
                # 在用：保留原名，并让引用位置显示出来
                self.select_state(state_id)
                self._refresh_reference()
            return False
        self._project = result.package
        self._changed = True
        self._pending = False
        self._refresh_flows(flow_id)
        # **仍选中同位置的新名**
        after = next((one["states"] for one in rf.read_flows(self._project)
                      if one["flowId"] == flow_id), [])
        wanted = new_name.strip()
        if 0 <= position < len(after) and after[position] == wanted:
            self.select_state(wanted)
        else:
            self.select_state(wanted)
        self.hint.setText(f"已把 {state_id} 改名为 {wanted}（草稿，保存才落盘）")
        self.hint.setStyleSheet("color:#1a6b1a;")
        return True

    def build_state_query(self) -> bool:
        """从所选状态建首个条件图；**已有图就只定位并显示**，不建竞争图。"""
        flow_id = self._current_flow()
        state_id = self._current_state()
        if flow_id is None or state_id is None:
            self.hint.setText("先选一个状态")
            self.hint.setStyleSheet("color:#b00020;")
            return False

        # ① 先定位：跨 `queries` 与 `patterns` 查该状态的既有图
        lookup = rfa.find_state_queries_across(self._project, flow_id, state_id)
        if lookup["ids"]:
            listed = "、".join(
                f"{one}（{'牌型' if where == 'patterns' else '查询'}）"
                for one, where in zip(lookup["ids"], lookup["collections"]))
            self.hint.setText(
                f"状态 {flow_id}/{state_id} 已有条件图：{listed}——"
                f"请改为编辑该图，不再新建竞争图。")
            self.hint.setStyleSheet("color:#b00020;")
            self._notify_existing(lookup)
            return False
        if lookup["diagnostics"]:
            self.hint.setText("定位失败：" + str(
                lookup["diagnostics"][0].get("message")))
            self.hint.setStyleSheet("color:#b00020;")
            return False

        states = next((one["states"] for one in rf.read_flows(self._project)
                       if one["flowId"] == flow_id), [])
        target, ok = QInputDialog.getItem(
            self, "从状态建图", f"{state_id} 的出口目标状态：", states, 0, False)
        if not ok or not target:
            self.hint.setText("已取消建图（工程未改动）")
            return False
        query_id, ok2 = QInputDialog.getText(
            self, "从状态建图", "新图 ID：")
        if not ok2 or not query_id.strip():
            self.hint.setText("已取消建图（工程未改动）")
            return False
        condition, ok3 = QInputDialog.getItem(
            self, "从状态建图", "初始条件：", ["true", "false"], 0, False)
        if not ok3 or not condition:
            self.hint.setText("已取消建图（工程未改动）")
            return False

        result = rfa.build_state_query(
            self._project, query_id=query_id.strip(), flow_id=flow_id,
            state_id=state_id, target=target, condition=condition,
            collection=self.query_collection_box.currentData())
        if not result.ok:
            detail = result.diagnostics[0] if result.diagnostics else {}
            self.hint.setText("被拒：" + str(detail.get("message") or detail))
            self.hint.setStyleSheet("color:#b00020;")
            return False
        self._project = result.package
        self._changed = True
        self._pending = False
        self._refresh_flows(flow_id)
        self.select_state(state_id)
        self.hint.setText(
            f"已为 {flow_id}/{state_id} 建图 {query_id.strip()}"
            f"（出口 go → {target}）；草稿，保存才落盘。")
        self.hint.setStyleSheet("color:#1a6b1a;")
        return True

    def _notify_existing(self, lookup: dict) -> None:
        """已有图时把集合与 ID 也写进引用提示，作者能直接看到在哪。"""
        self.reference_label.setText(
            "已有条件图：" + "、".join(
                f"{one}（{'牌型' if where == 'patterns' else '查询'}）"
                for one, where in zip(lookup["ids"], lookup["collections"])))
        self.reference_label.setStyleSheet("color:#b00020;")

    # ── 选牌输入轮（M025 续作 / C411-F 第 1 项）────────────────────────
    def edit_round(self) -> bool:
        """配一轮：轮 ID、状态、参与者、选牌字段、各人取牌区。"""
        flow_id = self._current_flow()
        if flow_id is None:
            self.hint.setText("先选一个流程")
            return False
        states = next((one["states"] for one in rf.read_flows(self._project)
                       if one["flowId"] == flow_id), [])
        if not states:
            self.hint.setText("流程还没有状态，先加状态")
            return False
        current = self._current_round()
        existing = (rfa.read_input_round(self._project, flow_id, current)
                    if current else None)

        round_id, ok = QInputDialog.getText(
            self, "选牌输入轮", "轮 ID：", text=str((existing or {}).get("id") or ""))
        if not ok or not round_id.strip():
            self.hint.setText("已取消输入轮")
            return False
        default_state = str((existing or {}).get("stateId") or states[0])
        index = states.index(default_state) if default_state in states else 0
        state_id, ok2 = QInputDialog.getItem(
            self, "选牌输入轮", "在哪个状态等待：", states, index, False)
        if not ok2 or not state_id:
            self.hint.setText("已取消输入轮")
            return False
        default_people = ", ".join(
            str(one) for one in (existing or {}).get("participantRefs") or [])
        people, ok3 = QInputDialog.getText(
            self, "选牌输入轮", "参与者（逗号或空格分隔）：",
            text=default_people)
        if not ok3:
            self.hint.setText("已取消输入轮")
            return False
        # 照 `pageState.ts::applyInputRound` 的顺序：**先**校验形状与必填，
        # 再处理 cardChoice。否则参与者写成重复值，作者还要白填一遍取牌区。
        refs = rfa.parse_participants(people)
        early = []
        if not refs:
            early.append("参与者不能为空")
        duplicated = sorted({one for one in refs if refs.count(one) > 1})
        if duplicated:
            early.append(f"参与者重复：{'、'.join(duplicated)}")
        if early:
            self.hint.setText("被拒：" + "；".join(early))
            self.hint.setStyleSheet("color:#b00020;")
            return False

        choice = (existing or {}).get("cardChoice")
        has_choice = isinstance(choice, dict)
        field_default = str((choice or {}).get("inputField") or "cardId")
        field, ok4 = QInputDialog.getText(
            self, "选牌输入轮", "选牌输入字段（通常是 cardId）：",
            text=field_default)
        if not ok4:
            self.hint.setText("已取消输入轮")
            return False

        mapping: dict[str, str] = {}
        for player in refs:
            previous = str(((choice or {}).get("regionByPlayer") or {})
                           .get(player) or "tableA")
            region, ok5 = QInputDialog.getText(
                self, "选牌输入轮", f"参与者 {player} 的取牌区：",
                text=previous)
            if not ok5:
                self.hint.setText("已取消输入轮")
                return False
            mapping[player] = region.strip()

        declaration: dict = {
            "id": round_id.strip(), "stateId": state_id,
            "participants": people,
            "cardChoice": {"inputField": field.strip(),
                           "regionByPlayer": mapping},
        }
        if not field.strip():
            declaration["cardChoice"]["inputField"] = ""
        result = rfa.edit_input_round(self._project, flow_id, declaration)
        return self._adopt_round(result, flow_id)

    def drop_round_choice(self) -> bool:
        """把选中轮的 `cardChoice` **明确删除**（`null` 三态里的那一态）。"""
        flow_id = self._current_flow()
        round_id = self._current_round()
        if flow_id is None or round_id is None:
            self.hint.setText("先在列表里选一轮")
            return False
        one = rfa.read_input_round(self._project, flow_id, round_id)
        if one is None:
            self.hint.setText("这一轮不存在")
            return False
        result = rfa.edit_input_round(self._project, flow_id, {
            "id": round_id, "stateId": one.get("stateId"),
            "participants": list(one.get("participantRefs") or []),
            "cardChoice": None})
        return self._adopt_round(result, flow_id)

    def _adopt_round(self, result, flow_id: str) -> bool:
        if not result.ok:
            self.hint.setText("被拒：" + "；".join(
                str(one.get("message") or one) for one in
                result.diagnostics[:2]))
            self.hint.setStyleSheet("color:#b00020;")
            return False
        self._project = result.package
        self._changed = True
        self._pending = False
        self._refresh_flows(flow_id)
        self.hint.setText("输入轮已应用为草稿；保存才落盘。")
        self.hint.setStyleSheet("color:#1a6b1a;")
        return True

