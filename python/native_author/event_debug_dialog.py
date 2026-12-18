"""Author-only event debugging on the rule editor's compiled match."""
from __future__ import annotations

from copy import deepcopy
import json
import sqlite3

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from rules_v1.domain.errors import BusinessFailure
from rules_v1.runtime.host_fields import fields, read_field

from .card_ui import style_dialog
from .debug_schedule import PHASE_LABELS
from .game_export import project_digest
from .receipt_source import ReceiptSourceDialog


_STATE_FIELDS = {
    "flowStates": "流程状态", "flowInstances": "流程实例", "regionContents": "区域及余额",
    "placements": "摆放及朝向", "gameResults": "玩法结算",
    "cards": "卡牌及朝向", "hostFields": "宿主属性", "matchParameters": "对局参数",
    "result": "对局结果", "participation": "参与状态", "registrations": "注册实例",
}


def _value(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def _state_changes(before, after):
    changes = []
    for field, title in _STATE_FIELDS.items():
        left, right = before.get(field, {}), after.get(field, {})
        for key in dict.fromkeys((*left, *right)):
            if key in left and key in right and left[key] == right[key]:
                continue
            previous = _value(left[key]) if key in left else "（无）"
            current = _value(right[key]) if key in right else "（无）"
            changes.append(f"{title} · {key}\n  {previous}\n  → {current}")
    return changes


def _dice_changes(records):
    messages = []
    for row in records:
        results = row["results"]
        faces = "、".join(f"{face['instanceId']}：{face['value']}（{face['face']}）" for face in results)
        if row["operation"] == "set_face":
            messages.append(f"指定骰面 · {faces}")
            continue
        action = "重掷" if row["operation"] == "reroll" else "掷骰"
        values = [face["value"] for face in results]
        total = f"，投掷总点数 {sum(values)}" if values and all(type(value) is int for value in values) else ""
        messages.append(f"{action} · {faces}{total}")
    return messages


def _movement_changes(before, after, records):
    messages = []
    positions = dict(before.get("movementPositions", {}))
    active = after.get("movementData", {}).get("active", {})
    # One concise line per walk in this change set. Per-step records remain below.
    first_step = {}
    last_step = {}
    for row in records:
        if row["operation"] == "step":
            first_step.setdefault(row["occurrence"], row["index"])
            last_step[row["occurrence"]] = row["index"]
    for row in records:
        operation = row["operation"]
        if operation == "step":
            piece, target, index = row["piece"], row["region"], row["index"]
            move = active.get(piece, {})
            path = move.get("route", ()) if move.get("occurrence") == row["occurrence"] else ()
            if index != last_step[row["occurrence"]]:
                continue
            start_index = first_step[row["occurrence"]] - 1
            source = path[start_index] if 0 <= start_index < len(path) else positions.get(piece)
            if path:
                total = len(path) - 1
                remaining = total - index
                progress = f"本次已走 {index}/{total} 步"
                if remaining > 0:
                    progress += f"，余 {remaining} 步"
                    if move.get("phase") == "ready" and row["occurrence"] in after.get("invalidMoves", ()):
                        progress += "，流程已切换，余步不能继续"
                    elif move.get("phase") == "ready":
                        progress += "。请到「查看与续步」继续"
                    if piece in after.get("simpleRoutes", ()):
                        progress += "。需要连走时，到「地图与走棋 → 事件动作」勾选「一次走完」"
                step = f"（{progress}）"
            else:
                step = f"（第 {index} 步）"
        elif operation == "arrival":
            messages.append(f"{row['piece']} 抵达终点，{row['group']} 已到 {row['arrived']}/{row['required']} 枚")
            continue
        elif operation == "rank":
            note = "（最后一组）" if row["last"] else ""
            messages.append(f"{row['group']} 第 {row['rank']} 名{note}")
            continue
        elif operation == "return":
            messages.append(f"{row['by']} 停在 {row['source']}，{row['piece']} 返回 {row['region']}")
            positions[row["piece"]] = row["region"]
            continue
        elif operation in ("T.PLACE", "T.RELOCATE"):
            piece, target = row["receiver"], row["parameters"]["target"]["region"]
            source, step = positions.get(piece), ""
            if source == target:
                continue
        else:
            continue
        start = f"从 {source} " if source is not None else ""
        messages.append(f"{piece} {start}移到 {target}{step}")
        positions[piece] = target
    return messages


def _checked(widget):
    return [widget.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(widget.count()) if widget.item(i).checkState() == Qt.CheckState.Checked]


class EventDebugDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.control = None
        self.session_id = None
        self.snapshot = {}
        self.schedule = {}
        self.events_by_state = {}
        self.pause_reason = ""
        self.setWindowTitle("事件调试")
        self.resize(690, 565)
        outer = QVBoxLayout(self)
        style_dialog(self, "事件调试")
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(5)
        self.summary = QLabel()
        self.status = QLabel()
        for label in (self.summary, self.status):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            outer.addWidget(label)

        commands = QHBoxLayout()
        outer.addLayout(commands)
        self.step_button = self._button(commands, "单事件步进", self.step)
        self.payment_button = self._button(commands, "支付后暂停", lambda: self._advance("step_payment"))
        self.payment_button.setToolTip("推进下一项。若有支付，先扣除并暂停。点继续执行结果。")
        self.run_button = self._button(commands, "继续", self.run)
        self.pause_button = self._button(commands, "暂停", self.pause)
        self.stop_button = self._button(commands, "停止对局", self.stop)
        commands.addStretch()

        player_commands = QHBoxLayout()
        outer.addLayout(player_commands)
        self.player_choice_button = self._button(player_commands, "模拟玩家选择…", self.simulate_player_choice)
        self.player_choice_button.setToolTip("为输入轮逐席选择并提交，例如投票、选牌或叫分。")
        self.input_button = self._button(player_commands, "玩家动作…", self.submit_player_input)
        self.input_button.setToolTip("选择玩家可用的对象动作，并将动作加入调试队列。")
        player_commands.addStretch()

        tabs = QTabWidget()
        outer.addWidget(tabs, 1)
        self.state = self._view(tabs, "局面与待办", "开局后查看当前流程、待办和局面。")
        self.changes = self._view(tabs, "最近变化", "执行事件后查看支付、结果和前后值。")

        breaks = QWidget()
        tabs.addTab(breaks, "断点")
        break_layout = QVBoxLayout(breaks)
        lists = QHBoxLayout()
        break_layout.addLayout(lists, 1)
        self.event_breakpoints = self._list(lists, "事件开始前")
        self.state_breakpoints = self._list(lists, "流程状态内的事件开始前")
        self.state_breakpoints.setToolTip("勾选状态会在该状态的每个事件开始前暂停。")
        break_commands = QHBoxLayout()
        break_layout.addLayout(break_commands)
        self.apply_button = self._button(break_commands, "应用断点", self.apply_breakpoints)
        break_commands.addStretch()

        bottom = QHBoxLayout()
        outer.addLayout(bottom)
        self.reopen_button = self._button(bottom, "按当前配置重新开局", self.reopen)
        self.source_button = self._button(bottom, "查看记录来源…", self.show_sources)
        bottom.addStretch()
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.button(QDialogButtonBox.StandardButton.Close).setText("返回规则编辑")
        close.button(QDialogButtonBox.StandardButton.Close).setAutoDefault(False)
        close.rejected.connect(self.reject)
        bottom.addWidget(close)
        self.timer = QTimer(self, interval=80)
        self.timer.timeout.connect(self._tick)
        self.finished.connect(self._on_finished)
        self._bind()

    @staticmethod
    def _button(layout, label, action):
        button = QPushButton(label)
        button.setAutoDefault(False)
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    @staticmethod
    def _view(tabs, label, placeholder):
        view = QPlainTextEdit(readOnly=True)
        view.setAccessibleName(label)
        view.setPlaceholderText(placeholder)
        tabs.addTab(view, label)
        return view

    @staticmethod
    def _list(layout, label):
        column = QVBoxLayout()
        layout.addLayout(column, 1)
        column.addWidget(QLabel(label))
        items = QListWidget()
        items.setAccessibleName(label)
        column.addWidget(items)
        return items

    def _live(self):
        control = self.control
        if (control is None or control is not self.window._debug_session or control.closed
                or control.session_id != self.session_id):
            return None
        return control.manager.sessions.get(self.session_id)

    def _stale(self):
        control = self.control
        expected_path = getattr(control, "source_package_path", None)
        selected_path = self.window._debug_pending_path if self.window._debug_use_external else None
        if expected_path != selected_path:
            return True
        if expected_path is not None and control.generation != self.window._debug_pending_generation:
            return True
        if expected_path is None:
            expected_digest = getattr(control, "source_project_digest", None)
            if expected_digest is not None:
                if self.window.applied is None or project_digest(self.window.applied) != expected_digest:
                    return True
        return getattr(control, "source_setup", None) != self.window._setup_from_edit()

    def _bind(self):
        self.timer.stop()
        self.control = self.window._debug_session
        self.session_id = self.control.session_id if self.control else None
        self.snapshot, self.schedule = {}, {}
        self.pause_reason = ""
        self.changes.clear()
        self.events_by_state.clear()
        for widget in (self.event_breakpoints, self.state_breakpoints):
            widget.clear()
        live = self._live()
        if live:
            for event_id, event in live.runtime.compiled.eventIndex.items():
                self._add_breakpoint(self.event_breakpoints, event_id, event_id,
                                     event_id in self.control.breakpoints)
                flow_id = event.get("flowId")
                state_id = (event.get("binding") or {}).get("state")
                if flow_id and state_id:
                    self.events_by_state.setdefault((flow_id, state_id), []).append(event_id)
            for key in self.events_by_state:
                self._add_breakpoint(self.state_breakpoints, " / ".join(key), key, False)
            self._refresh()
        self._render()

    @staticmethod
    def _add_breakpoint(widget, name, key, selected):
        item = QListWidgetItem(name)
        item.setData(Qt.ItemDataRole.UserRole, key)
        item.setCheckState(Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked)
        widget.addItem(item)

    def _augment(self, snapshot, live):
        runtime = live.runtime
        values = {}
        for identifier in fields(runtime.compiled):
            try:
                values[identifier] = read_field(runtime, identifier, internal=True)
            except BusinessFailure as error:
                values[identifier] = error.message
        results = {}
        for label, rows in (("地产交易", runtime.state.trade_history), ("比牌", runtime.state.compare_history),
                            ("罚牌", runtime.state.penalty_history)):
            if rows:
                results[f"{label} · 第 {len(rows)} 次"] = rows[-1]
        movement = deepcopy(runtime.state.movement_data)
        invalid_moves = {
            row["occurrence"] for row in movement.get("active", {}).values()
            if runtime.flow_instance(row["flow"]) != row["source"] or not runtime.is_active_flow(row["flow"])
        }
        return {**snapshot, "hostFields": values, "gameResults": results,
                "regionContents": snapshot.get("regions", {}).get("regions", {}),
                "placements": snapshot.get("regions", {}).get("placements", {}),
                "facilityDiceRecords": deepcopy(runtime.state.facility_dice.get("records", [])),
                "movementData": movement, "invalidMoves": invalid_moves,
                "conditionalMoves": {
                    event: sum(runtime._find_invocation(key)["methodBinding"]["methodId"] == "T.RELOCATE"
                               for key in (item.get("segments") or {}).get("resultInvocationIds", ()))
                    for event, item in runtime.compiled.eventIndex.items()
                    if any(plan.get("kind") == "move-guard/1" and
                           set(plan["guards"]).intersection((item.get("segments") or {}).get("resultInvocationIds", ()))
                           for plan in runtime.compiled.readPlans)},
                "simpleRoutes": {piece for plan in runtime.compiled.readPlans if plan.get("kind") == "movement/1"
                                 for route in plan["routes"] if not any(s.get("eventId") for s in route["stops"])
                                 for piece in route["pieces"]},
                "movementPositions": {key: value.region_id for key, value in runtime.state.placements.items()},
                "executions": list(runtime.execution_traces.values())}

    def _refresh(self):
        live = self._live()
        if not live:
            return
        reply = self.control.status()
        if reply.ok and reply.value("sessionId") == self.session_id:
            self.snapshot = self._augment(reply.snapshot, live)
            self.schedule = self.control.manager.view_region_schedule(self.session_id).get("schedule", {})
        else:
            self.pause_reason = reply.error or "无法读取调试状态。"

    def _unavailable(self):
        live = self._live()
        if not live:
            return "请先按当前配置开局。"
        if self._stale():
            return "工程、来源或开局配置已修改。重新开局后可以继续调试。"
        if live.plan_source != "author":
            return "事件调试需要使用已保存的规则来源。请按当前配置重新开局。"
        if self.snapshot.get("status") == "error" or self.schedule.get("phase") == "error":
            return "调度遇到错误。可查看记录或重新开局。"
        if self.snapshot.get("flowStart", {}).get("diagnostic"):
            return "开局暂停。返回规则编辑后可继续原开局。"
        return ""

    def _render(self):
        current = self.snapshot
        live = self._live()
        runtime = live.runtime if live else None
        unavailable = self._unavailable()
        running = self.timer.isActive()
        status = self.pause_reason or unavailable
        if live and not status:
            phase = self.schedule.get("phase", "ready")
            status = ("运行中" if self.timer.isActive() else PHASE_LABELS.get(phase, phase))
            waiting = current.get("waiting", {})
            if phase == "quiescent" and (waiting or current.get("flowStart", {}).get("inputOpen")):
                status = "正在等待玩家输入"
        paid = bool(live and live.runtime.paid_cursor)
        if paid and not self.pause_reason:
            status = "支付已提交。可以保存对局，点「继续」处理原事件的结果。"
        elif live and live.runtime.state.ending and not self.pause_reason:
            status = "结果已封存" if live.runtime.state.ending["sealed"] else "普通事件已停止，请打开「处理终局」。"
        if current:
            digest = current.get("authorDigest", "")
            steps = [f"{flow} / {state}" for flow, state in current.get("flowStates", {}).items()
                     if runtime and runtime.is_active_flow(flow)]
            lines = [f"对局 {current['matchId']} · 修订 {current['revision']} · 编译 {digest[:12]}"]
            if steps:
                lines.insert(0, "当前步骤 · " + "、".join(steps))
            self.summary.setText("\n".join(lines))
            pending = [f"  {item.get('eventId')} · {item['itemId']}" for item in current["pending"]]
            lines = ["待办（执行顺序）", *(pending or ["  当前没有排队事件"])]
            next_position = self.schedule.get("nextPosition")
            if next_position:
                lines.append(f"下一调度位置 · {_value(next_position)}")
            if current.get("active"):
                lines.append(f"正在处置 · {current['active']}")
            if waiting := current.get("waiting"):
                lines.append(f"等待输入 · {_value(waiting.get('waitingFor', []))}")
            if reason := self.schedule.get("stopReason"):
                lines.append(f"调度停止原因 · {reason}")
            for key, label in _STATE_FIELDS.items():
                if values := current.get(key):
                    lines.extend([label, *(f"  {name} · {_value(value)}" for name, value in values.items())])
            self.state.setPlainText("\n".join(lines))
        else:
            self.summary.clear()
            self.state.clear()
        available = not unavailable
        for button in (self.step_button, self.run_button, self.apply_button):
            button.setEnabled(available and not running)
        self.payment_button.setEnabled(available and not running and not paid)
        self.pause_button.setEnabled(running)
        ended = bool(runtime and (runtime.state.ending or runtime.host.lifecycle.lifecycle == "ended"))
        can_input = available and not running and not paid and not ended
        self.input_button.setEnabled(
            can_input and bool(runtime and runtime.compiled.methodBindings)
            and bool(current.get("flowStart", {}).get("inputOpen"))
            and not any(item["itemId"].startswith("submit-") for item in current.get("pending", ())))
        self.player_choice_button.setEnabled(can_input and self._can_simulate_choices(live))
        if can_input:
            if self.player_choice_button.isEnabled() and runtime.awaits_input_lock():
                hint = "点「模拟玩家选择」，为当前轮提交并锁定。"
            elif current.get("pending") and (not self.player_choice_button.isEnabled() or runtime.input_sealed):
                hint = "点「继续」执行待办事件。"
                if self.input_button.isEnabled():
                    hint += "点「玩家动作」可追加动作。"
            elif self.player_choice_button.isEnabled():
                hint = "点「模拟玩家选择」，开放当前轮或按席提交。"
            elif self.input_button.isEnabled():
                hint = "点「玩家动作」，选择一个动作加入调试队列。"
            else:
                hint = ""
            if hint:
                status = f"{status}　{hint}" if status else hint
        self.status.setText(status)
        self.stop_button.setEnabled(bool(live))
        self.reopen_button.setEnabled(not running and bool(self.window.applied or self.window._debug_pending_package))
        self.source_button.setEnabled(not running and bool(
            current.get("traceAll") or current.get("executions") or current.get("regionCommitRecords")))

    def _can_simulate_choices(self, live):
        if live is None or not callable(getattr(self.control.manager, "input_command", None)):
            return False
        runtime = live.runtime
        binding = runtime.input_binding or {}
        flow = binding.get("flowId")
        if (binding.get("collection") and runtime.input_round is not None
                and runtime.is_active_flow(flow) and binding["instanceId"] == runtime.flow_instance(flow)):
            return True
        return any(runtime.can_accept_flow_input(flow_id)
                   and any(row.get("stateId") == runtime.flow_states.get(flow_id) and "collection" in row
                           for row in flow.get("inputRounds", ()))
                   for flow_id, flow in runtime.compiled.flowIndex.items())

    def apply_breakpoints(self):
        if self._unavailable() or self.timer.isActive():
            return
        event_ids = _checked(self.event_breakpoints)
        for key in _checked(self.state_breakpoints):
            event_ids.extend(self.events_by_state[tuple(key)])
        reply = self.control.set_breakpoints(list(dict.fromkeys(event_ids)))
        self.pause_reason = f"已应用 {len(self.control.breakpoints)} 个事件断点。" if reply.ok else reply.error
        self._render()

    def _update_changes(self, before, after):
        traces = after.get("traceAll", [])[len(before.get("traceAll", [])):]
        records = after.get("regionCommitRecords", [])[len(before.get("regionCommitRecords", [])):]
        lines = []
        for trace in traces:
            lines.append(f"事件 {trace['eventId']} · {trace['segmentStatus']}")
            if diagnostic := trace.get("diagnostic"):
                lines.append(f"  {diagnostic.get('segment', '执行')} · {diagnostic.get('reason', diagnostic)}")
        for record in records:
            stage = {"payment": "支付", "result": "结果"}.get(record["segment"], record["segment"])
            methods = [call["methodId"] for call in record["calls"] if "methodId" in call]
            if method := (record.get("control") or {}).get("methodId"):
                methods.append(method)
            expected = after.get("conditionalMoves", {}).get(record["eventId"], 0)
            if record["segment"] == "result" and expected > methods.count("T.RELOCATE"):
                lines.append("移送条件未满足，已跳过。请核对本次点数和移送前的棋子位置。")
            methods = " → ".join(methods)
            lines.append(f"{record['eventId']} · {stage}已提交" + (f" · {methods}" if methods else ""))
        values = _state_changes(before, after)
        dice_records = [row for row in after.get("facilityDiceRecords", [])[len(before.get("facilityDiceRecords", [])):]
                        if row.get("results")]
        previous_moves = before.get("movementData", {}).get("records", [])
        movement_records = after.get("movementData", {}).get("records", [])[len(previous_moves):]
        brief = _dice_changes(dice_records) + _movement_changes(before, after, movement_records)
        if brief or lines or values or movement_records:
            sections = ["\n".join(brief), "\n".join(lines), "\n".join(values or ["当前快照字段没有变化。"])]
            if dice_records or movement_records:
                raw = [*(f"骰子 · {_value(row)}" for row in dice_records),
                       *(f"移动 · {_value(row)}" for row in movement_records)]
                sections.append("原始提交记录\n" + "\n".join(raw))
            self.changes.setPlainText("\n\n".join(section for section in sections if section))
        return any(trace.get("phase") == "failed" for trace in traces)

    def _advance(self, action):
        if self._unavailable():
            self.timer.stop()
            self.pause_reason = ""
            self._render()
            return False
        live = self._live()
        if live.runtime.awaits_input_lock():
            self.timer.stop()
            self.pause_reason = "正在等待本轮输入收齐并锁定。"
            self._render()
            return False

        before = self.snapshot
        request_id = self.control.next_command_id()
        try:
            reply = self.control.manager.schedule_command(self.session_id, request_id, action)
        except (OSError, ValueError, sqlite3.Error) as error:
            self.timer.stop()
            self._refresh()
            self.pause_reason = f"推进未完成：{error}"
            self._render()
            return False
        if (reply.get("requestId") != request_id
                or reply.get("sessionId") not in (None, self.session_id)
                or reply.get("matchId") not in (None, before.get("matchId"))):
            self.timer.stop()
            self.pause_reason = "回执身份不匹配。请关闭并重新打开调试窗口核对本局状态。"
            self._render()
            return False
        if reply.get("sessionId") == self.session_id:
            self.snapshot = self._augment(reply, live)
            self.schedule = reply.get("schedule", self.schedule)
        failed = self._update_changes(before, self.snapshot)
        if not reply.get("ok"):
            self.timer.stop()
            self.pause_reason = f"调度失败：{reply.get('error') or '运行时没有提供原因'}"
        elif failed:
            self.timer.stop()
            self.pause_reason = "事件执行失败，已暂停。查看「最近变化」确认已提交的段。"
        else:
            self.pause_reason = ""
        if self.schedule.get("phase") != "ready":
            self.timer.stop()
        self._render()
        return bool(reply.get("ok")) and not failed

    def step(self):
        if not self.timer.isActive():
            self._advance("step_event")

    def run(self):
        if self.timer.isActive() or self._unavailable():
            return
        phase = self.schedule.get("phase")
        # 放行命中的这一个事项。后续事项恢复正常的断点判定。
        if phase in ("breakpoint", "budget_pause") and not self._advance("resume_advance"):
            return
        if self.schedule.get("phase") == "ready" or phase == "quiescent":
            self.timer.start()
            self.pause_reason = ""
            self._render()

    def _tick(self):
        self._advance("advance")

    def pause(self):
        self.timer.stop()
        self.pause_reason = "已手动暂停。待办保留在当前对局。"
        self._render()

    def stop(self):
        self.timer.stop()
        if self._live():
            result = self.control.close()
            self.pause_reason = "对局已停止。可以重新开局。" if result.ok else result.error
        self._render()

    def reopen(self):
        self.timer.stop()
        previous = self.session_id
        opened = self.window.run_debug_start()
        control = self.window._debug_session
        if opened and control and control.session_id != previous:
            self._bind()
        else:
            self.pause_reason = f"未重新开局。{self.window.status_label.text()}"
            self._render()

    def submit_player_input(self):
        if self.timer.isActive() or self._unavailable():
            return
        from .play_action_dialog import PlayActionDialog

        before = self.snapshot
        dialog = PlayActionDialog(self._live(), self, defer=True)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
        self.pause_reason = ""
        self._refresh()
        if self.snapshot.get("pending") != before.get("pending"):
            self.pause_reason = "玩家输入已接纳。选择单事件步进或继续执行。"
        self._render()

    def simulate_player_choice(self):
        if self.timer.isActive() or self._unavailable() or not self.player_choice_button.isEnabled():
            return
        from .input_dialog import show_input_inspector

        before = self.snapshot
        if show_input_inspector(self.window):
            self.pause_reason = ""
            self._refresh()
            if self._update_changes(before, self.snapshot):
                self.pause_reason = "事件执行失败。查看「最近变化」确认已提交的段。"
            self._render()

    def show_sources(self):
        document = getattr(self.control, "source_document", None)
        if document and self.snapshot:
            dialog = ReceiptSourceDialog(document, self.snapshot, self)
            dialog.exec()
            dialog.deleteLater()

    def _on_finished(self):
        self.timer.stop()
        if self._live():
            self._refresh()
            self.window.debug_view.setPlainText("\n".join(self.window._describe_session(self.snapshot)))
            self.window._after_debug_command()
        elif self.control and self.control is self.window._debug_session and self.control.closed:
            self.window._debug_control.bind(None)
            self.window.debug_label.setText("调试对局已停止。")


def show_debug_window(window):
    """Open the modal controller without advancing the current debug match."""
    dialog = EventDebugDialog(window)
    try:
        return dialog.exec()
    finally:
        dialog.deleteLater()
