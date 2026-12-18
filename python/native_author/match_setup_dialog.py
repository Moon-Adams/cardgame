"""Edit the opening table setup as a single author transaction."""
from __future__ import annotations

from typing import Any, Mapping

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from . import match_rules
from .card_ui import label, style_dialog, tone
from .first_use_seats import edit_seats
from .material_document import Diagnostic


class MatchSetupDialog(QDialog):
    def __init__(self, project: Mapping[str, Any],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project = project
        self.candidate: dict[str, Any] | None = None
        document = project["document"]
        definitions = document.get("definitions") or []
        opening = document.get("initialSetup") or {}
        table_setup = opening.get("tableSetup") or {}
        players = [definition["id"] for definition in definitions
                   if definition["kind"] == "player"]
        self._relations = {
            (row["kind"], row["id"]): {**row, "controllers": list(row["controllers"])}
            for row in table_setup.get("relations", [])
        }

        self.setWindowTitle("开局配置")
        self.resize(520, 420)
        layout = QVBoxLayout(self)
        style_dialog(self, "开局配置", "应用后可在规则编辑器中保存到工程文件。")
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(7)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.tabs.addTab(self._seat_page(players, table_setup.get("seats", {})), "席位")
        self._build_relations(players, definitions, opening)

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        tone(self.status, "error")
        self.status.hide()
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.submit_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.submit_button.setText("应用")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _seat_page(self, players: list[str], seats: Mapping[str, str]) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        hint = label("填写互不重复的席位名称。留空表示暂未入座。", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.add_seats_button = QPushButton("批量创建玩家席位…")
        self.add_seats_button.setAutoDefault(False)
        self.add_seats_button.clicked.connect(self._add_seats)
        layout.addWidget(self.add_seats_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.seat_fields: dict[str, QLineEdit] = {}
        if players:
            rows = QWidget()
            form = QFormLayout(rows)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            for player in players:
                field = QLineEdit(seats.get(player, ""))
                field.setAccessibleName(f"{player}的席位")
                field.setPlaceholderText("暂未入座")
                player_label = QLabel()
                player_label.setTextFormat(Qt.TextFormat.PlainText)
                player_label.setText(player)
                player_label.setWordWrap(True)
                player_label.setBuddy(field)
                form.addRow(player_label, field)
                self.seat_fields[player] = field
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(rows)
            layout.addWidget(scroll)
        else:
            layout.addWidget(label("玩家席位还未建立。", "muted"))
            layout.addStretch()
        return page

    def _add_seats(self):
        seats = {player: field.text() for player, field in self.seat_fields.items()
                 if field.text().strip()}
        staged = match_rules.apply_setup_rules(self._project, {
            "version": "table-setup/1", "seats": seats, "relations": list(self._relations.values()),
        })
        if not staged.ok:
            self._show_diagnostics(staged.diagnostics)
            return
        candidate = edit_seats(staged.package, self)
        if candidate is None:
            return
        self._project = candidate
        document = candidate["document"]
        seats = dict(document["initialSetup"]["tableSetup"]["seats"])
        seats.update({player: field.text() for player, field in self.seat_fields.items()})
        players = [row["id"] for row in document["definitions"] if row["kind"] == "player"]
        old_page = self.tabs.widget(0)
        self.tabs.removeTab(0)
        self.tabs.insertTab(0, self._seat_page(players, seats), "席位")
        self.tabs.setCurrentIndex(0)
        old_page.deleteLater()
        known = {self.owner.itemData(index) for index in range(self.owner.count())}
        with QSignalBlocker(self.owner), QSignalBlocker(self.controllers):
            for player in players:
                if player not in known:
                    self._add_relation_player(player)
        self.owner.setEnabled(self.target.isEnabled())
        self.controllers.setEnabled(self.target.isEnabled())
        self.status.hide()

    def _add_relation_player(self, player):
        self.owner.addItem(player, player)
        item = QListWidgetItem(player)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Unchecked)
        self.controllers.addItem(item)

    def _build_relations(self, players: list[str], definitions: list,
                         opening: Mapping[str, Any]) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(form)

        self.target = QComboBox()
        self.owner = QComboBox()
        for box in (self.target, self.owner):
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)

        for definition in definitions:
            if definition["kind"] == "region":
                target_id = definition["id"]
                self.target.addItem(f"区域 · {target_id}", ("region", target_id))
        for key, caption in (("cards", "卡牌"), ("materials", "物料")):
            for instance in opening.get(key) or []:
                target_id = instance["id"]
                self.target.addItem(f"{caption} · {target_id}", ("material", target_id))

        self.target.setAccessibleName("开局关系目标")
        self.owner.setAccessibleName("归属人")
        self.owner.addItem("无归属", None)
        self.controllers = QListWidget()
        self.controllers.setAccessibleName("控制者，可多选")
        for player in players:
            self._add_relation_player(player)
        form.addRow("目标", self.target)
        form.addRow("归属人", self.owner)
        hint = label("例如，牌归甲所有，开局由乙控制。这里记录开局关系，操作权限由游戏规则决定。",
                     "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        controllers_label = QLabel("控制者（可多选或留空）")
        controllers_label.setBuddy(self.controllers)
        layout.addWidget(controllers_label)
        layout.addWidget(self.controllers, 1)

        has_targets = self.target.count() > 0
        self.target.setEnabled(has_targets)
        self.owner.setEnabled(has_targets and bool(players))
        self.controllers.setEnabled(has_targets and bool(players))
        if not has_targets:
            layout.addWidget(label("请先添加区域或登记开局物料。", "muted"))
        elif not players:
            layout.addWidget(label("请先添加玩家。", "muted"))
        self.target.currentIndexChanged.connect(self._load_relation)
        self.owner.currentIndexChanged.connect(self._change_owner)
        self.controllers.itemChanged.connect(self._change_controller)
        self._load_relation()
        self.tabs.addTab(page, "归属与控制")

    def _load_relation(self) -> None:
        relation = self._relations.get(self.target.currentData(), {})
        self.target.setToolTip(self.target.currentText())
        with QSignalBlocker(self.owner), QSignalBlocker(self.controllers):
            owner_index = self.owner.findData(relation.get("owner"))
            self.owner.setCurrentIndex(max(0, owner_index))
            for index in range(self.controllers.count()):
                item = self.controllers.item(index)
                checked = item.text() in relation.get("controllers", ())
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)

    def _current_relation(self) -> dict[str, Any]:
        kind, target_id = self.target.currentData()
        return self._relations.setdefault(
            (kind, target_id),
            {"kind": kind, "id": target_id, "owner": None, "controllers": []})

    def _change_owner(self) -> None:
        relation = self._current_relation()
        relation["owner"] = self.owner.currentData()
        self._remove_empty_relation(relation)

    def _change_controller(self, item: QListWidgetItem) -> None:
        relation = self._current_relation()
        controllers = relation["controllers"]
        player = item.text()
        if item.checkState() == Qt.CheckState.Checked and player not in controllers:
            controllers.append(player)
        elif item.checkState() == Qt.CheckState.Unchecked and player in controllers:
            controllers.remove(player)
        self._remove_empty_relation(relation)

    def _remove_empty_relation(self, relation: dict[str, Any]) -> None:
        if relation["owner"] is None and not relation["controllers"]:
            del self._relations[(relation["kind"], relation["id"])]

    def accept(self) -> None:
        seats = {player: field.text() for player, field in self.seat_fields.items()
                 if field.text().strip()}
        result = match_rules.apply_setup_rules(self._project, {
            "version": "table-setup/1",
            "seats": seats,
            "relations": list(self._relations.values()),
        })
        if not result.ok:
            self._show_diagnostics(result.diagnostics)
            return
        self.candidate = result.package
        super().accept()

    def _show_diagnostics(self, problems: list[Diagnostic]) -> None:
        message = "应用失败，请检查开局配置。"
        if problems:
            first = problems[0]
            message = first.message
            player = first.path.removeprefix("$.document.initialSetup.tableSetup.seats.")
            field = self.seat_fields.get(player)
            if field is not None and player != first.path:
                message = f"请修改{player}的席位“{field.text()}”。{message}。"
                self.tabs.setCurrentIndex(0)
                field.setFocus()
                field.selectAll()
            if len(problems) > 1:
                message += f"（另有 {len(problems) - 1} 项）"
        self.status.setText(message)
        self.status.setToolTip("\n".join(str(problem) for problem in problems))
        self.status.show()
