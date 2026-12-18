"""Read-only exit evaluation inside the current native author session."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel,
    QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.expression import from_dict
from rules_v1.runtime import query_snapshots as snapshots
from rules_v1.runtime.exit_eval import Snapshot, evaluate_exits
from rules_v1.runtime.saved_region_event_plan import build_saved_region_event_plan

from .card_ui import style_dialog

_COLLECTION = {"queries": "查询", "patterns": "牌型", "events": "事件资格"}
_BASES = {"committed_state": "已提交状态", "locked_input": "已锁定输入",
          "history": "历史记录", "plan_state": "段内计划"}
_SEGMENTS = {"payment": "支付段", "result": "结果段"}


def show_query_inspector(window):
    """Open a diagnostic view against the existing author session."""
    control = window._debug_session
    session = control.manager.sessions.get(control.session_id) if control and not control.closed else None
    if session is None:
        window._set_status("请先「编译并开局」，再试算判定。", error=True)
        return
    if not window._debug_use_external and window._debug_generation() != control.generation:
        window._set_status("工程已修改，请重新编译并开局后试算。", error=True)
        return
    dialog = QueryInspectorDialog(session, window)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()


def _field(row, name):
    return row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)


def _scoped(graph, flow, state):
    return replace(graph, exits=tuple(exit_ for exit_ in graph.exits
                                      if exit_.flow == flow and exit_.state == state))


def _label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _options(box, rows, preferred=None):
    previously_blocked = box.blockSignals(True)
    try:
        box.clear()
        for label, value in rows:
            box.addItem(label, value)
        if preferred is not None:
            index = box.findData(preferred)
            if index >= 0:
                box.setCurrentIndex(index)
    finally:
        box.blockSignals(previously_blocked)


def _outcome_text(outcome, has_scope):
    if outcome.kind == "candidate":
        candidate = outcome.candidate
        return (f"候选出口：{candidate.exit_id}\n目标状态：{candidate.target}\n"
                f"优先级：{candidate.priority}")
    if outcome.kind == "hold":
        if not has_scope:
            return "等待：所选流程实状态没有适用出口。"
        return "等待：所选范围的出口条件均未满足。"
    if outcome.kind == "conflict":
        return "冲突：多个出口同时满足。\n" + "\n".join(outcome.conflicted)
    return "试算失败\n" + "\n".join(outcome.diagnostics)


class QueryInspectorDialog(QDialog):
    """Inspect only graphs supplied by the compiled session."""

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.rt = session.runtime
        self.setWindowTitle("判定试算")
        self.resize(620, 520)
        layout = QVBoxLayout(self)
        style_dialog(self, "判定试算")
        layout.addWidget(_label("试算只报告出口结果，不提交动作或切换状态。"))

        self.graphs = []
        for expression in self.rt.compiled.expressions or ():
            graph = from_dict(dict(expression["graph"]))
            if graph.exits:
                self.graphs.append((expression["collection"], expression["id"], graph))

        self.graph = QComboBox()
        self.graph.setAccessibleName("判定图")
        _options(self.graph, [
            (f"{_COLLECTION.get(collection, collection)} · {graph_id}", i)
            for i, (collection, graph_id, _) in enumerate(self.graphs)
        ])
        self.basis = _label()
        self.source = QComboBox()
        self.source.setAccessibleName("已提交状态来源")
        self.scope = QComboBox()
        self.scope.setAccessibleName("流程实状态")
        self.record = QComboBox()
        self.record.setAccessibleName("历史提交记录")
        self.side = QComboBox()
        self.side.setAccessibleName("记录时点")
        _options(self.side, [("变更前", "before"), ("变更后", "after")])
        self.event = QComboBox()
        self.event.setAccessibleName("事件计划")
        self.segment = QComboBox()
        self.segment.setAccessibleName("计划段")
        _options(self.segment, [(label, key) for key, label in _SEGMENTS.items()], "result")
        for combo in (self.graph, self.source, self.scope, self.record, self.event):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(14)
        self.position = QSpinBox()
        self.position.setAccessibleName("已规划的普通动作数")
        self.position.setSpecialValueText("0 · 段开始前")
        self.capture = QPushButton("冻结当前资格快照")
        self.capture.clicked.connect(self.capture_eligibility)
        self.run = QPushButton("试算")
        self.run.setProperty("accent", True)
        self.run.clicked.connect(self.evaluate)
        self.notice = _label()
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setAccessibleName("试算结果")
        self.output.setPlaceholderText("试算后显示出口和诊断。")

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        scroll.setWidget(content)
        self.form = QFormLayout(content)
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.form.addRow("判定图", self.graph)
        self.form.addRow("读取依据", self.basis)
        for label, control in (
            ("来源", self.source), ("流程与实状态", self.scope),
            ("历史记录", self.record), ("记录时点", self.side),
            ("事件", self.event), ("段", self.segment), ("已规划的普通动作数", self.position),
        ):
            self.form.addRow(label, control)
        self.form.addRow(self.capture)
        self.form.addRow(self.notice)
        self.form.addRow(self.run)
        self.form.addRow(self.output)
        self.out_controls = (self.source, self.scope, self.record, self.side,
                             self.event, self.segment, self.position, self.capture)
        layout.addWidget(scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("返回调试")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.plans = {}
        self.records = {}
        self.graph.currentIndexChanged.connect(self.refresh)
        self.source.currentIndexChanged.connect(self.refresh)
        for choice in (self.event, self.segment, self.scope, self.record, self.side):
            choice.currentIndexChanged.connect(self.refresh_readiness)
        self.position.valueChanged.connect(self.output.clear)
        self.refresh()

    @property
    def selected_graph(self):
        index = self.graph.currentData()
        return self.graphs[index][2] if index is not None else None

    @property
    def frozen(self):
        return getattr(self.session, "_query_inspector_frozen", None)

    def _active_scopes(self):
        return {
            flow: (state, self.rt.flow_instance(flow))
            for flow, state in self.rt.flow_states.items()
            if self.rt.is_active_flow(flow) and self.rt.flow_instance(flow)
        }

    def _populate_plans(self):
        self.plans.clear()
        rt = self.rt
        if rt.state.lifecycle == "ended":
            return
        flow = rt._entry_flow_id()
        if flow not in self._active_scopes():
            return
        for event_id, event in (rt.compiled.eventIndex or {}).items():
            if (event.get("flowId") != flow
                    or (event.get("binding") or {}).get("state") != rt.flow_states.get(flow)
                    or not isinstance(event.get("segments"), Mapping)):
                continue
            try:
                self.plans[event_id] = build_saved_region_event_plan(
                    rt.compiled, event_id, allow_no_transition=True)
            except BusinessFailure as error:
                self.plans[event_id] = error

    def _populate_records(self):
        self.records = {row_id: row for row in self.rt.region_records
                        if (row_id := _field(row, "id")) and
                        _field(row, "matchId") == self.rt.state.match_id and
                        _field(row, "authorDigest") == self.rt.compiled.authorDigest}
        _options(self.record, [
            (f"{_field(row, 'eventId')} · {_SEGMENTS.get(_field(row, 'segment'), '提交段')}"
             f" · 版本 {_field(row, 'beforeRevision')} → {_field(row, 'afterRevision')} · {key}",
             key)
            for key, row in self.records.items()
        ], self.record.currentData())

    def refresh(self):
        graph = self.selected_graph
        basis = graph.basis if graph is not None else None
        self.basis.setText(_BASES.get(basis, ""))
        visible = {
            "committed_state": (self.source, self.scope, self.capture),
            "locked_input": (self.scope,),
            "history": (self.record, self.side),
            "plan_state": (self.event, self.segment, self.position),
        }.get(basis, ())
        for control in self.out_controls:
            self.form.setRowVisible(control, control in visible)
        preferred = self.source.currentData()
        rows = [("当前已提交状态", "current")]
        if self.frozen is not None:
            rows.append((f"冻结资格 · 版本 {self.frozen.revision}", "frozen"))
        _options(self.source, rows, preferred)
        scope = self._active_scopes()
        self.capture.setEnabled(bool(scope))
        if basis == "committed_state" and self.source.currentData() == "frozen":
            scope = {key: (state, self.frozen.flow_instances[key])
                     for key, state in self.frozen.flow_states.items()}
        _options(self.scope, [(f"{flow} · {state}（{instance}）", flow)
                              for flow, (state, instance) in scope.items()],
                 self.scope.currentData())
        if basis == "history":
            self._populate_records()
        if basis == "plan_state":
            self._populate_plans()
            _options(self.event, [(event_id, event_id) for event_id in self.plans],
                     self.event.currentData())
        self.refresh_readiness()

    def _has_locked_input(self, flow_id):
        rt = self.rt
        binding = rt.input_binding or {}
        return (flow_id is not None and rt.is_active_flow(flow_id)
                and rt.input_sealed and rt.input_round is not None and rt.input_round.locked
                and binding.get("flowId") == flow_id
                and binding.get("stateId") == rt.flow_states.get(flow_id)
                and binding.get("instanceId") == rt.flow_instance(flow_id))

    def refresh_readiness(self):
        self.output.clear()
        graph = self.selected_graph
        problem = ""
        self.position.setEnabled(False)
        if graph is None:
            problem = "本次编译没有带出口的判定图。请配置出口后重新编译。"
        elif graph.basis == "history":
            if self.record.currentData() is None:
                problem = "本局暂无已提交的区域记录。"
        elif graph.basis == "plan_state":
            plan = self.plans.get(self.event.currentData())
            if plan is None:
                problem = "当前流程没有可试算的事件计划。"
            elif isinstance(plan, BusinessFailure):
                problem = str(plan)
            else:
                commands = plan.payment_calls if self.segment.currentData() == "payment" else plan.result_calls
                count = len(commands) - int(
                    self.segment.currentData() == "result" and plan.match_end_call is not None)
                self.position.setMaximum(count)
                self.position.setEnabled(count > 0)
        elif graph.basis == "locked_input":
            if not self._has_locked_input(self.scope.currentData()):
                problem = "当前流程尚无已锁定的输入。请在「当前流程与输入」锁定后再试算。"
        elif graph.basis == "committed_state":
            if self.scope.currentData() is None:
                problem = "没有可读取的流程实状态。"
        else:
            problem = "该读取依据在当前工具中不可用。"
        self.notice.setText(problem)
        self.run.setEnabled(not problem)

    def capture_eligibility(self):
        try:
            self.session._query_inspector_frozen = snapshots.freeze_eligibility(self.rt)
        except BusinessFailure as error:
            self.notice.setText(str(error))
            return
        self.refresh()
        self.source.setCurrentIndex(self.source.findData("frozen"))
        self.evaluate()

    def _source_snapshot(self, graph):
        rt = self.rt
        flow_id = self.scope.currentData()
        if graph.basis == "history":
            record_id = self.record.currentData()
            record = self.records[record_id]
            event = rt.compiled.eventIndex.get(_field(record, "eventId"), {})
            source = (event.get("binding") or {}).get("state")
            scoped = _scoped(graph, _field(record, "flowId"), source)
            return scoped, snapshots.history_snapshot(rt, record_id, self.side.currentData())
        if graph.basis == "plan_state":
            plan = self.plans[self.event.currentData()]
            scoped = _scoped(graph, plan.flow_id, plan.source_state)
            return scoped, snapshots.plan_snapshot(
                rt, plan.event_id, self.segment.currentData(), self.position.value())
        scoped = _scoped(graph, flow_id, rt.flow_states.get(flow_id))
        values = rt.condition_values()
        if graph.basis == "locked_input":
            if not self._has_locked_input(flow_id):
                raise BusinessFailure("BUSINESS-001", "当前流程没有可用的已锁定输入")
            return scoped, Snapshot(values=rt.public_exit_values(rt._values_for_evaluation(scoped, values, flow_id)),
                                    locked_values=rt.locked_snapshot(flow_id))
        return scoped, Snapshot(values=rt.public_exit_values(values))

    def evaluate(self):
        if not self.run.isEnabled():
            return
        graph = self.selected_graph
        try:
            if graph.basis == "committed_state" and self.source.currentData() == "frozen":
                flow = self.scope.currentData()
                scoped = _scoped(graph, flow, self.frozen.flow_states.get(flow))
                outcome = snapshots.run_frozen(self.rt, self.frozen, scoped)
            else:
                scoped, source = self._source_snapshot(graph)
                outcome = evaluate_exits(scoped, source)
            self.output.setPlainText(_outcome_text(outcome, bool(scoped.exits)))
        except BusinessFailure as error:
            self.output.setPlainText(f"试算失败\n{error}")

