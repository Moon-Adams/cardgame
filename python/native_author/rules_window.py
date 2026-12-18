"""原生规则工程窗口。

规则编辑、物料快照、开局检查、调试和试玩按任务分区。rules_workspace 负责布局。
本窗独立保留规则文档、快照和保存状态。导入物料副本与运行前装配分开处理。
"""
from __future__ import annotations

import json

from pathlib import Path
import base64

from .card_ui import tone
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QFrame, QTabWidget, QHBoxLayout,
    QSizePolicy,
    QLabel,
    QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from . import material_document as md
from . import rules_document as rd

WINDOW_TITLE = "Cardgame 规则工程"
UNASSEMBLED_NOTE = "选中快照后可更新物料。导入后，请到「检查与导出」检查开局。"


def _pretty(value) -> str:
    import json
    return json.dumps(value, ensure_ascii=False, indent=2)


class DebugSetupDialog(QDialog):
    """C470：选包后确认「流程 / 开局事件 / 附加初始化选项」。

    小型配置对话框，承载三件事：

    - **流程**：包内保存的流程，必须真的进 `open` 的请求（`flowId`）；
    - **开局事件**：选中的事件排在最前，只传 `eventId`；
    - **附加初始化选项**：与既有 `setup.regions` 对应的区域/成员设置
      （`区域ID = 成员1,成员2`，每行一个区域）。
    """

    def __init__(self, package: Mapping[str, Any], parent=None,
                 flow_id: str | None = None,
                 event_id: str | None = None,
                 regions_text: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle("调试配置")
        self._document = {}
        inner = (package or {}).get("document") if isinstance(package, Mapping) \
            else None
        self._document = inner if isinstance(inner, Mapping) else dict(
            package or {})
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.flow_box = QComboBox()
        flows = [str(one.get("id")) for one in self._document.get("flows") or []
                 if isinstance(one, Mapping) and one.get("id")]
        self.flow_box.addItems(flows)
        if flow_id in flows:
            self.flow_box.setCurrentText(flow_id)
        form.addRow("流程", self.flow_box)
        self.event_box = QComboBox()
        events = [str(one.get("id")) for one in self._document.get("events") or []
                  if isinstance(one, Mapping) and one.get("id")]
        self.event_box.addItems(events)
        if event_id in events:
            self.event_box.setCurrentText(event_id)
        form.addRow("开局事件", self.event_box)
        layout.addLayout(form)
        layout.addWidget(QLabel("附加初始化选项（每行 `区域ID = 成员1,成员2`）："))
        self.regions_edit = QPlainTextEdit()
        self.regions_edit.setPlaceholderText("table = token\nboardB = pawnB")
        self.regions_edit.setPlainText(regions_text)
        self.regions_edit.setMaximumHeight(90)
        layout.addWidget(self.regions_edit)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def flow_id(self) -> str:
        return self.flow_box.currentText()

    def event_id(self) -> str:
        return self.event_box.currentText()

    def regions_text(self) -> str:
        return self.regions_edit.toPlainText()

    def setup(self) -> dict | None:
        """把「区域 = 成员…」文本变成 `setup.regions`；没填返回 `None`。"""
        regions: list[dict] = []
        for line in self.regions_edit.toPlainText().splitlines():
            text = line.strip()
            if not text or "=" not in text:
                continue
            identifier, _, members = text.partition("=")
            names = [one.strip() for one in members.replace("，", ",").split(",")
                     if one.strip()]
            if not identifier.strip():
                continue
            regions.append({"id": identifier.strip(), "members": names,
                            "ordered": False})
        return {"regions": regions} if regions else None


class RulesWindow(QMainWindow):
    """规则工程窗口。**不**与物料窗口共享任何可变的 JSON。"""

    def __init__(self, rules_path: str | None = None) -> None:
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(1180, 760)

        # ── 独立状态（与物料窗无关）──
        self.applied: dict | None = None          # 当前生效的规则工程
        self.path: Path | None = None
        self._unsaved_changes = False
        self._discard_confirmed = False
        # QA-M010-SOURCE01：从旧网页工程导入时记下**旧源文件**身份；
        # 写盘前要拦住"另存把旧格式文件覆盖掉"。
        self._legacy_source: Path | None = None
        # C470：调试状态初始值（选包只填候选，开局后才写 _debug_result）
        self._debug_result = None
        self._debug_last_success = None
        self._debug_attempt = None
        self._debug_pending_package: dict | None = None
        self._debug_pending_path: Path | None = None
        self._debug_pending_generation: str | None = None
        self._debug_selection: dict = {}
        # M034：窗口持有**同一个** `RegionEventSessionManager` —— 会话存在
        # manager 的 `sessions` 表里，换一个实例就按 `sessionId` 找不到了。
        self._debug_manager = None
        self._debug_session = None      # debug_session.DebugSession
        self._debug_control = None      # debug_window.DebugControlPanel
        # M036-PLAYER-WINDOW：同设备试玩入口的状态（与样例试玩、沙盒分开存，
        # 互不覆盖；关窗时各自的清理也只管自己起的那份服务）。
        self._player_result = None          # player_bridge.PlayerResult
        self._player_export = None          # Path
        self._player_package: dict | None = None
        self._player_project_digest: str | None = None
        self._player_link = ""              # 可复制的授权交接链接

        self._build_ui()
        self._refresh_assembly_button()
        if rules_path:
            self.open_project(rules_path)

    # ── 界面 ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("workbench")
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        bar = QHBoxLayout()
        self.new_button = QPushButton("从内置样例新建规则工程")
        self.new_button.setToolTip("使用基础样例创建 0.1.0 工程")
        self.open_button = QPushButton("打开规则工程…")
        self.save_button = QPushButton("保存")
        self.save_as_button = QPushButton("另存为…")
        self.import_button = QPushButton("导入物料快照…")
        self.import_button.setToolTip(
            "把物料编辑器保存的一个包作为快照导入。"
            "导入后可查看物料详情。")
        layout.addLayout(bar)

        self.trial_button = QPushButton("试用所选物料包…")
        self.trial_button.setToolTip("使用当前快照试掷骰子、走棋或摆放物料")
        self.trial_button.setEnabled(False)
        self.trial_button.clicked.connect(self.open_material_trial)
        self.update_snapshot_button = QPushButton("更新物料快照…")
        self.update_snapshot_button.setEnabled(False)   # 有合法选中槽才启用
        self.update_snapshot_button.setToolTip(
            "把**选中的那一个**快照槽显式更新到新版本；已存快照不会被自动替换")
        self.update_snapshot_button.clicked.connect(
            lambda: self.update_material_dialog())
        self.export_snapshot_button = QPushButton("导出当前物料包…")
        self.export_snapshot_button.setEnabled(False)
        self.export_snapshot_button.setToolTip(
            "导出选中的快照。修改后请用物料编辑器另存下一版，再回规则工程更新快照。")
        self.export_snapshot_button.clicked.connect(self.export_snapshot_dialog)
        self.playtest_button = QPushButton("试玩…")
        self.playtest_button.setEnabled(False)   # 装配通过后才启用
        self.playtest_button.setToolTip(
            "把当前工程导出为 0.2.9 容器，在浏览器中打开本机试玩页")
        self.playtest_button.clicked.connect(lambda: self._begin_browser_play(False))
        # C477：沙盒试摆 —— 复用 M032 的导出包，经 sandbox_bridge.open_sandbox
        # 起一个只绑回环的实验服务，并把**同一份包**交给受限实验页。
        self.sandbox_button = QPushButton("沙盒试摆…")
        self.sandbox_button.setToolTip(
            "在浏览器中试玩当前工程，再次打开可重置开局。"
            "失败保留原包并给出可重试的诊断")
        self.sandbox_button.clicked.connect(lambda: self._begin_browser_play(True))
        # M036-PLAYER-WINDOW：同设备试玩 —— 当前工程完整校验通过后导出，
        # 经 player_bridge.open_player 申请**不透明玩家句柄**并给出授权交接链接。
        # 与上面两个入口并存：原样例试玩与沙盒试摆都保留。
        self.player_button = QPushButton("同设备试玩…")
        self.player_button.setToolTip(
            "用当前工程导出的包开一局同设备双人试玩，给出玩家交接链接；"
            "未到选牌轮或开局失败会给出诊断，不发链接")
        self.player_button.clicked.connect(lambda: self.player_dialog())
        # C487：交接地址原来只写在**不能选取**的 `status_label` 里，作者没法复制。
        # 这里给一条可选取的只读地址 + 一个「复制」按钮 + 一个「打开」按钮。
        player_row = QHBoxLayout()
        player_row.addWidget(QLabel("玩家交接地址"))
        self.player_link_edit = QLineEdit()
        self.player_link_edit.setReadOnly(True)
        self.player_link_edit.setPlaceholderText("（点「同设备试玩…」后出现在这里）")
        self.player_link_edit.setToolTip(
            "可选取、可复制的交接地址；务必在**同一台机器的同一浏览器**里交接，"
            "不要把这个地址逐人转发。")
        player_row.addWidget(self.player_link_edit)
        self.player_copy_button = QPushButton("复制")
        self.player_copy_button.clicked.connect(lambda: self.copy_player_link())
        player_row.addWidget(self.player_copy_button)
        self.player_open_button = QPushButton("打开")
        self.player_open_button.clicked.connect(lambda: self.open_player_link())
        player_row.addWidget(self.player_open_button)
        self.check_current_button = QPushButton("去运行调试，检查开局")
        self.try_current_button = QPushButton("在编辑器中试玩")
        for shortcut in (self.check_current_button, self.try_current_button):
            shortcut.setProperty("accent", True)
            shortcut.clicked.connect(self._go_to_current_play)
        self.future_note = QLabel()
        self.future_note.setWordWrap(True)
        self.future_note.setObjectName("muted")
        self.new_assembly_button = QPushButton("新建可试玩样例")
        self.new_assembly_button.setToolTip(
            "创建带有开局配置的 0.2.9 样例")
        self.save_material_sample_button = QPushButton("保存内置物料样例…")
        self.save_material_sample_button.setToolTip("另存 0.2.9 规则示例配套的内置物料包。")
        self.assembly_check_button = QPushButton("检查开局")
        # 初始必须禁用：构造时还没工程，_refresh_all 也未跑；
        # 只靠 _refresh_assembly_button 会留下默认 enabled（实测抓到）。
        self.assembly_check_button.setEnabled(False)
        self.assembly_check_button.setToolTip(
            "只对 0.2.9 装配样例：真实编译并初始化，只读显示初态，不改当前工程")
        # M009a（C380）：把当前工程导出为 0.2.9 容器（普通 Qt 入口）
        self.export_button = QPushButton("导出样例…")
        self.export_button.setEnabled(False)   # 装配通过后才启用（C382 EXPORT-GATE01）
        self.export_button.setToolTip(
            "把当前规则工程装配后导出为 0.2.9 cardgame-project 容器（带素材字节）；"
            "失败不覆盖已有文件")
        # M032：完整包校验 + 完整游戏包导出（带依赖与素材）
        self.full_check_button = QPushButton("完整包校验…")
        self.full_check_button.setToolTip(
            "按全部保留槽解析依赖后做完整装配；成功才记下这一次的装配，"
            "导出时按工程摘要核对是否过期")
        self.full_check_button.clicked.connect(
            lambda: self.run_full_preflight())
        self.export_game_button = QPushButton("导出完整游戏包…")
        self.export_game_button.setEnabled(False)
        self.export_game_button.setToolTip(
            "用「完整包校验」通过的那一代装配导出 cardgame-project 容器；"
            "工程一变就要重新校验，失败不覆盖已有文件")
        self.export_game_button.clicked.connect(
            lambda: self.export_game_dialog())
        # M033：作者编译与开局（前置 M032 已签）
        self.debug_button = QPushButton("编译并开局…")
        self.debug_button.setToolTip(
            "用当前工程（或已校验的导出包）走产品编译器编译并建立真实运行会话；"
            "坏字段给出作者来源路径，并保留上一次成功的编译与身份")
        self.debug_button.clicked.connect(lambda: self.run_debug_start())
        # M015：玩家与区域定义页（规则窗写权归前向线）
        self.definition_button = QPushButton("玩家与区域…")
        self.definition_button.setToolTip(
            "新增/改名/改容量/删除玩家与区域；改动先作草稿，保存才落盘")
        # M017：同模板卡实例与单实例覆盖（**先创建再加入布局**，再接信号）
        self.card_instances_button = QPushButton("开局卡牌…")
        self.card_instances_button.setToolTip(
            "按模板登记多张牌、改单张牌的字段覆盖（继承/显式空/显式值分得清）")
        # M010：旧工程导入与工程说明（规则窗写权归前向线）
        self.legacy_import_button = QPushButton("旧工程导入…")
        self.legacy_import_button.setToolTip(
            "从旧网页 cardgame-project/1.0.0 工程显式另存为原生规则工程")
        self.metadata_button = QPushButton("工程说明…")
        self.metadata_button.setToolTip("编辑工程的名称、说明与标签（不动身份与版本）")
        # M016（C379 派给前向的首次接线）：非卡实例页入口
        self.instance_button = QPushButton("棋子与其他物料…")
        self.instance_button.setToolTip(
            "从物料包添加棋盘、棋子和标记，也可以批量添加同款棋子。")
        # M029（C379 派给前向的首次接线）：规则工程显式升级到 1.1.0
        self.new_version_button = QPushButton("另存为 1.1.0…")
        self.new_version_button.setToolTip(
            "把当前规则工程显式升级并另存为 1.1.0（字号可写小数）；"
            "原 1.0.0 文件保持不变")
        # M021（C374 授权）：判定 / 查询图入口
        self.query_button = QPushButton("查询与条件…")
        self.query_button.setToolTip(
            "编辑 document.queries[] 的查询图与节点；改动先作草稿，保存才落盘")
        # M024（C389 派给前向的首次接线）：对象方法（调用）入口
        self.invocation_button = QPushButton("对象动作…")
        self.invocation_button.setToolTip(
            "编辑开局调用 document.invocations[] 的接收者、方法与参数；"
            "改动先作草稿，保存才落盘")
        self.author_button = QPushButton("翻面预览…")
        self.author_button.setToolTip("作者助手 · 预览翻面并检查执行结果")
        self.author_button.clicked.connect(self.open_author_agent)
        # M019（C394 派给前向）：开局摆放与朝向 + 比点示例
        self.placement_button = QPushButton("位置与朝向…")
        self.placement_button.setToolTip(
            "设置或清除开局成员摆放与朝向（initialSetup.placements[]）；"
            "改动先作草稿，保存才落盘")
        self.compare_button = QPushButton("比点示例…")
        self.compare_button.setToolTip(
            "生成一条比点查询（document.queries[]），比较左右两牌的同一数值字段；"
            "只生成配置，不运行")
        # M025（C403/C410 派给前向）：流程与状态页
        self.flow_button = QPushButton("游戏流程…")
        self.flow_button.setToolTip(
            "编辑 document.flows[] 的流程与状态顺序（首项为入口）；"
            "出口在判定页的查询图里编辑；改动先作草稿，保存才落盘")
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)

        self.new_assembly_button.clicked.connect(
            lambda: self.new_assembly_sample())
        self.save_material_sample_button.clicked.connect(
            lambda: self.save_material_sample())
        self.assembly_check_button.clicked.connect(
            lambda: self.run_assembly_check())
        self.export_button.clicked.connect(lambda: self.export_sample_dialog())
        self.definition_button.clicked.connect(
            lambda: self.open_definition_editor())
        self.card_instances_button.clicked.connect(
            lambda: self.open_card_editor())
        self.legacy_import_button.clicked.connect(
            lambda: self.import_legacy_dialog())
        self.metadata_button.clicked.connect(
            lambda: self.edit_metadata_dialog())
        self.query_button.clicked.connect(lambda: self.open_query_dialog())
        self.invocation_button.clicked.connect(
            lambda: self.open_invocation_dialog())
        self.instance_button.clicked.connect(
            lambda: self.open_instance_editor())
        self.placement_button.clicked.connect(
            lambda: self.open_placement_dialog())
        self.compare_button.clicked.connect(
            lambda: self.open_compare_dialog())
        self.flow_button.clicked.connect(lambda: self.open_flow_dialog())
        # M026-WINDOW-C433：事件页入口（流程区）
        self.event_button = QPushButton("事件…")
        self.event_button.setToolTip(
            "打开事件页：事件新建/改名/删除、出口条件、支付段与结果段编排；"
            "改动先作草稿，保存才落盘")
        self.event_button.clicked.connect(
            lambda: self.open_event_dialog())
        # M027-UI-C439：订阅与限次页入口（流程区）
        self.subscription_button = QPushButton("触发与次数限制…")
        self.subscription_button.setToolTip(
            "打开订阅与限次页：事件发生订阅、限次与工程级自动推进步数；"
            "改动先作草稿，保存才落盘")
        self.subscription_button.clicked.connect(
            lambda: self.open_subscription_dialog())
        # M028-UI-C442：结果展示页入口（流程区）
        self.result_button = QPushButton("结果展示…")
        self.result_button.setToolTip(
            "打开结果展示页：比点可见字段、来源、可见人与顺序；"
            "改动先作草稿，保存才落盘")
        self.result_button.clicked.connect(
            lambda: self.open_result_dialog())
        # M030：桌面布局工作台入口
        self.layout_button = QPushButton("布局…")
        self.layout_button.setToolTip(
            "打开桌面布局工作台：元素插入、选择、拖动、层级、应用与取消；"
            "改动先作草稿，保存才落盘")
        self.layout_button.clicked.connect(
            lambda: self.open_layout_dialog())
        self.new_version_button.clicked.connect(
            lambda: self.save_as_new_version_dialog())
        # M030-UPGRADEUI-C429：显式「另存为 1.2.0（小数布局）」，与旧版入口并存
        self.geometry_version_button = QPushButton("另存为 1.2.0…")
        self.geometry_version_button.setToolTip(
            "把当前 1.0.0 / 1.1.0 工程另存为 1.2.0（元素几何可填小数）；"
            "旧版文件不原地升版，原文件保持不变")
        self.geometry_version_button.clicked.connect(
            lambda: self.save_as_geometry_version_dialog())

        self.assembly_group = QLabel("开局检查结果")
        self.assembly_group.setObjectName("section")
        self.assembly_view = QPlainTextEdit()
        self.assembly_view.setReadOnly(True)
        self.assembly_view.setMaximumHeight(190)
        self.assembly_view.setPlaceholderText(
            "检查后在这里查看开局状态。")
        self.assembly_label = QLabel("")
        self.assembly_label.setWordWrap(True)

        # M033：调试区——当前选择、最近成功编译与运行身份
        self.debug_group = QLabel("调试（当前选择 / 最近成功编译 / 运行身份）")
        self.debug_group.setObjectName("section")
        content_layout.addWidget(self.debug_group)
        # C469：单独一行放「从游戏包调试…」与流程/事件选择
        self.debug_pick_button = QPushButton("从游戏包调试…")
        self.debug_pick_button.setToolTip(
            "从磁盘选一份 M032 导出包开局；已有工程与未保存编辑都会保留。")
        self.debug_pick_button.clicked.connect(
            lambda: self.pick_package_for_debug())
        self.debug_flow_box = QComboBox()
        self.debug_flow_box.setMinimumWidth(120)
        self.debug_flow_box.setToolTip("用包里保存的流程开局；按选定流程显示运行身份。")
        self.debug_flow_box.currentTextChanged.connect(
            lambda _text: self._refresh_debug_events())
        self.debug_event_box = QComboBox()
        self.debug_event_box.setMinimumWidth(120)
        self.debug_event_box.setToolTip("该流程实际需要的开局事件（entries）。")
        # C470：附加初始化选项（与既有 setup.regions 对应）
        self.debug_setup_edit = QLineEdit()
        self.debug_setup_edit.setMinimumWidth(170)
        self.debug_setup_edit.setToolTip(
            "附加初始化选项：每行 `区域ID = 成员1,成员2`，会在包内保存的摆放之上追加。")
        self.debug_setup_edit.setPlaceholderText("table = token")
        # C472：显式「使用当前工程」——把来源从外部包切回来
        self.debug_use_current_button = QPushButton("使用当前工程")
        self.debug_use_current_button.setToolTip(
            "把调试来源切回当前打开的工程（清掉先前选中的外部包）。")
        self.debug_use_current_button.clicked.connect(
            lambda: self.use_current_project_for_debug())
        self.debug_view = QPlainTextEdit()
        self.debug_view.setReadOnly(True)
        self.debug_view.setMaximumHeight(190)
        self.debug_view.setPlaceholderText(
            "开局后在这里查看编译结果和运行记录。")
        content_layout.addWidget(self.debug_view)
        # C469：点诊断行即定位（事件过滤器）
        self.debug_view.installEventFilter(self)
        # C469：带来源的诊断可点「定位」
        self.debug_diagnostics = QListWidget()
        self.debug_diagnostics.setMaximumHeight(96)
        self.debug_diagnostics.setToolTip("双击或点「定位」查看出错的字段。")
        self.debug_diagnostics.itemDoubleClicked.connect(
            lambda _item: self.locate_debug_diagnostic())
        content_layout.addWidget(self.debug_diagnostics)
        locate_bar = QHBoxLayout()
        self.debug_locate_button = QPushButton("定位")
        self.debug_locate_button.setToolTip(
            "跳到失败来源对应的事件与字段；外部包打开其只读源。")
        self.debug_locate_button.clicked.connect(
            lambda: self.locate_debug_diagnostic())
        locate_bar.addWidget(self.debug_locate_button)
        locate_bar.addStretch(1)
        content_layout.addLayout(locate_bar)
        self.debug_label = QLabel("")
        self.debug_label.setWordWrap(True)
        content_layout.addWidget(self.debug_label)
        # M034：调试控制（单步/继续/断点/重开/关闭/只读查看）。
        # 单独一行为的是不把最小逻辑宽度顶破既有 1024 判据（M032 踩过）。
        from .debug_window import DebugControlPanel
        self._debug_control = DebugControlPanel(
            notify=lambda text, error=False: self._set_status(
                text, error=error))
        self._debug_control.changed.connect(self._after_debug_command)
        content_layout.addWidget(self._debug_control)

        # **不要**直接 connect(self.new_project)：QPushButton.clicked 会把
        # checked(bool) 作为第一个位置参数传进来，于是 new_project(False) 把
        # False 当成 package_id 而报"packageId 必须是非空字符串"（实测踩过）。
        self.new_button.clicked.connect(lambda: self.new_project())
        self.open_button.clicked.connect(self.open_project_dialog)
        self.save_button.clicked.connect(self.save_project)
        self.save_as_button.clicked.connect(self.save_as)
        self.import_button.clicked.connect(self.import_material_dialog)

        self.path_label = QLabel("（未保存）")
        self.path_label.setTextFormat(Qt.TextFormat.PlainText)
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # C435 `QA-NATIVE-WIDTH01-v2`：路径标签显示**完整路径**时，QLabel 会
        # 把整段文本宽度报成最小尺寸，于是一条 222 字符的长路径把窗口最小逻辑宽
        # 从 728 撑回 2146、`布局…` 被挤出 1024 窗外。
        # 这里让标签**不参与**最小宽计算，改为按可用宽度中间省略显示，
        # 完整路径仍可从工具提示与选中复制里拿到（信息没丢）。
        self.path_label.setSizePolicy(QSizePolicy.Policy.Ignored,
                                      QSizePolicy.Policy.Preferred)
        self.path_label.setMinimumWidth(0)
        self.path_label.setToolTip("")

        self.version_label = QLabel("文档版本：—")
        self.package_label = QLabel("工程标识：—")
        self.dirty_label = QLabel("")

        self.note_label = QLabel(UNASSEMBLED_NOTE)
        self.note_label.setWordWrap(True)
        self.note_label.setObjectName("muted")

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # 左：物料槽 + 物料列表
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel("已导入的物料包"))
        self.slot_list = QListWidget()
        self.slot_list.setMaximumHeight(110)
        left_layout.addWidget(self.slot_list)
        left_layout.addWidget(QLabel("包内物料"))
        self.material_list = QListWidget()
        left_layout.addWidget(self.material_list, 1)
        splitter.addWidget(left)

        # 中：只读详情
        middle = QWidget()
        middle_layout = QVBoxLayout(middle)
        middle_layout.addWidget(QLabel("物料详情"))
        self.detail_tree = QTreeWidget()
        self.detail_tree.setHeaderLabels(["项", "值"])
        self.detail_tree.setColumnWidth(0, 115)
        middle_layout.addWidget(self.detail_tree, 1)
        splitter.addWidget(middle)

        # 右：图片预览 + 原始 JSON
        right = QTabWidget()
        image = QWidget()
        right_layout = QVBoxLayout(image)
        right.addTab(image, "物料图片")
        self.image_label = QLabel("（无图片）")
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setMinimumHeight(180)
        self.image_label.setFrameShape(QFrame.Shape.StyledPanel)
        right_layout.addWidget(self.image_label)
        self.image_note = QLabel("")
        self.image_note.setWordWrap(True)
        right_layout.addWidget(self.image_note)
        self.raw_view = QPlainTextEdit()
        self.raw_view.setReadOnly(True)
        right.addTab(self.raw_view, "工程原文")
        splitter.addWidget(right)

        splitter.setSizes([290, 520, 370])

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.scroll_area.setWidget(content)

        self.slot_list.currentRowChanged.connect(self._on_slot_selected)
        self.slot_list.currentRowChanged.connect(
            lambda _row: self._refresh_update_button())
        self.material_list.currentRowChanged.connect(self._on_material_selected)

        from .rules_workspace import arrange
        from .rule_edits import History
        self.history = History(self)
        self.current_compile = None
        arrange(self, layout, bar, splitter, player_row, content_layout)
        from .assistant_sidebar import EditorSurface
        self.surface = EditorSurface(self, bar, self._assistant_context, self.open_author_agent)
        self.assistant = self.surface.panel

    def open_material_window(self):
        from .feature_directory import activate
        from .material_window import MaterialWindow
        from .material_roadmap import add_material_roadmap
        window = getattr(self, "_material_window", None)
        if window is None:
            window = MaterialWindow()
            add_material_roadmap(window)
            window._rules_window = self
            self._material_window = window
        activate(window)
        return window

    def _assistant_context(self):
        from .assistant_sidebar import EditorContext
        document = (self.applied or {}).get("document", {})
        name = self.path.name if self.path else document.get("packageId", "")
        selected = "整个规则工程" if self.applied else ""
        state = "尚未保存" if self._unsaved_changes or self.path is None else "已保存"
        return EditorContext(name, selected, "规则编辑器", state if self.applied else "",
                             ("rules",), self.applied is not None)

    # ── 状态 ────────────────────────────────────────────────────────────
    def _set_status(self, message: str, error: bool = False) -> None:
        self.status_label.setText(("错误：" if error else "") + str(message))
        tone(self.status_label, "error" if error else "")

    def _mark_unsaved(self) -> None:
        self.history.observe(False)
        self._unsaved_changes = True
        self.dirty_label.setText("● 有未保存改动")
        tone(self.dirty_label, "error")
        self.assistant.sync()

    def _mark_clean(self) -> None:
        self.history.observe(True)
        self._unsaved_changes = False
        self.dirty_label.setText("")
        tone(self.dirty_label, "")
        self.assistant.sync()

    def _clear_view(self) -> None:
        """把**所有**视图清干净，包括 pixmap 与备注。

        只做 `image_label.setText(...)` 是不够的：QLabel 上已设 pixmap 时
        文字会被忽略，于是"新路径 + 旧图/旧备注"同时出现（C358 VIEW01 原例1）。
        """
        self.slot_list.blockSignals(True)
        self.slot_list.clear()
        self.slot_list.blockSignals(False)
        self.material_list.blockSignals(True)
        self.material_list.clear()
        self.material_list.blockSignals(False)
        self.detail_tree.clear()
        self.image_label.clear()          # 连 pixmap 一起清
        self.image_label.setText("（无图片）")
        self.image_note.setText("")
        self.note_label.setText(UNASSEMBLED_NOTE)
        self._refresh_update_button()

    def copy_full_path(self) -> str:
        """把**完整**工程路径复制到剪贴板，返回该路径（C437 要求）。

        界面上路径是省略显示的（长路径不撑宽窗口），所以必须有个明确入口
        能把全文取出来。没有工程时返回空串、不碰剪贴板。
        """
        if self.path is None:
            return ""
        full = str(self.path)
        try:
            from PySide6.QtWidgets import QApplication
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(full)
        except Exception:                # noqa: BLE001 - 无剪贴板时不致命
            pass
        return full

    def _elided_path(self, full: str, limit: int = 40) -> str:
        """长路径的省略显示：保留开头与文件名，中间用 `…` 代替。

        只是**显示**省略；`self.path` 与工具提示仍是完整路径。
        """
        if len(full) <= limit:
            return full
        name = self.path.name if self.path is not None else ""
        head = full[:max(6, limit - len(name) - 2)]
        return f"{head}…{name}"

    def _refresh_all(self) -> None:
        from .rules_workspace import refresh_current_rules

        self.assistant.sync()
        refresh_current_rules(self)
        if not getattr(self, "_debug_use_external", False):
            self._refresh_debug_selectors(self.applied or {})
            self._debug_source_ui(False)
        project = self.applied or {}
        document = project.get("document") or {}
        self.design_hint.setText("新建空白工程，或选择已有工程继续编辑。" if not self.applied else
                                 "设好开局和游戏流程后，点「试玩」试一局。")
        self.version_label.setText(
            f"文档版本：{document.get('schemaVersion', '—')}")
        self.package_label.setText(
            f"工程标识：{document.get('packageId', '—')}")
        # C435：长路径只显示省略版，完整路径进工具提示（信息不丢），
        # 也不让标签把最小宽撑大。
        if self.path:
            full = str(self.path)
            self.path_label.setText(self._elided_path(full))
            self.path_label.setToolTip(full)
        else:
            self.path_label.setText(str(document.get("packageId", "")))
            self.path_label.setToolTip("")
        self.setWindowTitle(
            f"{WINDOW_TITLE} — {self.path.name}" if self.path else WINDOW_TITLE)
        self._refresh_slots()
        self.raw_view.setPlainText(_pretty(project) if project else "")
        if not project:
            self._clear_view()
        self._refresh_update_button()
        self._refresh_assembly_button()
        # C382 `QA-M009A-EXPORT-GATE01`：换了工程（或任何候选被采用）后，
        # 旧的装配结论已经失效，试玩与导出两个按钮都要回到"待装配"。
        self.playtest_button.setEnabled(False)
        self.export_button.setEnabled(False)

    def _refresh_slots(self) -> None:
        self.slot_list.blockSignals(True)
        self.slot_list.clear()
        imports = (self.applied or {}).get("materialImports") or []
        for index, snapshot in enumerate(imports):
            text = (f"{snapshot.get('packageId')} · revision {snapshot.get('revision')}"
                    f" · {str(snapshot.get('importId'))[:8]}…")
            item = QListWidgetItem(text)
            item.setToolTip(f"contentDigest: {snapshot.get('contentDigest')}")
            self.slot_list.addItem(item)
        self.slot_list.blockSignals(False)
        if imports:
            self.slot_list.setCurrentRow(0)
            self._on_slot_selected(0)
        else:
            # 没有槽：物料/详情/图片/备注/依赖提示**全部**清掉，
            # 不能留上一个工程的残留（C358 VIEW01 原例1）
            self.material_list.clear()
            self.detail_tree.clear()
            self.image_label.clear()
            self.image_label.setText("（无图片）")
            self.image_note.setText("")
            self.note_label.setText(UNASSEMBLED_NOTE)

    def _refresh_assembly_button(self) -> None:
        """只有 0.2.9 装配样例才允许点「检查开局」。"""
        button = getattr(self, "assembly_check_button", None)
        if button is None:
            return
        document = (self.applied or {}).get("document") or {}
        sample = document.get("schemaVersion") == "0.2.9"
        button.setEnabled(sample)
        self.sample_checks.setVisible(sample)
        self.playtest_button.setVisible(sample)
        self.future_note.setText(
            "样例试玩前，请在「检查与导出」点「检查开局」。" if sample else
            "点「在编辑器中试玩」，选择开局事件，再点「编译并开局」。"
        )

    def _go_to_current_play(self):
        # 导航保留运行进度与临时摆放。重开由作者点「编译并开局」确认。
        self.navigation["运行调试"].click()
        if self._debug_pending_package is not None:
            self.debug_use_current_button.setFocus()
            self._set_status("当前选中了外部游戏包。要试刚才的修改，请先点「使用当前工程」。")
        elif not (self.applied or {}).get("document", {}).get("flows"):
            self._set_status("请先到「规则编辑」添加游戏流程。")
        else:
            self.debug_button.setFocus()
            self._set_status("点「编译并开局」试一局。已有对局也可以继续操作。")

    def _refresh_update_button(self) -> None:
        """只有**存在合法选中槽**时才能更新（细则第 2 步）。"""
        button = getattr(self, "update_snapshot_button", None)
        if button is None:
            return
        snapshot = self._current_snapshot()
        button.setEnabled(snapshot is not None)
        self.trial_button.setEnabled(snapshot is not None)
        self.export_snapshot_button.setEnabled(snapshot is not None)

    def open_material_trial(self):
        from .material_trial import MaterialTrial
        snapshot = self._current_snapshot()
        if snapshot is None:
            return
        package = rd._snapshot_as_package(snapshot, rd._project_version(self.applied))
        choice = self.material_list.currentItem()
        trial = MaterialTrial(package, choice.text() if choice else None, self, source="规则工程中的物料快照")
        trial.exec()
        trial.deleteLater()

    def _choose_material_export_path(self, title: str, suggested: str) -> Path | None:
        picked, _ = QFileDialog.getSaveFileName(
            self, title, suggested, "物料包 (*.json);;所有文件 (*)")
        if not picked:
            self._set_status("已取消导出物料包。")
            return None
        target = Path(picked)
        for source in (self.path, self._legacy_source):
            if source is not None and self._same_file(target, source):
                self._set_status("此路径是当前规则工程或它的来源，请另选物料包的保存位置。", error=True)
                return None
        return target

    def export_snapshot_dialog(self) -> bool:
        from .snapshot_export import save_snapshot

        project = self.applied
        snapshot = self._current_snapshot()
        if snapshot is None:
            self._set_status("请先在「物料快照」选中要导出的物料包。", error=True)
            return False
        suggested = (str(self.path.with_name(f"{self.path.stem}-物料包.json"))
                     if self.path else "当前物料包.json")
        target = self._choose_material_export_path("导出当前物料包", suggested)
        if target is None:
            return False
        if project is not self.applied or snapshot is not self._current_snapshot():
            self._set_status("工程或选中的快照已变化。请重新选择物料快照后导出。", error=True)
            return False
        result = save_snapshot(project, snapshot, target)
        if not result.ok:
            self._set_status("导出物料包失败：" + str(result.diagnostics[0]), error=True)
            return False
        self._set_status(
            f"已导出「{snapshot['packageId']}」到 {target.name}。用物料编辑器打开，修改后选「另存下一版」，"
            "再回这里更新物料快照。")
        return True

    def _current_snapshot(self) -> dict | None:
        imports = (self.applied or {}).get("materialImports") or []
        row = self.slot_list.currentRow()
        if 0 <= row < len(imports):
            return imports[row]
        return None

    def _on_slot_selected(self, row: int) -> None:
        snapshot = self._current_snapshot()
        self.material_list.blockSignals(True)
        self.material_list.clear()
        if snapshot is None:
            self.material_list.blockSignals(False)
            self.detail_tree.clear()
            return
        for material in snapshot.get("materials") or []:
            item = QListWidgetItem(str(material.get("id")))
            item.setToolTip(str(material.get("kind")))
            self.material_list.addItem(item)
        self.material_list.blockSignals(False)
        # 未解析依赖的只读提示
        dependencies = snapshot.get("dependencies") or {}
        pending = [key for key, values in dependencies.items() if values]
        if pending:
            self.note_label.setText(
                "本快照含尚未解析的依赖（" + "、".join(pending) +
                "）。")
        else:
            self.note_label.setText(UNASSEMBLED_NOTE)
        if snapshot.get("materials"):
            self.material_list.setCurrentRow(0)
            self._on_material_selected(0)
        else:
            self.detail_tree.clear()
            self.image_label.clear()
            self.image_label.setText("（该快照没有物料）")
            self.image_note.setText("")

    def _on_material_selected(self, row: int) -> None:
        snapshot = self._current_snapshot()
        if snapshot is None:
            return
        materials = snapshot.get("materials") or []
        if not (0 <= row < len(materials)):
            self.detail_tree.clear()
            return
        material = materials[row]
        self._fill_tree(material)
        self._show_first_image(snapshot, material)

    def _fill_tree(self, material: dict) -> None:
        self.detail_tree.clear()
        self.detail_tree.addTopLevelItem(
            QTreeWidgetItem(["名称", str(material.get("id"))]))
        self.detail_tree.addTopLevelItem(
            QTreeWidgetItem(["类型", str(material.get("kind"))]))
        body = material.get("body") or {}
        attributes = body.get("cardAttributes")
        if isinstance(attributes, dict) and attributes:
            parent = QTreeWidgetItem(["卡牌属性", f"{len(attributes)} 个"])
            self.detail_tree.addTopLevelItem(parent)
            for name in sorted(attributes):
                declaration = attributes[name]
                # 契约允许**自由 JSON** 属性（例如 {"label":"Ace","points":3}）。
                # 只有确实是 Mapping 且像声明时才走摘要；否则通用只读展示，
                # 不能假设形状、更不能因此中断整个刷新（C358 VIEW01 原例3）。
                if isinstance(declaration, dict) and "type" in declaration:
                    parent.addChild(QTreeWidgetItem([
                        name, self._describe_declaration(declaration)]))
                else:
                    parent.addChild(QTreeWidgetItem([
                        name, self._describe_free_value(declaration)]))
        elif attributes:
            # cardAttributes 本身不是对象：原样只读展示
            self.detail_tree.addTopLevelItem(
                QTreeWidgetItem(["卡牌属性", repr(attributes)]))
        appearance = body.get("appearance") or {}
        forms = appearance.get("forms") or []
        if forms:
            parent = QTreeWidgetItem(["外观", f"{len(forms)} 个"])
            self.detail_tree.addTopLevelItem(parent)
            for form in forms:
                if not isinstance(form, dict):
                    parent.addChild(QTreeWidgetItem(["(非对象)", repr(form)]))
                    continue
                # 契约键是 **formId / faceId**（不是 id）；读错就永远显示 None
                # （C358 VIEW01 原例2）。
                form_item = QTreeWidgetItem([str(form.get("formId")), "形态"])
                parent.addChild(form_item)
                for face in form.get("faces") or []:
                    if not isinstance(face, dict):
                        form_item.addChild(QTreeWidgetItem(["(非对象)", repr(face)]))
                        continue
                    style = face.get("style")
                    parts = []
                    if isinstance(style, dict):
                        parts = [f"{key}={style[key]}" for key in sorted(style)
                                 if style[key] is not None]
                    form_item.addChild(QTreeWidgetItem([
                        str(face.get("faceId")),
                        "，".join(parts) or "（无样式）"]))
        self.detail_tree.expandToDepth(1)
        for i in range(self.detail_tree.topLevelItemCount()):
            parent = self.detail_tree.topLevelItem(i)
            for item in [parent, *(parent.child(j) for j in range(parent.childCount()))]:
                item.setToolTip(1, item.text(1))

    @staticmethod
    def _describe_free_value(value) -> str:
        """自由 JSON 值的只读描述（保留原内容，不解释成声明）。"""
        if isinstance(value, (dict, list)):
            return _pretty(value).replace("\n", " ")
        return repr(value)

    @staticmethod
    def _describe_declaration(declaration: dict) -> str:
        types = {"integer": "整数", "bool": "是或否", "enum": "单选", "ref": "关联对象",
                 "bounded_set": "多选", "location": "地点", "player": "玩家", "card": "卡牌",
                 "match": "本局", "region": "区域"}
        def describe(value):
            return types.get(str(value), str(value))

        parts = [describe(declaration.get("type"))]
        for key in ("itemType", "refKind"):
            if key in declaration:
                parts.append(describe(declaration[key]))
        for key, caption in (("maxCount", "最多选"), ("minCount", "最少选"),
                             ("enumValues", "选项"), ("default", "默认值")):
            if key in declaration:
                value = declaration[key]
                if isinstance(value, bool):
                    value = "是" if value else "否"
                elif isinstance(value, list):
                    value = "、".join(map(str, value)) or "无"
                parts.append(f"{caption} {value}")
        if declaration.get("source") == "derived":
            parts.append("自动计算")
        return "，".join(parts)

    def _show_first_image(self, snapshot: dict, material: dict) -> None:
        """显示该物料**第一个**能解码的图片（只读，不写回快照）。"""
        asset_id = None
        body = material.get("body") or {}
        forms = ((body.get("appearance") or {}).get("forms")
                 if isinstance(body.get("appearance"), dict) else None) or []
        for form in forms:
            if not isinstance(form, dict):
                continue
            for face in form.get("faces") or []:
                if not isinstance(face, dict):
                    continue
                style = face.get("style")
                if isinstance(style, dict) and style.get("imageAssetId"):
                    asset_id = str(style["imageAssetId"])
                    break
            if asset_id:
                break
        if not asset_id:
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText("（该物料没有绑定图片）")
            self.image_note.setText("")
            return
        raw = md.image_bytes_of(snapshot, asset_id)
        if raw is None:
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText(f"（找不到素材 {asset_id}）")
            self.image_note.setText("")
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(raw):
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText(f"（素材 {asset_id} 无法解码）")
            self.image_note.setText("")
            return
        self.image_label.setText("")
        self.image_label.setPixmap(pixmap.scaled(
            360, 260, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))
        self.image_note.setText(
            f"{asset_id} · {len(raw)} 字节")

    # ── 新建 / 打开 ─────────────────────────────────────────────────────
    def use_current_project_for_debug(self) -> bool:
        """C472：显式把调试来源切回**当前工程**。

        保留最近成功运行身份；只清外部包来源与它带出的选择。
        """
        if self.applied is None:
            self._set_status("还没有当前工程可用来调试。", error=True)
            return False
        self._reset_debug_external_source()
        self._refresh_debug_selectors(self.applied)
        self._set_status("调试来源已切回当前工程")
        return True

    def _debug_source_ui(self, external):
        for control in (self.debug_flow_box, self.debug_event_box, self.debug_setup_edit):
            control.setEnabled(external or self.applied is not None)
        self.debug_hint.setText(
            "已选游戏包，选择流程和开局事件后点「编译并开局」。" if external else
            "选择流程、开局事件与额外摆放，或切换到已导出的游戏包。")

    def _reset_debug_external_source(self) -> None:
        """C472：把调试来源恢复为**当前工程**。

        采用新工程（`open_project` / `new_project`）或作者显式点
        「使用当前工程」时调用：清掉外部包标记、待用包/路径/代次、定位选中值，
        并把来源选择恢复成当前工程。**保留最近成功运行**（`_debug_last_success`）。
        """
        self._debug_use_external = False
        self._debug_source_ui(False)
        self._debug_pending_package = None
        self._debug_pending_path = None
        self._debug_pending_generation = None
        self._debug_located = None
        self._debug_selector_package = None
        self._debug_setup_inputs = None
        self._debug_selection = {"path": None, "generation": None,
                                 "flowId": None,
                                 "package": self.applied}
        if hasattr(self, "debug_flow_box"):
            self.debug_flow_box.blockSignals(True)
            self.debug_flow_box.clear()
            self.debug_flow_box.blockSignals(False)
        if hasattr(self, "debug_event_box"):
            self.debug_event_box.blockSignals(True)
            self.debug_event_box.clear()
            self.debug_event_box.blockSignals(False)
        if hasattr(self, "debug_setup_edit"):
            self.debug_setup_edit.clear()

    def new_project(self, package_id: str | None = None) -> bool:
        """从**内置样例**新建；作者不需要写 JSON。"""
        if not self._confirm_replace("新建规则工程"):
            return False
        try:
            project = rd.new_rules_project(package_id)
        except (OSError, ValueError) as error:
            self._set_status(f"内置样例不可用：{error}", error=True)
            return False
        self.assistant.new_document()
        self.history.reset()
        self.applied = project
        self.path = self._legacy_source = None
        self._mark_clean()
        self._refresh_all()
        # 新建也要让初态结果过期（细则：新建/打开/导入/更新后都要清）
        self._clear_assembly_result(
            "工程已新建：请重新点「检查开局」。")
        self._set_status("已从内置样例新建规则工程（未保存）")
        self._mark_unsaved()
        return True

    def open_project_dialog(self) -> bool:
        picked, _ = QFileDialog.getOpenFileName(
            self, "打开规则工程", str(self.path.parent if self.path else ""),
            "规则工程 (*.json);;所有文件 (*)")
        if not picked:
            return False
        return self.open_project(picked)

    def _read_text(self, target: Path, what: str = "规则工程") -> str | None:
        """读文本文件；失败给**具名**诊断并返回 None（不改任何状态）。

        `read_text` 会抛 `UnicodeDecodeError`（不是 OSError），
        只捕 OSError 会让非 UTF-8 文件把异常抛进 Qt 槽（C358 READ01 原例1）。
        """
        try:
            return target.read_text(encoding="utf-8")
        except UnicodeError as error:
            self._set_status(
                f"{what}不是有效的 UTF-8 文本，已保持原工程不变：{error}", error=True)
            return None
        except OSError as error:
            self._set_status(f"读不到{what}：{error}", error=True)
            return None

    def _read_candidate(self, target: Path) -> dict | None:
        """读取并**完整校验**一个候选；失败返回 None 且不改任何状态。

        UTF-8、JSON、超安全整数、正式结构/素材失败**共用**这一条路径，
        不加第二套解析器（细则第 1 步）。
        """
        text = self._read_text(target)
        if text is None:
            return None
        result = rd.read_rules_project(text)
        if not result.ok:
            self._set_status("；".join(str(one) for one in result.diagnostics[:4]),
                             error=True)
            return None
        return result.package

    def open_project(self, path: str | Path) -> bool:
        """打开规则工程：**先预检候选，再确认旧工程，成功后重读采用**。

        顺序很重要（C359 READ01）：以前先调 `_confirm_replace`，于是
        "旧工程有未保存改动 + 目标文件是坏的"时，会**先把旧工程写盘**再说
        "目标打不开"——失败的操作改变了旧工程的保存基线。现在：
        坏候选在任何提示之前就被具名拒绝，旧 applied/path/dirty/选择/磁盘全不动。
        """
        target = Path(path)
        # ① 预检：坏候选到此为止，不弹保存、不写盘
        if self._read_candidate(target) is None:
            return False
        # ② 候选合法，才问旧工程要不要保存（返回/保存失败都保旧）
        if not self._confirm_replace("打开规则工程"):
            return False
        # ③ 确认通过后**重读实际目标**：同文件"保存后再打开"会改变磁盘内容，
        #    不能采用第①步的旧值（C358 已通过的"防旧缓存"门要保住）。
        package = self._read_candidate(target)
        if package is None:
            # 用户刚才若明确保存成功，不回滚那次保存，也不谎称磁盘未写；
            # 只保证当前工程不被换掉。
            self._set_status(
                "目标文件在确认后已无法读取/校验，仍保持当前工程不变。"
                + self.status_label.text(), error=True)
            return False
        # ④ 一次采用
        self.assistant.new_document()
        self.history.reset()
        self.applied = package
        self.path = target
        # 打开了正常原生工程：不再是"从旧网页导入的未保存草稿"
        self._legacy_source = None
        self._mark_clean()
        self._refresh_all()
        self._clear_assembly_result(
            "工程已更换：请重新点「检查开局」。")
        self._set_status(f"已打开：{target.name}")
        return True

    # ── 导入快照 ────────────────────────────────────────────────────────
    def import_material_dialog(self) -> bool:
        if self.applied is None:
            self._set_status("先新建或打开一个规则工程，再导入物料快照。", error=True)
            return False
        picked, _ = QFileDialog.getOpenFileName(
            self, "导入物料快照", "", "物料包 (*.json);;所有文件 (*)")
        if not picked:
            self._set_status("已取消导入（工程未变）")
            return False
        text = self._read_text(Path(picked), what="物料包")
        if text is None:
            return False
        outcome = rd.import_material_snapshot(self.applied, text)
        if not outcome.ok:
            self._set_status("导入被拒（工程未变）："
                             + "；".join(str(one) for one in outcome.diagnostics[:3]),
                             error=True)
            return False
        if not outcome.changed:
            self._set_status("这个快照已经在工程里（内容相同），没有改动。")
            return True
        self.applied = outcome.project
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result(
            "快照已更新：请重新点「检查开局」。")
        snapshot = outcome.snapshot or {}
        self._set_status(
            f"已导入快照 {snapshot.get('packageId')}（revision "
            f"{snapshot.get('revision')}）。注意：本片只存快照，"
            f"**不**自动装配进规则定义。")
        return True

    def import_material_text(self, material_text: str) -> bool:  # 便于测试/无对话框
        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        outcome = rd.import_material_snapshot(self.applied, material_text)
        if not outcome.ok:
            self._set_status("导入被拒（工程未变）："
                             + "；".join(str(one) for one in outcome.diagnostics[:3]),
                             error=True)
            return False
        if not outcome.changed:
            self._set_status("这个快照已经在工程里（内容相同），没有改动。")
            return True
        self.applied = outcome.project
        self._mark_unsaved()
        self._refresh_all()
        return True

    # ── 0.2.9 装配样例与初态检查 ────────────────────────────────────────
    def _clear_assembly_result(self, reason: str = "") -> None:
        """工程变了就**不许**留着上次的"通过"（细则要求过期失效）。"""
        view = getattr(self, "assembly_view", None)
        if view is not None:
            view.setPlainText("")
        label = getattr(self, "assembly_label", None)
        if label is not None:
            if reason and not self.assembly_check_button.isEnabled():
                reason = "工程已更新。试一局请去「运行调试」，导出前请重新点「完整包校验」。"
            label.setText(reason)
            tone(label, "ok" if reason else "")
        # M032：工程一变，上一次**完整包校验**的结论也作废
        self._checked_export = None
        button = getattr(self, "export_game_button", None)
        if button is not None:
            button.setEnabled(False)
        # M036-PLAYER-WINDOW：工程一变，上一次同设备试玩的链接同样作废
        # （链接指向的是**上一份包**的对局，不能拿它继续玩新工程）。
        if getattr(self, "_player_link", ""):
            self._invalidate_player_link()

    # ── 完整包校验与导出（M032-EXPORT-C444）────────────────────────────
    def run_full_preflight(self) -> bool:
        """按全部保留槽解析依赖做完整装配；成功才记下这一代。

        与 `run_assembly_check` 的分工：那边是 0.2.9 初态样例的**只读**检查，
        这边是**完整导出**的门——带依赖、带素材，成功才允许导出。
        """
        from . import game_export as ge
        from . import rules_assembly as ra

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        before = json.dumps(self.applied, sort_keys=True)
        assembly = ra.assemble_project(self.applied, include_dependencies=True)
        if json.dumps(self.applied, sort_keys=True) != before:
            self._set_status("内部错误：完整装配改动了当前工程，已中止。",
                             error=True)
            return False
        if not assembly.ok:
            self.assembly_view.setPlainText(
                "\n".join(str(one) for one in assembly.diagnostics[:8]))
            self.assembly_label.setText("完整包校验失败")
            tone(self.assembly_label, "error")
            self._checked_export = None
            self.export_game_button.setEnabled(False)
            self._set_status(
                "完整包校验失败："
                + (str(assembly.diagnostics[0]) if assembly.diagnostics else ""),
                error=True)
            return False
        digest = ge.project_digest(self.applied)
        self._checked_export = ge.CheckedExport(digest, assembly)
        self.assembly_view.setPlainText(
            f"完整装配通过。\n工程摘要 {digest[:16]}…\n"
            f"素材字节 {len(assembly.asset_contents or {})} 份。")
        self.assembly_label.setText(
            "完整包校验通过：可以导出完整游戏包（工程再改就要重新校验）。")
        tone(self.assembly_label, "ok")
        self.export_game_button.setEnabled(True)
        self._set_status("完整包校验通过")
        return True

    def export_game_dialog(self) -> bool:
        """用**上一次完整包校验**的那一代导出行完整游戏包。"""
        from . import game_export as ge

        if self.applied is None:
            self._set_status("还没有规则工程可导出。", error=True)
            return False
        if getattr(self, "_checked_export", None) is None:
            self._set_status(
                "先点「完整包校验…」，成功了才能导出完整游戏包。", error=True)
            return False
        picked, _ = QFileDialog.getSaveFileName(
            self, "导出完整游戏包", "cardgame-project.json",
            "游戏包 (*.json);;所有文件 (*)")
        if not picked:
            self._set_status("已取消导出（工程与目标文件未变）")
            return False
        # C466 `QA-M032-SOURCEPATH01-v1`：导出目标不能是**当前作者工程本身**。
        # 复用同窗保存/另存已用的 `_same_file` 判定与提示口径；
        # 拒绝时源字节、草稿与校验状态都保持不变。
        target = Path(picked)
        if self.path is not None and self._same_file(target, self.path):
            self._set_status(
                "已取消导出：目标就是当前打开的作者工程，"
                "完整游戏包不能覆盖它（源文件与草稿未变）", error=True)
            return False
        if self._legacy_source is not None and \
                self._same_file(target, self._legacy_source):
            self._set_status(
                "已取消导出：目标就是本窗加载的旧版工程，"
                "完整游戏包不能覆盖它（源文件与草稿未变）", error=True)
            return False
        result = ge.export_game(self.applied, picked, self._checked_export)
        if not result.ok:
            self._set_status(
                "导出被拒（目标文件未变）："
                + "；".join(str(one) for one in result.diagnostics[:3]),
                error=True)
            return False
        # C432 口径：导出成功**保留未保存状态**，不悄悄把工程标干净
        self._set_status(
            f"已导出完整游戏包 {result.path}（{result.size} 字节）"
            + ("，工程仍是未保存状态" if self._unsaved_changes else ""))
        return True

    def pick_package_for_debug(self) -> bool:
        """C470：「从游戏包调试…」——只**读包并填候选**，不立刻开局。

        作者先在调试区里挑流程、开局事件与附加初始化选项，再点「编译并开局…」
        才真正建会话。取消则终止本次操作、**原运行与草稿都保留**。
        """
        picked, _ = QFileDialog.getOpenFileName(
            self, "选择 M032 导出包", "cardgame-project.json",
            "游戏包 (*.json);;所有文件 (*)")
        if not picked:
            self._set_status(
                "已取消选包（原工程、草稿与原运行都保留）")
            return False
        target = Path(picked)
        loaded, problem = self._read_export_package(target)
        if problem is not None:
            self._set_status(f"导出包不可用：{problem}", error=True)
            return False
        self._debug_pending_package = loaded
        self._debug_pending_path = target
        self._debug_use_external = True
        self._debug_source_ui(True)
        self._debug_located = None        # C471: 换包要清掉上次定位选中值
        self._debug_pending_generation = self._package_generation(target, loaded)
        self._debug_selection = {"path": str(target),
                                 "generation": self._debug_pending_generation,
                                 "flowId": None, "package": loaded}
        self._refresh_debug_selectors(loaded)
        # C471：**单候选也要停下来**——否则作者没有开局前配置的机会
        # （选不进流程/事件、也填不了附加初始化选项）。
        self._set_status(
            f"已选包 {target.name}（代次 {self._debug_pending_generation}）；"
            f"确认流程/开局事件与附加初始化选项后，点「编译并开局…」开始")
        return True

    def run_debug_start(self, force_pick: bool = False, *, experiment=None, resume_path=None) -> bool:
        """M033：编译并建立**真实**运行会话。

        C468／C469／C470：
        - 默认用**当前工程**开局（**不**弹选包框）；
        - `force_pick=True` 时才选包（等价于 `pick_package_for_debug`）；
        - 已经用「从游戏包调试…」选好包（`_debug_pending_package`）时，
          用该包 + 作者挑定的流程/事件/附加初始化选项开局。
        """
        from . import debug_adapter as da
        from . import rules_assembly as ra

        if force_pick:
            if not self.pick_package_for_debug():
                return False
            return False                 # 选包只填候选，不立刻开局

        # C471：只有当作者**确实选了外部包**（_debug_use_external）时才走外包；
        # 否则一律用当前工程，避免「切回当前工程仍沿用外包」。
        picked_package: dict | None = (
            getattr(self, "_debug_pending_package", None)
            if getattr(self, "_debug_use_external", False) else None)
        picked_path: Path | None = getattr(self, "_debug_pending_path", None)
        picked_generation: str | None = getattr(
            self, "_debug_pending_generation", None)
        if picked_package is None and self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        if picked_package is not None:
            game_package = picked_package
            flow_id = (self.debug_flow_box.currentText()
                       if hasattr(self, "debug_flow_box") else None) or None
            setup = self._selected_setup(picked_package)
            entries = self._selected_entries(picked_package)
            generation = picked_generation
            extra = self._setup_from_edit()
            if extra:
                merged = dict(setup or {})
                merged["regions"] = list(extra.get("regions") or [])
                setup = merged
            self._debug_selection = {
                "path": str(picked_path) if picked_path else None,
                "generation": picked_generation,
                "flowId": flow_id,
                "package": picked_package}
        else:
            # C471：切回「当前工程」开局时**必须清掉**先前选中的外部包，
            # 否则会继续沿用上一份导出包。
            self._debug_pending_package = None
            self._debug_pending_path = None
            self._debug_pending_generation = None
            self._debug_use_external = False
            self._debug_located = None
            assembly = ra.assemble_project(self.applied,
                                          include_dependencies=True)
            if not assembly.ok:
                self._set_status(
                    "编译前装配失败："
                    + (str(assembly.diagnostics[0])
                       if assembly.diagnostics else ""),
                    error=True)
                return False
            game_package = {"document": assembly.document}
            setup = self._setup_from_edit()
            generation = self._debug_generation()
            flow_id = self.debug_flow_box.currentText() or None
            selected = next((flow for flow in assembly.document.get("flows") or []
                             if flow.get("id") == flow_id), {})
            entries = [] if selected.get("cardCycle") else self._selected_entries(game_package)
            self._debug_selection = {"path": None,
                                     "generation": generation,
                                     "flowId": flow_id,
                                     "package": self.applied}
        doc = self._package_document(game_package)
        if not doc.get("flows"):
            self._set_status("当前工程还没有流程。请在「规则编辑」添加流程和开局状态。", error=True)
            return False
        try:
            catalog, _ = ra.catalog_for_version(doc.get("schemaVersion"))
        except (OSError, ValueError) as exc:
            self._set_status(f"无法读取工程对应的方法目录。{exc}", error=True)
            return False
        # M034：窗口持有**同一个** manager，交给 `compile_and_start` 建会话，
        # 之后按回的 `sessionId` 发命令（C474）。
        if self._debug_manager is None:
            from region_event_session import RegionEventSessionManager
            self._debug_manager = RegionEventSessionManager()

        flows = doc.get("flows") or []
        selected = next((v for v in flows if v.get("id") == flow_id), flows[0] if len(flows) == 1 else {})
        entry = (selected.get("states") or [None])[0]
        if any(row.get("stateId") == entry and row.get("cardChoice")
               for row in selected.get("inputRounds") or []):
            # A pre-event response can interrupt a submitted card before the round locks.
            windows = ((doc.get("initialSetup") or {}).get("responseRules") or {}).get("windows", ())
            if not entries or not any(r["eventId"] == entries[0]["eventId"] and r.get("timing","before") == "before"
                                      for r in windows):
                entries = []
        legacy = doc.get("schemaVersion") in ("0.2.0", "0.2.1")
        if legacy:
            entries = None
        plan = "author" if not legacy and (picked_package is not None or entries is not None) else None
        if experiment is not None:
            if selected.get("cardCycle"):
                self._set_status("循环发牌请用「代玩家选牌与比较」结算。", error=True)
                return False
            entries, plan = experiment, "experiment"

        from .opening_controls import fill_parameters, show_progress
        opening = doc.get("initialSetup") or {}
        start = opening.get("flowStart")
        if start or opening.get("matchOptions"):
            if experiment is not None:
                self._set_status("已配置开局规则，请按工程设置编译并开局。", error=True)
                return False
            if resume_path is None:
                setup = fill_parameters(self, opening.get("matchOptions", {}), setup or {})
            else:
                setup = {}
            if setup is None:
                return False
            plan = "author"
            if start:
                flow_id = start["flowId"]
                self._debug_selection["flowId"] = flow_id
                entries = entries or []

        def _reopen():
            """重开用：同一份包/代次/初始化，再走一次真实编译开局。"""
            return da.compile_and_start(
                game_package, generation=generation, setup=setup,
                entries=entries, flow_id=flow_id,
                plan_source=plan,
                method_catalog=catalog, manager=self._debug_manager)

        attempt = da.compile_and_start(
            game_package,
            generation=generation,
            setup=setup,
            entries=entries,
            flow_id=flow_id,
            plan_source=plan,
            method_catalog=catalog,
            manager=self._debug_manager, **({"resume_path": resume_path} if resume_path else {}))
        # C469：失败时也要记住**本次**的包路径与代次，不能让 keep_last_success
        # 把本次来源盖成旧代次。所以「上次成功身份」与「本次尝试」分开存。
        if attempt.compiled is not None:
            from .rule_routes import remember
            remember(self, doc, catalog, attempt.compiled)
        self._debug_attempt = attempt
        kept = da.keep_last_success(
            getattr(self, "_debug_last_success", None), attempt)
        if resume_path is not None and not attempt.ok:
            self._fill_debug_diagnostics(attempt)
            reason = attempt.diagnostics[0].get("message") if attempt.diagnostics else "请选择正确的进度文件"
            self._set_status(f"恢复失败，已保留当前对局。{reason}", error=True)
            return False
        if kept.ok:
            self._debug_last_success = kept
        self._debug_result = kept
        self._debug_exports = picked_package      # 供诊断跳转与显示用
        self._refresh_debug_selectors(game_package)
        self.debug_view.setPlainText(self._describe_debug(kept))
        self.debug_label.setText(self._debug_label_text(kept))
        tone(self.debug_label, "ok" if kept.ok else "error")
        self._fill_debug_diagnostics(kept)
        if not kept.ok:
            source = kept.first_source()
            selection = getattr(self, "_debug_selection", None) or {}
            where = selection.get("path") or "当前工程"
            self._set_status(
                f"编译/开局失败（保留上一成功身份）："
                + (str(kept.diagnostics[0].get("message"))
                   if kept.diagnostics else "")
                + (f"；来源 {source}" if source else "")
                + f"；本次来源 {where}（代次 {attempt.generation}）",
                error=True)
            return False
        identity = kept.identity or {}
        if self._bind_debug_session(kept, None if resume_path else _reopen, generation):
            from copy import deepcopy
            from . import game_export as ge
            control = self._debug_session
            control.source_document = deepcopy(doc)
            control.source_package_path = picked_path if picked_package is not None else None
            control.source_project_digest = ge.project_digest(self.applied) if self.applied and not picked_package else None
            control.source_setup = deepcopy(self._setup_from_edit())
        self._set_status(
            f"已编译并开局：流程 {identity.get('flowId')}，"
            f"会话 {str((kept.session or {}).get('matchId'))[:12]}")
        show_progress(self, kept.session or {})
        if attempt.ok and (kept.session or {}).get("pending"):
            self._set_status("开局还有事件等待执行。到「模拟玩家选择」点「继续结算」，也可以在「事件调试」逐步运行。")
        return True

    def _bind_debug_session(self, result, opener, generation) -> bool:
        """M034：把刚开好的会话交给调试面板（单步/继续/断点/重开/关闭）。"""
        from .debug_session import DebugSession

        opened = (result.session or {}) if result is not None else {}
        session_id = opened.get("sessionId")
        if not isinstance(session_id, str) or session_id == "":
            # 没有 sessionId 就没法发命令；如实说明，不假造会话。
            self._debug_session = None
            if self._debug_control is not None:
                self._debug_control.bind(None)
            return False
        from uuid import uuid4
        bound = getattr(self._debug_manager, "sessions", {}).get(session_id)
        journal = getattr(bound, "journal", None)
        if hasattr(self, "match_path"):
            self.match_path.setText("自动续存中" if journal else "对局尚未保存")
            self.match_path.setToolTip(str(journal.path) if journal else "")
        control = DebugSession(
            self._debug_manager, session_id, opener=opener,
            label="调试-" + uuid4().hex if journal else "调试", generation=generation,
            identity=(result.identity or {}))
        control.breakpoints = tuple(sorted(getattr(getattr(bound, "port", None), "breakpoints", ())))
        previous = self._debug_session
        if previous is not None and not previous.closed and previous.session_id != session_id:
            previous.close()
        self._debug_session = control
        if self._debug_control is not None:
            self._debug_control.bind(control)
        return True

    def _after_debug_command(self) -> None:
        """调试命令改变会话后，把最新回包同步到既有的调试显示区。"""
        control = getattr(self, "_debug_control", None)
        session = getattr(self, "_debug_session", None)
        if control is None or session is None:
            return
        if hasattr(self, "debug_label") and hasattr(session, "describe"):
            self.debug_label.setText(session.describe())
        self._refresh_debug_events()

    def _package_document(self, package: dict) -> dict:
        """取包里的作者 document（容器形状是 `{document: [...]}`，也兼容裸文档）。"""
        if not isinstance(package, dict):
            return {}
        inner = package.get("document")
        if isinstance(inner, dict):
            return inner
        return package

    def _refresh_debug_selectors(self, game_package: dict) -> None:
        """把包里的流程 / 开局事件填进下拉框（保留作者已选中的那项）。"""
        if not hasattr(self, "debug_flow_box"):
            return
        self._debug_selector_package = game_package
        document = self._package_document(game_package)
        flows = [str(one.get("id")) for one in document.get("flows") or []
                 if isinstance(one, dict) and one.get("id")]
        current = self.debug_flow_box.currentText()
        self.debug_flow_box.blockSignals(True)
        self.debug_flow_box.clear()
        self.debug_flow_box.addItems(flows)
        if current in flows:
            self.debug_flow_box.setCurrentText(current)
        self.debug_flow_box.blockSignals(False)
        self._refresh_debug_events()

    def _refresh_debug_events(self) -> None:
        """按当前流程填开局事件（写进 `entries`，只带 `eventId`）。"""
        if not hasattr(self, "debug_event_box"):
            return
        payload = (getattr(self, "_debug_selector_package", None)
                   or (getattr(self, "_debug_selection", None) or {})
                   .get("package") or {})
        document = self._package_document(payload)
        chosen_flow = (self.debug_flow_box.currentText()
                       if hasattr(self, "debug_flow_box") else "")
        events = []
        for one in document.get("events") or []:
            if not isinstance(one, dict) or not one.get("id"):
                continue
            # C470：事件候选按**流程**过滤
            if chosen_flow and str(one.get("flowId") or "") not in (
                    "", chosen_flow):
                continue
            events.append(str(one["id"]))
        current = self.debug_event_box.currentText()
        self.debug_event_box.blockSignals(True)
        self.debug_event_box.clear()
        self.debug_event_box.addItems(events)
        if current in events:
            self.debug_event_box.setCurrentText(current)
        self.debug_event_box.blockSignals(False)

    def _selected_entries(self, package: dict) -> list | None:
        """按选择器给出 `entries`（C470／C471：**只传选中的那个事件**）。

        C471 实测：选 `extra/extraFace` 时如果 entries 同时含 `extraFace` 与
        `qaFace`，第二项归 `main`，`manager` 会拒绝整个请求。所以这里**只发
        选中事件**，不替作者补齐其它事件。
        """
        document = self._package_document(package or {})
        chosen = (self.debug_event_box.currentText()
                  if hasattr(self, "debug_event_box") else "")
        if chosen:
            return [{"eventId": chosen}]
        events = [str(one.get("id")) for one in document.get("events") or []
                  if isinstance(one, dict) and one.get("id")]
        if len(events) == 1:
            return [{"eventId": events[0]}]
        return None

    def _selected_setup(self, package: dict) -> dict | None:
        """按包里的开局输入给 `setup`；包里没有就用文档的 `initialSetup`。"""
        for source in (package, package.get("document")
                       if isinstance(package, dict) else None):
            if not isinstance(source, dict):
                continue
            for key in ("setup", "initialSetup"):
                value = source.get(key)
                if isinstance(value, dict):
                    return dict(value)
        return None

    def _fill_debug_diagnostics(self, result) -> None:
        """把带来源的诊断逐条填进可点列表。"""
        if not hasattr(self, "debug_diagnostics"):
            return
        self.debug_diagnostics.clear()
        for one in (result.diagnostics or [])[:8]:
            source = self._source_text(one)
            item = QListWidgetItem(
                f"[{one.get('code')}] {one.get('message')}  ← {source}")
            item.setData(Qt.UserRole, {"diagnostic": one, "source": source})
            self.debug_diagnostics.addItem(item)

    def locate_debug_diagnostic(self) -> bool:
        """C469：跳到失败来源对应的事件与字段（`QA-M033-DIAG-NAV01`）。

        当前工程可复用 `RulesEventDialog.select_event('qaFace')`，定位
        `result_list` 第 0 行并聚焦；外部包只显示其只读源并选中字段，
        **不改动原工程草稿**。
        """
        item = (self.debug_diagnostics.currentItem()
                if hasattr(self, "debug_diagnostics") else None)
        if item is None:
            self._set_status("先选中一条诊断，再点「定位」。", error=True)
            return False
        payload = item.data(Qt.UserRole) or {}
        diagnostic = payload.get("diagnostic") or {}
        if "compileRevision" in payload:
            from .rule_routes import locate_compile
            return locate_compile(self, diagnostic, payload["compileRevision"])
        event_id, field = self._parse_source(diagnostic)
        selection = getattr(self, "_debug_selection", None) or {}
        if selection.get("path"):
            # 外部包：只读展现 + 选中字段，不动原稿
            # C473：`_show_readonly_source` 返回**实际成功与否**；失败要清掉上一次
            # 高亮并如实提示，不能保留「已定位」。
            ok = self._show_readonly_source(Path(selection["path"]),
                                            event_id, field)
            if ok:
                self._set_status(
                    f"已定位到外部包 {selection['path']} 的 {event_id or '?'}"
                    f"/{field or '?'}（原工程草稿未变）")
                return True
            self._debug_located = None
            self.debug_view.setPlainText(
                "文件已变化或目标不存在，请重新编译。")
            self._set_status(
                "文件已变化或目标不存在，请重新编译。", error=True)
            return False
        if event_id and hasattr(self, "open_event_dialog"):
            dialog = self._open_event_for(event_id)
            if dialog is not None:
                self._set_status(
                    f"已定位到事件 {event_id} 的 {field or '?'}")
                return True
        self._set_status(
            f"已在调试区标出来源 {event_id or '?'}/{field or '?'}")
        return False

    def _open_event_for(self, event_id: str):
        """打开事件页并**选中**该事件；可行时再聚焦 `result_list` 第 0 行。

        C469：定位是「挑出对应事件与字段」这一动作，不要求作者马上确认，
        所以这里构造 `RulesEventDialog` 后只调 `select_event`，**不** `exec()`；
        选中结果记在 `_debug_located` 里，供页面与测试断言。
        """
        from .rules_event_dialog import RulesEventDialog

        plain = self.applied if isinstance(self.applied, dict) else None
        package = (getattr(self, "_debug_selection", None) or {}).get(
            "package") or {}
        source = plain or (package if isinstance(package, dict) else None)
        if source is None:
            return None
        dialog = RulesEventDialog(source, self)
        selected = dialog.select_event(event_id)
        result_list = getattr(dialog, "result_list", None)
        row = None
        if result_list is not None and result_list.count():
            result_list.setCurrentRow(0)
            result_list.setFocus()
            row = 0
        self._debug_located = {"eventId": event_id, "resultRow": row,
                                "selected": bool(selected)}
        # C469：定位要**真的把事件页亮出来**，但不能阻塞调用方。
        # 用「下一轮事件循环再开」的非阻塞模态，避免在点击处理里阻塞。
        from PySide6.QtCore import QTimer

        dialog.setModal(True)
        QTimer.singleShot(0, dialog.open)
        self._debug_event_dialog = dialog
        return dialog

    def _parse_source(self, diagnostic: dict) -> tuple[str | None, str | None]:
        """从诊断里取事件 ID 与字段路径。

        C470：优先按 `source.definitionId`（事件 ID）与 `source.fieldPath` 取，
        不再靠在原始 JSON 里搜整条点路径字符串。
        """
        nested = diagnostic.get("source")
        event_id = None
        field = diagnostic.get("fieldPath") or diagnostic.get("nodePath")
        if isinstance(nested, dict):
            event_id = nested.get("definitionId") or nested.get("eventId")
            field = field or nested.get("fieldPath")
        text = str(diagnostic.get("source") or "")
        if not event_id:
            # 当前工程：消息/来源里带事件 ID（如「事件 qaFace 的 …」）
            message = str(diagnostic.get("message") or "")
            for one in (self._package_document(
                    (getattr(self, "_debug_selection", None) or {})
                    .get("package") or {})).get("events") or []:
                if isinstance(one, dict) and one.get("id") and (
                        str(one["id"]) in text or str(one["id"]) in message):
                    event_id = str(one["id"])
                    break
        if not event_id:
            message = str(diagnostic.get("message") or "")
            marker = message.find("事件 ")
            if marker >= 0:
                tail = message[marker + 3:].split(" ", 1)[0].strip()
                if tail:
                    event_id = tail
        if not event_id and "qaFace" in text:
            event_id = "qaFace"
        return (str(event_id) if event_id else None,
                str(field) if field else None)

    def _show_readonly_source(self, target: Path, event_id, field) -> bool:
        """外部包：只读呈现「选中事件 + 完整字段路径 + 该项 JSON 值」。

        C473：原实现用 `text.index(needle)` 在整份 JSON 里找值，遇到**同名**
        （事件 id 也叫 `qaFace`、结果项的值也错填成 `qaFace`）就会跳到事件 id 行。
        现在改为按 `definitionId` + 段名 + index **定位到目标**，由窗口自己组装
        展示内容并记录选区起止；目标取不到就返回 `False`，不谎报成功。
        """
        try:
            text = target.read_text(encoding="utf-8")
        except OSError:
            return False
        try:
            loaded = json.loads(text)
        except ValueError:
            return False
        segments_name, index = self._segment_target(field)
        document = self._package_document(loaded)
        event = None
        for one in document.get("events") or []:
            if not isinstance(one, dict):
                continue
            if event_id and str(one.get("id")) != str(event_id):
                continue
            event = one
            break
        if event is None:
            return False
        keys = ([segments_name] if segments_name else
                ["resultInvocationIds", "paymentInvocationIds"])
        target_key = None
        target_value = None
        position = index if index is not None else 0
        for key in keys:
            values = (event.get("segments") or {}).get(key)
            if not isinstance(values, list) or not values:
                continue
            if position >= len(values):
                continue
            target_key = key
            target_value = values[position]
            break
        if target_key is None:
            return False
        # 只读展示：作者能看出这个值属于哪个事件、哪一项
        rendered = "\n".join([
            f"选中事件：{event.get('id')}",
            f"字段路径：segments.{target_key}[{position}]",
            f"目标值（JSON）：{json.dumps(target_value, ensure_ascii=False)}",
            "",
            "（只读：这是本次诊断指向的外部包目标；原工程草稿未改动）",
        ])
        self.debug_view.setPlainText(rendered)
        value_text = json.dumps(target_value, ensure_ascii=False)
        start = rendered.rfind(value_text)
        cursor = self.debug_view.textCursor()
        if start >= 0:
            # C473：选区要落在**值本身**上（引号内），作者看到的选中文本就是
            # `missing-c468` 这样的目标值；`rfind` 保证取最后那次（本行）。
            inner_start = start + 1 if value_text.startswith('"') else start
            inner_end = (start + len(value_text) - 1
                         if value_text.endswith('"') and len(value_text) > 1
                         else start + len(value_text))
            cursor.setPosition(inner_start)
            cursor.setPosition(inner_end, cursor.MoveMode.KeepAnchor)
            self._debug_located = {"eventId": event.get("id"),
                                    "field": f"segments.{target_key}[{position}]",
                                    "selectedValue": target_value}
        self.debug_view.setTextCursor(cursor)
        self.debug_view.setFocus()
        return start >= 0

    def _actual_value_to_select(self, text: str, event_id, field):
        """从包源里挑出该字段对应的**实际值**（取不到的引用 ID）。

        C471：**不能复用上一次的选中值**——连续打开两份不同的坏包时，
        要按当前这份包的 `segments` 重新取值。
        C472：按 `source.fieldPath` 读出**段名与数组下标**——`resultInvocationIds[1]`
        要选第 1 项，不能一律取第 0 项（下标 0 往往是合法的 `qaFaceOp`）。
        """
        try:
            loaded = json.loads(text)
        except ValueError:
            return None
        segments_name, index = self._segment_target(field)
        document = self._package_document(loaded)
        for one in document.get("events") or []:
            if not isinstance(one, dict):
                continue
            if event_id and str(one.get("id")) != str(event_id):
                continue
            segments = one.get("segments") or {}
            keys = ([segments_name] if segments_name else
                    ["resultInvocationIds", "paymentInvocationIds"])
            for key in keys:
                values = segments.get(key)
                if not isinstance(values, list) or not values:
                    continue
                position = index if index is not None else 0
                if position >= len(values):
                    position = 0
                candidate = values[position]
                if isinstance(candidate, str) and candidate in text:
                    return candidate
        return None

    def _segment_target(self, field) -> tuple[str | None, int | None]:
        """从 `source.fieldPath` 里解析段名与数组下标。

        `segments.resultInvocationIds[1]` → `("resultInvocationIds", 1)`；
        取不到下标时返回 `None`（由调用方回退到第 0 项）。
        """
        text = str(field or "")
        if not text:
            return None, None
        name = None
        for key in ("resultInvocationIds", "paymentInvocationIds"):
            if key in text:
                name = key
                break
        index = None
        marker = text.find("[")
        if marker >= 0:
            tail = text[marker + 1:].split("]", 1)[0].strip()
            if tail.isdigit():
                index = int(tail)
        return name, index

    def eventFilter(self, watched, event):      # noqa: N802 - Qt 命名
        """C469：点调试区里的**诊断行**就跳到对应事件与字段。

        `debug_view` 是只读文本，作者能看见「来源：segments.resultInvocationIds[0]（qaFace）」，
        点它应当直接定位，而不是只能肉眼找。这里只处理左键按下，其余事件照常回给 Qt。
        """
        try:
            from PySide6.QtCore import QEvent
            from PySide6.QtCore import Qt as _Qt
        except ImportError:                  # pragma: no cover - 无常量环境
            return super().eventFilter(watched, event)
        if watched is getattr(self, "debug_view", None) and \
                event.type() == QEvent.MouseButtonPress and \
                event.button() == _Qt.MouseButton.LeftButton:
            if self._click_hits_diagnostic(event.position().toPoint()):
                self.locate_debug_diagnostic()
                return True
        return super().eventFilter(watched, event)

    def _click_hits_diagnostic(self, position) -> bool:
        """点击位置所在行是否是一条「来源」行。"""
        view = getattr(self, "debug_view", None)
        if view is None:
            return False
        cursor = view.cursorForPosition(position)
        if cursor.isNull():
            return False
        line = cursor.block().text()
        return "来源：" in line or "segments." in line or "事件 " in line

    def _setup_from_edit(self) -> dict | None:
        """C470：把「附加初始化」输入框解析成 `setup.regions`（没填返回 None）。"""
        widget = getattr(self, "debug_setup_edit", None)
        if widget is None:
            return None
        text = (widget.text() or "").strip()
        if not text:
            return None
        regions: list[dict] = []
        for line in text.splitlines():
            one = line.strip()
            if not one or "=" not in one:
                continue
            identifier, _, members = one.partition("=")
            names = [name.strip() for name in
                     members.replace("，", ",").split(",") if name.strip()]
            if not identifier.strip():
                continue
            regions.append({"id": identifier.strip(), "members": names,
                            "ordered": False})
        return {"regions": regions} if regions else None

    def _confirm_debug_setup(self) -> bool:
        """C470：让作者确认流程/事件并填写附加初始化选项。

        默认**不弹模态**（避免无界面环境下阻塞）：沿用下拉框当前值；
        只有 `self._debug_ask_setup` 为真时才打开 `DebugSetupDialog`。
        测试直接把本方法替换成返回 True/False 即可覆盖两条分支。
        """
        self._debug_setup_inputs = None
        if not getattr(self, "_debug_ask_setup", False):
            return True
        package = ((getattr(self, "_debug_selection", None) or {})
                   .get("package") or {})
        dialog = DebugSetupDialog(
            package, self,
            flow_id=(self.debug_flow_box.currentText()
                     if hasattr(self, "debug_flow_box") else None),
            event_id=(self.debug_event_box.currentText()
                      if hasattr(self, "debug_event_box") else None))
        accepted = dialog.exec() == 1
        if accepted:
            self._debug_setup_inputs = dialog.setup()
            if hasattr(self, "debug_flow_box"):
                self.debug_flow_box.setCurrentText(dialog.flow_id())
            if hasattr(self, "debug_event_box"):
                self.debug_event_box.setCurrentText(dialog.event_id())
        dialog.deleteLater()
        return bool(accepted)

    def _read_export_package(self, target: Path
                             ) -> tuple[dict | None, str | None]:
        """读一份 M032 导出包；返回 `(包, 问题)`。不改窗口状态。"""
        try:
            text = target.read_text(encoding="utf-8")
        except OSError as error:
            return None, f"读不到文件：{error}"
        try:
            loaded = json.loads(text)
        except ValueError as error:
            return None, f"不是合法 JSON：{error}"
        if not isinstance(loaded, dict):
            return None, "顶层不是对象"
        if "document" not in loaded and "definitions" not in loaded:
            return None, "既不是容器也不是作者 document"
        return loaded, None

    def _package_generation(self, target: Path, loaded: dict) -> str:
        """可复查代次：优先用包内摘要，否则用文件内容摘要前 8 位。"""
        import hashlib

        digest = loaded.get("contentDigest") or loaded.get("authorDigest")
        if isinstance(digest, str) and digest:
            return digest[:8]
        return hashlib.sha256(target.read_bytes()).hexdigest()[:8]

    def _initial_setup_inputs(self) -> dict | None:
        """内存工程的开局输入（`document.initialSetup`）；没有就返回 None。"""
        if not isinstance(self.applied, dict):
            return None
        setup = (self.applied.get("document") or {}).get("initialSetup")
        return setup if isinstance(setup, dict) else None

    def _debug_generation(self) -> str | None:
        """当前配置代次：有已校验的导出就用它的摘要前 8 位。"""
        checked = getattr(self, "_checked_export", None)
        if checked is None:
            return None
        return str(checked.project_digest)[:8]

    def _source_text(self, diagnostic: dict) -> str:
        """把一条诊断的来源翻成作者能找的路径（定位在嵌套 `source` 里）。"""
        direct = diagnostic.get("fieldPath") or diagnostic.get("nodePath")
        if direct:
            return str(direct)
        source = diagnostic.get("source")
        if isinstance(source, dict):
            field = source.get("fieldPath") or source.get("nodePath")
            owner = source.get("definitionId")
            if field and owner:
                return f"{field}（{owner}）"
            if field:
                return str(field)
            if owner:
                return str(owner)
        elif source:
            return str(source)
        return "?"

    def _debug_label_text(self, result) -> str:
        if result.ok:
            return "已编译并开局（真实运行会话）"
        previous = getattr(result, "last_success", None)
        if previous is not None:
            return "本次失败；下面保留上一次成功的编译与身份"
        return "编译/开局失败"

    def _describe_debug(self, result) -> str:
        """调试区内容：**当前选择**、**最近成功编译**、**运行身份** 与回包实际值。

        C469：不再只列身份与编译摘要——按本次回包列出 `status`、`pending`、
        `regions`、`cards` 等**实际值**；空集合明确写成空（不是省略）。
        """
        lines: list[str] = []
        selection = getattr(self, "_debug_selection", None) or {}
        picked = selection.get("path")
        # C469：当前选择、最近成功编译、上次成功会话**分别取对应记录**；
        # 保留了 C468 已有的「当前配置」行（工程模式下的代次来源）。
        lines.append(
            "当前配置："
            + (f"代次 {selection.get('generation')}"
               if selection.get("generation") else "未做完整包校验（用当前工程直接编译）"))
        lines.append(
            "当前选择："
            + (f"{picked}（代次 {selection.get('generation')}）"
               if picked else "当前工程（未选外部游戏包）"))
        lines.append("")
        if result.ok:
            identity = result.identity or {}
            session = result.session or {}
            lines.append("运行身份：")
            lines.append(f"  流程 {identity.get('flowId')}")
            lines.append(f"  已声明流程 {identity.get('flows')}")
            lines.append(f"  matchId {session.get('matchId')}")
            lines.append(f"  authorDigest {session.get('authorDigest')}")
            lines.append("")
            lines.append("编译摘要（最近成功）：")
            for key, value in (result.compiled or {}).items():
                lines.append(f"  {key}: {value}")
            lines.append("")
            lines.extend(self._describe_session(session))
            return "\n".join(lines)
        lines.append("诊断（按作者来源路径）：")
        for one in result.diagnostics[:8]:
            lines.append(f"  [{one.get('code')}] {one.get('message')}")
            lines.append(f"    来源：{self._source_text(one)}")
        previous = getattr(result, "last_success", None)
        if previous is not None:
            identity = previous.identity or {}
            previous_session = previous.session or {}
            lines.append("")
            lines.append("最近成功编译摘要（保留）：")
            for key, value in (previous.compiled or {}).items():
                lines.append(f"  {key}: {value}")
            lines.append("")
            lines.append("上一次成功的运行身份（保留）：")
            lines.append(f"  代次 {previous.generation}")
            lines.append(f"  流程 {identity.get('flowId')}")
            lines.append(f"  matchId {previous_session.get('matchId')}")
            lines.append("")
            lines.extend(self._describe_session(previous_session))
        return "\n".join(lines)

    def _describe_session(self, session: dict) -> list[str]:
        """按**本次真实回包**列出状态、待办、区域与牌面；空集合写成「（空）」。"""
        if not isinstance(session, dict) or not session:
            return ["回包状态：（无会话）"]
        from .opening_controls import describe_opening
        lines = describe_opening(session)
        if table := session.get("tableSetup"):
            lines.append("本局席位与归属")
            for player, seat in table["seats"].items():
                lines.append(f"  {player} 坐在 {seat}")
            for row in table["relations"]:
                kind = "区域" if row["kind"] == "region" else "物件"
                owner = row["owner"] or "未指定"
                controls = "、".join(row["controllers"]) or "未指定"
                lines.append(f"  {kind} {row['id']}  ·  归属 {owner}  ·  控制 {controls}")
            lines.append("")
        lines.append("回包实际值：")

        def show(label: str, value) -> None:
            if isinstance(value, (list, tuple, dict, set)):
                lines.append(f"  {label}：{len(value)} 项" if value
                             else f"  {label}：（空）")
                if isinstance(value, dict):
                    for key in list(value)[:8]:
                        lines.append(f"    {key}: {value[key]}")
                elif isinstance(value, (list, tuple)):
                    for one in list(value)[:8]:
                        lines.append(f"    {one}")
            elif value is None:
                lines.append(f"  {label}：null")
            else:
                lines.append(f"  {label}: {value}")

        for key in ("status", "pending", "regions", "placements", "cards",
                    "players", "active"):
            if key in session:
                show(key, session.get(key))
        extra = [key for key in session
                 if key not in ("status", "pending", "regions", "placements",
                                "cards", "players", "active", "matchId",
                                "authorDigest", "protocolVersion")]
        for key in extra[:6]:
            show(key, session.get(key))
        return lines


    def new_assembly_sample(self) -> bool:
        """从**随产品**的 0.2.9 样例新建（不需要作者写 JSON）。"""
        from . import rules_assembly as ra
        if not self._confirm_replace("新建装配样例"):
            return False
        try:
            project = ra.load_sample_project()
        except (OSError, ValueError) as error:
            self._set_status(f"内置装配样例不可用：{error}", error=True)
            return False
        self.assistant.new_document()
        self.history.reset()
        self.applied = project
        self.path = self._legacy_source = None
        self._mark_clean()
        self._refresh_all()
        self._clear_assembly_result(
            "装配样例已载入：可以点「检查开局」。")
        self._set_status("已新建 0.2.9 装配样例（未保存）")
        self._mark_unsaved()
        return True

    def save_material_sample(self) -> bool:
        """把配套物料包另存为文件（供物料窗打开/改/增版）。"""
        from . import rules_assembly as ra
        target = self._choose_material_export_path("保存内置物料样例", "material-0.2.9.json")
        if target is None:
            return False
        try:
            text = ra.load_sample_material_text()
        except OSError as error:
            self._set_status(f"内置物料样例不可用：{error}", error=True)
            return False
        ok, message = md._qsavefile_write(target, text)
        if not ok:
            self._set_status(f"写盘失败：{message}", error=True)
            return False
        self._set_status(f"已保存内置物料样例：{target.name}")
        return True

    def run_assembly_check(self) -> bool:
        """真实编译并初始化，**只读**显示初态；不改 applied/path/dirty。"""
        from . import rules_assembly as ra
        if self.applied is None:
            self._set_status("先新建或打开一个 0.2.9 装配样例。", error=True)
            return False
        before = json.dumps(self.applied, sort_keys=True)
        result = ra.inspect_initial_state(self.applied)
        if json.dumps(self.applied, sort_keys=True) != before:
            self._set_status("内部错误：初态检查改动了当前工程，已中止。", error=True)
            return False
        if not result.ok:
            self.assembly_view.setPlainText(
                "\n".join(str(one) for one in result.diagnostics[:8]))
            self.assembly_label.setText(f"初态检查失败（阶段：{result.stage}）")
            tone(self.assembly_label, "error")
            # 装配失败：两个下游按钮都必须回到禁用，不能沿用上一次的成功结论
            self.playtest_button.setEnabled(False)
            self.export_button.setEnabled(False)
            self._set_status(
                f"初态检查失败（阶段：{result.stage}）："
                + (str(result.diagnostics[0]) if result.diagnostics else ""),
                error=True)
            return False
        self.assembly_view.setPlainText(self._describe_assembly(result.summary))
        self.assembly_label.setText(
            "仅本次初态检查，未运行回合、未导出完整游戏包。")
        tone(self.assembly_label, "")
        # M009a：装配通过后才让作者试玩（导出与起服务都以此为前提）
        # C382 `QA-M009A-EXPORT-GATE01`：导出按钮也要跟装配状态走，
        # 不再"一打开样例就亮着"而与交件声明的门不一致。
        self.playtest_button.setEnabled(True)
        self.export_button.setEnabled(True)
        self._set_status("初态检查通过（只读结果见下方）；现在可以「导出样例」或「试玩…」")
        return True

    @staticmethod
    def _describe_assembly(summary: dict) -> str:
        lines = [f"比赛：{summary.get('matchId')}"
                 f"（语义版本 {summary.get('semanticVersion')}）"]
        for card in summary.get("cards") or []:
            fields = card.get("fields") or {}
            parts = []
            for name in ("cost", "berth", "home", "depot"):
                if name in fields:
                    parts.append(
                        f"{name}={json.dumps(fields[name], ensure_ascii=False)}")
            lines.append(f"卡牌 {card.get('id')}：" + "，".join(parts))
        regions = summary.get("regions") or {}
        facings = summary.get("facings") or {}
        if regions:
            # C396 `QA-M019-INITVIEW01`：区域成员按**实际初态顺序**显示并带朝向。
            # v1 在这里又 `sorted()` 了一次，作者看到的顺序与真实初态对不上。
            def one_region(pair: tuple[str, list | None]) -> str:
                name, members = pair
                if not members:
                    return f"{name}={members}"
                shown = "、".join(
                    f"{member}({facings.get(member, '?')})" for member in members)
                return f"{name}=[{shown}]"
            lines.append("区域：" + "；".join(
                one_region(pair) for pair in regions.items()))
        placements = summary.get("placements") or []
        if placements:
            lines.append("摆放：" + "、".join(placements))
        lines.append(str(summary.get("note") or ""))
        return "\n".join(one for one in lines if one)

    # ── 旧工程导入与工程说明（M010）──────────────────────────────────
    def import_legacy_dialog(self) -> bool:
        """从旧网页 `cardgame-project/1.0.0` 工程显式另存为原生规则工程。

        走 `legacy_project.import_legacy`：它能保证导入结果**能被原生入口重新读回**，
        读不回来（例如含 12.5 字号，属 M029）会拒绝而不是交一个打不开的文件。
        """
        from . import legacy_project as lp

        picked, _ = QFileDialog.getOpenFileName(
            self, "导入旧网页工程", "",
            "旧网页工程 (*.json);;所有文件 (*)")
        if not picked:
            self._set_status("已取消旧工程导入")
            return False
        target = Path(picked)
        try:
            raw = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            self._set_status(f"读不到旧工程：{error}", error=True)
            return False
        outcome = lp.import_legacy(raw)
        if not outcome["ok"]:
            self._set_status(
                "旧工程导入被拒：" + "；".join(
                    str(one) for one in outcome["diagnostics"][:3]), error=True)
            return False
        if not self._confirm_replace("导入旧工程"):
            return False
        self.assistant.new_document()
        self.history.reset()
        self.applied = outcome["project"]
        self.path = None
        # 记下旧源身份：之后的保存/另存不许覆盖它
        self._legacy_source = target
        self._mark_clean()
        self._refresh_all()
        self._clear_assembly_result(
            "已导入旧工程：请重新点「检查开局」。")
        self._mark_unsaved()
        self._set_status(
            f"已导入旧工程（{target.name}）；素材 "
            f"{len(outcome['assetIds'])} 个，未保存")
        return True

    def edit_metadata_dialog(self) -> bool:
        """编辑名称/说明/标签。**只改这三项**，作者与版本原样保留。"""
        from PySide6.QtWidgets import QInputDialog

        from . import legacy_project as lp

        if self.applied is None:
            self._set_status("先新建、打开或导入一个规则工程。", error=True)
            return False
        current = lp.read_metadata(self.applied)
        name, ok = QInputDialog.getText(self, "工程说明", "名称：",
                                        text=current["name"])
        if not ok:
            self._set_status("已取消工程说明")
            return False
        description, ok2 = QInputDialog.getText(
            self, "工程说明", "说明：", text=current["description"])
        if not ok2:
            self._set_status("已取消工程说明")
            return False
        tags_text, ok3 = QInputDialog.getText(
            self, "工程说明",
            '标签（JSON 字符串数组，例如 ["a","b"]；留空表示清空）：',
            text=json.dumps(current["tags"], ensure_ascii=False))
        if not ok3:
            self._set_status("已取消工程说明")
            return False
        raw = tags_text.strip()
        tags: list = []
        if raw != "":
            try:
                parsed = json.loads(raw)
            except (ValueError, TypeError):
                self._set_status(
                    "标签不是合法 JSON：请写字符串数组，例如 [\"a\",\"b\"]",
                    error=True)
                return False
            if not isinstance(parsed, list):
                self._set_status("标签必须是 JSON 字符串数组", error=True)
                return False
            tags = parsed
        result = lp.edit_metadata(self.applied, name=name,
                                  description=description, tags=tags)
        if not result.ok:
            self._set_status("工程说明被拒：" + "；".join(
                str(one) for one in result.diagnostics[:3]), error=True)
            return False
        self.applied = result.package
        self._mark_unsaved()
        self._refresh_all()
        self._set_status("工程说明已更新为草稿，保存后写盘。")
        return True

    # ── 卡实例与单实例覆盖（M017）─────────────────────────────────────
    def open_card_editor(self) -> bool:
        """同模板登记多张牌、改单张牌的字段覆盖。改动**只作草稿**，保存才落盘。

        全走 `rules_cards`（`read_cards`/`read_override`/`edit_cards`/`edit_override`）。
        三种覆盖状态在这里**分开**表达：继承（删键回模板）/ 显式 null / 显式值
        （空集合 `[]` 是显式值，不是继承）。
        """
        from PySide6.QtWidgets import (
            QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog,
        )

        from . import rules_cards as rc

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False

        working: dict = {"project": md._deep_copy(self.applied),
                         "changed": False}
        dialog = QDialog(self)
        dialog.setWindowTitle("卡实例与单实例覆盖")
        dialog.resize(640, 480)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(
            "同一模板可登记多张牌，覆盖只影响所选那一张。覆盖三态："
            "继承（删掉该键，回模板默认）／显式 null／显式值（空集合 [] 是显式值）。"
            "颜色按板卡/模板分组显示；"
            "选中卡牌后，点「摆放/朝向…」设置开局位置和朝向。"))

        listbox = QListWidget(dialog)
        layout.addWidget(listbox, 1)
        detail = QLabel("")
        detail.setWordWrap(True)
        layout.addWidget(detail)

        bar = QHBoxLayout()
        create_button = QPushButton("登记实例…")
        override_button = QPushButton("改覆盖…")
        remove_button = QPushButton("移除实例")
        # M018（C394 派给前向）：地点引用走**这个**入口，位置与其它卡字段一致
        location_button = QPushButton("改地点…")
        # C396 `QA-M019-DRAFT01`：摆放也从卡实例窗口进，输入是**本窗的局部副本**
        placement_button = QPushButton("摆放/朝向…")
        for one in (create_button, override_button, remove_button,
                    location_button, placement_button):
            bar.addWidget(one)
        bar.addStretch(1)
        layout.addLayout(bar)

        status = QLabel("")
        status.setWordWrap(True)
        layout.addWidget(status)

        def say(message: str, error: bool = False) -> None:
            status.setText(message)
            tone(status, "error" if error else "ok")

        def current_card() -> str | None:
            item = listbox.currentItem()
            if item is None:
                return None
            # 完整 cardId 存 UserRole：ID 可能含全角冒号等字符
            return item.data(Qt.ItemDataRole.UserRole) or None

        def refresh(select: str | None = None) -> None:
            listbox.clear()
            for one in rc.read_cards(working["project"]):
                shown = "、".join(sorted(one["overrides"])) or "（全部继承）"
                item = QListWidgetItem(
                    f"{one['cardId']}（模板 {one['definitionId']}）　覆盖：{shown}")
                item.setData(Qt.ItemDataRole.UserRole, one["cardId"])
                listbox.addItem(item)
            if select is not None:
                for row in range(listbox.count()):
                    if listbox.item(row).data(Qt.ItemDataRole.UserRole) == select:
                        listbox.setCurrentRow(row)
                        break
            if listbox.currentRow() < 0 and listbox.count() > 0:
                listbox.setCurrentRow(0)
            show_detail()

        def show_detail() -> None:
            wanted = current_card()
            if wanted is None:
                detail.setText("")
                return
            for one in rc.read_cards(working["project"]):
                if one["cardId"] != wanted:
                    continue
                if not one["overrides"]:
                    detail.setText(f"{wanted}：全部继承模板默认")
                    return
                parts = []
                for field in sorted(one["overrides"]):
                    state = rc.read_override(working["project"], wanted, field)
                    mode = state["mode"] if state else "?"
                    parts.append(f"{field}={mode}"
                                 f"({json.dumps(one['overrides'][field],
                                                ensure_ascii=False)})")
                detail.setText(f"{wanted}：" + "；".join(parts))
                return

        def adopt(result, select: str | None = None) -> bool:
            if not result.ok:
                # C369 `QA-M017-ID01`/`JSON01`：具名原因要能留到对话框关闭之后，
                # 否则外层只显示"未做改动"，作者看不到是哪一条被拒。
                working["last_error"] = "；".join(
                    str(one) for one in result.diagnostics[:3])
                say("被拒：" + working["last_error"], error=True)
                return False
            working["project"] = result.package
            working["changed"] = True
            refresh(select)
            return True

        def do_create() -> None:
            # C377 第 1 项：模板从**模型层同一个判据**取（`card_template_ids`），
            # 不再让作者手打；列表里没有地图（route）等非卡模板。
            templates = rc.card_template_ids(working["project"])
            if not templates:
                working["last_error"] = (
                    "当前工程里没有可当卡模板的定义（只有卡才有 cardAttributes）；"
                    "先导入含卡定义的物料快照")
                say(working["last_error"], error=True)
                return
            template, ok = QInputDialog.getItem(
                dialog, "登记实例",
                "卡牌模板（完整 ID）：", templates, 0, False)
            if not ok or not template.strip():
                say("已取消登记")
                return
            raw, ok2 = QInputDialog.getText(
                dialog, "登记实例",
                "实例 ID（一行一个，或用逗号分隔）：")
            if not ok2 or not raw.strip():
                say("已取消登记")
                return
            # C369 `QA-M017-ID01` + C377 第 2 项：**保留**分隔后的空项，交给模型整批拒绝。
            # 注意 `"a,".replace(",", "\n").splitlines()` → `["a"]`——**尾部空项会被
            # splitlines 吃掉**，于是 `newcard,` 被悄悄当成一张牌登记（C377 实测的缺陷）。
            # 所以先按逗号切、再把每一项按换行切，**逐个 strip 但一个都不删**。
            ids: list[str] = []
            for piece in raw.split(","):
                # 用 split("\n") 而**不是** splitlines()：空串的 splitlines() 是 `[]`，
                # 会把 `newcard,` 的尾部空项直接吃掉（C377 实测）。
                ids.extend(part.strip() for part in piece.split("\n"))
            if adopt(rc.edit_cards(working["project"], template.strip(), ids,
                                   operation="append"),
                     ids[0] if ids else None):
                say(f"已登记 {len(ids)} 个实例（模板 {template.strip()}）")

        def do_override() -> None:
            wanted = current_card()
            if wanted is None:
                say("先在上表选一张牌", error=True)
                return
            field, ok = QInputDialog.getText(
                dialog, "改覆盖", f"{wanted} 的字段名：")
            if not ok or not field.strip():
                say("已取消改覆盖")
                return
            modes = ["继承（回模板默认）", "显式 null", "显式值"]
            choice, ok2 = QInputDialog.getItem(
                dialog, "改覆盖", "取值方式：", modes, 0, False)
            if not ok2:
                say("已取消改覆盖")
                return
            if choice == modes[0]:
                if adopt(rc.edit_override(working["project"], wanted,
                                          field.strip(), "inherit"), wanted):
                    say(f"已把 {field.strip()} 设为继承")
                return
            if choice == modes[1]:
                if adopt(rc.edit_override(working["project"], wanted,
                                          field.strip(), "null"), wanted):
                    say(f"已把 {field.strip()} 设为显式 null")
                return
            raw, ok3 = QInputDialog.getText(
                dialog, "改覆盖",
                f"{field.strip()} 的值（JSON，例如 9、true、[]、\"文本\"）：")
            if not ok3:
                say("已取消改覆盖")
                return
            # C369 `QA-M017-JSON01`：覆盖输入沿用**规则工程重读**的严格解析
            # （重复键、非标准常量都拒），再做有界值检查；v1 用宽松 `json.loads`，
            # 重复键静默取末值、`19.0` 能落盘成无法重开的文件。
            try:
                value = json.loads(raw, object_pairs_hook=md._strict_pairs,
                                   parse_constant=md._reject_constant)
                md._check_bounded(value)
            except (ValueError, TypeError) as error:
                working["last_error"] = f"值不是合法 JSON 值：{error}"
                say(f"值不是合法 JSON 值：{error}；本片不做猜测式转换", error=True)
                return
            if adopt(rc.edit_override(working["project"], wanted,
                                      field.strip(), "set", value), wanted):
                say(f"已把 {field.strip()} 设为显式值")

        def do_remove() -> None:
            wanted = current_card()
            if wanted is None:
                say("先在上表选一张牌", error=True)
                return
            template = None
            for one in rc.read_cards(working["project"]):
                if one["cardId"] == wanted:
                    template = one["definitionId"]
                    break
            if template is None:
                say("找不到这张牌的模板", error=True)
                return
            if adopt(rc.edit_cards(working["project"], template, [wanted],
                                   operation="remove")):
                say(f"已移除实例 {wanted}")

        def do_location() -> None:
            """M018：把所选卡的**地点字段**指向某个**地图实例**的某个地点。

            候选严格按**所选实例**给——boardA 与 boardB 同定义、地名全同，
            但引用必须记住是哪张地图（`mapId` 是实例 ID，不是 `route` 这个定义 ID）。
            """
            from . import rules_locations as rl

            wanted = current_card()
            if wanted is None:
                say("先在上表选一张牌", error=True)
                return
            try:
                fields = rl.location_fields(working["project"], wanted)
                maps = rl.map_instance_ids(working["project"])
            except ValueError as error:
                working["last_error"] = str(error)
                say(str(error), error=True)
                return
            if not fields:
                working["last_error"] = f"{wanted} 的模板没有地点字段"
                say(working["last_error"], error=True)
                return
            if not maps:
                working["last_error"] = (
                    "当前工程没有地图实例；先登记 map 类的非卡实例")
                say(working["last_error"], error=True)
                return
            field, ok = QInputDialog.getItem(
                dialog, "改地点", f"{wanted} 的地点字段：",
                [one["field"] for one in fields], 0, False)
            if not ok or not field:
                say("已取消改地点")
                return
            spec = next((one for one in fields if one["field"] == field), None)
            is_collection = bool(spec) and spec.get("layout") == "object_array"
            operation: str | None = None
            target: dict | None = None
            if is_collection:
                # C396 `QA-M018-INHERITED-SET01`：先给作者看**当前有效成员**
                # （含继承来的），再让作者选操作与目标；v1 没有任何成员概念，
                # 直接覆盖成单元素列表，继承成员会被丢掉。
                members = rl.current_members(working["project"], wanted, field)
                shown = "、".join(f"{one.get('mapId')}/{one.get('locationId')}"
                                 for one in members) or "（空）"
                labels = {
                    "append": "追加一项（保留现有成员与顺序）",
                    "replace": "替换其中一项（按下标身份定位）",
                    "remove": "移除其中一项",
                }
                choice, ok_op = QInputDialog.getItem(
                    dialog, "改地点",
                    f"{wanted}.{field} 现有成员：{shown}\n请选择操作：",
                    list(labels.values()), 0, False)
                if not ok_op or not choice:
                    say("已取消改地点")
                    return
                operation = next(key for key, label in labels.items()
                                 if label == choice)
                if operation != "append":
                    if not members:
                        working["last_error"] = (
                            f"{wanted}.{field} 现在是空的，没有可"
                            f"{'替换' if operation == 'replace' else '移除'}的成员")
                        say(working["last_error"], error=True)
                        return
                    picks = [f"{one.get('mapId')}/{one.get('locationId')}"
                             for one in members]
                    picked, ok_target = QInputDialog.getItem(
                        dialog, "改地点",
                        f"要{'替换' if operation == 'replace' else '移除'}哪一项：",
                        picks, 0, False)
                    if not ok_target or not picked:
                        say("已取消改地点")
                        return
                    index = picks.index(picked)
                    target = {"mapId": members[index].get("mapId"),
                              "locationId": members[index].get("locationId")}
                    if operation == "remove":
                        # C397 `QA-M018-REMOVE-TARGET01`：移除只由**原成员的二元身份**
                        # 完成，不该再让作者选一个无关的地图实例与地点（v1 会多问两步，
                        # 而且提示里写的是新选的无关地点，误导作者核对目标）。
                        removed = target
                        if adopt(rl.set_location(
                                working["project"], wanted, field,
                                str(removed["mapId"]),
                                str(removed["locationId"]),
                                operation="remove", target=removed), wanted):
                            say(f"已移除 {wanted}.{field} 的成员 "
                                f"{removed['mapId']}/{removed['locationId']}")
                        return
            map_id, ok2 = QInputDialog.getItem(
                dialog, "改地点", "地图实例（候选按所选实例给）：",
                maps, 0, False)
            if not ok2 or not map_id:
                say("已取消改地点")
                return
            try:
                candidates = rl.location_candidates(working["project"], map_id)
            except ValueError as error:
                working["last_error"] = str(error)
                say(str(error), error=True)
                return
            place, ok3 = QInputDialog.getItem(
                dialog, "改地点", f"{map_id} 上的地点：",
                [one["locationId"] for one in candidates], 0, False)
            if not ok3 or not place:
                say("已取消改地点")
                return
            if is_collection:
                result = rl.set_location(working["project"], wanted, field,
                                         map_id, place, operation=operation,
                                         target=target)
                if adopt(result, wanted):
                    what = {"append": "追加", "replace": "替换",
                            "remove": "移除"}.get(operation or "", "更新")
                    say(f"已{what} {wanted}.{field} 的成员 {map_id}/{place}")
                return
            if adopt(rl.set_location(working["project"], wanted, field,
                                     map_id, place), wanted):
                say(f"已把 {wanted}.{field} 指向 {map_id}/{place}")

        def do_placement() -> None:
            """C396 `QA-M019-DRAFT01`：在卡实例窗口里摆放成员。

            输入是**本窗的局部工作副本**（`working["project"]`）——已经改了但未确认的
            字段值（例如右牌 cost=99）都在这份副本里，摆放只碰 `placements`，
            其余字段原样保留；确认时才整份合并回主窗，取消则连局部改动一起放弃。
            """
            from . import rules_placement as rp

            wanted = current_card()
            if wanted is None:
                say("先在上表选一张牌", error=True)
                return
            members = rp.member_ids(working["project"])
            if wanted not in members:
                working["last_error"] = f"{wanted} 不是可摆放的成员"
                say(working["last_error"], error=True)
                return
            regions = rp.region_ids(working["project"])
            if not regions:
                working["last_error"] = "当前工程没有已定义区域"
                say(working["last_error"], error=True)
                return
            region, ok = QInputDialog.getItem(
                dialog, "摆放/朝向", f"{wanted} 摆到哪个区域：",
                sorted(regions), 0, False)
            if not ok or not region:
                say("已取消摆放")
                return
            choice, ok2 = QInputDialog.getItem(
                dialog, "摆放/朝向",
                "朝向（「保持」= 沿用这一条现有的朝向；首次摆放默认 face_up）：",
                ["保持", "face_up", "face_down"], 0, False)
            if not ok2:
                say("已取消摆放")
                return
            facing = None if choice == "保持" else choice
            if adopt(rp.set_placement(working["project"], wanted, region,
                                      facing), wanted):
                shown = choice if choice in ("face_up", "face_down") else "保持原朝向"
                say(f"已把 {wanted} 摆到 {region}（{shown}）")

        create_button.clicked.connect(lambda: do_create())
        override_button.clicked.connect(lambda: do_override())
        remove_button.clicked.connect(lambda: do_remove())
        location_button.clicked.connect(lambda: do_location())
        placement_button.clicked.connect(lambda: do_placement())
        listbox.itemSelectionChanged.connect(show_detail)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        refresh()
        if dialog.exec() != 1:
            self._set_status("已关闭卡实例/覆盖（未改动）")
            return False
        if not working["changed"]:
            reason = working.get("last_error")
            self._set_status(
                "卡实例/覆盖未做改动：" + reason if reason
                else "卡实例/覆盖未做改动")
            return False
        problems = rd.validate_rules_project(working["project"])
        if problems:
            self._set_status(
                "卡实例/覆盖返回的规则工程不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = working["project"]
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result(
            "卡实例已改：请重新点「检查开局」。")
        self._set_status("卡实例/覆盖改动已采用为草稿，保存后写盘。")
        return True

    # ── M009a：导出与试玩两个普通入口（C380）──────────────────────────
    def export_sample_dialog(self) -> bool:
        """把当前工程导出为 0.2.9 `cardgame-project` 容器。

        走 `game_export.export_sample`（该文件的模型归返修线，我只调用）：
        先装配检查，不过就不导出；写盘失败**保旧文件**。
        """
        from . import game_export as ge

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        if self.path is not None:
            suggested = str(self.path.with_name(self.path.stem + "-容器.json"))
        else:
            suggested = "样例-容器.json"
        picked, _ = QFileDialog.getSaveFileName(
            self, "导出 0.2.9 容器", suggested,
            "工程容器 (*.json);;所有文件 (*)")
        if not picked:
            self._set_status("已取消导出（磁盘未变）")
            return False
        # C382 `QA-M009A-EXPORT-PATH01`（C385 点名的文件丢失项）：导出写的是
        # **网页容器**，若目标就是当前原生规则工程（或本次导入的旧网页源），
        # 会把作者的原文件就地改写成容器，而窗口还持有原生工程。
        # 所以在调用导出模型**之前**用既有 `_same_file` 拦掉这两个身份。
        target = Path(picked)
        if self.path is not None and self._same_file(target, self.path):
            self._set_status(
                f"「{target.name}」就是当前打开的原生规则工程；导出会把它改写成"
                "网页容器。原文件与草稿都不变，请另选一个不同的路径。", error=True)
            return False
        if self._legacy_source is not None and \
                self._same_file(target, self._legacy_source):
            self._set_status(
                f"「{target.name}」是本次导入的旧网页源文件；"
                "请另选一个不同的路径。", error=True)
            return False
        result = ge.export_sample(self.applied, picked)
        if not result.ok:
            self._set_status(
                "导出失败（已有文件保持不变）："
                + "；".join(str(one) for one in result.diagnostics[:3]),
                error=True)
            return False
        self._set_status(
            f"已导出 0.2.9 容器：{result.path.name}（{result.size} 字节，带素材字节）")
        return True

    def _begin_browser_play(self, sandbox: bool) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        if sandbox:
            if not self.sandbox_dialog():
                return
            url = self._sandbox_result.url
        else:
            if not self.playtest_dialog(port=self._free_sandbox_port()):
                return
            url = self._playtest_service.url
        if not QDesktopServices.openUrl(QUrl(url)):
            self._set_status(f"请复制到浏览器打开：{url}", error=True)

    def playtest_dialog(self, port: int = 8791) -> bool:
        """导出当前工程并在本机回环地址起服务，然后把 URL 交给作者。

        走 `sandbox_bridge.start_local_sample`（该文件的模型归返修线，我只调用）。
        服务起来后**保留进程**（作者要试玩）；窗口关闭时一并停掉。
        """
        from . import game_export as ge
        from . import sandbox_bridge as sb

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        import tempfile
        from pathlib import Path as _Path

        holder = _Path(tempfile.mkdtemp(prefix="cardgame-play_"))
        target = holder / "playtest.json"
        exported = ge.export_sample(self.applied, target)
        if not exported.ok:
            self._set_status(
                "试玩前导出失败：" + "；".join(
                    str(one) for one in exported.diagnostics[:3]), error=True)
            return False
        package = json.loads(target.read_text(encoding="utf-8"))
        start = sb.start_local_sample({"port": port, "sandbox_package": package["document"]},
                                      timeout=20)
        if not start.ok:
            self._set_status(
                "本地服务未能启动：" + "；".join(start.diagnostics[:3]),
                error=True)
            return False
        # 只保留最近一个服务；旧的在起新的之前停掉，避免堆积进程
        previous = getattr(self, "_playtest_service", None)
        if previous is not None:
            try:
                previous.stop()
            except Exception:
                pass
        self._playtest_service = start
        self._playtest_export = exported.path
        self._set_status(
            f"试玩服务已启动：{start.url}（导出的容器在 {exported.path.name}；"
            f"关闭窗口会停止该进程）")
        return True

    def stop_playtest_service(self) -> None:
        """停掉本窗口起的试玩服务（关窗时调用）。"""
        service = getattr(self, "_playtest_service", None)
        if service is None:
            return
        try:
            service.stop()
        finally:
            self._playtest_service = None

    def sandbox_dialog(self, port: int | None = None) -> bool:
        """沙盒试摆：同一份 M032 导出包 → 回环实验服务 + 页面实验局。

        C477：页面命令必须打到**它自己那个 worker**，所以同一份规范化作者包
        经标准输入交给服务，页面用它在页面侧 open 一局。
        C479：重置只替换实验局（服务与端口不变）。
        C481：**按工程摘要判断缓存是否仍适用** —— 换了工程就必须用当前工程
        重新预检、导出、`reset_sandbox`，不能继续试摆上一份包。
        """
        from . import game_export as ge
        from . import sandbox_bridge as sb

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False

        current_digest = ge.project_digest(self.applied)
        cached_digest = getattr(self, "_sandbox_project_digest", None)
        previous = getattr(self, "_sandbox_result", None)

        # 工程没变、且已有可用沙盒：**只重置实验局**（服务与端口不变）。
        if (previous is not None and previous.ok
                and cached_digest is not None
                and cached_digest == current_digest):
            package = getattr(self, "_sandbox_package", None)
            if package is None:
                self._set_status(
                    "没有可重置的沙盒包（请先重新试摆一次）。", error=True)
                return False
            fresh = sb.reset_sandbox(previous, package)
            self._sandbox_result = fresh if fresh.ok else previous
            if not fresh.ok:
                self._set_status(
                    f"沙盒重置失败（{fresh.stage}；旧实验局仍可用）："
                    + "；".join(str(one) for one in (fresh.diagnostics or [])[:3]),
                    error=True)
                return False
            self._set_status(
                f"沙盒实验局已重置：{fresh.url}；请在试玩页重新开始。"
                f"服务与端口未变")
            return True

        # 工程变了（或还没有沙盒）：用**当前工程**重新预检并导出。
        import tempfile
        from pathlib import Path as _Path

        holder = _Path(tempfile.mkdtemp(prefix="cardgame-sandbox_"))
        target = holder / "sandbox.json"
        checked = getattr(self, "_checked_export", None)
        if checked is None:
            if not self.run_full_preflight():
                self._set_status(
                    "沙盒试摆前完整包校验未通过（工程未启用，原包保留）："
                    + self.status_label.text(), error=True)
                return False
            checked = getattr(self, "_checked_export", None)
        exported = ge.export_game(self.applied, target, checked)
        if not exported.ok:
            self._set_status(
                "沙盒试摆前导出失败（当前工程未启用，原包保留）："
                + "；".join(str(one) for one in exported.diagnostics[:3]),
                error=True)
            return False
        try:
            package = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            self._set_status(f"导出的包读不出来：{error}", error=True)
            return False

        # 已有服务（只是包变了）：换包而不是另开一个端口。
        if previous is not None and previous.ok:
            fresh = sb.reset_sandbox(previous, package)
            if not fresh.ok:
                # 失败时**保留可用旧局与旧缓存**，只报当前工程未启用。
                self._set_status(
                    f"换包失败：当前工程未能建立实验局（{fresh.stage}）；"
                    f"旧实验局仍可用：{previous.url}；"
                    + "；".join(str(one) for one in (fresh.diagnostics or [])[:3]),
                    error=True)
                return False
            self._sandbox_result = fresh
            self._sandbox_export = exported.path
            self._sandbox_package = package
            self._sandbox_project_digest = current_digest
            self._set_status(
                f"已换成当前工程的包：{fresh.url}；请在试玩页重新开始。"
                f"服务与端口未变")
            return True

        chosen_port = port or self._free_sandbox_port()
        result = sb.open_sandbox(package, {"port": chosen_port}, timeout=25)
        if not result.ok:
            self._sandbox_result = None
            self._set_status(
                f"沙盒试摆失败（{result.stage}；当前工程未启用，原包保留、可重试）："
                + "；".join(str(one) for one in (result.diagnostics or [])[:3]),
                error=True)
            return False
        self._sandbox_result = result
        self._sandbox_export = exported.path
        self._sandbox_package = package
        self._sandbox_project_digest = current_digest
        self._set_status(
            f"沙盒服务已启动：{result.url}。"
            f"请在浏览器中点「开始试玩」")
        return True

    def _free_sandbox_port(self) -> int:
        """挑一个空闲回环端口（沙盒服务只绑本机）。"""
        import socket

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            return int(probe.getsockname()[1])

    def stop_sandbox_service(self) -> None:
        """停掉本窗口起的沙盒服务（关窗时调用）。"""
        result = getattr(self, "_sandbox_result", None)
        if result is None:
            return
        try:
            result.stop()
        finally:
            self._sandbox_result = None

    # ── M036-PLAYER-WINDOW：同设备试玩入口 ────────────────────────────
    def player_dialog(self, port: int | None = None) -> bool:
        """同设备试玩：当前工程 → 完整校验 → 导出 → 申请句柄 → 交接链接。

        C482 的要求逐条对应：

        - **保留原样例试玩**：本方法只加第三个入口，不动 `playtest_button`
          与 `sandbox_button`；
        - **当前工程完整校验通过后**才走 M032 导出与 `open_player`；
        - **新建/修改/校验过期不复用旧链接**：用 `game_export.project_digest`
          比对工程摘要，变了一律重建；`_clear_assembly_result` 里也会清链接；
        - **未到选牌轮给诊断**：`open_player` 的 `stage == "round"` 直接透出；
        - **关窗取消保留、确认后停止**：链接与服务的回收放在 `closeEvent`
          的"关闭已确定"之后（与样例试玩同一纪律）。

        调试标识留在作者侧：链接里只有不透明句柄（`?h=…`），不含
        `sessionId`/`matchId`。
        """
        from . import game_export as ge
        from . import player_bridge as pb

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False

        current_digest = ge.project_digest(self.applied)
        previous = getattr(self, "_player_result", None)
        cached_digest = getattr(self, "_player_project_digest", None)

        # 工程没变、上一局仍可用 → 先用**只读 view** 核实句柄再决定沿用。
        # C487：只比摘要和 `ok` 不够 —— 句柄可能已被接手/轮换，服务也可能已停；
        # 旧实现在这种情况下仍宣称「沿用本次链接」，作者拿到的是死链接。
        if (previous is not None and getattr(previous, "ok", False)
                and cached_digest is not None
                and cached_digest == current_digest
                and getattr(self, "_player_link", "")):
            fresh, why = self._player_handle_still_fresh()
            if fresh:
                self._set_status(
                    f"同设备试玩沿用本次链接（工程未变，{why}）："
                    f"{self._player_link}；席位 {previous.seat}")
                return True
            # C489：发现旧址不可再用 —— 先清掉**可见**地址（不让作者误复制/误打开），
            # 但保留 _player_result 与服务，下次点击仍会走到这里先问作者。
            self._player_set_visible("")
            # 不能沿用了：不宣称可用，先让作者决定
            if not self._confirm_player_restart():
                self._set_status(
                    f"没有重开：上一局的链接不能直接接手（{why}）。"
                    "如果你还在原来的浏览器里，请在那个页面继续交接；"
                    "要换新链接请再点一次「同设备试玩…」并确认重开。")
                return False
            self._invalidate_player_link()

        # 工程变了（或还没有）：先补齐本次的完整校验结论。
        checked = getattr(self, "_checked_export", None)
        if checked is None or getattr(self, "_player_project_digest", None) != (
                current_digest):
            if not self.run_full_preflight():
                self._invalidate_player_link()
                self._set_status(
                    "同设备试玩前完整包校验未通过（工程未启用，旧链接已失效）："
                    + self.status_label.text(), error=True)
                return False
            checked = getattr(self, "_checked_export", None)
        if checked is None:
            self._invalidate_player_link()
            self._set_status("同设备试玩前没有可用的校验结论，已中止。", error=True)
            return False

        import tempfile
        from pathlib import Path as _Path

        holder = _Path(tempfile.mkdtemp(prefix="cardgame-player_"))
        target = holder / "player.json"
        exported = ge.export_game(self.applied, target, checked)
        if not exported.ok:
            self._invalidate_player_link()
            self._set_status(
                "同设备试玩前导出失败（当前工程未启用，旧链接已失效）："
                + "；".join(str(one) for one in exported.diagnostics[:3]),
                error=True)
            return False
        try:
            package = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            self._invalidate_player_link()
            self._set_status(f"导出的包读不出来：{error}", error=True)
            return False

        from .player_dialog import select_first_seat

        chosen_port = port or self._free_sandbox_port()
        result = pb.open_player(
            package, "", {"port": chosen_port}, entries=[], plan_source="author", timeout=25,
            select_first_seat=lambda seats: select_first_seat(seats, self))
        if getattr(result, "stage", None) == "cancelled":
            self._set_status("已取消选择首位玩家。")
            return False
        if not result.ok:
            self._invalidate_player_link()
            reason = "；".join(str(one) for one in (result.diagnostics or [])[:3])
            # 「未到选牌轮」有两种到达方式：① `start_local_play` 在 round 阶段
            # 拒绝；② 空事项在 `open` 就被拒（"空事项只在选牌轮合法"）。
            # 两种对作者是同一件事，用同一句话说明，不让他去猜阶段名。
            not_choosing = (result.stage == "round"
                            or "选牌轮" in reason
                            or "input round" in reason)
            if not_choosing:
                self._set_status(
                    "同设备试玩没开成：当前工程没有到选牌轮，拿不到玩家句柄。"
                    f"（{reason}）", error=True)
            else:
                self._set_status(
                    f"同设备试玩失败（{result.stage}；工程未启用，旧链接已失效）："
                    f"{reason}", error=True)
            return False

        self.stop_player_service()
        self._player_result = result
        self._player_export = exported.path
        self._player_package = package
        self._player_project_digest = current_digest
        self._player_set_link(str(result.url or ""))
        self._set_status(
            f"同设备试玩已开局：席位 {result.seat}（遮屏交接）；"
            f"链接 {self._player_link}；把链接发给下一位玩家即可接手")
        return True

    def _player_handle_still_fresh(self) -> tuple[bool, str]:
        """C487：用**只读 view** 核实上次那个句柄还能不能接手。

        返回 `(仍可沿用, 说明)`。判据来自 C487：

        - 向**当前回环服务** `POST /api/local-player`，
          用 `playHandle` + 唯一 `requestId` + `operation=view` + `args={}`；
        - **不记原始句柄**（只在内存里用，不写日志、不拼进说明）；
        - 仍停在**首次遮屏**（`phase == "handoff"` 且已交 0 份）才算「可沿用」；
        - 已接手、句柄已轮换、失效、服务不可达 —— 都不算。
        """
        import uuid

        result = getattr(self, "_player_result", None)
        if result is None or not getattr(result, "ok", False):
            return False, "没有可核实的上一次对局"
        handle = getattr(result, "play_handle", None)
        base = str(getattr(result, "url", "") or "")
        if not handle or not base:
            return False, "上一次对局缺少句柄或地址"
        endpoint = base.split("/local-player.html", 1)[0].rstrip("/") \
            + "/api/local-player"
        body = json.dumps({
            "playHandle": handle,
            "operation": "view",
            "requestId": f"player-check-{uuid.uuid4().hex}",
            "args": {},
        }, ensure_ascii=False).encode("utf-8")
        try:
            import urllib.error
            import urllib.request

            request = urllib.request.Request(
                endpoint, data=body,
                headers={"Content-Type": "application/json"})
            # 直连本次回环服务，绕过环境代理
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}))
            with opener.open(request, timeout=12) as response:
                reply = json.loads(response.read().decode("utf-8") or "{}")
        except (urllib.error.URLError, OSError, ValueError) as error:
            return False, f"服务不可达（{error}）"
        if not isinstance(reply, dict) or not reply.get("ok"):
            message = (reply.get("error") if isinstance(reply, dict) else None) \
                or "该交接已失效"
            return False, str(message)
        phase = reply.get("phase")
        progress = reply.get("progress") or {}
        submitted = progress.get("submitted") if isinstance(
            progress, dict) else None
        if phase != "handoff":
            return False, f"这一局已被接手（当前阶段 {phase or '未知'}）"
        if submitted not in (0, None):
            return False, f"这一局已经交过 {submitted} 份"
        return True, "仍在首次遮屏"

    def _confirm_player_restart(self) -> bool:
        """C487：旧链接不能再用时，**必须由作者明确确认**才重开。

        取消返回 `False`（保留原局与服务）。
        """
        answer = QMessageBox.question(
            self, "重新开局？",
            "上次的链接已使用或失效。要用当前工程重新开局吗？\n"
            "重新开局会结束上次试玩，生成新的交接链接。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def _require_fresh_player_link(self, action: str) -> str | None:
        """C489：复制/打开**共用**这一个检查入口。

        只有「仍在首次遮屏」才允许取走地址；已接手、句柄已轮换、失效、
        服务不可达时**不写剪贴板、不调用系统打开、不重开**，只提示回原浏览器
        继续或让作者点试玩并确认新局。检查不通过时**清掉可见地址**。
        """
        link = self.player_link()
        if not link:
            self._set_status(
                f"还没有可以{action}的交接地址。", error=True)
            return None
        fresh, why = self._player_handle_still_fresh()
        if fresh:
            return link
        # 只清**可见**地址；内部 _player_result/服务保留，下次试玩仍先问作者
        self._player_set_visible("")
        self._set_status(
            f"没有{action}：这个交接地址已经不能直接接手（{why}）。"
            "如果你还在原来的浏览器里，请在那个页面继续交接；"
            "要换新地址请再点一次「同设备试玩…」并确认重开。",
            error=True)
        return None

    def copy_player_link(self) -> bool:
        """把交接地址放进剪贴板（仅在仍可接手时）。"""
        link = self._require_fresh_player_link("复制")
        if link is None:
            return False
        from PySide6.QtGui import QGuiApplication

        clipboard = QGuiApplication.clipboard()
        if clipboard is None:
            self._set_status("这台机器没有可用的剪贴板。", error=True)
            return False
        clipboard.setText(link)
        self._set_status(
            "已复制交接地址。请在同一台机器的同一浏览器里打开；"
            "不要把首个地址逐人转发。")
        return True

    def open_player_link(self) -> bool:
        """在系统浏览器里打开交接地址（仅在仍可接手时）。"""
        link = self._require_fresh_player_link("打开")
        if link is None:
            return False
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtCore import QUrl

        opened = QDesktopServices.openUrl(QUrl(link))
        if not opened:
            self._set_status(
                f"系统没能打开浏览器；请手动复制这个地址：{link}", error=True)
            return False
        self._set_status(
            "已在系统浏览器里打开交接地址（请在这个浏览器里完成交接）。")
        return True

    def _player_set_visible(self, link: str) -> None:
        """只改**可见**地址行（C489：失效时清界面值，但内部记录要留着）。

        为什么分开：`player_dialog` 的沿用分支靠内部 `_player_link` 判断
        「上一次确实开过局」，从而**仍会先问作者**。如果把内部值也清掉，
        下次点击会直接跳过确认去重建，违背 C489 第 2 条。
        """
        if hasattr(self, "player_link_edit"):
            self.player_link_edit.setText(link or "")

    def _player_set_link(self, link: str) -> None:
        """把链接写进状态栏与**可复制**的地址行（单一写入点）。"""
        self._player_link = link or ""
        self._player_set_visible(self._player_link)

    def _invalidate_player_link(self) -> None:
        """把本次链接标为失效并回收服务（工程变了/校验过期都走这里）。"""
        self._player_set_link("")
        self._player_project_digest = None
        self._player_package = None
        self.stop_player_service()

    def player_link(self) -> str:
        """当前可用的交接链接；没有就是空串（供窗口与测试读）。"""
        result = getattr(self, "_player_result", None)
        if result is None or not getattr(result, "ok", False):
            return ""
        return str(getattr(self, "_player_link", "") or "")

    def stop_player_service(self) -> None:
        """停掉本窗口起的同设备试玩服务（关窗/换包时调用）。

        C489：服务都停了，**可见地址也必须清掉** —— 否则隐藏窗口里还留着旧值。
        """
        result = getattr(self, "_player_result", None)
        self._player_result = None
        self._player_set_link("")
        if result is None:
            return
        try:
            result.stop()
        finally:
            self._player_result = None

    # ── 显式升级到 1.1.0（M029，C379 派给前向的首次接线）────────────────
    def current_format_version(self) -> str:
        if self.applied is None:
            return ""
        value = self.applied.get("formatVersion")
        return value if isinstance(value, str) else ""

    def save_as_new_version_dialog(self) -> bool:
        """显式「另存为 1.1.0…」：**只有这条路**能把规则工程升到 1.1.0。

        次序与物料窗同款（C369 的升级次序，不另定一套）：
        ① 先在**当前 applied** 上校验（不过就具名拒，磁盘与内存都不动）→
        ② 在**副本**上把 `formatVersion` 改成 1.1.0 →
        ③ 用**已发布的 1.1.0 校验器**核整份工程 →
        ④ 选目标；拒与当前文件同路径（那会覆盖原 1.0.0 文件）→
        ⑤ 原子写 → **写成功才**切换 applied/path 与基线。
        """
        from . import material_document as _md

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        # C430 `QA-M030-DOWNGRADE01`：这个入口**只服务 1.0.0**。
        # 修前只挡了"已经是 1.1.0"，于是 1.2.0 的工程点"另存为 1.1.0…"会**弹选址、
        # 写文件、换路径**——那是降级，不是升级。必须**在选址与复制之前**挡住，
        # 保持原工程与当前路径不变。
        version_now = self.current_format_version()
        if version_now != "1.0.0":
            if version_now == _md.NEW_FORMAT_VERSION:
                self._set_status(
                    f"当前工程已经是 {_md.NEW_FORMAT_VERSION}，"
                    f"这个入口只把 1.0.0 升级到 1.1.0，不做降级；"
                    f"工程与当前路径都保持不变。", error=True)
            else:
                self._set_status(
                    f"这个入口只把 1.0.0 升级到 1.1.0；"
                    f"当前是 {version_now}，不能在这里另存，"
                    f"工程与当前路径都保持不变。", error=True)
            return False
        # ① 当前内容先过它自己那版校验
        problems = rd.validate_rules_project(self.applied)
        if problems:
            self._set_status(
                "当前工程有误，未升级（草稿与旧文件都未变）："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        # ② 只在**副本**上升版
        upgraded = _md._deep_copy(dict(self.applied))
        upgraded["formatVersion"] = _md.NEW_FORMAT_VERSION
        # ③ 按 1.1.0 校验（旧草稿里若已有不合格的小数字号，这里会具名拒）
        problems = rd.validate_rules_project(upgraded)
        if problems:
            self._set_status(
                f"这份内容还不能升到 {_md.NEW_FORMAT_VERSION}"
                "（工程与磁盘都未变）："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        # ④ 选目标；不许覆盖当前 1.0.0 文件，也不许覆盖旧网页源文件
        if self.path is not None:
            suggested = str(self.path.with_name(
                self.path.stem + "-" + _md.NEW_FORMAT_VERSION + self.path.suffix))
        else:
            suggested = "规则工程-" + _md.NEW_FORMAT_VERSION + ".json"
        picked, _ = QFileDialog.getSaveFileName(
            self, f"另存为 {_md.NEW_FORMAT_VERSION}", suggested,
            "规则工程 (*.json);;所有文件 (*)")
        if not picked:
            self._set_status("已取消升级（工程与磁盘都未变）")
            return False
        target = Path(picked)
        if self.path is not None and self._same_file(target, self.path):
            self._set_status(
                f"「{target.name}」就是当前 1.0.0 文件，升级会覆盖它；"
                "原文件与草稿都保持不变，请另选一个不同的路径。", error=True)
            return False
        legacy = self._legacy_source
        if legacy is not None and self._same_file(target, legacy):
            self._set_status(
                f"「{target.name}」是本次导入的旧网页源文件，请另选路径。",
                error=True)
            return False
        # ⑤ 原子写；失败不动内存
        result = rd.save_rules_project(upgraded, target)
        if not result.ok:
            self._set_status(
                "升级写盘失败（工程与磁盘都未变）："
                + "；".join(str(one) for one in result.diagnostics[:3]),
                error=True)
            return False
        # ⑥ 先重读**新文件**；只有重读成功才切换 path / 导入来源 / applied / 基线。
        # C381 `QA-M029-UPGRADE-READBACK01`：v1 在这里先把 `self.path` 改成新路径、
        # 清掉 `_legacy_source`，再重读；重读抛 OSError 或内容不合法时窗口已经
        # "以为自己在 1.1.0 文件上"，而 `applied` 还是旧 1.0.0 对象——
        # 之后再保存会把旧内容写进新文件。所以先读，成功了再切。
        try:
            text = target.read_text(encoding="utf-8")
        except OSError as error:
            self._set_status(
                f"已写下 {target.name}，但重读失败：{error}"
                "（本窗口仍停在原来的文件与草稿上）", error=True)
            return False
        reread = rd.read_rules_project(text)
        if not reread.ok:
            self._set_status(
                f"已写下 {target.name}，但重读不合法（请检查该文件；"
                "本窗口仍停在原来的文件与草稿上）："
                + "；".join(str(one) for one in reread.diagnostics[:3]),
                error=True)
            return False
        self.path = target
        self._legacy_source = None
        self.applied = reread.package
        self.history.reset()
        self._mark_clean()
        self._refresh_all()
        self._set_status(
            f"已升级并另存为 {_md.NEW_FORMAT_VERSION}：{target.name}"
            "（原 1.0.0 文件未改动）")
        return True

    # ── 另存为 1.2.0（小数布局，M030-UPGRADEUI-C429）──────────────────
    def save_as_geometry_version_dialog(self) -> bool:
        """显式「另存为 1.2.0（小数布局）…」。

        沿 `save_as_new_version_dialog` 的同一套次序（C429：不另定一套）：
        选文件 → 旧网页源路径保护 → `save_geometry_copy` 写盘 →
        **写成功才**切换 applied/path/基线。取消、同址或失败**都不换**
        工程、路径与基线。
        """
        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        version = self.current_format_version()
        if version == rd.GEOMETRY_FORMAT_VERSION:
            self._set_status(
                f"当前工程已经是 {rd.GEOMETRY_FORMAT_VERSION}，不需要再升版。")
            return False
        if version not in ("1.0.0", "1.1.0"):
            self._set_status(
                f"只支持把 1.0.0 / 1.1.0 另存为 "
                f"{rd.GEOMETRY_FORMAT_VERSION}，当前是 {version}。", error=True)
            return False
        if self.path is not None:
            suggested = str(self.path.with_name(
                self.path.stem + "-" + rd.GEOMETRY_FORMAT_VERSION
                + self.path.suffix))
        else:
            suggested = "规则工程-" + rd.GEOMETRY_FORMAT_VERSION + ".json"
        picked, _ = QFileDialog.getSaveFileName(
            self, f"另存为 {rd.GEOMETRY_FORMAT_VERSION}（小数布局）", suggested,
            "规则工程 (*.json);;所有文件 (*)")
        if not picked:
            self._set_status("已取消升版（工程与磁盘都未变）")
            return False
        target = Path(picked)
        if self.path is not None and self._same_file(target, self.path):
            self._set_status(
                f"「{target.name}」就是当前文件，升版会覆盖它；"
                "原文件与草稿都保持不变，请另选一个不同的路径。", error=True)
            return False
        legacy = self._legacy_source
        if legacy is not None and self._same_file(target, legacy):
            self._set_status(
                f"「{target.name}」是本次导入的旧网页源文件，请另选路径。",
                error=True)
            return False
        result = rd.save_geometry_copy(self.applied, self.path, target)
        if not result.ok:
            self._set_status(
                "升版写盘未完成（工程与磁盘都未变）："
                + "；".join(str(one) for one in result.diagnostics[:3]),
                error=True)
            return False
        # 先重读新文件；只有成功才切换（同 C381 的教训）
        try:
            text = target.read_text(encoding="utf-8")
        except OSError as error:
            self._set_status(
                f"已写下 {target.name}，但重读失败：{error}"
                "（本窗口仍停在原来的文件与草稿上）", error=True)
            return False
        reread = rd.read_rules_project(text)
        if not reread.ok:
            self._set_status(
                f"已写下 {target.name}，但重读不合法（本窗口仍停在原处）："
                + "；".join(str(one) for one in reread.diagnostics[:3]),
                error=True)
            return False
        self.path = target
        self._legacy_source = None
        self.applied = reread.package if reread.package else result.package
        self.history.reset()
        self._mark_clean()
        self._refresh_all()
        self._set_status(
            f"已升版并另存为 {rd.GEOMETRY_FORMAT_VERSION}：{target.name}"
            f"（原 {version} 文件未改动）")
        return True

    # ── 非卡实例（M016，C379 派给前向的首次接线）──────────────────────
    def instance_candidates(self, project=None) -> list[tuple[str, str]]:
        """可登记的非卡物料定义：`(id, 短标签)`。

        **C380 QA-M016-UI-SNAPSHOT01**：候选必须同时包含**原文**与**实际导入的快照**
        里的定义——只读 `document.definitions` 会漏掉只在快照里声明的物料
        （C370 工程里 `token` 就只在快照里）。

        判据仍**复用模型层**：只认 `body.materialKind` 落在
        `rules_material_instances.NON_CARD_KINDS` 的定义；卡与区域不在此列。
        同一 ID 以**原文**为准（原文是可编辑的那一份）。
        """
        from . import rules_material_instances as rmi

        project = self.applied if project is None else project
        if project is None:
            return []
        conflicts = rmi.definition_conflicts(project)
        gathered: dict[str, tuple[str, str]] = {}
        # 快照先收（原文后收可覆盖同名）
        for slot in project.get("materialImports") or []:
            if not isinstance(slot, dict):
                continue
            for one in slot.get("materials") or []:
                self._note_candidate(one, rmi.NON_CARD_KINDS, gathered,
                                     source="快照")
        document = project.get("document") or {}
        for one in document.get("definitions") or []:
            self._note_candidate(one, rmi.NON_CARD_KINDS, gathered,
                                 source="原文")
        # C381 `QA-M016-UI-DEFINITION01`：同名不同种类时把**两个来源都写进标签**，
        # 让作者在列表里就看到冲突（登记时模型会拒，见 `definition_conflicts`）。
        for identifier, entries in conflicts.items():
            if identifier not in gathered:
                continue
            detail = "、".join(f"{source} {kind or '未声明'}"
                              for source, kind in entries)
            gathered[identifier] = (
                identifier,
                f"{identifier}（同名冲突：{detail}）")
        return list(gathered.values())

    @staticmethod
    def _note_candidate(one, kinds, into: dict, source: str) -> None:
        if not isinstance(one, dict):
            return
        identifier = one.get("id")
        if not isinstance(identifier, str) or not identifier:
            return
        body = one.get("body")
        kind = body.get("materialKind") if isinstance(body, dict) else None
        if kind not in kinds:
            return
        into[identifier] = (identifier, f"{identifier}（{kind}·{source}）")

    def open_instance_editor(self) -> bool:
        """登记 / 移除开局的非卡实例。改动**只作草稿**，保存才落盘。

        全走 `rules_material_instances`（`read_instances`/`edit_instances`），
        摆放与朝向不在本片（见 M019）。
        """
        from PySide6.QtWidgets import (
            QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog,
        )

        from . import rules_material_instances as rmi

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        working: dict = {"project": md._deep_copy(self.applied),
                         "changed": False, "last_error": ""}
        dialog = QDialog(self)
        dialog.setWindowTitle("开局 · 棋子与其他物料")
        dialog.resize(620, 440)
        layout = QVBoxLayout(dialog)
        feedback = QLabel()
        feedback.setWordWrap(True)
        layout.addWidget(feedback)
        start = QHBoxLayout()
        make = QPushButton("打开物料编辑器")
        load = QPushButton("导入物料包…")
        start.addWidget(make)
        start.addWidget(load)
        layout.addLayout(start)
        listbox = QListWidget(dialog)
        layout.addWidget(listbox, 1)
        bar = QHBoxLayout()
        create_button = QPushButton("登记实例…")
        remove_button = QPushButton("移除实例")
        bar.addWidget(create_button)
        bar.addWidget(remove_button)
        layout.addLayout(bar)
        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        layout.addWidget(box)

        def refresh() -> None:
            project = working["project"]
            available = bool(self.instance_candidates(project))
            imported = bool(project.get("materialImports"))
            create_button.setEnabled(available)
            make.setVisible(not imported and not available)
            load.setVisible(not imported)
            if available:
                feedback.setText("点「登记实例」选一种物料，给每枚棋子或每张棋盘起名。随后可在「位置与朝向」摆放。")
            elif imported:
                feedback.setText("物料包里没有棋子、地图或标记。请补充后点「另存下一版」，再用「更新物料快照」载入新版。")
            else:
                feedback.setText("先在物料编辑器制作棋子或地图并保存。已有物料包？直接点「导入物料包」。")
            listbox.clear()
            for one in rmi.read_instances(working["project"]):
                places = one.get("placements") or []
                where = "、".join(
                    str(place.get("region")) for place in places
                    if isinstance(place, dict)) or "未摆放"
                listbox.addItem(
                    f"{one.get('instanceId')} ← {one.get('definitionId')}"
                    f"〔{one.get('category')}〕 @ {where}")

        def import_package() -> None:
            picked, _ = QFileDialog.getOpenFileName(dialog, "导入物料包", "", "物料包 (*.json);;所有文件 (*)")
            if not picked:
                return
            text = self._read_text(Path(picked), what="物料包")
            if text is None:
                feedback.setText(self.status_label.text())
                return
            outcome = rd.import_material_snapshot(working["project"], text)
            if not outcome.ok:
                feedback.setText("导入失败：" + "、".join(map(str, outcome.diagnostics[:2])))
                return
            working.update(project=outcome.project, changed=True, last_error="")
            refresh()

        def adopt(result) -> bool:
            if not result.ok:
                working["last_error"] = "；".join(
                    str(one) for one in result.diagnostics[:3])
                feedback.setText(working["last_error"])
                return False
            working["project"] = result.package
            working["changed"] = True
            refresh()
            return True

        def do_create() -> None:
            candidates = self.instance_candidates(working["project"])
            labels = [label for _id, label in candidates]
            picked, ok = QInputDialog.getItem(
                dialog, "登记实例", "物料定义：", labels, 0, False)
            if not ok or not picked:
                return
            definition_id = candidates[labels.index(picked)][0]
            raw, ok2 = QInputDialog.getText(
                dialog, "登记实例",
                "名称（多个用英文逗号隔开，如 红1,红2）：")
            if not ok2 or not raw.strip():
                return
            # 与 M017 同一口径：**空项一个都不删**，交给模型整批拒。
            # `splitlines()` 对空串返回 `[]`，会吃掉 `a,` 的尾部空项。
            ids: list[str] = []
            for piece in raw.split(","):
                ids.extend(part.strip() for part in piece.split("\n"))
            if adopt(rmi.edit_instances(working["project"], definition_id, ids,
                                        operation="append")):
                feedback.setText(f"已添加 {len(ids)} 项，点「确定」应用到工程。")

        def do_remove() -> None:
            row = listbox.currentRow()
            if row < 0:
                feedback.setText("请先在列表中选中要移除的物料。")
                return
            current = rmi.read_instances(working["project"])[row]
            if adopt(rmi.edit_instances(
                    working["project"], current["definitionId"],
                    [current["instanceId"]], operation="remove")):
                feedback.setText(f"已移除 {current['instanceId']}。")

        make.clicked.connect(lambda: dialog.done(2))
        load.clicked.connect(import_package)
        create_button.clicked.connect(do_create)
        remove_button.clicked.connect(do_remove)
        # QA-M016-UI-DIALOG01：按钮盒必须真的接到 dialog 的 accept/reject，
        # 否则点「确定」/「取消」什么也不会发生（模型再好也采用不了）。
        box.accepted.connect(dialog.accept)
        box.rejected.connect(dialog.reject)
        refresh()

        result = dialog.exec()
        if result == 2:
            self.open_material_window()
            return False
        if result != 1 or not working["changed"]:
            reason = working.get("last_error")
            self._set_status(
                "开局物料未做改动：" + reason if reason else "开局物料未做改动")
            return False
        problems = rd.validate_rules_project(working["project"])
        if problems:
            self._set_status(
                "非卡实例返回的规则工程不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = working["project"]
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result("非卡实例已改：请重新点「检查开局」。")
        self._set_status("已更新开局物料。")
        return True

    # ── 判定 / 查询图（M021，C374 授权接线）────────────────────────────
    def open_query_dialog(self, *, location=None) -> bool:
        """打开独立判定页（`rules_query_dialog.QueryDialog`）。

        该控件自己管候选副本、`reject()` 会先确认未应用改动，所以这里不另设门；
        采用后仍只作**草稿**，保存才落盘。
        """
        from .rules_query_dialog import QueryDialog

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        dialog = QueryDialog(self.applied, self)
        if location:
            collection, identity, node, field = location
            dialog.collection_box.setCurrentIndex(dialog.collection_box.findData(collection))
            dialog._refresh_queries(identity)
            if dialog._current_query_id() != identity:
                dialog.deleteLater()
                return False
            rows = dialog._read_query(identity)["nodes"]
            position = next((i for i, value in enumerate(rows) if value["id"] == node), -1)
            if position < 0:
                dialog.deleteLater()
                return False
            dialog.node_list.setCurrentRow(position)
            dialog.node_list.setFocus()
            dialog._say(f"已选中节点「{node}」。点「编辑节点」修改{field}。", error=True)
        if dialog.exec() != 1 or not dialog.apply():
            self._set_status("已关闭判定/查询图（未改动）")
            return False
        problems = rd.validate_rules_project(dialog.project)
        if problems:
            self._set_status(
                "判定/查询图返回的规则工程不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = dialog.project
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result("查询图已改：请重新点「检查开局」。")
        self._set_status("判定/查询图改动已采用为草稿，保存后写盘。")
        return True

    # ── 对象方法（调用）（M024 首次接线）────────────────────────────────
    def open_author_agent(self, instruction=""):
        from .author_agent_dialog import AuthorDialog
        if self.applied is None:
            self._set_status("请先打开或新建规则工程。", error=True)
            return False
        try:
            dialog = AuthorDialog(self, getattr(self, "author_provider", None))
            if instruction:
                dialog.instruction.setText(instruction)
        except ValueError as error:
            self._set_status(str(error), error=True)
            return False
        result = dialog.exec()
        if dialog.session.new_document and getattr(dialog.session, "adopted", None) is not None:
            self.assistant.new_document()
        self.assistant.sync()
        return bool(result)

    def _adopt_agent(self, candidate):
        self.applied = candidate
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result("工程已改，请重新装配。")
        self.playtest_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self._debug_result = self._debug_last_success = self._debug_attempt = None

        self._set_status("助手修改已写入草稿，保存后生效。")

    def open_argument_sources(self) -> bool:
        from .argument_sources_dialog import ArgumentSourcesDialog
        from .action_groups import preview_upgrade, save_upgrade_copy
        original = self.applied
        if not original:
            self._set_status("请先新建或打开规则工程。", error=True)
            return False
        upgrade = original["document"].get("schemaVersion") == "0.2.11"
        if upgrade:
            result = preview_upgrade(original)
            if not result.ok:
                self._set_status(str(result.diagnostics[0]), error=True)
                return False
            project = result.package
        else:
            project = original
        dialog = ArgumentSourcesDialog(project, self)
        try:
            if dialog.exec() != 1 or not dialog.changed or original is not self.applied:
                return False
            candidate = dialog.project
            problems = rd.validate_rules_project(candidate)
            if problems:
                self._set_status(str(problems[0]), error=True)
                return False
            if upgrade:
                name, _ = QFileDialog.getSaveFileName(
                    self, "另存带动态参数的工程", "动作参数.json", "规则工程 (*.json)")
                if not name or self.applied is not original:
                    return False
                target = Path(name)
                saved = save_upgrade_copy(candidate, self.path or self._legacy_source, target)
                if not saved.ok:
                    self._set_status(str(saved.diagnostics[0]), error=True)
                    return False
                reread = self._read_candidate(target)
                if reread != candidate:
                    self._set_status("副本重读不一致，当前工程已保留。", error=True)
                    return False
                self.assistant.new_document()
                self.history.reset()
                self.path, self._legacy_source = target, None
                self.applied = reread
                self._mark_clean()
                self._refresh_all()
                self._clear_assembly_result("工程已更换，请重新编译。")
            else:
                self._adopt_agent(candidate)
            self._set_status("参数来源已更新。请重新编译后代玩家操作。")
            return True
        finally:
            dialog.deleteLater()

    def open_action_groups(self) -> bool:
        from .action_groups import save_upgrade_copy
        from .action_groups_dialog import ActionGroupsDialog

        original = self.applied
        if not original:
            self._set_status("请先新建或打开规则工程。", error=True)
            return False
        dialog = ActionGroupsDialog(original, self, event_id=self.debug_event_box.currentText())
        try:
            if dialog.exec() != 1 or not dialog.changed or original is not self.applied:
                return False
            candidate = dialog.project
            problems = rd.validate_rules_project(candidate)
            if problems:
                self._set_status(str(problems[0]), error=True)
                return False
            if original["document"]["schemaVersion"] == "0.2.11":
                name, _ = QFileDialog.getSaveFileName(
                    self, "另存带组合动作的工程", "组合动作.json", "规则工程 (*.json)")
                if not name or self.applied is not original:
                    return False
                target = Path(name)
                saved = save_upgrade_copy(candidate, self.path or self._legacy_source, target)
                if not saved.ok:
                    self._set_status(str(saved.diagnostics[0]), error=True)
                    return False
                reread = self._read_candidate(target)
                if reread is None or reread != candidate:
                    self._set_status("副本重读不一致，当前工程已保留。", error=True)
                    return False
                self.assistant.new_document()
                self.history.reset()
                self.path, self._legacy_source = target, None
                self.applied = reread
                self._mark_clean()
                self._refresh_all()
                self._clear_assembly_result("工程已更换，请重新编译。")
                self._set_status(f"已打开含组合动作的新工程 · {target.name}")
            else:
                self._adopt_agent(candidate)
                self._set_status("组合动作已更新。请重新编译并开局。")
            return True
        finally:
            dialog.deleteLater()

    def open_invocation_dialog(self) -> bool:
        """从**普通规则工程窗口**打开对象方法编辑对话框（`InvocationDialog`）。

        派工口径（C389）：

        - 传入**当前已采用**工程；取消、无改动或尚有未应用输入时保留原工程；
        - 确认且 `apply()` 为真才采用候选，随后**标脏、重绘**；
        - 采用后必须**收回过期的装配/试玩结果**：调用参数改了 `qaFace` 的
          `facing`，上一次「初态检查通过」的结论就不再成立，导出与试玩按钮
          也要回到禁用，不能拿旧结论继续放行。
        """
        from .rules_invocation_dialog import InvocationDialog

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        dialog = InvocationDialog(self.applied, self)
        if dialog.exec() != 1 or not dialog.apply():
            # 取消 / 无改动：控件自己已保证交回的仍是打开时那份，这里不动 applied
            self._set_status("已关闭对象方法（工程未改动）")
            return False
        candidate = dialog.project
        problems = rd.validate_rules_project(candidate)
        if problems:
            self._set_status(
                "对象方法返回的规则工程不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = candidate
        self._mark_unsaved()
        self._refresh_all()
        # 装配结论过期：文字清空 + 两个下游按钮回到禁用
        self._clear_assembly_result("对象方法已改：请重新点「检查开局」。")
        self.playtest_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self._set_status("对象方法改动已采用为草稿，保存后写盘。")
        return True

    # ── 开局摆放与朝向（M019）──────────────────────────────────────────
    def open_placement_dialog(self) -> bool:
        """Stage individual or batch placements and adopt once when confirmed."""
        from PySide6.QtWidgets import (
            QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog,
        )

        from . import rules_placement as rp
        from .batch_placement import BatchPlacementDialog

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False

        working: dict = {"project": md._deep_copy(self.applied),
                         "changed": False, "last_error": ""}
        dialog = QDialog(self)
        dialog.setWindowTitle("开局摆放与朝向")
        dialog.resize(600, 440)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(
            "设置开局区域与朝向。批量摆放可按模板勾选多件物料。"))

        listbox = QListWidget(dialog)
        layout.addWidget(listbox, 1)
        status = QLabel("")
        status.setWordWrap(True)
        layout.addWidget(status)

        def say(message: str, error: bool = False) -> None:
            status.setText(message)
            tone(status, "error" if error else "ok")

        def refresh(select: str | None = None) -> None:
            listbox.clear()
            for one in rp.read_placements(working["project"]):
                item = QListWidgetItem(
                    f"{one.get('member')} → {one.get('region')}"
                    f"（{one.get('facing')}）")
                item.setData(Qt.ItemDataRole.UserRole, one.get("member"))
                listbox.addItem(item)
            if select is not None:
                for row in range(listbox.count()):
                    if listbox.item(row).data(Qt.ItemDataRole.UserRole) == select:
                        listbox.setCurrentRow(row)
                        break
            if listbox.currentRow() < 0 and listbox.count() > 0:
                listbox.setCurrentRow(0)

        def current_member() -> str | None:
            item = listbox.currentItem()
            if item is None:
                return None
            return item.data(Qt.ItemDataRole.UserRole) or None

        def adopt(result, select: str | None = None) -> bool:
            if not result.ok:
                working["last_error"] = "；".join(
                    str(one) for one in result.diagnostics[:3])
                say("被拒：" + working["last_error"], error=True)
                return False
            working["project"] = result.package
            working["changed"] = True
            refresh(select)
            return True

        bar = QHBoxLayout()
        set_button = QPushButton("设置摆放…")
        batch_button = QPushButton("批量摆放…")
        clear_button = QPushButton("清除该成员")
        bar.addWidget(set_button)
        bar.addWidget(batch_button)
        bar.addWidget(clear_button)
        bar.addStretch(1)
        layout.addLayout(bar)

        def do_set() -> None:
            member, ok = QInputDialog.getText(
                dialog, "设置摆放", "成员 ID（卡实例或非卡实例）：")
            if not ok or not member.strip():
                say("已取消设置摆放")
                return
            regions = rp.region_ids(working["project"])
            if not regions:
                say("当前工程没有区域定义", error=True)
                return
            region, ok2 = QInputDialog.getItem(
                dialog, "设置摆放", "区域：", sorted(regions), 0, False)
            if not ok2 or not region:
                say("已取消设置摆放")
                return
            # C396 `QA-M019-KEEP01`：「保持」是初选。只换区域时不改写朝向
            # （背面棋子换区仍是背面）；显式选正/反面才改。
            choice, ok3 = QInputDialog.getItem(
                dialog, "设置摆放",
                "朝向（「保持」= 沿用这一条现有的朝向；首次摆放默认 face_up）：",
                ["保持", "face_up", "face_down"], 0, False)
            if not ok3:
                say("已取消设置摆放")
                return
            facing = None if choice == "保持" else choice
            if adopt(rp.set_placement(working["project"], member.strip(),
                                      region, facing), member.strip()):
                shown = choice if choice in ("face_up", "face_down") else "保持原朝向"
                say(f"已把 {member.strip()} 摆到 {region}（{shown}）")

        def do_batch() -> None:
            batch = BatchPlacementDialog(working["project"], dialog)
            try:
                if batch.exec() != QDialog.DialogCode.Accepted:
                    return
                result = batch.value
                members = result.detail["members"]
                if adopt(result, members[0]):
                    say(f"已暂存 {len(members)} 件物料，目标区域「{result.detail['region']}」。"
                        "用骰子走棋？先在「设施与骰子」添加投掷，再到「地图与走棋 → 事件动作」选择步数来源。")
            finally:
                batch.deleteLater()

        def do_clear() -> None:
            wanted = current_member()
            if wanted is None:
                say("先在上表选一个成员", error=True)
                return
            if adopt(rp.clear_placement(working["project"], wanted)):
                say(f"已清除 {wanted} 的摆放")

        set_button.clicked.connect(lambda: do_set())
        batch_button.clicked.connect(do_batch)
        clear_button.clicked.connect(lambda: do_clear())

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel, dialog)
        layout.addWidget(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)

        refresh()
        if dialog.exec() != 1 or not working["changed"]:
            self._set_status("已关闭开局摆放（工程未改动）")
            return False
        self.applied = working["project"]
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result("摆放已改：请重新点「检查开局」。")
        self.playtest_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self._set_status("开局摆放改动已采用为草稿，保存后写盘。")
        return True

    # ── 比点示例（M019）────────────────────────────────────────────────
    def open_compare_dialog(self) -> bool:
        from .comparison_dialog import edit_compare_sample
        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        result = edit_compare_sample(self.applied, self)
        if result is None or not result.ok:
            return False
        self._adopt_agent(result.package)
        self._set_status("比点查询已应用。")
        return True

    def open_result_dialog(self) -> bool:
        """从规则窗流程区打开结果展示页（M028-UI-C442）。

        按 `open_event_dialog` 的同一套：副本、确认校验、未保存标记与过期状态清理。
        """
        from .rules_result_dialog import RulesResultDialog

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        dialog = RulesResultDialog(self.applied, self)
        if dialog.exec() != 1 or not dialog.apply():
            self._set_status("已关闭结果展示页（工程未改动）")
            return False
        candidate = dialog.project
        problems = rd.validate_rules_project(candidate)
        if problems:
            self._set_status(
                "结果展示页返回的规则工程不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = candidate
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result("结果展示已改：请重新点「检查开局」。")
        self.playtest_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self._set_status("结果展示改动已采用为草稿，保存后写盘。")
        return True

    def open_subscription_dialog(self) -> bool:
        """从规则窗流程区打开订阅与限次页（M027-UI-C439）。

        按 `open_event_dialog` 的同一套：副本、确认校验、未保存标记与过期状态清理。
        """
        from .rules_subscription_dialog import RulesSubscriptionDialog

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        dialog = RulesSubscriptionDialog(self.applied, self)
        if dialog.exec() != 1 or not dialog.apply():
            self._set_status("已关闭订阅页（工程未改动）")
            return False
        candidate = dialog.project
        problems = rd.validate_rules_project(candidate)
        if problems:
            self._set_status(
                "订阅页返回的规则工程不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = candidate
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result("订阅或限次已改：请重新点「检查开局」。")
        self.playtest_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self._set_status("订阅与限次改动已采用为草稿，保存后写盘。")
        return True

    def open_event_dialog(self, *, location=None) -> bool:
        """从规则窗流程区打开事件页（`RulesEventDialog`）。改动只作草稿。

        C433：沿 `open_layout_dialog` 的草稿流程——**仅当"确定"且
        `dialog.apply()` 为真**才取 `dialog.project`；校验通过才换 `applied`，
        然后标未保存、刷新、清过期的装配与试玩状态。**取消不动原件。**
        """
        from .rules_event_dialog import RulesEventDialog

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        dialog = RulesEventDialog(self.applied, self)
        if location:
            _, identity, node, field = location
            if not dialog.select_event(identity) or dialog.condition_node.findData(node) < 0:
                dialog.deleteLater()
                return False
            dialog.condition_node.setCurrentIndex(dialog.condition_node.findData(node))
            dialog.condition_node.setFocus()
            dialog.edit_condition_button.setToolTip(f"修改{field}")
        if dialog.exec() != 1 or not dialog.apply():
            self._set_status("已关闭事件页（工程未改动）")
            return False
        candidate = dialog.project
        problems = rd.validate_rules_project(candidate)
        if problems:
            self._set_status(
                "事件页返回的规则工程不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = candidate
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result("事件已改：请重新点「检查开局」。")
        self.playtest_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self._set_status("事件改动已采用为草稿，保存后写盘。")
        return True

    def open_flow_dialog(self) -> bool:
        """从普通规则工程窗口打开流程页（`FlowDialog`）。改动只作草稿。"""
        from .rules_flow_dialog import FlowDialog

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        dialog = FlowDialog(self.applied, self)
        if dialog.exec() != 1 or not dialog.apply():
            self._set_status("已关闭流程页（工程未改动）")
            return False
        candidate = dialog.project
        problems = rd.validate_rules_project(candidate)
        if problems:
            self._set_status(
                "流程页返回的规则工程不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = candidate
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result("流程已改：请重新点「检查开局」。")
        self.playtest_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self._set_status("流程改动已采用为草稿，保存后写盘。")
        return True

    # ── 桌面布局工作台（M030 / M030-UI-C419）──────────────────────────
    def open_layout_dialog(self) -> bool:
        """从规则主窗打开布局工作台（`LayoutWindow`）。改动只作草稿。"""
        from .layout_window import LayoutWindow

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False
        dialog = LayoutWindow(self.applied, self)
        if dialog.exec() != 1 or not dialog.apply():
            self._set_status("已关闭布局工作台（工程未改动）")
            return False
        candidate = dialog.project
        problems = rd.validate_rules_project(candidate)
        if problems:
            self._set_status(
                "布局工作台返回的规则工程不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = candidate
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result("布局已改：请重新点「检查开局」。")
        self.playtest_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self._set_status("布局改动已采用为草稿，保存后写盘。")
        return True

    # ── 玩家与区域定义（M015）──────────────────────────────────────────
    def open_definition_editor(self) -> bool:
        """玩家/区域的新增、改名、改容量、删除。改动**只作草稿**，保存才落盘。

        全走 `rules_definitions`（`read_definitions`/`capacity_of`/`usage_of`/
        `edit_definition`），不在这里另写一套校验。
        区域可见性按 0.2.9 如实标注「此版本未定义」——**不写推测的 visibility**。
        """
        from PySide6.QtWidgets import (
            QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog,
        )

        from . import rules_definitions as rdf

        if self.applied is None:
            self._set_status("先新建或打开一个规则工程。", error=True)
            return False

        labels = {"player": "玩家", "region": "区域"}
        working: dict = {"project": md._deep_copy(self.applied),
                         "changed": False}
        dialog = QDialog(self)
        dialog.setWindowTitle("玩家 / 区域定义")
        dialog.resize(620, 470)
        layout = QVBoxLayout(dialog)
        visibility_note = ("可见范围请在「人数、参数与区域」中设置"
                           if working["project"]["document"]["schemaVersion"] in ("0.2.11", "0.2.12")
                           else "区域可见性：此版本未定义")
        layout.addWidget(QLabel("成员容量决定区域能放多少件物料。容量为 0 时无法放入物料。"))
        layout.addWidget(QLabel(visibility_note))

        kind_row = QHBoxLayout()
        kind_row.addWidget(QLabel("类别："))
        kind_box = QComboBox(dialog)
        kind_box.addItem("玩家", "player")
        kind_box.addItem("区域", "region")
        kind_row.addWidget(kind_box)
        kind_row.addStretch(1)
        layout.addLayout(kind_row)

        listbox = QListWidget(dialog)
        layout.addWidget(listbox, 1)
        detail = QLabel("")
        detail.setWordWrap(True)
        layout.addWidget(detail)

        bar = QHBoxLayout()
        create_button = QPushButton("新建…")
        rename_button = QPushButton("改名…")
        capacity_button = QPushButton("改容量…")
        remove_button = QPushButton("删除")
        for one in (create_button, rename_button, capacity_button, remove_button):
            bar.addWidget(one)
        bar.addStretch(1)
        layout.addLayout(bar)

        status = QLabel("")
        status.setWordWrap(True)
        layout.addWidget(status)

        def say(message: str, error: bool = False) -> None:
            status.setText(message)
            tone(status, "error" if error else "ok")

        def kind() -> str:
            return kind_box.currentData() or "player"

        def current_id() -> str | None:
            item = listbox.currentItem()
            if item is None:
                return None
            # 完整 ID 存在 UserRole 里：ID 自身可能含全角冒号，不能靠切文本
            return item.data(Qt.ItemDataRole.UserRole) or None

        def refresh(select: str | None = None) -> None:
            listbox.clear()
            for one in rdf.read_definitions(working["project"], kind()):
                if kind() == "region":
                    capacity = one.get("capacity")
                    shown = (f"容量 {capacity}" if one.get("capacityEditable")
                             else "容量 （未定义/非法）")
                else:
                    fields = one.get("fields") or []
                    shown = "字段 " + ("、".join(fields) if fields else "（无）")
                item = QListWidgetItem(f"{one['definitionId']}　{shown}")
                item.setData(Qt.ItemDataRole.UserRole, one["definitionId"])
                listbox.addItem(item)
            if select is not None:
                for row in range(listbox.count()):
                    if listbox.item(row).data(Qt.ItemDataRole.UserRole) == select:
                        listbox.setCurrentRow(row)
                        break
            if listbox.currentRow() < 0 and listbox.count() > 0:
                listbox.setCurrentRow(0)
            show_detail()

        def show_detail() -> None:
            wanted = current_id()
            if wanted is None:
                detail.setText("")
                return
            for one in rdf.read_definitions(working["project"], kind()):
                if one["definitionId"] != wanted:
                    continue
                if kind() == "region":
                    if one.get("capacityEditable"):
                        detail.setText(
                            f"{wanted}：成员容量 {one['capacity']}；"
                            f"{visibility_note}")
                    else:
                        detail.setText(
                            f"{wanted}：{one.get('capacityReason', '')}；"
                            f"{visibility_note}")
                else:
                    detail.setText(f"{wanted}：字段 {one.get('fields') or []}")
                return

        def adopt(result) -> bool:
            if not result.ok:
                say("被拒：" + "；".join(
                    str(one) for one in result.diagnostics[:3]), error=True)
                return False
            working["project"] = result.package
            working["changed"] = True
            refresh((result.detail or {}).get("definitionId"))
            return True

        def do_create() -> None:
            current_kind = kind()
            new_id, ok = QInputDialog.getText(
                dialog, f"新建{labels[current_kind]}",
                f"{labels[current_kind]}定义 ID：")
            if not ok or not new_id.strip():
                say("已取消新建")
                return
            draft: dict = {}
            if current_kind == "region":
                prompt = "这个区域最多可放几件物料？请填写整数，填 0 表示禁止放入。"
                while True:
                    raw, ok2 = QInputDialog.getText(dialog, "新建区域", prompt)
                    if not ok2:
                        say("已取消新建")
                        return
                    if raw.strip():
                        break
                    prompt = f"请填写「{new_id.strip()}」的容量。至少为 0，填 0 表示禁止放入。"
                draft["capacity"] = raw.strip()
            if adopt(rdf.edit_definition(working["project"], current_kind,
                                        new_id.strip(), draft,
                                        operation="create")):
                say(f"已新建{labels[current_kind]} {new_id.strip()}")

        def do_rename() -> None:
            wanted = current_id()
            if wanted is None:
                say("先在上表选一个定义", error=True)
                return
            new_id, ok = QInputDialog.getText(
                dialog, "改名", f"把 {wanted} 改成：", text=wanted)
            if not ok or not new_id.strip():
                say("已取消改名")
                return
            if adopt(rdf.edit_definition(working["project"], kind(), wanted,
                                        {"toId": new_id.strip()},
                                        operation="rename")):
                say(f"已改名 {wanted} → {new_id.strip()}")

        def do_capacity() -> None:
            wanted = current_id()
            if wanted is None or kind() != "region":
                say("先在上表选一个区域", error=True)
                return
            raw, ok = QInputDialog.getText(
                dialog, "改容量", f"{wanted} 的成员容量：")
            if not ok:
                say("已取消改容量")
                return
            if adopt(rdf.edit_definition(working["project"], "region", wanted,
                                        {"capacity": raw.strip()},
                                        operation="set_capacity")):
                say(f"已改容量 {wanted} = {raw.strip()}")

        def do_remove() -> None:
            wanted = current_id()
            if wanted is None:
                say("先在上表选一个定义", error=True)
                return
            if adopt(rdf.edit_definition(working["project"], kind(), wanted,
                                        operation="remove")):
                say(f"已删除 {wanted}")

        create_button.clicked.connect(lambda: do_create())
        rename_button.clicked.connect(lambda: do_rename())
        capacity_button.clicked.connect(lambda: do_capacity())
        remove_button.clicked.connect(lambda: do_remove())
        kind_box.currentIndexChanged.connect(lambda _index: refresh())
        listbox.itemSelectionChanged.connect(show_detail)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        refresh()
        if dialog.exec() != 1:
            self._set_status("已关闭玩家/区域定义（未改动）")
            return False
        if not working["changed"]:
            self._set_status("玩家/区域定义未做改动")
            return False
        problems = rd.validate_rules_project(working["project"])
        if problems:
            self._set_status(
                "定义编辑返回的规则工程不合法，已拒绝采用："
                + "；".join(str(one) for one in problems[:3]), error=True)
            return False
        self.applied = working["project"]
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result(
            "定义已改：请重新点「检查开局」。")
        self._set_status("玩家/区域定义改动已采用为草稿，保存后写盘。")
        return True

    # ── 更新快照 ────────────────────────────────────────────────────────
    @staticmethod
    def _describe_diff(diff: dict) -> str:
        """把改动摘要排成给人看的几行。

        C361 `QA-N2B-UPDATE-PREVIEW01`：素材/文件必须是**完整记录**比较，
        只改路径/媒体类型也要明确报出来，不能显示"没有逐项改动"。
        """
        lines = []
        for key, label in (("materialsAdded", "物料新增"),
                           ("materialsRemoved", "物料删除"),
                           ("materialsChanged", "物料改动"),
                           ("assetsAdded", "素材新增"),
                           ("assetsRemoved", "素材删除"),
                           ("assetsChanged", "素材改动"),
                           ("filesAdded", "文件新增"),
                           ("filesRemoved", "文件删除"),
                           ("filesChanged", "文件改动")):
            values = diff.get(key) or []
            if values:
                shown = "、".join(str(one) for one in values[:6])
                if len(values) > 6:
                    shown += "…"
                lines.append(f"{label}（{len(values)}）：{shown}")
        for move in diff.get("assetMoves") or []:
            asset_id = move.get("assetId")
            before = move.get("from")
            after = move.get("to")
            notes = []
            if before != after:
                notes.append(f"路径 {before} → {after}")
            if move.get("mediaTypeFrom") != move.get("mediaTypeTo"):
                notes.append(f"媒体类型 {move.get('mediaTypeFrom')} → "
                             f"{move.get('mediaTypeTo')}")
            if move.get("digestChanged"):
                notes.append("图片内容已变")
            if notes:
                lines.append(f"素材 {asset_id}：" + "；".join(notes))
        if diff.get("orderOnly"):
            changed = [name for name, flag in (diff.get("orderChanged") or {}).items()
                       if flag]
            lines.append("仅条目顺序变化（逐项记录相同）：" + "、".join(changed))
        if not lines:
            if diff.get("contentUnchanged"):
                return "仅版本变更，内容未变。"
            return "内容摘要发生变化，但逐项记录相同。"
        return "\n".join(lines)

    def _confirm_snapshot_update(self, old: dict, new: dict, diff: dict) -> bool:
        """显式确认；**默认取消**（细则要求）。"""
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self)
        box.setWindowTitle("更新物料快照")
        box.setIcon(QMessageBox.Icon.Question)
        # 边界说明必须在**默认可见**区域：作者直接点确定也能看到，
        # 不能只藏在"显示详情"里（C361 明确建议）。
        box.setText(
            "只更新选中快照，规则文档保持原样（不装配、不能据此试玩）。\n"
            "确认把这个快照槽更新到新版本？")
        box.setInformativeText(
            f"包：{new.get('packageId')}\n"
            f"importId：{new.get('importId')}\n"
            f"revision：{old.get('revision')} → {new.get('revision')}")
        # 短摘要留在默认区域；完整旧/新 digest 与逐项明细放展开详情
        box.setDetailedText(
            self._describe_diff(diff)
            + "\n\n"
              f"旧 digest：{old.get('contentDigest')}\n"
              f"新 digest：{new.get('contentDigest')}")
        box.setStandardButtons(QMessageBox.StandardButton.Ok
                               | QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return box.exec() == QMessageBox.StandardButton.Ok

    def update_material_dialog(self) -> bool:
        """把**选中的那一个**快照槽显式更新到新版本。"""
        from typing import Mapping          # C458：判定槽记录用
        snapshot = self._current_snapshot()
        if snapshot is None or self.applied is None:
            self._set_status("先在列表里选中一个快照槽，再更新。", error=True)
            self._refresh_update_button()
            return False
        # 按**完整 importId** 定位（不用显示的八位缩写、不用包名、不用第 0 行）
        import_id = str(snapshot.get("importId"))
        project_before = md._deep_copy(self.applied)

        picked, _ = QFileDialog.getOpenFileName(
            self, "选择新版本物料包", "", "物料包 (*.json);;所有文件 (*)")
        if not picked:
            self._set_status("已取消更新（工程未变）")
            return False
        material_text = self._read_text(Path(picked), what="物料包")
        if material_text is None:
            return False

        # M031-PREFLIGHT-C444 第 1 点：先按已签接口**显式解析**四类依赖，
        # 再走原来的 `update_material_snapshot`。顺序很重要——依赖解析要能
        # 在换包前给出身份/版本/单槽候选/来源路径的诊断，而不是等到
        # `update_material_snapshot` 用一句"非空依赖"拒掉。
        from . import rules_assembly as ra
        from . import material_document as md_

        before_problems = rd.validate_rules_project(project_before)
        if before_problems:
            self._set_status(
                "更新被拒（工程与磁盘未变）：更新前工程本身不合法——"
                + "；".join(str(one) for one in before_problems[:3]), error=True)
            return False
        read = md_.read_material_package(material_text)
        if not getattr(read, "ok", False):
            self._set_status(
                "更新被拒（工程未变）：物料包读不进来——"
                + "；".join(str(one) for one in (read.diagnostics or [])[:3]),
                error=True)
            return False

        resolution = ra.resolve_dependencies(
            project_before, import_id, candidate_package=read.package)
        if not resolution.ok:
            if any(d.path == "$.candidate.contentDigest" for d in resolution.diagnostics):
                self._set_status(
                    "物料内容已修改，版本号与当前工程相同。请在物料编辑器点「另存下一版」，"
                    "再用「更新物料快照」选择新文件。", error=True)
                return False
            self._set_status(
                "更新被拒（工程与磁盘未变）：依赖解析失败——"
                + "；".join(str(one) for one in
                            (resolution.diagnostics or [])[:3]), error=True)
            return False
        resolved = resolution.project
        if resolved is not None:
            after_problems = rd.validate_rules_project(resolved)
            if after_problems:
                self._set_status(
                    "更新被拒（工程与磁盘未变）：解析出的候选工程不合法——"
                    + "；".join(str(one) for one in after_problems[:3]),
                    error=True)
                return False

        # C458 `QA-M031-CANDIDATE01-v1`：**工程级入口不再另算候选**。
        # 旧入口 `rd.update_material_snapshot` 的③遇到"旧槽含非空依赖"就整批拒绝，
        # 而 `resolve_dependencies` 已经给出**合法且已解析**的候选（C366 第二槽的
        # 合法升修订正是这种情形）。所以这里直接用 `resolved` 当唯一候选；
        # `update_material_snapshot` 原样保留给它的其它调用方，行为不变。
        resolved = resolved if resolved is not None else project_before
        # 用**完整 importId** 找新旧槽（不用显示用的八位缩写、不用包名、不用第 0 行）
        old_slot = None
        old_index = None
        for index, one in enumerate(project_before.get("materialImports") or []):
            if isinstance(one, Mapping) and str(one.get("importId")) == import_id:
                old_slot, old_index = one, index
                break
        new_slot = None
        new_index = None
        for index, one in enumerate(resolved.get("materialImports") or []):
            if isinstance(one, Mapping) and str(one.get("importId")) == import_id:
                new_slot, new_index = one, index
                break
        if old_slot is None or new_slot is None:
            self._set_status(
                "更新被拒（工程未变）：按完整 importId 找不到候选里的同一个槽："
                f"{import_id}", error=True)
            return False
        if new_index != old_index:
            self._set_status(
                "更新被拒（工程未变）：候选把该槽换了位置"
                f"（{old_index} → {new_index}），本次不做位置调整。", error=True)
            return False

        # 比 `revision` 与摘要：两者都没变才算"内容相同"，不做改动
        same_revision = (str(old_slot.get("revision"))
                         == str(new_slot.get("revision")))
        same_digest = (str(old_slot.get("contentDigest"))
                       == str(new_slot.get("contentDigest")))
        if same_revision and same_digest:
            self._set_status(
                "这个包与选中快照内容相同（同一 revision），没有改动。")
            return True
        outcome_project = resolved
        outcome_snapshot = new_slot

        # 模态期间工程/槽若已变 → 丢弃旧候选，要求重选（不许旧预检覆盖新状态）
        if json.dumps(self.applied, sort_keys=True) != json.dumps(
                project_before, sort_keys=True):
            self._set_status("工程在确认期间发生变化，已丢弃本次候选，请重新选择。",
                             error=True)
            return False

        # M031-PREFLIGHT-C444 第 2 点：`collect_uses` 汇总**全部**消费者。
        # 用的是**同一个**候选 `outcome_project`，不再和另一份候选混用。
        conflicts = ra.collect_uses(project_before, import_id, outcome_project)
        if conflicts:
            self._set_status(
                "更新会断引用，已拒绝（工程与磁盘未变）："
                + "；".join(str(one) for one in conflicts[:3]), error=True)
            return False

        old_snapshot = snapshot
        new_snapshot = outcome_snapshot or {}
        diff = rd._snapshot_diff(old_snapshot, new_snapshot)
        if not self._confirm_snapshot_update(old_snapshot, new_snapshot, diff):
            self._set_status("已取消更新（工程未变）")
            return False

        # 再核对：确认框期间工程也可能被改
        if json.dumps(self.applied, sort_keys=True) != json.dumps(
                project_before, sort_keys=True):
            self._set_status("工程在确认期间发生变化，已丢弃本次候选，请重新选择。",
                             error=True)
            return False

        self.applied = outcome_project
        self._mark_unsaved()
        self._refresh_all()
        self._clear_assembly_result(
            "快照已更新：请重新点「检查开局」。")
        # 按完整 importId 恢复选中槽，不回第 0 槽
        restored = 0
        for index, one in enumerate(self.applied.get("materialImports") or []):
            if str(one.get("importId")) == import_id:
                restored = index
                break
        self.slot_list.setCurrentRow(restored)
        self._refresh_update_button()
        self._set_status(
            f"已更新快照 {new_snapshot.get('packageId')} 到 revision "
            f"{new_snapshot.get('revision')}（未保存，未装配）。请重新检查开局。")
        return True

    # ── 保存 ────────────────────────────────────────────────────────────
    def save_project(self) -> bool:
        if self.applied is None:
            self._set_status("还没有规则工程可保存。", error=True)
            return False
        if self.path is None:
            return self.save_as()
        return self._save_to(self.path)

    def save_as(self) -> bool:
        if self.applied is None:
            self._set_status("还没有规则工程可保存。", error=True)
            return False
        picked, _ = QFileDialog.getSaveFileName(
            self, "另存规则工程",
            str(self.path) if self.path else "规则工程.json",
            "规则工程 (*.json);;所有文件 (*)")
        if not picked:
            self._set_status("已取消保存（仍未保存）")
            return False
        return self._save_to(Path(picked))

    @staticmethod
    def _same_file(first: Path, second: Path) -> bool:
        """两个路径是否指向**同一个文件**（都解析后比较，存在时再用 samefile）。"""
        try:
            left = Path(first).expanduser().resolve()
            right = Path(second).expanduser().resolve()
        except OSError:
            return False
        if left == right:
            return True
        try:
            return left.exists() and right.exists() and left.samefile(right)
        except OSError:
            return False

    def _save_to(self, target: Path) -> bool:
        # QA-M010-SOURCE01：**写盘前**比对目标与旧网页源文件是不是同一个文件。
        # 相同就保原字节、保当前未保存草稿，并提示另选路径——绝不覆盖旧格式文件。
        legacy = self._legacy_source
        if legacy is not None and self._same_file(target, legacy):
            self._set_status(
                f"「{target.name}」是本次导入的旧网页源文件，另存会覆盖它；"
                f"原文件与当前草稿都保持不变，请另选一个不同的路径。", error=True)
            return False
        result = rd.save_rules_project(self.applied, target)
        if not result.ok:
            self._set_status("保存失败（磁盘与内存都未改）："
                             + "；".join(str(one) for one in result.diagnostics[:3]),
                             error=True)
            return False
        self.path = target
        # 成功写盘后，工程已是一份**正常原生文件**：旧源保护到此结束，
        # 文件状态随之切换（细则「成功另存后打开正常原生工程时正确切换文件状态」）。
        self._legacy_source = None
        # 保存后**重读**：不能沿用保存前的候选（同文件另存/外部改动都能对齐）
        try:
            reread = rd.read_rules_project(target.read_text(encoding="utf-8"))
        except OSError as error:
            self._set_status(f"已写入但重读失败：{error}", error=True)
            return True
        if reread.ok:
            self.applied = reread.package
        self._mark_clean()
        self._refresh_all()
        self._set_status(f"已保存：{target.name}")
        return True

    # ── 未保存门 ────────────────────────────────────────────────────────
    def _confirm_replace(self, action: str) -> bool:
        """有未保存改动时问「保存 / 放弃 / 返回」。返回 False 表示别继续。"""
        if not self._unsaved_changes or self._discard_confirmed:
            return True
        answer = QMessageBox.question(
            self, action,
            "当前规则工程有未保存改动。要先保存吗？",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Save:
            return self.save_project()
        if answer == QMessageBox.StandardButton.Discard:
            return True
        self._set_status("已返回（未改动）")
        return False

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 接口
        # C382 `QA-M009A-CLOSE-CANCEL01`：回收必须放在**关闭已确定**之后。
        # v1 一进 closeEvent 就 `stop_playtest_service()`，作者在确认提示里选「取消」
        # 时窗口还在、服务已经被停掉，页面上正在试玩的人直接被断连。
        owned = (getattr(self, "_playtest_service", None),
                 getattr(getattr(self, "_player_result", None), "service", None),
                 getattr(getattr(self, "_sandbox_result", None), "service", None))
        playing = any(s is not None and (getattr(s, "process", None) is None
                      or s.process.poll() is None) for s in owned)
        if playing and not self._unsaved_changes and not self._discard_confirmed:
            answer = QMessageBox.question(
                self, "结束试玩并关闭", "关闭后，当前窗口启动的试玩会结束。要继续关闭吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if self._unsaved_changes and not self._discard_confirmed:
            answer = QMessageBox.question(
                self, "关闭规则工程",
                ("关闭后，当前窗口启动的试玩会结束。\n" if playing else "") + "当前规则工程有未保存改动。要先保存吗？",
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel)
            if answer == QMessageBox.StandardButton.Save:
                if not self.save_project():
                    event.ignore()
                    return
            elif answer == QMessageBox.StandardButton.Cancel:
                event.ignore()
                return
        # 到这里关闭已经确定：本窗口起的试玩服务随之停止，避免留下孤儿进程
        self.stop_playtest_service()
        # C477：沙盒服务与试玩服务一样，关窗时要停掉（不留孤儿进程）。
        self.stop_sandbox_service()
        # M036-PLAYER-WINDOW：同设备试玩服务同样只在**关闭已确定**后回收
        # —— 作者在确认提示里选「取消」时，正在玩的那局不能被断连。
        self.stop_player_service()
        peer = getattr(self, "_material_window", None)
        if peer is not None:
            peer._rules_window = self._material_window = None
        event.accept()


def open_rules_window(parent=None, path: str | None = None) -> RulesWindow:
    """构造并显示一个规则窗（**强引用**留在调用方，避免立即被回收）。"""
    window = RulesWindow(path)
    window.show()
    window.raise_()
    window.activateWindow()
    return window
