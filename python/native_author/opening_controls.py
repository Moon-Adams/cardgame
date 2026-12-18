"""Qt author operations shared by the workspace and the feature directory."""
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QVBoxLayout, QFormLayout, QComboBox, QLineEdit, QLabel
from .card_ui import style_dialog


def configure(window, kind):
    if window.applied is None:
        from .rule_edits import new_blank
        new_blank(window)
        if window.applied is None:
            return
    if window.applied["document"]["schemaVersion"] not in ("0.2.11", "0.2.12"):
        window._set_status("此设置需要 0.2.11 规则。请先到「工程与版本」查看升级选项。", error=True)
        return
    if kind == "attachedCapacity":
        from .attached_capacity_dialog import AttachedCapacityDialog as Editor
    elif kind == "matchOptions":
        from .match_options_dialog import MatchOptionsDialog as Editor
    else:
        from .flow_rules_dialog import FlowRulesDialog as Editor
    dialog = Editor(window.applied, window)
    if dialog.exec() and dialog.candidate != window.applied:
        window._adopt_agent(dialog.candidate)
        window._set_status("已应用。到「运行调试」点「编译并开局」查看结果。")
    dialog.deleteLater()


class HostParameters(QDialog):
    def __init__(self, parameters, parent):
        super().__init__(parent)
        self.setWindowTitle("本局参数")
        self.fields = {}
        self.values = {}
        outer = QVBoxLayout(self)
        layout = QFormLayout()
        outer.addLayout(layout)
        style_dialog(self, "本局参数", "由主持人填写，只用于本次开局。")
        for name, rule in parameters.items():
            kind = rule["type"]
            if kind == "boolean":
                field = QComboBox()
                field.addItem("请选择", None)
                field.addItem("是", True)
                field.addItem("否", False)
                if "default" in rule:
                    field.setCurrentIndex(1 if rule["default"] else 2)
            else:
                field = QLineEdit(str(rule.get("default", "")))
                field.setPlaceholderText("整数" if kind == "integer" else "文字")
            self.fields[name] = (kind, field)
            field.setAccessibleName(name)
            layout.addRow(name, field)
        self.notice = QLabel()
        layout.addRow(self.notice)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("开局")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def accept(self):
        for name, (kind, field) in self.fields.items():
            try:
                value = field.currentData() if kind == "boolean" else field.text()
                if kind == "integer":
                    value = int(value)
                if value is None:
                    raise ValueError
            except ValueError:
                self.notice.setText(f"请检查「{name}」的值。")
                field.setFocus()
                return
            self.values[name] = value
        super().accept()


def fill_parameters(window, options, setup):
    parameters = {key: value for key, value in options.get("parameters", {}).items()
                  if value["filledBy"] == "host"}
    if not parameters:
        return setup
    dialog = HostParameters(parameters, window)
    accepted = dialog.exec()
    dialog.deleteLater()
    return {**setup, "matchParameters": dialog.values} if accepted else None


def describe_opening(snapshot):
    lines = [f"本局参数 · {name} = {value}" for name, value in snapshot.get("matchParameters", {}).items()]
    if registered := snapshot.get("registrations"):
        for field, title in (("regions", "区域"), ("materials", "物件")):
            for key, definition in registered[field].items():
                lines.append(f"{title} · {key} · 来自 {definition}")
        for key in registered["removed"]:
            lines.append(f"已移除区域 · {key}")
    names = {"ready": "准备", "playing": "进行中", "left": "已离开"}
    for player, state in snapshot.get("participation", {}).items():
        lines.append(f"{player} · {names.get(state, state)}")
    start = snapshot.get("flowStart")
    if start:
        if start["diagnostic"]:
            stage = "进入状态" if start["phase"] == "entry" else "全局开局"
            lines.append(f"{stage}停在 {start['eventId']} · {start['diagnostic']}")
        elif start["phase"] == "ended":
            lines.append("对局已结束")
        elif not start.get("activeFlow") and not snapshot.get("flowStates"):
            lines.append("流程已结束")
        else:
            active = start.get("activeFlow")
            current = snapshot["flowStates"].get(active)
            lines.append(f"当前流程 · {active} · {current}" if current else
                         "已进入 " + "、".join(snapshot["flowStates"].values()))
        if start["inputOpen"]:
            lines.append("允许操作的玩家 · " + ("、".join(start["actors"]) or "未指定"))
        else:
            lines.append("当前暂停接收输入")
    return lines


def retry(window):
    session = window._debug_session
    if not session or session.closed:
        window._set_status("请先编译并开局。", error=True)
        return
    current = session.manager.sessions.get(session.session_id)
    if not current or not current.runtime.flow_start_progress:
        window._set_status("请先配置开局流程。", error=True)
        return
    result = session.send("retryStart", {"requestId": current.runtime.flow_start_progress.requestId})
    if not result.ok:
        window._set_status(result.error, error=True)
        return
    window.debug_view.setPlainText("\n".join(window._describe_session(result.snapshot)))
    show_progress(window, result.snapshot)


def show_progress(window, snapshot):
    error = snapshot.get("flowStart", {}).get("diagnostic")
    window.retry_start_button.setEnabled(bool(error))
    window.save_start_button.setEnabled(bool(error))
    if error:
        window._set_status("开局暂停。查看原因后，点「继续开局」从原进度重试。", error=True)
    elif snapshot.get("flowStart"):
        window._set_status("开局步骤已完成，请查看本局状态。")


def checkpoint(window, *, save):
    from PySide6.QtWidgets import QFileDialog
    import sqlite3
    dialog = QFileDialog.getSaveFileName if save else QFileDialog.getOpenFileName
    path, _ = dialog(window, "保存开局进度" if save else "恢复开局进度", "", "开局进度 (*.sqlite)")
    if not path:
        return
    if not save:
        return window.run_debug_start(resume_path=path)
    session = window._debug_session
    if not session or session.closed:
        window._set_status("请先按当前工程开局。", error=True)
        return
    try:
        session.manager.save_opening(session.session_id, path)
    except (OSError, ValueError, TypeError, sqlite3.Error) as error:
        window._set_status(f"保存进度失败。{error}", error=True)
        return
    window._set_status("进度已保存。下次打开同一工程，选择「恢复开局进度」。")


def match_checkpoint(window, *, save):
    from pathlib import Path
    import sqlite3
    from PySide6.QtWidgets import QFileDialog
    from rules_v1.runtime.region_commit import ResumeMatch

    control = window._debug_session
    if save:
        if not control or control.closed:
            window._set_status("请先编译并开局。", error=True)
            return
        if not window._debug_use_external and window._debug_generation() != control.generation:
            window._set_status("工程已修改，请重新编译并开局。", error=True)
            return
    choose = QFileDialog.getSaveFileName if save else QFileDialog.getOpenFileName
    name, _ = choose(window, "另存对局" if save else "恢复当前工程的对局", "", "对局进度 (*.sqlite)")
    if not name:
        return
    path = Path(name)
    if save:
        if not path.suffix:
            path = path.with_suffix(".sqlite")
        try:
            control.manager.save_match(control.session_id, path)
        except (ValueError, OSError, sqlite3.Error) as error:
            window._set_status(f"未保存对局。{error}", error=True)
            return
    elif not window.run_debug_start(resume_path=ResumeMatch(path)):
        return
    window.match_path.setText("自动续存中")
    window.match_path.setToolTip(str(path))
    window._set_status(f"已{'保存' if save else '恢复'}对局，后续进度自动保存到 {path.name}")
