"""Rule document transactions. Edits enter history only when the window adopts them."""
from copy import deepcopy
from PySide6.QtWidgets import QInputDialog, QPushButton


class History:
    def __init__(self, window):
        self.window = window
        self.undo = []
        self.redo = []
        self.head = self.saved = None
        self.moving = False
        self.revision = 0
        from .opening_controls import configure, retry
        for name, title, key, callback in [
            ("attachment_button","附着与计容…",None,lambda: configure(window, "attachedCapacity")),
            ("match_options_button","人数限制、参数与区域…",None,lambda: configure(window, "matchOptions")),
            ("flow_start_button","开局流程与第一步…",None,lambda: configure(window, "flowStart")),
            ("retry_start_button","继续开局",None,lambda: retry(window)),
            ("undo_button","撤销","Ctrl+Z",lambda: self.move(False)),
            ("redo_button","重做","Ctrl+Y",lambda: self.move(True)),
            ("blank_button","新建空白工程…","Ctrl+N",lambda: new_blank(window)),
            ("batch_seats_button","批量创建玩家席位…",None,lambda: batch_seats(window)),
            ("table_setup_button","玩家席位与归属…",None,lambda: edit_table(window)),
            ("round_button","抽牌与计分…",None,lambda: edit_rounds(window)),
            ("match_button","逐轮试玩…",None,lambda: play_rounds(window)),
        ]:
            button = QPushButton(title, window)
            setattr(window, name, button)
            if key:
                button.setShortcut(key)
            button.clicked.connect(callback)
        window.retry_start_button.setEnabled(False)
        self.sync()

    def sync(self):
        self.window.undo_button.setEnabled(bool(self.undo))
        self.window.redo_button.setEnabled(bool(self.redo))

    def reset(self):
        self.head = self.saved = None
        self.undo.clear()
        self.redo.clear()
        self.sync()

    def invalidate_preview(self):
        # 即使撤销回同一内容，上一轮调试的请求身份也已经失效。
        self.revision += 1
        w = self.window
        w.current_compile = None
        w.retry_start_button.setEnabled(False)
        w.save_start_button.setEnabled(False)
        w._debug_located = None
        if w._debug_session is not None:
            w._debug_session.close()
            w._debug_session = None
            w._debug_control.bind(None)
        w.debug_view.clear()
        w.debug_diagnostics.clear()
        w.debug_label.setText("请用当前工程重新编译或开局。")
        w._clear_assembly_result()
        w.playtest_button.setEnabled(False)
        w.export_button.setEnabled(False)

    def observe(self, clean):
        if self.moving:
            return
        w = self.window
        if self.head != w.applied:
            if self.head is None:
                # 仅切换工程时清除旧包选择；同一工程内仍可显式试跑上次成功快照。
                w.compiled_snapshot = None
                w._reset_debug_external_source()
            else:
                self.undo.append(self.head)
                del self.undo[:-40]
                self.redo.clear()
            self.head = deepcopy(w.applied)
            self.invalidate_preview()
        if clean:
            self.saved = self.head if w.path else None
        self.sync()

    def move(self, forward):
        take, put = (self.redo, self.undo) if forward else (self.undo, self.redo)
        if not take:
            return
        w = self.window
        put.append(self.head)
        self.head = take.pop()
        self.moving = True
        try:
            self.invalidate_preview()
            w._adopt_agent(deepcopy(self.head))
            if self.head == self.saved:
                w._mark_clean()
            w._set_status("已重做" if forward else "已撤销")
        finally:
            self.moving = False
            self.sync()


def new_blank(w):
    from python.author_agent.creation import edit
    name, accepted = QInputDialog.getText(w, "新建空白规则工程", "工程名称")
    if not accepted:
        return
    try:
        project = edit({}, "new_project", dict(package_id=name.strip().replace(" ", "_"),
                                              name=name.strip(), schema_version="0.2.12"))
    except ValueError as exc:
        w._set_status(f"请检查工程名称。{exc}", error=True)
        return
    if not w._confirm_replace("新建空白规则工程"):
        return
    w.assistant.new_document()
    w.history.reset()
    w.applied, w.path, w._legacy_source = project, None, None
    w._reset_debug_external_source()
    w._adopt_agent(project)
    w.navigation["规则编辑"].click()
    w._set_status("空白工程已建立。可先创建玩家席位，再安排游戏从哪里开始。")


def batch_seats(w):
    from .first_use_seats import edit_seats, player_count
    if w.applied is None:
        new_blank(w)
        if w.applied is None:
            return
    project = w.applied
    if project["document"]["schemaVersion"] not in ("0.2.11", "0.2.12"):
        w._set_status("批量创建席位需要规则版本 0.2.11 或更高。", error=True)
        return
    candidate = edit_seats(project, w)
    if candidate is not None and w.applied is project:
        w._adopt_agent(candidate)
        w._set_status(f"草稿已有 {player_count(candidate)} 位玩家。可设置身份、物料或游戏流程。")


def edit_table(w):
    from .match_setup_dialog import MatchSetupDialog
    if w.applied is None:
        new_blank(w)
        if w.applied is None:
            return
    if w.applied["document"]["schemaVersion"] not in ("0.2.11", "0.2.12"):
        w._set_status("席位与归属需要 0.2.11 规则。请先到「工程与版本」升级规则版本。", error=True)
        return
    dialog = MatchSetupDialog(w.applied, w)
    if dialog.exec() and dialog.candidate != w.applied:
        w._adopt_agent(dialog.candidate)
        w._set_status("已应用席位与归属。到「运行调试」点「编译并开局」查看本局关系。")
    dialog.deleteLater()


def edit_rounds(w):
    from .round_dialog import RoundEditor
    if w.applied is None:
        new_blank(w)
        if w.applied is None:
            return
    if w.applied["document"]["schemaVersion"] not in ("0.2.11", "0.2.12"):
        w._set_status("循环发牌需要 0.2.11 规则。请选择「新建空白工程」或打开已有 0.2.11 文件。", error=True)
        return
    dialog = RoundEditor(w.applied, w)
    if dialog.exec() and dialog.candidate != w.applied:
        w._adopt_agent(dialog.candidate)
        w._set_status("规则已编译。点「逐轮试玩」查看每轮结果。")
    dialog.deleteLater()


def play_rounds(w):
    from .round_dialog import RoundPlay, cycles
    if not w.applied or not cycles(w.applied):
        w._set_status("先在「抽牌与计分」设置发牌和获胜条件。")
        return
    dialog = RoundPlay(w.applied, w)
    dialog.exec()
    dialog.deleteLater()
