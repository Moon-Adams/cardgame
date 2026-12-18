"""Qt authoring and read-only debug history for committed round scores."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLineEdit,
    QListWidget, QListWidgetItem, QTableWidget, QTableWidgetItem,
    QVBoxLayout,
)

from rules_v1.compiler.host_fields import FieldError, LIMIT
from rules_v1.compiler.round_score import KIND

from .card_ui import style_dialog
from .host_fields_dialog import _buttons, _choices, _notice, _number, _options, _scroll_form
from .host_rules import supported
from .input_dialog import _button, _live_session
from .round_score_rules import (
    METRICS, ScoreRuleEdit, apply_score_rule, result_events, score_fields, score_rules, score_sources,
)


_ITEM_ID = Qt.ItemDataRole.UserRole
_AUDIENCES = {None: "不显示", "public": "公开", "self": "仅本人"}


def _pick(combo, choices, preferred=None, *, missing=None):
    rows = [("请选择", None), *choices]
    if preferred is not None and not any(data == preferred for _, data in rows):
        rows.append((f"不可用 · {missing}", preferred))
    _options(combo, rows, preferred)


class ScoreTermRow(QGroupBox):
    def __init__(self, parent, value, audience):
        super().__init__(parent)
        self.setTitle("计分项")
        form = QFormLayout(self)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.identifier = QLineEdit(value.get("id", ""))
        self.identifier.setMaxLength(64)
        self.identifier.setPlaceholderText("以英文字母开头")
        self.source = _choices({})
        self.weight = QLineEdit(str(value.get("weight", 1)))
        self.audience = _choices(_AUDIENCES)
        self.audience.setCurrentIndex(self.audience.findData(audience))
        for label, control in (("计分项编号", self.identifier), ("查询输出", self.source),
                               ("权重", self.weight), ("项分可见性", self.audience)):
            form.addRow(label, control)
        _button(form, "移除此项", lambda: parent.remove_term(self))

    def set_sources(self, sources, current):
        _pick(self.source, [(f"{query} → {output}", (query, output)) for query, output in sources],
              current, missing=" → ".join(current) if current else None)

    def value(self):
        identifier = self.identifier.text().strip()
        selected = self.source.currentData()
        if not identifier or selected is None:
            raise ValueError("每个计分项都需要填写编号并选择查询输出。")
        return {"id": identifier, "source": {"queryId": selected[0], "output": selected[1]},
                "weight": _number(self.weight.text(), "权重")}


class ScoreRuleForm(QDialog):
    def __init__(self, project, original=None, parent=None):
        super().__init__(parent)
        self.project = project
        self.original = original
        self.edit = None
        self.setWindowTitle("轮积分规则")
        self.resize(540, 620)
        layout = QVBoxLayout(self)
        style_dialog(self, "轮积分规则", "在已配置事件的结果段起点，按各项加权累计每位玩家的积分。")
        form = _scroll_form(layout)
        row = original or {}
        editing = row.get("id")
        placement = row.get("placement", {})
        events = result_events(project, editing)
        self.identifier = QLineEdit(editing or "")
        self.identifier.setMaxLength(128)
        self.identifier.setReadOnly(original is not None)
        self.version = QLineEdit(row.get("ruleVersion", "1"))
        self.version.setMaxLength(128)
        self.flow = _choices({})
        flow_ids = list(dict.fromkeys(event["flowId"] for event in events))
        selected_flow = placement.get("settlementFlowId")
        _pick(self.flow, [(value, value) for value in flow_ids], selected_flow, missing=selected_flow)
        self.event = _choices({})
        self.events = events
        self._set_events(placement.get("eventId"))
        self.flow.currentIndexChanged.connect(lambda: self._set_events())
        self.field = _choices({})
        field = (row["scoreField"], row["unit"]) if original is not None else None
        _pick(self.field, [(f"{name}（{unit}）", (name, unit)) for name, unit in score_fields(project, editing)],
              field, missing=" · ".join(field) if field else None)
        self.minimum = QLineEdit(str(row.get("totalRange", {}).get("min", -LIMIT)))
        self.maximum = QLineEdit(str(row.get("totalRange", {}).get("max", LIMIT)))
        self.direction = _choices({"desc": "高分在前", "asc": "低分在前"})
        self.direction.setCurrentIndex(self.direction.findData(row.get("ranking", {}).get("direction", "desc")))
        ties = _notice()
        ties.setText("同分同名次，后续名次跳位（1、1、3）。")
        for label, control in (("规则编号", self.identifier), ("规则版本", self.version),
                               ("结算流程", self.flow), ("结算事件", self.event),
                               ("玩家积分属性", self.field), ("最低累计分数", self.minimum),
                               ("最高累计分数", self.maximum), ("名次方向", self.direction),
                               ("并列名次", ties)):
            form.addRow(label, control)

        view = {entry["field"]: entry["audience"] for entry in row.get("view", ())}
        self.metrics = {}
        for name, label in METRICS.items():
            picker = _choices(_AUDIENCES)
            picker.setCurrentIndex(picker.findData(view.get(name)))
            self.metrics[name] = picker
            form.addRow(f"{label}可见性", picker)

        self.terms = []
        terms = QGroupBox("计分项")
        self.term_layout = QVBoxLayout(terms)
        form.addRow(terms)
        self.add_term_button = _button(self.term_layout, "添加计分项", self.add_term)
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "确认规则")
        try:
            self.sources = score_sources(project)
        except FieldError as error:
            self.sources = []
            self.status.setText(str(error))
        for term in row.get("terms", ()) or ({},):
            self.add_term(term, view.get(f"term.{term.get('id')}"))
        self.field.currentIndexChanged.connect(self._refresh_sources)

    def _set_events(self, selected=None):
        rows = [(f"{row['id']} · {state}" if state else row["id"], row["id"])
                for row in self.events if row["flowId"] == self.flow.currentData()
                for state in ((row.get("binding") or {}).get("state"),)]
        _pick(self.event, rows, selected, missing=selected)

    def _matching_sources(self):
        field = self.field.currentData()
        unit = field[1] if field else None
        return [(query, output) for query, output, output_unit in self.sources
                if field and (output_unit is None or output_unit == unit)]

    def _refresh_sources(self):
        choices = self._matching_sources()
        for term in self.terms:
            term.set_sources(choices, term.source.currentData())

    def add_term(self, value=None, audience=None):
        if len(self.terms) == 32:
            return
        value = value or {}
        term = ScoreTermRow(self, value, audience)
        source = value.get("source")
        preferred = (source["queryId"], source["output"]) if source else None
        term.set_sources(self._matching_sources(), preferred)
        self.term_layout.insertWidget(len(self.terms), term)
        self.terms.append(term)
        self.add_term_button.setEnabled(len(self.terms) < 32)

    def remove_term(self, term):
        self.terms.remove(term)
        self.term_layout.removeWidget(term)
        term.hide()
        term.deleteLater()
        self.add_term_button.setEnabled(True)

    def _rule(self):
        identifier = self.identifier.text().strip()
        version = self.version.text().strip()
        flow, event, field = self.flow.currentData(), self.event.currentData(), self.field.currentData()
        if not identifier or not version or flow is None or event is None or field is None:
            raise ValueError("请填写规则编号和版本，选择结算流程、事件和玩家积分属性。")
        if not self.terms:
            raise ValueError("请添加至少一个计分项。")
        terms = [term.value() for term in self.terms]
        disclosed = {name: picker.currentData() for name, picker in self.metrics.items()}
        disclosed.update((f"term.{value['id']}", term.audience.currentData())
                         for value, term in zip(terms, self.terms))
        # Existing declarations may choose a different stable order for I6 fields.
        previous = [view["field"] for view in (self.original or {}).get("view", ())]
        ordered = dict.fromkeys([*previous, *disclosed])
        view = [{"field": name, "audience": disclosed[name]} for name in ordered if disclosed.get(name)]
        return {
            "kind": KIND, "id": identifier, "ruleVersion": version,
            "placement": {"settlementFlowId": flow, "eventId": event, "segment": "result", "at": "start"},
            "scoreField": field[0], "unit": field[1],
            "totalRange": {"min": _number(self.minimum.text(), "最低累计分数"),
                           "max": _number(self.maximum.text(), "最高累计分数")},
            "terms": terms, "ranking": {"by": "total", "direction": self.direction.currentData(),
                                        "ties": "competition"},
            "view": view,
        }

    def accept(self):
        try:
            row = self._rule()
        except ValueError as error:
            self.status.setText(str(error))
            return
        edit = ScoreRuleEdit(row["id"], row, create=self.original is None)
        result = apply_score_rule(self.project, edit)
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.edit, self.project = edit, result.package
        super().accept()


class RoundScoreEditorDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.original = self.project = project
        self.setWindowTitle("轮积分配置")
        self.resize(560, 400)
        layout = QVBoxLayout(self)
        style_dialog(self, "轮积分配置", "设置结算事件、计分来源和积分展示范围。")
        self.rows = QListWidget()
        self.rows.setAccessibleName("已配置的轮积分规则")
        layout.addWidget(self.rows, 1)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.add = _button(actions, "新增规则…", lambda: self.open_form(False))
        self.edit_button = _button(actions, "编辑…", lambda: self.open_form(True))
        self.remove = _button(actions, "移除", self.remove_rule)
        actions.addStretch()
        self.status = _notice()
        layout.addWidget(self.status)
        self.confirm = _buttons(layout, self, "应用到工程")
        self.rows.currentItemChanged.connect(self._sync)
        self.rows.itemDoubleClicked.connect(lambda: self.open_form(True))
        self.refresh()

    @property
    def changed(self):
        return self.project != self.original

    def _selection(self):
        item = self.rows.currentItem()
        return item.data(_ITEM_ID) if item else None

    def _sync(self):
        selected = self._selection() is not None
        self.edit_button.setEnabled(selected)
        self.remove.setEnabled(selected)
        self.confirm.setEnabled(self.changed)

    def refresh(self, preferred=None):
        rules = score_rules(self.project)
        self.rows.clear()
        for row in rules:
            placement = row["placement"]
            label = f"{row['id']} · {placement['settlementFlowId']} / {placement['eventId']}"
            item = QListWidgetItem(label, self.rows)
            item.setToolTip(label)
            item.setData(_ITEM_ID, row["id"])
            if row["id"] == preferred:
                self.rows.setCurrentItem(item)
        if self.rows.count() and self.rows.currentItem() is None:
            self.rows.setCurrentRow(0)
        reason = ""
        if not result_events(self.project):
            reason = "新增规则需要尚未使用且已保存结果段的事件。"
        elif not score_fields(self.project):
            reason = "新增规则需要所有玩家具有同路径、同单位、可增加且有初值的整数属性。"
        else:
            try:
                if not score_sources(self.project):
                    reason = "新增规则需要无参数、逐人输出 playerRef 和整数 value 的查询。"
            except FieldError as error:
                reason = str(error)
        self.add.setEnabled(not reason)
        self.status.setText(reason or ("" if rules else "此工程还没有轮积分规则。"))
        self._sync()

    def open_form(self, existing):
        row = None
        if existing:
            row = next((row for row in score_rules(self.project) if row["id"] == self._selection()), None)
            if row is None:
                return
        form = ScoreRuleForm(self.project, row, self)
        try:
            if form.exec() == QDialog.DialogCode.Accepted:
                self.project = form.project
                self.refresh(form.edit.rule_id)
        finally:
            form.deleteLater()

    def remove_rule(self):
        identifier = self._selection()
        if identifier is None:
            return
        result = apply_score_rule(self.project, ScoreRuleEdit(identifier, None))
        if not result.ok:
            self.status.setText(str(result.diagnostics[0]))
            return
        self.project = result.package
        self.refresh()


class RoundScoreInspectorDialog(QDialog):
    def __init__(self, window, control):
        super().__init__(window)
        self.window = window
        self.control = control
        self.records = ()
        self.setWindowTitle("轮积分历史")
        self.resize(635, 515)
        layout = QVBoxLayout(self)
        style_dialog(self, "轮积分历史", "作者调试视角。查看本局已提交的总分、并列排名与计分来源。")
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.record_picker = _choices({})
        form.addRow("结算记录", self.record_picker)
        layout.addLayout(form)
        _button(layout, "刷新对局数据", self.refresh)
        self.status = _notice()
        layout.addWidget(self.status)
        self.scores = QTableWidget(0, 5)
        self.scores.setHorizontalHeaderLabels(["玩家", "结算前", "本轮增减", "累计分数", "名次"])
        self.scores.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.scores.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.scores.setAccessibleName("本轮玩家积分")
        self.scores.verticalHeader().hide()
        self.scores.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.scores, 2)
        self.sources = QTableWidget(0, 4)
        self.sources.setHorizontalHeaderLabels(["计分项与查询", "查询值", "项分", "读取依据"])
        self.sources.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sources.setAccessibleName("所选玩家的计分来源及项分")
        self.sources.verticalHeader().hide()
        self.sources.verticalHeader().setDefaultSectionSize(26)
        header = self.sources.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.sources, 2)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("返回调试")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.record_picker.currentIndexChanged.connect(self._show_record)
        self.scores.currentCellChanged.connect(self._show_sources)
        self.refresh()

    def refresh(self):
        selected = self.record_picker.currentData()
        live = _live_session(self.window, self.control)
        self.records = tuple(reversed(live.runtime.state.score_history)) if live is not None else ()
        rows = [(f"第 {record['round']['number']} 轮 · {record['rule']['id']}（版本 {record['rule']['ruleVersion']}）",
                 record["recordId"]) for record in self.records]
        _options(self.record_picker, rows, selected)
        if live is None:
            self.status.setText("调试对局已失效。请重新开局后再查看。")
        else:
            self.status.setText("" if rows else "本局还没有已提交的轮积分。")
        self._show_record()

    def _record(self):
        return next((record for record in self.records
                     if record["recordId"] == self.record_picker.currentData()), None)

    def _show_record(self):
        record = self._record()
        self.scores.clearContents()
        self.scores.setRowCount(len(record["scores"]) if record else 0)
        if record:
            for index, score in enumerate(record["scores"]):
                for column, key in enumerate(("playerId", "before", "roundDelta", "total", "rank")):
                    self.scores.setItem(index, column, QTableWidgetItem(str(score[key])))
            self.scores.selectRow(0)
            self.status.setText(f"已提交 · 事件 {record['commit']['eventId']} · 修订 {record['commit']['revision']}")
        self._show_sources()

    def _show_sources(self):
        record = self._record()
        row = self.scores.currentRow()
        self.sources.setRowCount(0)
        if record is None or not 0 <= row < len(record["scores"]):
            return
        terms = record["scores"][row]["terms"]
        reads = {read["termId"]: read for read in record["reads"]}
        self.sources.setRowCount(len(terms))
        for index, term in enumerate(terms):
            read = reads[term["termId"]]
            source = read["source"]
            label = f"{term['termId']} · {source['queryId']} → {source['output']}"
            basis = read["basisId"]
            for column, (value, tip) in enumerate((
                (label, label), (str(term["observed"]), ""), (f"{term['delta']:+d}", ""),
                (basis if len(basis) <= 10 else f"{basis[:10]}…", basis),
            )):
                item = QTableWidgetItem(value)
                if tip:
                    item.setToolTip(tip)
                self.sources.setItem(index, column, item)


def show_round_score_editor(window) -> bool:
    original = window.applied
    if not original or not supported(original):
        window._set_status("请新建或打开双 0.2.12 工程。", error=True)
        return False
    dialog = RoundScoreEditorDialog(original, window)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.changed:
            return False
        if window.applied is not original:
            window._set_status("工程已经变化，请重新打开轮积分配置。", error=True)
            return False
        window._adopt_agent(dialog.project)
        window._set_status("轮积分已写入草稿。保存后可重新编译开局。")
        return True
    finally:
        dialog.deleteLater()


def show_round_score_inspector(window) -> bool:
    control = window._debug_session
    if _live_session(window, control) is None:
        window._set_status("请用当前工程编译并开局，再查看轮积分历史。", error=True)
        return False
    dialog = RoundScoreInspectorDialog(window, control)
    try:
        dialog.exec()
        return True
    finally:
        dialog.deleteLater()

