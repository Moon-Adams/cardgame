"""Shared routes for the workspace and feature directory. Each opens the applied project."""
from PySide6.QtWidgets import QPushButton


# Keep labels in one place: the directory always invokes the workspace button.
SECTIONS = {
    "secret_role_editor": ("分配身份与技能", "roles", "roles"),
    "role_phases": ("阶段顺序与投票", "roles", "phases"),
    "role_ending": ("阵营胜负", "roles", "ending"),
    "trade_accounts": ("玩家账户", "trade", "accounts"),
    "trade_ownership": ("区域归属与收益", "trade", "ownership"),
    "trade_editor": ("交易与清偿", "trade", "transfers"),
    "turn_policy_editor": ("轮流行动", "turn_policy", None),
    "movement_turn_editor": ("轮流掷骰选棋", "movement", "turn"),
    "landing_editor": ("落点碰撞", "movement", "landing"),
    "finish_order_editor": ("终点与排名", "movement", "finish"),
    "branch_editor": ("固定路线与分支", "branch", "path"),
    "branch_arrival": ("到达时修改属性", "branch", "arrival"),
    "compare_bid": ("叫分与分队", "compare", "bid"),
    "compare_rule_editor": ("牌组比较与倍率", "compare", "play"),
    "compare_pass": ("过牌与清桌", "compare", "pass"),
    "compare_award": ("胜者与队伍计分", "compare", "award"),
    "penalty_order": ("出牌顺序", "play", "order"),
    "penalty_editor": ("出牌条件", "play", "match"),
    "penalty_draw": ("抽牌与跳过", "play", "draw"),
    "hand_source": ("手牌与判定来源", "hand", "source"),
    "hand_groups": ("手牌分组", "hand", "group"),
    "hand_score_editor": ("计分项与资格", "hand", "terms"),
    "hand_formula": ("计分公式与输出", "hand", "formula"),
}


def open_section(window, route):
    from .branch_dialog import show_branch_editor
    from .compare_rule_dialog import show_compare_editor
    from .hand_score_dialog import show_hand_score_editor
    from .movement_dialog import show_movement_editor
    from .penalty_dialog import show_penalty_editor
    from .secret_role_dialog import show_secret_role_editor
    from .trade_dialog import show_trade_editor
    from .turn_policy_dialog import show_turn_policy_editor

    title, family, section = SECTIONS[route]
    if window.applied is None:
        window._set_status(f"要编辑「{title}」，请先新建或打开工程。")
        window.blank_button.setFocus()
        return False
    editor = {"roles": show_secret_role_editor, "trade": show_trade_editor, "turn_policy": show_turn_policy_editor,
              "branch": show_branch_editor, "movement": show_movement_editor, "compare": show_compare_editor,
              "play": show_penalty_editor, "hand": show_hand_score_editor}[family]
    return editor(window, section=section)


def build_section_buttons(window):
    for key, (title, _, _) in SECTIONS.items():
        button = QPushButton(title + "…")
        button.clicked.connect(lambda checked=False, route=key: open_section(window, route))
        setattr(window, key + "_button", button)
