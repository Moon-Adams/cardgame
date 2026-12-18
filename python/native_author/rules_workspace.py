"""Task pages for the native rule editor. Actions remain owned by RulesWindow."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QPushButton, QScrollArea,
    QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)
from .card_ui import label
from .turn_policy_rules import parameters


_SCORE_ORDER = ("targetScore", "target", "initialPoints", "cap", "springFactor", "counterSpringFactor", "deposit")


def _block(title, hint, *actions, priority_action=None):
    frame = QFrame()
    frame.setObjectName("block")
    grid = QGridLayout(frame)
    grid.setContentsMargins(18, 14, 18, 16)
    grid.setHorizontalSpacing(10)
    grid.setVerticalSpacing(9)
    grid.addWidget(label(title, "section"), 0, 0, 1, 2)
    if hint:
        grid.addWidget(label(hint, "muted"), 1, 0, 1, 2)
    first_row = 2
    if priority_action is not None:
        grid.addWidget(priority_action, first_row, 0, 1, 2)
        first_row += 1
    for index, button in enumerate(actions):
        span = 2 if len(actions) % 2 and index == len(actions) - 1 else 1
        grid.addWidget(button, first_row + index // 2, index % 2, 1, span)
    grid.setColumnStretch(0, 1)
    grid.setColumnStretch(1, 1)
    grid.setRowStretch(grid.rowCount(), 1)
    return frame


def _open_current_parameter(window, parameter_id):
    from .turn_policy_dialog import show_turn_policy_editor

    return show_turn_policy_editor(window, parameter_id=parameter_id)


def show_current_parameter(button, entry):
    button.setText(f"{entry['name']} {entry['value']}…")
    button.setAccessibleName(f"修改{entry['name']}，当前 {entry['value']}")
    button.setToolTip(f"在轮流行动中修改{entry['name']}")


def current_score_parameter(project):
    rows = parameters(project) if project else ()
    by_id = {row["id"]: row for row in rows}
    return next((by_id[key] for key in _SCORE_ORDER if key in by_id), None)


def refresh_current_rules(window):
    rows = parameters(window.applied) if window.applied else []
    if rows == window.current_rule_values:
        return
    window.current_rule_values = rows
    frame = window.current_rules
    layout = frame.layout()
    for button in window.current_rule_buttons.values():
        layout.removeWidget(button)
        button.hide()
        button.deleteLater()
    window.current_rule_buttons.clear()
    for index, row in enumerate(rows):
        key = row["id"]
        button = QPushButton()
        button.setAutoDefault(False)
        button.clicked.connect(lambda checked=False, param=key: _open_current_parameter(window, param))
        show_current_parameter(button, row)
        window.current_rule_buttons[key] = button
        layout.addWidget(button, 1 + index // 2, index % 2)
    frame.setVisible(bool(rows))

    score = current_score_parameter(window.applied)
    shortcut = window.current_score_button
    shortcut.setVisible(score is not None)
    shortcut.setProperty("parameter_id", score["id"] if score else None)
    if score:
        show_current_parameter(shortcut, score)


def arrange(w, layout, bar, splitter, player_row, debug):
    layout.setContentsMargins(18, 14, 18, 10)
    layout.setSpacing(12)
    bar.addWidget(label("规则编辑器", "title"))
    bar.addSpacing(14)
    for button in (w.open_button, w.save_button, w.save_as_button, w.undo_button, w.redo_button):
        bar.addWidget(button)
    bar.addWidget(w.path_label, 1)
    bar.addWidget(w.dirty_label)
    w.save_button.setProperty("accent", True)
    w.save_button.setShortcut("Ctrl+S")
    w.open_button.setShortcut("Ctrl+O")
    row = QHBoxLayout()
    row.setSpacing(16)
    layout.addLayout(row, 1)
    rail = QFrame()
    rail.setObjectName("block")
    rail.setFixedWidth(154)
    nav = QVBoxLayout(rail)
    nav.setContentsMargins(10, 18, 10, 16)
    nav.setSpacing(6)
    nav.addWidget(label("  工作区", "muted"))
    row.addWidget(rail)
    w.pages = QStackedWidget()
    row.addWidget(w.pages, 1)
    group = QButtonGroup(w)
    w.navigation = {}

    def page(title, subtitle, existing=None):
        index = w.pages.count()
        button = QPushButton(title)
        button.setObjectName("nav")
        button.setCheckable(True)
        group.addButton(button, index)
        w.navigation[title] = button
        button.clicked.connect(lambda: w.pages.setCurrentIndex(index))
        nav.addWidget(button)
        if index == 0:
            button.setChecked(True)
        if existing is None:
            area = QScrollArea()
            area.setWidgetResizable(True)
            body = QWidget()
            area.setWidget(body)
            column = QVBoxLayout(body)
        else:
            area, column = existing
            body = area.widget()
        body.setObjectName("page")
        column.setContentsMargins(2, 4, 6, 8)
        column.setSpacing(12)
        column.insertWidget(0, label(title, "hero"))
        column.insertWidget(1, label(subtitle, "muted"))
        w.pages.addWidget(area)
        return column

    def cards(column, *items):
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, item in enumerate(items):
            grid.addWidget(item, i // 2, i % 2)
        for col in range(2):
            grid.setColumnStretch(col, 1)
        column.addLayout(grid)

    design = page("规则编辑", "新建空白工程，或选择已有工程继续编辑。")
    w.design_hint = design.itemAt(1).widget()
    w.blank_button.setProperty("accent", True)
    start = QHBoxLayout()
    start.addWidget(w.blank_button)
    start.addWidget(w.new_assembly_button)
    start.addWidget(w.round_button)
    start.addWidget(w.match_button)
    start.addStretch()
    design.addLayout(start)
    w.current_rules = _block("本工程规则", "")
    w.current_rules.hide()
    w.current_rule_values = []
    w.current_rule_buttons = {}
    design.addWidget(w.current_rules)
    # Qt 控件只能放在一个布局里。快捷入口复用下方编辑操作，保留原分区。
    first_steps = _block("开始创建游戏", "先定人数，再安排游戏步骤，最后选择从哪一步开始。")
    shortcuts = QHBoxLayout()
    shortcuts.setSpacing(10)
    shortcuts.addWidget(w.batch_seats_button, 1)
    for target in (w.flow_button, w.flow_start_button):
        shortcut = QPushButton(target.text())
        shortcut.clicked.connect(target.click)
        shortcuts.addWidget(shortcut, 1)
    first_steps.layout().addLayout(shortcuts, 2, 0, 1, 2)
    design.addWidget(first_steps)
    w.resource_editor_button = QPushButton("余额与库存…")
    def edit_resources():
        from .resource_dialog import show_resource_editor
        show_resource_editor(w)
    w.resource_editor_button.clicked.connect(edit_resources)
    from .rule_sections import build_section_buttons
    build_section_buttons(w)
    w.vote_result_editor_button = QPushButton("统计投票…")
    def edit_vote():
        from .vote_result_dialog import show_vote_result_editor
        show_vote_result_editor(w)
    w.vote_result_editor_button.clicked.connect(edit_vote)
    w.result_order_editor_button = QPushButton("结算顺序…")

    def edit_result_order():
        from .result_order_dialog import show_result_order_editor
        show_result_order_editor(w)

    w.result_order_editor_button.clicked.connect(edit_result_order)
    w.end_editor_button = QPushButton("终局规则…")
    def edit_end():
        from .end_dialog import show_end_editor
        show_end_editor(w)
    w.end_editor_button.clicked.connect(edit_end)
    w.round_score_editor_button = QPushButton("每轮积分…")
    def edit_round_score():
        from .round_score_dialog import show_round_score_editor
        show_round_score_editor(w)
    w.round_score_editor_button.clicked.connect(edit_round_score)
    w.pipeline_editor_button = QPushButton("集合与批量操作…")
    def edit_pipeline():
        from .query_pipeline_dialog import show_pipeline_editor
        show_pipeline_editor(w)
    w.pipeline_editor_button.clicked.connect(edit_pipeline)
    w.wall_editor_button = QPushButton("摸牌与弃牌…")
    def edit_wall():
        from .wall_dialog import show_wall_editor
        show_wall_editor(w)
    w.wall_editor_button.clicked.connect(edit_wall)
    w.observer_editor_button = QPushButton("玩家可见范围…")
    def edit_access():
        from .observer_dialog import show_observer_editor
        show_observer_editor(w)
    w.observer_editor_button.clicked.connect(edit_access)
    w.response_editor_button = QPushButton("中途响应…")
    def edit_response():
        from .response_dialog import show_response_editor
        show_response_editor(w)
    w.response_editor_button.clicked.connect(edit_response)
    w.marker_editor_button = QPushButton("授予与消耗标记…")
    def edit_markers():
        from .marker_dialog import show_marker_editor
        show_marker_editor(w)
    w.marker_editor_button.clicked.connect(edit_markers)
    w.input_editor_button = QPushButton("多人提交…")
    def edit_inputs():
        from .input_dialog import show_input_editor
        show_input_editor(w)
    w.input_editor_button.clicked.connect(edit_inputs)
    w.facility_editor_button = QPushButton("设施与骰子…")
    def edit_facility():
        from .facility_dialog import show_facility_editor
        show_facility_editor(w)
    w.facility_editor_button.clicked.connect(edit_facility)
    w.movement_editor_button = QPushButton("地图与走棋…")
    def edit_movement():
        from .movement_dialog import show_movement_editor
        show_movement_editor(w)
    w.movement_editor_button.clicked.connect(edit_movement)
    w.lifecycle_editor_button = QPushButton("计时与寄存…")
    def edit_lifecycle():
        from .host_lifecycle_dialog import show_lifecycle_editor
        show_lifecycle_editor(w)
    w.lifecycle_editor_button.clicked.connect(edit_lifecycle)
    w.host_editor_button = QPushButton("属性与变更…")
    def edit_fields():
        from .host_fields_dialog import show_host_editor
        show_host_editor(w)
    w.host_editor_button.clicked.connect(edit_fields)
    w.pattern_editor_button = QPushButton("牌型与大小…")
    def edit_patterns():
        from .pattern_dialog import show_pattern_editor
        show_pattern_editor(w)
    w.pattern_editor_button.clicked.connect(edit_patterns)
    w.argument_sources_button = QPushButton("动作参数来源…")
    w.argument_sources_button.clicked.connect(w.open_argument_sources)
    w.action_groups_button = QPushButton("组合与专属动作…")
    w.action_groups_button.clicked.connect(w.open_action_groups)
    w.current_score_button = QPushButton()
    w.current_score_button.setAutoDefault(False)
    w.current_score_button.hide()
    w.current_score_button.clicked.connect(
        lambda: _open_current_parameter(w, w.current_score_button.property("parameter_id")))
    cards(design,
          _block("开局设置", "安排玩家、物料和初始状态", w.definition_button,
                 w.card_instances_button, w.instance_button, w.placement_button, w.table_setup_button,
                 w.match_options_button, w.secret_role_editor_button, w.observer_editor_button,
                 w.attachment_button, w.flow_start_button),
          _block("事件与流程", "设置行动顺序、提交时机和事件", w.flow_button,
                 w.event_button, w.turn_policy_editor_button, w.subscription_button, w.lifecycle_editor_button,
                 w.input_editor_button, w.response_editor_button, w.role_phases_button,
                 w.vote_result_editor_button, w.penalty_order_button, w.compare_bid_button,
                 w.result_order_editor_button),
          _block("条件与动作", "选取对象，设置触发条件和动作", w.query_button,
                 w.invocation_button, w.argument_sources_button, w.action_groups_button,
                 w.host_editor_button, w.marker_editor_button, w.pipeline_editor_button, w.penalty_editor_button),
          _block("地图与资源", "安排移动路线、落点、排名和资源变化", w.movement_editor_button, w.branch_editor_button,
                 w.movement_turn_editor_button, w.landing_editor_button, w.finish_order_editor_button,
                 w.branch_arrival_button,
                 w.facility_editor_button, w.resource_editor_button, w.trade_accounts_button,
                 w.trade_ownership_button, w.trade_editor_button),
          _block("手牌与牌组", "设置抽取、出牌和牌组判定", w.wall_editor_button, w.penalty_draw_button,
                 w.pattern_editor_button, w.compare_rule_editor_button, w.compare_pass_button,
                 w.hand_source_button, w.hand_groups_button, w.hand_score_editor_button),
          _block("计分与展示", "计算得分，设置终局和桌面", w.round_score_editor_button, w.compare_award_button,
                 w.hand_formula_button, w.end_editor_button, w.role_ending_button, w.result_button,
                 w.layout_button, w.metadata_button, w.compare_button, w.author_button,
                 priority_action=w.current_score_button))
    design.addStretch()

    assets = page("物料快照", "导入物料包，查看工程中保存的卡牌、棋子和图片。")
    actions = QHBoxLayout()
    for button in (w.import_button, w.update_snapshot_button, w.trial_button, w.export_snapshot_button):
        actions.addWidget(button)
    actions.addStretch()
    assets.addLayout(actions)
    assets.addWidget(splitter, 1)
    assets.addWidget(w.note_label)

    checks = page("检查与导出", "在编辑器中试一局，或校验并导出完整游戏包。")
    checks.addWidget(w.check_current_button)
    w.sample_checks = _block("样例开局（0.2.9）", "通过后可以试玩或导出样例",
                             w.assembly_check_button, w.export_button)
    cards(checks, w.sample_checks,
          _block("完整游戏", "检查工程与配套文件", w.full_check_button, w.export_game_button))
    checks.addWidget(w.assembly_group)
    checks.addWidget(w.assembly_view)
    checks.addWidget(w.assembly_label)
    checks.addStretch()

    page("运行调试", "按当前工程的开局设置运行，或从游戏包选择流程和事件。", (w.scroll_area, debug))
    w.debug_hint = debug.itemAt(1).widget()
    w.debug_group.setText("运行记录")
    sources = QHBoxLayout()
    sources.addWidget(w.debug_use_current_button)
    sources.addWidget(w.debug_pick_button)
    sources.addStretch()
    sources.addWidget(w.debug_button)
    sources.addWidget(w.retry_start_button)
    w.debug_button.setProperty("accent", True)
    from .opening_controls import checkpoint
    w.save_start_button = QPushButton("保存开局进度…")
    w.save_start_button.setEnabled(False)
    w.resume_start_button = QPushButton("恢复开局进度…")
    w.save_start_button.clicked.connect(lambda: checkpoint(w, save=True))
    w.resume_start_button.clicked.connect(lambda: checkpoint(w, save=False))

    from .region_observation_dialog import show_view
    w.observe_button = QPushButton("玩家视角…")
    w.observe_button.clicked.connect(lambda: show_view(w))

    debug.insertLayout(2, sources)
    fields = QGridLayout()
    for i, (title, widget) in enumerate((("流程", w.debug_flow_box), ("开局事件", w.debug_event_box),
                                        ("额外摆放（选填）", w.debug_setup_edit))):
        fields.addWidget(label(title, "section"), 0, i)
        fields.addWidget(widget, 1, i)
        fields.setColumnStretch(i, 1)
    debug.insertLayout(3, fields)
    from .rule_routes import attach
    attach(w)
    sources.addWidget(w.experiment_button)

    from .live_flow_dialog import show_live_flow
    w.live_flow_button = QPushButton("当前流程与输入…")
    w.live_flow_button.clicked.connect(lambda: show_live_flow(w))

    from .play_action_dialog import show_play_action
    w.play_action_button = QPushButton("代玩家操作…")
    w.play_action_button.clicked.connect(lambda: show_play_action(w))

    w.query_inspector_button = QPushButton("判定试算…")
    def inspect():
        from .query_inspector import show_query_inspector
        show_query_inspector(w)
    w.query_inspector_button.clicked.connect(inspect)

    from .opening_controls import match_checkpoint

    w.save_match_button = QPushButton("保存对局并自动续存…")
    w.resume_match_button = QPushButton("恢复对局…")
    w.save_match_button.clicked.connect(lambda: match_checkpoint(w, save=True))
    w.resume_match_button.clicked.connect(lambda: match_checkpoint(w, save=False))
    w.match_path = label("对局尚未保存", "muted")
    w.match_path.setWordWrap(True)

    w.pattern_inspector_button = QPushButton("试算牌型…")
    def try_patterns():
        from .pattern_dialog import show_pattern_inspector
        show_pattern_inspector(w)
    w.pattern_inspector_button.clicked.connect(try_patterns)

    w.host_inspector_button = QPushButton("属性与记录…")
    def see_fields():
        from .host_fields_dialog import show_host_inspector
        show_host_inspector(w)
    w.host_inspector_button.clicked.connect(see_fields)

    w.observer_inspector_button = QPushButton("模拟席位…")
    def simulate_seats():
        from .observer_dialog import show_observer_inspector
        show_observer_inspector(w)
    w.observer_inspector_button.clicked.connect(simulate_seats)
    w.response_inspector_button = QPushButton("处理响应…")
    def see_response():
        from .response_dialog import show_response_inspector
        show_response_inspector(w)
    w.response_inspector_button.clicked.connect(see_response)
    w.marker_inspector_button = QPushButton("标记与到期…")
    def inspect_markers():
        from .marker_dialog import show_marker_inspector
        show_marker_inspector(w)
    w.marker_inspector_button.clicked.connect(inspect_markers)
    w.input_inspector_button = QPushButton("模拟玩家选择…")
    w.input_inspector_button.setToolTip("逐席模拟玩家提交选择，锁定本轮并运行结算。")
    def see_inputs():
        from .input_dialog import show_input_inspector
        show_input_inspector(w)
    w.input_inspector_button.clicked.connect(see_inputs)
    w.event_debug_button = QPushButton("事件调试…")
    def debug_events():
        from .event_debug_dialog import show_debug_window
        show_debug_window(w)
    w.event_debug_button.clicked.connect(debug_events)
    w.facility_inspector_button = QPushButton("等级与投掷…")
    def see_facility():
        from .facility_dialog import show_facility_inspector
        show_facility_inspector(w)
    w.facility_inspector_button.clicked.connect(see_facility)
    w.movement_inspector_button = QPushButton("查看与续步…")
    def see_movement():
        from .movement_dialog import show_movement_inspector
        show_movement_inspector(w)
    w.movement_inspector_button.clicked.connect(see_movement)
    w.lifecycle_inspector_button = QPushButton("时钟与寄存明细…")
    def see_lifecycle():
        from .host_lifecycle_dialog import show_lifecycle_inspector
        show_lifecycle_inspector(w)
    w.lifecycle_inspector_button.clicked.connect(see_lifecycle)
    w.resource_inspector_button = QPushButton("资源明细…")
    def see_resources():
        from .resource_dialog import show_resource_inspector
        show_resource_inspector(w)
    w.resource_inspector_button.clicked.connect(see_resources)
    w.hand_score_inspector_button = QPushButton("查看和牌…")
    def inspect_hand():
        from .hand_score_dialog import show_hand_score_inspector
        show_hand_score_inspector(w)
    w.hand_score_inspector_button.clicked.connect(inspect_hand)
    w.end_inspector_button = QPushButton("处理终局…")
    def inspect_end():
        from .end_dialog import show_end_inspector
        show_end_inspector(w)
    w.end_inspector_button.clicked.connect(inspect_end)
    w.round_score_inspector_button = QPushButton("积分与排名…")
    def inspect_score():
        from .round_score_dialog import show_round_score_inspector
        show_round_score_inspector(w)
    w.round_score_inspector_button.clicked.connect(inspect_score)
    w.batch_inspector_button = QPushButton("批量记录…")
    def see_batches():
        from .batch_inspector import show_batches
        show_batches(w)
    w.batch_inspector_button.clicked.connect(see_batches)
    tools = QGridLayout()
    for i, (title, buttons) in enumerate((
        ("编译", (w.compile_current_button, w.previous_run_button, w.receipt_button, w.query_inspector_button)),
        ("运行", (w.event_debug_button, w.play_action_button, w.live_flow_button, w.lifecycle_inspector_button)),
        ("输入", (w.input_inspector_button, w.response_inspector_button, w.debug_choices_button, w.pattern_inspector_button)),
        ("物料", (w.movement_inspector_button, w.facility_inspector_button, w.marker_inspector_button, w.resource_inspector_button)),
        ("视角", (w.observer_inspector_button, w.observe_button, w.host_inspector_button, w.batch_inspector_button)),
        ("结算", (w.round_score_inspector_button, w.end_inspector_button, w.hand_score_inspector_button)),
        ("进度", (w.save_match_button, w.resume_match_button, w.save_start_button, w.resume_start_button)),
    )):
        tools.addWidget(label(title, "section"), i, 0)
        for col, button in enumerate(buttons, 1):
            tools.addWidget(button, i, col)
            tools.setColumnStretch(col, 1)
    tools.addWidget(w.match_path, 5, 4, 1, 1)
    debug.insertLayout(4, tools)
    w._debug_source_ui(False)

    play = page("试玩", "选择试玩方式，或复制地址交给玩家。")
    play.addWidget(w.try_current_button)
    play.addWidget(_block("游戏桌", "浏览器试玩适用于旧版样例。同设备试玩适用于双人游戏包。",
                          w.playtest_button, w.sandbox_button, w.player_button))
    play.addWidget(w.future_note)
    play.addLayout(player_row)
    play.addStretch()

    settings = page("工程与版本", "查看工程信息、导入旧工程或另存新版。")
    for item in (w.package_label, w.version_label):
        item.setWordWrap(True)
        item.setTextFormat(Qt.TextFormat.PlainText)
        settings.addWidget(item)
    settings.addWidget(_block("版本管理", "另存为新文件，保留原工程。",
                              w.new_version_button, w.geometry_version_button, w.legacy_import_button))
    settings.addWidget(_block("规则版本", "为当前规则启用新版能力", w.upgrade_rules_button, w.export_document_button))
    settings.addWidget(_block("规则示例", "基础工程和八种旧版玩法",
                              w.new_button, w.sample_list_button, w.save_material_sample_button))
    settings.addStretch()
    nav.addStretch()
    from .feature_directory import show_directory
    w.directory_button = QPushButton("功能导航…")
    w.directory_button.clicked.connect(lambda: show_directory(w))
    nav.addWidget(w.directory_button)
    w.material_button = QPushButton("物料编辑器")
    w.material_button.clicked.connect(w.open_material_window)
    nav.addWidget(w.material_button)
    w.status_label.setTextFormat(Qt.TextFormat.PlainText)
    w.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    layout.addWidget(w.status_label)
