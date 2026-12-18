"""Shared directory of editor destinations and the parts awaiting implementation.

A destination opens the existing editor through its normal guards. Reserved
actions carry their schedule row and have no document or runtime handler.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QListWidget, QPushButton,
    QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)
from .card_ui import label, style_dialog
from .rule_sections import SECTIONS as RULE_SECTIONS
from .rules_workspace import current_score_parameter, show_current_parameter

# Each group links to a real workspace. Each pending item names the *remaining*
# operation, not an entire module which may already have an editor.
MATERIAL_CATEGORIES = {
    "地图": "map", "棋子": "pawn", "旗帜与设施": "site_piece",
    "状态标记": "marker", "资源": "resource", "骰子": "die",
}
SECTIONS = (
    ("工程与文件", ("工程与版本", "物料包", "物料快照", "更多规则示例", "升级规则版本", "新建空白工程", "撤销上一步", "重做上一步", "编译当前工程"), (
        ("E01b", "恢复自动保存的草稿"), ("E01b", "只保存选定内容"),
    )),
    ("卡牌与素材", ("卡牌属性", "牌面设计", "批量制牌", "总览与复制", "素材库", "其他物料与设置"), (
        ("E05a", "自动计算属性"), ("E05a", "通用属性重置时机"),
        
    )),
    ("地图与其他物料", (*MATERIAL_CATEGORIES, "授予与消耗标记", "标记与到期", "试用物料", "设施与骰子", "等级与投掷", "地图与走棋", "轮流掷骰选棋", "落点碰撞", "终点与排名", "查看与续步", "余额与库存", "资源明细", "玩家账户", "区域归属与收益", "交易与清偿", "固定路线与分支", "到达时修改属性", "规则编辑", "其他物料与设置"), (
    )),
    ("开局与布局", ("规则编辑", "批量创建玩家席位", "玩家席位与归属", "分配身份与技能", "人数限制、参数与区域", "附着与计容", "开局流程与第一步", "玩家可见范围", "物料快照", "布局"), (
        ("M039", "状态数据定义"), ("M039", "定义字段管理"),
    )),
    ("条件与牌型", ("查询与条件", "出牌条件", "集合与批量操作", "批量记录", "摸牌与弃牌", "事件", "规则编辑", "判定试算", "牌型与大小", "试算牌型"), (
        ("M021", "管理查询读取声明"), ("M021", "调整出口顺序"),
    )),
    ("流程与事件", ("游戏流程", "轮流行动", "阶段顺序与投票", "出牌顺序", "叫分与分队", "事件", "结算顺序", "对象动作", "触发与次数限制", "组合与专属动作", "动作参数来源", "属性与变更", "属性与记录", "计时与寄存", "时钟与寄存明细", "多人提交", "模拟玩家选择", "中途响应", "处理响应", "候选与裁决"), (
        ("M026", "修改已复制条件的来源"), 
    )),
    ("计分与结束", ("终点与排名", "统计投票", "每轮积分", "积分与排名", "终局规则", "处理终局", "胜者与队伍计分", "计分项与资格", "计分公式与输出", "阵营胜负", "查看和牌", "抽牌与计分", "逐轮试玩", "结果展示", "规则编辑"), (
    )),
    ("手牌与牌组", ("抽牌与跳过", "牌组比较与倍率", "过牌与清桌", "手牌与判定来源", "手牌分组", "牌型与大小", "摸牌与弃牌"), ()),
    ("调试与试玩", ("检查与导出", "运行调试", "事件调试", "模拟席位", "试玩", "保存对局", "恢复对局", "代玩家操作", "当前流程与输入", "玩家视角"), (
        ("P01–P03", "导入游戏包创建正式对局"), ("P04–P05", "玩家桌面与行动"),
        ("P06–P07", "席位交接与秘密选择"), ("P08", "恢复正式对局"),
        ("P09", "查看终局成绩"), ("P11", "启动独立玩家服务"),
    )),
    ("创作助手", ("助手", "翻面预览", "本机助手"), (
        ("AA04", "连接在线模型"), ("AA05", "按报错自动修订"),
        ("AA06", "从空白制作完整游戏"),
    )),
)

MATERIAL_TABS = ("卡牌属性", "牌面设计", "其他物料与设置")
MATERIAL_ACTIONS = {"批量制牌": "open_card_table", "总览与复制": "open_card_gallery",
                    "素材库": "open_asset_library"}
RULE_ACTIONS = {title: route for route, (title, _, _) in RULE_SECTIONS.items()}
RULE_ACTIONS.update({"结算顺序": "result_order_editor", "统计投票": "vote_result_editor", "终局规则": "end_editor", "每轮积分": "round_score_editor", "集合与批量操作": "pipeline_editor", "摸牌与弃牌": "wall_editor", "玩家可见范围": "observer_editor", "中途响应": "response_editor", "授予与消耗标记": "marker_editor", "多人提交": "input_editor", "布局": "layout", "查询与条件": "query", "游戏流程": "flow",
                "事件": "event", "对象动作": "invocation", "触发与次数限制": "subscription",
                "结果展示": "result", "翻面预览": "author",
                "牌型与大小": "pattern_editor", "组合与专属动作": "action_groups",
                "动作参数来源": "argument_sources", "属性与变更": "host_editor",
                "计时与寄存": "lifecycle_editor", "设施与骰子": "facility_editor", "地图与走棋": "movement_editor", "余额与库存": "resource_editor"})
DEBUG_ACTIONS = {"查看和牌": "hand_score_inspector", "处理终局": "end_inspector", "积分与排名": "round_score_inspector", "批量记录": "batch_inspector", "模拟席位": "observer_inspector", "处理响应": "response_inspector", "标记与到期": "marker_inspector", "模拟玩家选择": "input_inspector", "事件调试": "event_debug", "保存对局": "save_match", "恢复对局": "resume_match", "代玩家操作": "play_action",
                 "当前流程与输入": "live_flow", "玩家视角": "observe", "试算牌型": "pattern_inspector",
                 "判定试算": "query_inspector", "属性与记录": "host_inspector",
                 "时钟与寄存明细": "lifecycle_inspector", "等级与投掷": "facility_inspector", "查看与续步": "movement_inspector", "资源明细": "resource_inspector"}


class FeatureDirectory(QDialog):
    def __init__(self, host):
        super().__init__(host)
        self.setWindowTitle("功能导航")
        self.destination = None
        self.resize(760, 565)
        outer = QVBoxLayout(self)
        body = QHBoxLayout()
        outer.addLayout(body, 1)
        self.categories = QListWidget()
        self.categories.setObjectName("templates")
        self.categories.setFixedWidth(166)
        body.addWidget(self.categories)
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        rules_host = host if hasattr(host, "navigation") else getattr(host, "_rules_window", None)
        current_score = current_score_parameter(getattr(rules_host, "applied", None))
        for title, routes, pending in SECTIONS:
            self.categories.addItem(title)
            page = QWidget()
            column = QVBoxLayout(page)
            column.setContentsMargins(8, 2, 8, 6)
            column.addWidget(label(title, "title"))
            if title == "计分与结束":
                if current_score:
                    column.addWidget(label("本工程计分", "muted"))
                    button = QPushButton()
                    button.setAutoDefault(False)
                    show_current_parameter(button, current_score)
                    target = ("current-rule", current_score["id"])
                    button.clicked.connect(lambda checked=False, route=target: self._select(route))
                    column.addWidget(button)
                else:
                    column.addWidget(label("当前工程没有可直接修改的计分数值。", "muted"))
            grid = QGridLayout()
            column.addLayout(grid)
            for i, route in enumerate(routes):
                button = QPushButton(route)
                button.setAutoDefault(False)
                button.clicked.connect(lambda checked=False, target=route: self._select(target))
                grid.addWidget(button, i // 2, i % 2)
            column.addSpacing(12)
            column.addWidget(label("开发中", "muted"))
            future = QGridLayout()
            column.addLayout(future)
            for i, (task, name) in enumerate(pending):
                button = QPushButton(name)
                button.setEnabled(False)
                button.setProperty("schedule", task)
                button.setToolTip(f"{name} · 开发中 · {task}")
                future.addWidget(button, i // 2, i % 2)
            column.addStretch()
            scroll = QScrollArea()
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            self.pages.addWidget(scroll)
        self.categories.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.categories.setCurrentRow(3 if hasattr(host, "navigation") else 1)
        close = QPushButton("返回编辑器")
        close.clicked.connect(self.reject)
        outer.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        style_dialog(self, "功能导航")
        self.categories.setFocus()

    def _select(self, title):
        self.destination = title
        self.accept()


def activate(window):
    if window.isMinimized():
        window.showNormal()
    window.show()
    window.raise_()
    window.activateWindow()


def show_directory(host):
    dialog = FeatureDirectory(host)
    if dialog.exec():
        go_to(host, dialog.destination)
    dialog.deleteLater()


def go_to(host, title):
    title = {
        "席位与归属": "玩家席位与归属",
        "人数、参数与区域": "人数限制、参数与区域",
        "开局步骤与行动者": "开局流程与第一步",
        "提交与锁定": "模拟玩家选择",
    }.get(title, title)
    if title == "试用物料":
        if hasattr(host, "navigation"):
            host.navigation["物料快照"].click()
            if host.trial_button.isEnabled():
                host.trial_button.click()
            else:
                host._set_status("请先导入一个物料包，再试用所选快照。")
        else:
            host.open_material_trial()
        return
    if title == "助手":
        host.surface.button.setChecked(True)
        return
    rules = hasattr(host, "navigation")
    if title in MATERIAL_CATEGORIES or title in MATERIAL_TABS or title in MATERIAL_ACTIONS or title == "物料包":
        w = host.open_material_window() if rules else host
        if title == "物料包":
            activate(w)
        elif title in MATERIAL_CATEGORIES:
            def select_kind():
                index = w.categories.findData(MATERIAL_CATEGORIES[title])
                if index == w.categories.currentIndex():
                    # Returning to the same category should also reveal the selected item.
                    w.find_card.clear()
                    w.sections.setCurrentIndex(0)
                elif index >= 0:
                    w.categories.setCurrentIndex(index)
            w._open_in_package(select_kind)
        elif title in MATERIAL_ACTIONS:
            w._open_in_package(getattr(w, MATERIAL_ACTIONS[title]))
        else:
            def select_tab():
                if title == "卡牌属性":
                    w.categories.setCurrentIndex(w.categories.findData("card"))
                if title == "卡牌属性" and w.categories.currentData() != "card":
                    return
                w.sections.setCurrentIndex(MATERIAL_TABS.index(title))
            w._open_in_package(select_tab)
        return
    if rules:
        w = host
    else:
        host.open_rules_window()
        w = host._rules_window
    if isinstance(title, tuple) and title[0] == "current-rule":
        w.navigation["规则编辑"].click()
        button = w.current_rule_buttons.get(title[1])
        if button is not None:
            button.click()
        else:
            w._set_status("当前工程的计分设置已变化，请重新打开功能导航。")
        return
    quick = {"更多规则示例":"sample_list", "升级规则版本":"upgrade_rules", "新建空白工程":"blank", "撤销上一步":"undo", "重做上一步":"redo",
             "批量创建玩家席位": "batch_seats", "玩家席位与归属": "table_setup",
             "人数限制、参数与区域": "match_options", "附着与计容": "attachment",
             "开局流程与第一步": "flow_start", "抽牌与计分": "round", "逐轮试玩": "match"}
    if title in DEBUG_ACTIONS:
        w.navigation["运行调试"].click()
        getattr(w, DEBUG_ACTIONS[title] + "_button").click()
        return
    if title == "候选与裁决":
        w.navigation["运行调试"].click()
        panel = w._debug_control.checkpoint_panel
        w.scroll_area.ensureWidgetVisible(panel)
        if not w._debug_session:
            w._set_status("请先编译并开局，再冻结和裁决候选事件。")
        return
    if title == "编译当前工程":
        w.navigation["运行调试"].click()
        w.compile_current_button.click()
        return
    if title in quick:
        w.navigation["规则编辑"].click()
        button = getattr(w, quick[title] + "_button")
        if button.isEnabled():
            button.click()
        else:
            w._set_status("当前没有可" + title[:2] + "的修改。")
        return
    if title == "本机助手":
        w.open_author_agent()
        return
    if title in RULE_ACTIONS:
        w.navigation["规则编辑"].click()
        if w.applied is None:
            w._set_status(f"要编辑「{title}」，请先新建空白工程或打开已有工程。")
            w.blank_button.setFocus()
            return
        getattr(w, RULE_ACTIONS[title] + "_button").click()
    else:
        w.navigation[title].click()
