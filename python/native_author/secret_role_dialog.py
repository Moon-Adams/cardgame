"""Author seat allocation and the ordered secret-role flow from the native editor."""
from collections.abc import Mapping
from copy import deepcopy

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialogButtonBox, QInputDialog, QLabel, QLineEdit, QListView, QPushButton, QSpinBox,
)

from rules_v1.compiler.host_fields import FieldError
from rules_v1.compiler.role_rules import (
    ACTION_EFFECT, AUDIENCES, DEFERRED_EFFECTS, EFFECTS, FACTION_WINS, FREE_KIND, KIND,
    OPPOSITION_WINS, PATH, PHASES, TIES, VOTE_TIES, assignment_options, compile_roles, flow_options,
    marker_options, phase_event_options, phase_input_options, players, role_write_options,
)

from .first_use_marker import choose_use_marker, create_use_marker
from .first_use_seats import edit_seats
from .host_fields_dialog import _choices, _options
from .host_lifecycle_dialog import _read_id
from .host_rules import supported
from .match_options import match_option_definitions
from .material_document import Diagnostic, EditResult
from .pattern_dialog import _FormDialog, _Rows, _read_dialog
from .role_effects_dialog import RoleEffectDialog, summarize_effect
from .rules_assembly import assemble_project
from .rules_document import validate_rules_project
from .vote_result_dialog import _select, input_options


_VOTE_LABELS = VOTE_TIES | {"revote": "并列时全员再投一次"}

_SECTIONS = {
    None: ("秘密角色与昼夜流程", "分配秘密角色，设置阶段顺序、投票与结束条件。"),
    "roles": ("分配身份与技能", "先写角色和每种角色的人数，然后选择开局从哪里发放身份。"),
    "phases": ("阶段顺序与投票", "按执行顺序配置技能、投票与死亡触发。移除全部阶段会保留开局身份分配。"),
    "ending": ("阵营胜负", "设置各阵营如何获胜，以及是否向全席披露出局身份。"),
}


def apply_secret_role_rules(project, edit):
    """Validate one author transaction; a failed draft leaves the original untouched."""
    if not supported(project):
        return EditResult(None, [Diagnostic("$.document.schemaVersion", "秘密角色需要双 0.2.12 工程。")])
    candidate = deepcopy(project)
    setup = candidate["document"].setdefault("initialSetup", {})
    if not isinstance(setup, dict):
        return EditResult(None, [Diagnostic(PATH, "开局设置应为对象。")])
    if isinstance(edit, Mapping):
        setup["roleRules"] = deepcopy(dict(edit))
    elif edit is None:
        setup.pop("roleRules", None)
    else:
        return EditResult(None, [Diagnostic(PATH, "请配置角色规则后再应用。")])
    errors = validate_rules_project(candidate)
    if errors:
        return EditResult(None, errors)
    if edit is not None:
        assembled = assemble_project(candidate, include_dependencies=True)
        if not assembled.ok:
            return EditResult(None, assembled.diagnostics)
        try:
            compile_roles(assembled.document)
        except FieldError as error:
            return EditResult(None, [Diagnostic(error.path, str(error).partition(" · ")[2])])
    return EditResult(candidate, detail={"changed": candidate != project})


def _add(form, label, control):
    control.setAccessibleName(label)
    form.addRow(label, control)


def _enum(options, value):
    control = _choices(options)
    current = control.findData(value)
    if current >= 0:
        control.setCurrentIndex(current)
    return control


def _event_rows(events):
    rows = []
    for key, event in events.items():
        name = event.get("name") or key
        rows.append((name if name == key else f"{name}（{key}）", key))
    return rows


class TargetGroupDialog(_FormDialog):
    def __init__(self, roles, selected, other_groups, parent):
        super().__init__("配置胜利目标组", "勾选同一组内必须全部出局的角色。",
                         parent, width=465, height=300, accept="应用到目标组")
        self.roles = {}
        self.other_groups = other_groups
        for identifier in roles:
            checkbox = QCheckBox(identifier)
            checkbox.setChecked(identifier in selected)
            self.form.addRow(checkbox)
            self.roles[identifier] = checkbox
        if set(selected) - self.roles.keys():
            self.notice.setText("原组含已移除或属于本阵营的角色，请重新选择。")

    def accept(self):
        selected = [identifier for identifier, checkbox in self.roles.items() if checkbox.isChecked()]
        if not selected:
            self.notice.setText("请至少选一个其他阵营的角色。")
            return
        if frozenset(selected) in self.other_groups:
            self.notice.setText("已有目标组包含完全相同的角色，请调整这组。")
            return
        self.value = selected
        super().accept()


class FactionDialog(_FormDialog):
    def __init__(self, row, names, parent=None, *, roles=(), ending_only=False, first_for_role=False):
        if first_for_role:
            title = "新增角色 · 先创建阵营"
            hint = "每个角色都要属于一个阵营。创建第一个阵营后，将继续填写角色。"
            accept = "创建阵营并继续"
        else:
            title = "配置阵营"
            hint = "选择独立胜利条件，或在普通流程中通过终局事件结束对局。"
            accept = "确定"
        super().__init__(title, hint, parent, width=510, height=340, accept=accept)
        data = row or {}
        self.names = names - {data.get("name")}
        self.target_roles = tuple(role["id"] for role in roles if role["faction"] != data.get("name"))
        self.name = QLineEdit(data.get("name", ""))
        self.name.setReadOnly(ending_only)
        self.win = _enum(FACTION_WINS, data.get("win", "none"))
        _add(self.form, "阵营名称", self.name)
        _add(self.form, "胜利条件", self.win)
        self.target_hint = QLabel()
        self.target_hint.setWordWrap(True)
        self.form.addRow(self.target_hint)
        self.target_groups = _Rows("目标组", data.get("targetGroups", []), "、".join, self._edit_group)
        self.form.addRow("目标组", self.target_groups)
        self.target_groups.add.setText("新增目标组")
        self.target_groups.add.setEnabled(bool(self.target_roles))
        self.win.currentIndexChanged.connect(self._show_groups)
        self._show_groups()

    def _show_groups(self):
        show = self.win.currentData() == "groups"
        explanation = "本阵营仍有人，且任一组中的角色全部出局，即可获胜。满足一组即可。"
        if not self.target_roles:
            explanation += "请先在「分配身份与技能」添加其他阵营的角色。"
        self.target_hint.setText(explanation)
        self.form.setRowVisible(self.target_hint, show)
        self.form.setRowVisible(self.target_groups, show)
        self.notice.clear()

    def _edit_group(self, saved):
        others = {frozenset(group) for group in self.target_groups.rows if group is not saved}
        return _read_dialog(TargetGroupDialog(self.target_roles, saved or [], others, self))

    def accept(self):
        try:
            name = _read_id(self.name.text(), "阵营名称")
            if name in self.names or name == "draw":
                raise ValueError("请选择唯一的阵营名称，draw 保留用于平局。")
        except ValueError as error:
            self.notice.setText(str(error))
            return
        win = self.win.currentData()
        value = dict(name=name, win=win)
        if win == "groups":
            groups = self.target_groups.rows
            if not groups:
                self.notice.setText("请新增至少一个目标组。")
                return
            invalid = next((index for index, group in enumerate(groups)
                            if not group or any(role not in self.target_roles for role in group)), None)
            if invalid is not None:
                self.target_groups.list.setCurrentRow(invalid)
                self.notice.setText(f"第 {invalid + 1} 组含已移除或属于本阵营的角色，请编辑此组。")
                return
            value["targetGroups"] = groups
        self.value = value
        super().accept()


class RoleDialog(_FormDialog):
    def __init__(self, row, factions, seat_count, parent=None, *, other_roles=()):
        super().__init__("配置角色", "人数决定开局发放数量。身份仅在授权座位视图中显示。",
                         parent, width=480, height=350)
        data = row or {}
        self.other_roles = set(other_roles)
        self.identifier = QLineEdit(data.get("id", ""))
        self.count = QSpinBox()
        self.count.setRange(1, max(seat_count, data.get("count", 1), 999))
        self.count.setValue(data.get("count", 1))
        self.faction = _choices({})
        preferred_faction = data.get("faction", factions[0] if len(factions) == 1 else None)
        _select(self.faction, [(name, name) for name in factions], preferred_faction, "选择阵营")
        self.audience = _enum(AUDIENCES, data.get("audience", "self"))
        for label, widget in (("角色名称", self.identifier), ("人数", self.count),
                              ("阵营", self.faction), ("身份受众", self.audience)):
            _add(self.form, label, widget)

    def accept(self):
        try:
            name = _read_id(self.identifier.text(), "角色名称")
            if name in self.other_roles:
                raise ValueError(f"角色「{name}」已存在，请使用其他名称。")
            faction = self.faction.currentData()
            if not faction:
                raise ValueError("请选择阵营。")
        except ValueError as error:
            self.notice.setText(str(error))
            return
        self.value = dict(id=name, count=self.count.value(), faction=faction, audience=self.audience.currentData())
        super().accept()


class RolePhaseDialog(_FormDialog):
    def __init__(self, doc, flow, roles, row=None, parent=None, *, skill_only=False, free=False,
                 project=None, occupied=(), staged_markers=None, choice_groups=()):
        super().__init__("配置昼夜阶段", "选择在哪一步让指定角色选人，再决定选中后发生什么。",
                         parent, width=535, height=500)
        data = row or {}
        self.doc, self.flow = doc, flow
        self.project = self.original_project = project
        self.prepared_pair = None
        self.pending_marker = data.get("newMarker")
        self.staged_markers = staged_markers or {}
        self.occupied = set(occupied)
        self.free = free
        self.inputs = phase_input_options(doc, flow)
        self.kind = _enum({"skill": PHASES["skill"]} if skill_only else PHASES, data.get("kind", "skill"))
        self.source, self.event, self.role, self.marker = (_choices({}) for _ in range(4))
        self.field_error = ""
        self.fields = {}
        self.effects = dict(EFFECTS)
        if free:
            try:
                self.fields = role_write_options(doc)
            except FieldError as error:
                self.field_error = str(error)
            self.effects[ACTION_EFFECT] = "执行技能动作" if self.fields else "执行技能动作（需配置可改属性）"
        self.effect = _choices({})
        self._load_effects(selected=data.get("effect", "inspect"))
        self.actions = _RuleRows("技能动作", data.get("effects", []), summarize_effect,
                                 self._edit_action, ordered=True)
        self.actions.add.setEnabled(bool(self.fields))
        # Restore the saved vote before the first availability refresh.
        ties = VOTE_TIES if free and self.kind.currentData() == "vote" else TIES
        self.tie = _enum(ties, data.get("tie", "skip"))
        self.roles = {role["id"] for role in roles}
        definitions = match_option_definitions(project) if project is not None else doc.get("definitions", [])
        self.markers = marker_options({**doc, "definitions": definitions})
        self._load_inputs(data.get("inputId"))
        if project is not None:
            self.prepare_button = QPushButton("选择让玩家选人的步骤…")
            self.prepare_button.setAutoDefault(False)
            self.prepare_button.clicked.connect(self._prepare_input)
            self.form.addRow(self.prepare_button)
        _select(self.role, [(role["id"], role["id"]) for role in roles], data.get("roleId"), "选择可行动角色")
        self._load_markers(data.get("markerDef"))
        for label, widget in (
            ("阶段用途", self.kind), ("在哪一步选人", self.source), ("选完后执行的事件", self.event),
            ("谁可以选人", self.role), ("选中后做什么", self.effect),
        ):
            _add(self.form, label, widget)
        self.one_choice = QCheckBox("每轮只能选一个")
        self.one_choice.setChecked(bool(data.get("choiceGroup")))
        self.choice_group = _choices({})
        self.choice_group.setEditable(True)
        self.choice_group.addItems(sorted(set(choice_groups)))
        self.choice_group.lineEdit().setMaxLength(128)
        self.choice_group.lineEdit().setPlaceholderText("输入新组名，或选择已有组名")
        self.choice_group.setEditText(data.get("choiceGroup", ""))
        self.choice_hint = QLabel(
            "例如给保护和附加攻击填写同一个组名。每位玩家每轮只可使用组内一个技能。弃权后仍可使用组里的其他技能。")
        self.choice_hint.setWordWrap(True)
        self.form.addRow(self.one_choice)
        _add(self.form, "同组选一个", self.choice_group)
        self.form.addRow(self.choice_hint)
        _add(self.form, "每人可用次数", self.marker)
        if project is not None:
            self.limit_uses_button = QPushButton("限制使用次数…")
            self.limit_uses_button.setAutoDefault(False)
            self.limit_uses_button.clicked.connect(self._limit_uses)
            self.form.addRow(self.limit_uses_button)
        self.marker.setToolTip("选用已有次数设置，或点下方按钮新建。每位具备此角色的玩家各有这些次数。")
        _add(self.form, "同票处理", self.tie)
        self.effect_hint = QLabel()
        self.effect_hint.setWordWrap(True)
        self.form.addRow(self.effect_hint)
        self.opponents_only = QCheckBox("只能选择其他阵营")
        self.opponents_only.setChecked(data.get("opponentsOnly", False))
        self.form.insertRow(self.form.getWidgetPosition(self.effect)[0] + 1, self.opponents_only)
        _add(self.form, "技能动作顺序", self.actions)
        self.confirm = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.actions.changed.connect(self._availability)
        self.effect.currentIndexChanged.connect(self._availability)
        self.tie.currentIndexChanged.connect(self._availability)
        self.source.currentIndexChanged.connect(self._load_events)
        self.event.currentIndexChanged.connect(self._availability)
        self.role.currentIndexChanged.connect(self._availability)
        self.kind.currentIndexChanged.connect(self._change_kind)
        self.one_choice.toggled.connect(self._availability)
        self.choice_group.editTextChanged.connect(self._availability)
        self._load_events(selected=data.get("eventId"))

    def _load_effects(self, *, selected):
        effects = self.effects
        if self.free and self.kind.currentData() == "skill":
            effects = effects | DEFERRED_EFFECTS
        _options(self.effect, ((label, key) for key, label in effects.items()),
                 selected if selected in effects else "inspect")

    def _change_kind(self):
        self._load_effects(selected=self.effect.currentData())
        self._availability()

    def _draft_markers(self):
        if self.pending_marker is None:
            return self.staged_markers
        name, uses = self.pending_marker
        return self.staged_markers | {name: uses}

    def _load_markers(self, selected):
        options = [(f"{key} · {count} 次", key) for key, count in self.markers.items()]
        options.extend((f"{key} · {count} 次（随阶段创建）", key) for key, count in self._draft_markers().items())
        _select(self.marker, options, selected, "不限次数")

    def _limit_uses(self):
        choice = choose_use_marker(self.project, self, saved=self.pending_marker, reserved=self.staged_markers)
        if choice is not None:
            self.pending_marker = choice
            self._load_markers(choice[0])

    def _load_inputs(self, selected):
        _select(self.source, [(f"{item['stateId']} / {key}", key) for key, item in self.inputs.items()],
                selected, "选择已配置选人的步骤")

    def _prepare_input(self):
        from .first_use_phase import prepare_phase

        opening = (self.doc.get("initialSetup") or {}).get("flowStart") or {}
        flow = flow_options(self.doc).get(self.flow, {})
        blocked = self.occupied | {opening.get("entryState")}
        steps = [state for state in flow.get("states", ()) if state not in blocked]
        if not steps:
            self.notice.setText("当前没有空闲步骤。请先在「游戏流程」添加一个选人步骤。")
            return
        state, accepted = QInputDialog.getItem(
            self, "选择在哪一步选人", "选择一个已有步骤。系统会准备选人和选完后的事件。", steps, 0, False)
        if not accepted:
            return
        result = prepare_phase(self.original_project, self.flow, state)
        if not result.ok:
            self.notice.setText(result.diagnostics[0].message)
            self.notice.setToolTip(str(result.diagnostics[0]))
            return
        self.project = result.package
        self.doc = self.project["document"]
        self.inputs = phase_input_options(self.doc, self.flow)
        self.prepared_pair = result.detail["inputId"], result.detail["eventId"]
        self._load_inputs(self.prepared_pair[0])
        self._load_events(selected=self.prepared_pair[1])

    def _edit_action(self, saved):
        return _read_dialog(RoleEffectDialog(self.fields, saved, self))

    def _load_events(self, _index=None, *, selected=None):
        self.events = phase_event_options(self.doc, self.flow, self.source.currentData())
        _select(self.event, _event_rows(self.events), selected or self.event.currentData(), "选择选完后执行的事件")
        self._availability()

    def _is_free_skill(self):
        return self.free and self.kind.currentData() == "skill"

    def _availability(self):
        grouped = self._is_free_skill()
        needs_group_name = grouped and self.one_choice.isChecked()
        self.form.setRowVisible(self.one_choice, grouped)
        self.form.setRowVisible(self.choice_group, needs_group_name)
        self.form.setRowVisible(self.choice_hint, needs_group_name)
        kind = self.kind.currentData()
        skill = kind != "vote"
        effect = self.effect.currentData() if skill else None
        self.form.setRowVisible(self.opponents_only, grouped and effect == "defer")
        actions = effect == ACTION_EFFECT
        self.form.setRowVisible(self.actions, actions)
        self.form.setRowVisible(self.tie, not skill or effect in ("eliminate", "defer"))
        if kind == "vote" and self.free:
            ties = VOTE_TIES
        elif effect == "defer":
            ties = TIES | {"skip": "同票时不暂记目标"}
        else:
            ties = TIES
        _options(self.tie, ((label, key) for key, label in ties.items()), self.tie.currentData())
        hint = {
            "defer": "只记下选中的出局目标。请在后面加上「保护目标并结算出局」，再一起应用。",
            "protect": "行动角色可保护暂记目标或弃权。目标是自己时可以自保，无人保护时目标出局。"
                       "可设定每人可保护的次数。",
        }.get(effect, "")
        if kind == "vote" and self.tie.currentData() == "revote":
            hint = ("最高票并列时再投一次。所有存活席位可在并列者中选一席或弃权，不能投自己。"
                    "再平或无人投票，本轮无人出局。")
        elif kind == "death":
            hint = ("死亡触发只响应紧前一步造成的出局。要在保护结算后响应，就把死亡触发紧接在保护结算之后。"
                    "无需触发的其他出局技能可安排在死亡触发之后。")
        self.effect_hint.setText(hint)
        self.form.setRowVisible(self.effect_hint, bool(hint))
        for widget in (self.role, self.effect, self.marker):
            self.form.setRowVisible(widget, skill)
        if hasattr(self, "limit_uses_button"):
            self.form.setRowVisible(self.limit_uses_button, skill)
        message = ""
        if not self.inputs:
            message = ("点「选择让玩家选人的步骤」，自动准备选人和选完后的事件。"
                       if self.project is not None else "请先为该步骤配置玩家选人。")
        elif self.source.currentData() not in self.inputs:
            message = "请选择在哪一步让玩家选人。"
        elif not self.events:
            message = ("这个步骤还没有结算事件。点上方按钮准备，或在事件编辑器中创建。"
                       if self.project is not None else "请为此步骤添加一个空的结算事件。")
        elif self.event.currentData() not in self.events:
            message = "请选择玩家选完后执行的事件。"
        elif skill and self.role.currentData() not in self.roles:
            message = "请选择谁可以选人。" if self.roles else "请先在「分配身份与技能」新增角色。"
        elif actions and not self.fields:
            message = self.field_error or "请先为所有席位声明同名、仅规则可见且开放相同增减操作的实例整数属性。"
        elif actions and not self.actions.rows:
            message = "请至少添加一个技能动作。"
        elif needs_group_name and not self.choice_group.currentText().strip():
            message = "填写组名，或选择要共用的已有组名。"
        self.notice.setText(message)
        self.confirm.setEnabled(not message)

    def accept(self):
        if not self.confirm.isEnabled():
            return
        kind = self.kind.currentData()
        selection = self.source.currentData(), self.event.currentData()
        if self.prepared_pair and selection != self.prepared_pair:
            original = self.original_project["document"]
            original_events = phase_event_options(original, self.flow, selection[0])
            if selection[1] not in original_events:
                self.notice.setText("请选择这一步刚配置的结算事件。")
                return
            self.project = self.original_project
        marker = self.marker.currentData()
        self.value = dict(kind=kind, inputId=selection[0], eventId=selection[1],
                          tie=self.tie.currentData())
        if kind != "vote":
            self.value.update(roleId=self.role.currentData(), effect=self.effect.currentData(),
                              markerDef=marker)
            if marker in self._draft_markers():
                self.value["newMarker"] = marker, self._draft_markers()[marker]
            if self.effect.currentData() == ACTION_EFFECT:
                self.value["effects"] = self.actions.rows
        if self._is_free_skill():
            if self.one_choice.isChecked():
                self.value["choiceGroup"] = self.choice_group.currentText().strip()
            if self.effect.currentData() == "defer" and self.opponents_only.isChecked():
                self.value["opponentsOnly"] = True
        super().accept()


class _RuleRows(_Rows):
    changed = Signal()

    def __init__(self, name, rows, summary, edit, *, ordered=False, detail=None):
        self.detail = detail
        super().__init__(name, rows, summary, edit, ordered=ordered)
        if detail is not None:
            self.list.setWordWrap(True)
            self.list.setResizeMode(QListView.ResizeMode.Adjust)
            self.list.setTextElideMode(Qt.TextElideMode.ElideNone)
            self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def refresh(self, current=-1):
        super().refresh(current)
        for index in range(self.list.count()):
            item = self.list.item(index)
            item.setToolTip(self.detail(self.rows[index]) if self.detail is not None else item.text())
        self.changed.emit()


class SecretRoleDialog(_FormDialog):
    def __init__(self, project, parent=None, *, section=None):
        title, hint = _SECTIONS[section]
        super().__init__(title, hint, parent, width=655, height=700 if section is None else 540,
                         accept="应用到工程")
        self.project, self.section = project, section
        self.prepared_steps = {}
        self.doc = project["document"]
        self.existing = (self.doc.get("initialSetup") or {}).get("roleRules")
        data = self.existing if isinstance(self.existing, Mapping) else {}
        free = data.get("version") == FREE_KIND
        factions = {} if free else data.get("factions", {})
        self.mode = _enum({FREE_KIND: "自由阵营", "legacy": "旧双阵营"},
                          FREE_KIND if free or not data else "legacy")
        self.flow, self.assign, self.next_state = (_choices({}) for _ in range(3))
        self.flow_map = {}
        self.seat_count = len(players(self.doc))
        self.majority = QLineEdit(factions.get("majority", "守方"))
        self.opposition = QLineEdit(factions.get("opposition", "攻方"))
        self.win = _enum(OPPOSITION_WINS, data.get("oppositionWin", "eliminate"))
        self.reveal = QCheckBox("向所有座位披露出局者的身份")
        self.reveal.setChecked(data.get("revealOnDeath", False))
        self.roles = _RuleRows("角色", data.get("roles", []), self._role_summary, self._edit_role)
        self.factions = _RuleRows("阵营", data.get("factions", []) if free else [],
                                  self._faction_summary, self._edit_faction)
        self.phases = _RuleRows("阶段", data.get("phases", []), self._phase_summary, self._edit_phase,
                                ordered=True, detail=self._phase_detail)
        self.role_count = QLabel()
        self.role_count.setWordWrap(True)
        self.form.addRow(self.role_count)
        self.form.addRow(self.roles)
        self.factions.list.setMinimumHeight(0)
        self.factions.list.setMaximumHeight(105)
        self.add_seats_button = self._action("批量创建玩家席位…", self._add_seats)
        for label, widget in (
            ("阵营与胜利条件", self.factions), ("阵营配置方式", self.mode),
            ("守方阵营名", self.majority), ("攻方阵营名", self.opposition),
            ("主流程", self.flow), ("开局分配事件", self.assign), ("发放后去向", self.next_state),
        ):
            _add(self.form, label, widget)
        self.opening_hint = QLabel()
        self.opening_hint.setWordWrap(True)
        self.form.addRow(self.opening_hint)
        self.choose_opening_button = self._action("设置开局流程与第一步…", self._choose_opening)
        self.create_assignment_button = self._action("创建身份分配事件…", self._create_assignment)
        self.phase_order_hint = QLabel()
        self.phase_order_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.phase_order_hint.setWordWrap(True)
        self.form.addRow(self.phase_order_hint)
        self.form.addRow("执行顺序", self.phases)
        self.insert_phase_button = self._action("在选中阶段前新增…", self._insert_phase)
        _add(self.form, "攻方获胜条件", self.win)
        _add(self.form, "死亡披露", self.reveal)

        if section == "roles":
            # Keep stable indexes into the unified phase order when editing a
            # filtered list. New skills append to the end of that order.
            rows = [dict(index=index, phase=row) for index, row in enumerate(self.phases.rows)
                    if row["kind"] == "skill"]
            self.skills = _RuleRows("夜间技能", rows, lambda row: self._phase_summary(row["phase"]),
                                    self._edit_skill, detail=lambda row: self._phase_detail(row["phase"]))
            self.form.addRow("夜间技能", self.skills)
            self.skills.changed.connect(self._availability)

        if section == "ending":
            self.factions.add.hide()
            self.factions.remove.hide()
        if section is not None:
            groups = {"roles": (self.flow, self.assign, self.next_state, self.role_count, self.roles,
                                 self.add_seats_button, self.opening_hint, self.choose_opening_button,
                                 self.create_assignment_button),
                      "phases": (self.phase_order_hint, self.phases, self.insert_phase_button),
                      "ending": (self.reveal,)}
            for key, widgets in groups.items():
                if key != section:
                    for widget in widgets:
                        self.form.setRowVisible(widget, False)
        self.roles.changed.connect(self._roles_changed)
        self.factions.changed.connect(self._factions_changed)
        self.phases.changed.connect(self._availability)
        self.phases.list.currentRowChanged.connect(self._sync_phase_selection)
        if self.existing is not None and section in (None, "roles"):
            remove = self.buttons.addButton("移除身份与全部阶段", QDialogButtonBox.ButtonRole.ActionRole)
            remove.setAutoDefault(False)
            remove.clicked.connect(lambda: self._apply(None))
        self.confirm = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self._mode_changed()
        self.flow.currentIndexChanged.connect(self._load_events)
        self.assign.currentIndexChanged.connect(self._availability)
        self._refresh_opening(flow=data.get("flowId"), event=data.get("assignEventId"), next_state=data.get("nextState"))
        self._roles_changed()

    def _action(self, title, callback):
        button = QPushButton(title)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        self.form.addRow(button)
        return button

    def _refresh_opening(self, *, flow=None, event=None, next_state=None):
        self.doc = self.project["document"]
        self.flow_map = flow_options(self.doc)
        opening = (self.doc.get("initialSetup") or {}).get("flowStart") or {}
        preferred = flow if flow in self.flow_map else next(iter(self.flow_map), None)
        _select(self.flow, [(key, key) for key in self.flow_map], preferred, "选择主流程")
        flow_states = self.flow_map.get(preferred, {}).get("states", [])
        _select(self.next_state, [(state, state) for state in flow_states
                                  if state != opening.get("entryState") or state == next_state],
                next_state, "留在开局第一步")
        self._load_events(selected=event)
        self.seat_count = len(players(self.doc))
        self._roles_changed()

    def _add_seats(self):
        suggested = sum(row["count"] for row in self.roles.rows)
        candidate = edit_seats(self.project, self, suggested=suggested or None)
        if candidate is not None:
            self.project = candidate
            self._refresh_opening(event=self.assign.currentData(), next_state=self.next_state.currentData())

    def _choose_opening(self):
        from .flow_rules_dialog import FlowRulesDialog
        from .rules_flow_dialog import FlowDialog

        if not self.doc.get("flows"):
            dialog = FlowDialog(self.project, self)
            try:
                if not dialog.exec() or not dialog.apply():
                    return
                self.project = dialog.project
                self._refresh_opening()
            finally:
                dialog.deleteLater()
        dialog = FlowRulesDialog(self.project, self)
        dialog.enabled.setChecked(True)
        try:
            if dialog.exec() and dialog.candidate is not None:
                self.project = dialog.candidate
                self._refresh_opening(event=self.assign.currentData(), next_state=self.next_state.currentData())
        finally:
            dialog.deleteLater()

    def _create_assignment(self):
        from .rules_event import edit_event

        opening = self.doc["initialSetup"]["flowStart"]
        name, accepted = QInputDialog.getText(self, "创建身份分配事件",
                                              f"在「{opening['entryState']}」发放身份。填写事件名称。")
        if not accepted:
            return
        result = edit_event(self.project, name, "create", {
            "flowId": opening["flowId"], "binding": {"state": opening["entryState"]},
        })
        if not result.ok:
            self.notice.setText(result.diagnostics[0].message)
            return
        self.project = result.package
        self._refresh_opening(event=name.strip(), next_state=self.next_state.currentData())

    def _factions_changed(self):
        self.roles.add.setText("新增角色")
        self.factions.add.setText("新增阵营")

    def _roles_changed(self):
        count = sum(row["count"] for row in self.roles.rows)
        self.role_count.setText(f"角色与人数（已配置 {count} / 共 {self.seat_count} 席）")
        self.factions.refresh(self.factions.list.currentRow())
        self._availability()

    def _is_free(self):
        return self.mode.currentData() == FREE_KIND

    def _mode_changed(self):
        free = self._is_free()
        section = self.section
        existing_version = (self.existing or {}).get("version")
        self.form.setRowVisible(self.mode, section in (None, "roles") and existing_version != FREE_KIND)
        self.form.setRowVisible(self.factions, free and section in (None, "roles", "ending"))
        for widget in (self.majority, self.opposition):
            self.form.setRowVisible(widget, not free and section in (None, "roles"))
        self.form.setRowVisible(self.win, not free and section in (None, "ending"))
        if free and not self.factions.rows and self.existing:
            old = self._legacy_factions()
            self.factions.rows = [dict(name=old["majority"], win="eliminate"),
                                  dict(name=old["opposition"], win=self.win.currentData())]
            self.factions.refresh()
        self._factions_changed()

    def _faction_summary(self, row):
        count = sum(role["count"] for role in self.roles.rows if role["faction"] == row["name"])
        suffix = f"（{len(row['targetGroups'])} 组）" if row.get("targetGroups") else ""
        return f"{row['name']} · {count} 人 · {FACTION_WINS[row['win']]}{suffix}"

    def _edit_faction(self, saved):
        names = {row["name"] for row in self.factions.rows}
        result = _read_dialog(FactionDialog(saved, names, self, roles=self.roles.rows,
                                            ending_only=self.section == "ending"))
        if result and saved and result["name"] != saved["name"]:
            for index, role in enumerate(self.roles.rows):
                if role["faction"] == saved["name"]:
                    self.roles.rows[index] = dict(role, faction=result["name"])
            self.roles.refresh(self.roles.list.currentRow())
        return result

    @staticmethod
    def _role_summary(row):
        return f"{row['id']} · {row['count']} 人 · {row['faction']} · {AUDIENCES.get(row['audience'], row['audience'])}"

    def _phase_step(self, row):
        step = self.prepared_steps.get((row["inputId"], row["eventId"]))
        if step is not None:
            return step
        opening = (self.doc.get("initialSetup") or {}).get("flowStart") or {}
        selection = input_options(self.doc).get((opening.get("flowId"), row["inputId"]), {})
        return selection.get("stateId", "未关联流程步骤")

    def _phase_summary(self, row):
        kind = row["kind"]
        summary = f"{PHASES.get(kind, kind)} · {self._phase_step(row)}"
        if kind == "vote":
            return f"{summary} · {_VOTE_LABELS.get(row['tie'], row['tie'])}"
        effect = row["effect"]
        label = (f"{len(row['effects'])} 项技能动作" if effect == ACTION_EFFECT else
                 DEFERRED_EFFECTS.get(effect, EFFECTS.get(effect, effect)))
        summary += f" · {row['roleId']} / {label}"
        if row.get("choiceGroup"):
            summary += " · 每轮选一"
        return summary

    def _phase_detail(self, row):
        lines = [self._phase_summary(row), f"输入编号：{row['inputId']}", f"结算事件：{row['eventId']}"]
        if group := row.get("choiceGroup"):
            lines.append(f"每轮选一组名：{group}")
        return "\n".join(lines)

    def _legacy_factions(self):
        return dict(majority=self.majority.text().strip(), opposition=self.opposition.text().strip())

    def _edit_role(self, saved):
        first_faction = None
        if not self._is_free():
            names = self._legacy_factions().values()
        elif self.factions.rows:
            names = (row["name"] for row in self.factions.rows)
        else:
            first_faction = _read_dialog(FactionDialog(None, set(), self, first_for_role=True))
            if first_faction is None:
                return None
            names = (first_faction["name"],)
        choices = tuple(dict.fromkeys(choice for choice in names if choice))
        other_roles = [row["id"] for row in self.roles.rows if row is not saved]
        role = _read_dialog(RoleDialog(saved, choices, self.seat_count, self, other_roles=other_roles))
        if role is not None and first_faction is not None:
            self.factions.rows.append(first_faction)
            self.factions.refresh(0)
        if role is not None and saved is not None and role["id"] != saved["id"]:
            for faction in self.factions.rows:
                if "targetGroups" in faction:
                    faction["targetGroups"] = [
                        [role["id"] if identifier == saved["id"] else identifier for identifier in group]
                        for group in faction["targetGroups"]
                    ]
            for phase in self._ordered_phases():
                if phase.get("roleId") == saved["id"]:
                    phase["roleId"] = role["id"]
            if self.section == "roles":
                self.skills.refresh(self.skills.list.currentRow())
            self.phases.refresh(self.phases.list.currentRow())
        return role

    def _phase_candidate(self, phases):
        # 只重建本次对话中仍在使用的步骤。移除新阶段时，原工程的声明保持原样。
        from .first_use_phase import prepare_phase

        candidate = self.project
        selected = {(row["inputId"], row["eventId"]) for row in phases}
        for pair, state in self.prepared_steps.items():
            if pair not in selected:
                continue
            result = prepare_phase(candidate, self.flow.currentData(), state)
            if not result.ok:
                self.notice.setText(result.diagnostics[0].message)
                return None
            if pair != (result.detail["inputId"], result.detail["eventId"]):
                self.notice.setText(f"「{state}」的选人或结算事件已变动，请重新选择这一步。")
                return None
            candidate = result.package
        return candidate

    def _read_phase(self, saved, *, skill_only=False):
        flow = self.flow.currentData()
        candidate = self._phase_candidate(self._ordered_phases())
        if candidate is None:
            return None
        inputs = phase_input_options(candidate["document"], flow)
        other_phases = [row for row in self._ordered_phases() if row is not saved]
        occupied = [inputs[row["inputId"]]["stateId"] for row in other_phases if row["inputId"] in inputs]
        staged_markers = dict(row["newMarker"] for row in other_phases if "newMarker" in row)
        choice_groups = [row["choiceGroup"] for row in other_phases if "choiceGroup" in row]
        dialog = RolePhaseDialog(
            candidate["document"], flow, self.roles.rows, saved, self, skill_only=skill_only, free=self._is_free(),
            project=candidate, occupied=occupied, staged_markers=staged_markers, choice_groups=choice_groups,
        )
        try:
            if not dialog.exec():
                return None
            pair = dialog.value["inputId"], dialog.value["eventId"]
            if dialog.prepared_pair == pair:
                self.prepared_steps[pair] = dialog.inputs[pair[0]]["stateId"]
            return dialog.value
        finally:
            dialog.deleteLater()

    def _edit_phase(self, saved):
        return self._read_phase(saved)

    def _sync_phase_selection(self):
        index = self.phases.list.currentRow()
        rows = self.phases.rows
        selected = 0 <= index < len(rows)
        self.insert_phase_button.setEnabled(self.phases.add.isEnabled() and selected)
        hint = "选中一项可在它前面新增，或用「上移」「下移」调整顺序。"
        if selected and rows[index]["kind"] == "death":
            if index == 0:
                hint = "前面没有阶段。请把死亡触发紧接在会导致出局的步骤后。"
            else:
                previous = rows[index - 1]
                step = self._phase_step(previous)
                effect = previous.get("effect")
                if previous["kind"] == "vote":
                    hint = f"响应上一步：{step}"
                elif effect in ("eliminate", "protect"):
                    label = DEFERRED_EFFECTS.get(effect) or EFFECTS[effect]
                    hint = f"响应上一步：{step}（{label}）"
                else:
                    hint = f"当前上一步：{step}。请把死亡触发紧接在会导致出局的步骤后。"
        self.phase_order_hint.setText(hint)

    def _insert_phase(self):
        index = self.phases.list.currentRow()
        if index < 0:
            return
        phase = self._read_phase(None)
        if phase is not None:
            self.phases.rows.insert(index, phase)
            self.phases.refresh(index)

    def _edit_skill(self, saved):
        phase = self._read_phase(saved["phase"] if saved else None, skill_only=True)
        return dict(index=saved["index"] if saved else None, phase=phase) if phase is not None else None

    def _ordered_phases(self):
        if self.section != "roles":
            return self.phases.rows
        skills = {row["index"]: row["phase"] for row in self.skills.rows if row["index"] is not None}
        ordered = []
        for index, phase in enumerate(self.phases.rows):
            if index in skills:
                ordered.append(skills[index])
            elif phase["kind"] != "skill":
                ordered.append(phase)
        return ordered + [row["phase"] for row in self.skills.rows if row["index"] is None]

    def _load_events(self, _index=None, *, selected=None):
        self.assignment_events = assignment_options(self.doc, self.flow.currentData())
        _select(self.assign, _event_rows(self.assignment_events), selected or self.assign.currentData(), "选择分配事件")
        self._availability()

    def _deferred_phase_prompt(self, phases):
        pending = False
        for phase in phases:
            effect = phase.get("effect")
            if effect == "protect":
                if not pending:
                    return "请把「保护目标并结算出局」排在对应的「暂记出局目标」之后。"
                pending = False
            elif pending and (phase["kind"] != "skill" or effect not in ("inspect", ACTION_EFFECT)):
                return "请把保护结算移到投票、出局或下一次暂记之前。两步之间可以安排查验或技能动作。"
            elif effect == "defer":
                pending = True
        return "请补上「保护目标并结算出局」，两步需一起应用。" if pending else ""

    def _availability(self):
        phases = self._ordered_phases()
        has_phases = bool(phases)
        if self.section in (None, "roles"):
            self.form.setRowVisible(self.next_state, not has_phases)
        opening = (self.doc.get("initialSetup") or {}).get("flowStart") or {}
        entry = opening.get("entryState")
        has_entry_input = entry and any(
            item["stateId"] == entry for (flow, _), item in input_options(self.doc).items()
            if flow == opening.get("flowId"))
        self.opening_hint.setText(
            f"身份分配事件在「{entry}」发放身份。" if entry else
            "开局第一步决定游戏一开始在哪发放身份。")
        self.create_assignment_button.setEnabled(bool(self.flow_map) and not has_entry_input)
        message = ""
        if self.section in ("phases", "ending") and not self.existing:
            message = "请先在「分配身份与技能」应用开局身份分配。"
        elif not self.seat_count:
            message = "点「批量创建玩家席位」填写总人数。"
        elif not self.flow_map:
            message = "点「设置开局流程与第一步」，选择主流程和发放身份的步骤。"
        elif self.flow.currentData() not in self.flow_map:
            message = "请选择角色使用的主流程。"
        elif has_entry_input:
            message = "开局第一步须先发放身份。请选一个没有多人提交的步骤，或移除该处的提交。"
        elif not self.assignment_events:
            message = "点「创建身份分配事件」，准备好开局发放身份的动作。"
        elif self.assign.currentData() not in self.assignment_events:
            message = "请选择开局用哪个事件发放身份。"
        self.phases.add.setEnabled(not message)
        self._sync_phase_selection()
        if self.section == "roles":
            self.skills.add.setEnabled(not message and bool(self.roles.rows))
        if not message and self.section in (None, "roles"):
            count = sum(row["count"] for row in self.roles.rows)
            if count != self.seat_count:
                message = f"角色人数合计为 {count}，请分配满 {self.seat_count} 个席位。"
        if not message and self._is_free() and self.section != "ending":
            message = self._deferred_phase_prompt(phases)
            if message and self.section == "roles":
                message += "可在「阶段顺序与投票」调整全部阶段。"
        self.confirm.setEnabled(not message)
        if not message and self.section == "ending" and not has_phases:
            message = "结束条件将在加入身份阶段后生效。"
        self.notice.setText(message)

    def _apply(self, draft):
        from .flow_rules import apply_flow_rules

        candidate = self._phase_candidate(draft["phases"] if draft is not None else [])
        if candidate is None:
            return
        if draft is not None:
            draft = deepcopy(draft)
            new_markers = dict(phase.pop("newMarker") for phase in draft["phases"] if "newMarker" in phase)
            for name, count in new_markers.items():
                configured = create_use_marker(candidate, name, count)
                if not configured.ok:
                    self.notice.setText(configured.diagnostics[0].message)
                    self.notice.setToolTip(str(configured.diagnostics[0]))
                    return
                candidate = configured.package
        if draft and (next_state := draft.get("nextState")):
            opening = deepcopy(self.doc["initialSetup"]["flowStart"])
            if not any(state["id"] == next_state for state in opening["states"]):
                opening["states"].append({"id": next_state, "actors": [], "input": "open", "enterEvents": []})
                configured = apply_flow_rules(candidate, opening)
                if not configured.ok:
                    self.notice.setText(configured.diagnostics[0].message)
                    return
                candidate = configured.package
        result = apply_secret_role_rules(candidate, draft)
        if not result.ok:
            self.notice.setText(result.diagnostics[0].message)
            self.notice.setToolTip(str(result.diagnostics[0]))
            return
        self.value = result
        super().accept()

    def accept(self):
        if not self.confirm.isEnabled():
            return
        draft = deepcopy(dict(self.existing or {}))
        if self.section in (None, "roles"):
            draft.update(flowId=self.flow.currentData(), assignEventId=self.assign.currentData(),
                         roles=self.roles.rows)
        if self.section in (None, "ending"):
            draft["revealOnDeath"] = self.reveal.isChecked()
        draft.setdefault("revealOnDeath", self.reveal.isChecked())
        phases = self._ordered_phases()
        draft["phases"] = phases
        if self._is_free():
            draft.update(version=FREE_KIND, factions=self.factions.rows)
            draft.pop("oppositionWin", None)
        else:
            if phases:
                draft["version"] = KIND if any(row["kind"] == "vote" for row in phases) else "stages/1"
            else:
                draft["version"] = "assignment/1"
            draft.update(factions=self._legacy_factions(), oppositionWin=self.win.currentData())
        if phases:
            draft.pop("nextState", None)
        else:
            draft["nextState"] = self.next_state.currentData()
        self._apply(draft)


def show_secret_role_editor(window, section=None):
    project = window.applied
    if not project or not supported(project):
        window._set_status("请新建或打开双 0.2.12 工程。", error=True)
        return False
    result = _read_dialog(SecretRoleDialog(project, window, section=section))
    if result is None or result.package == project:
        return False
    title, _ = _SECTIONS[section]
    if window.applied is not project:
        window._set_status(f"工程已经变化，请重新打开「{title}」。", error=True)
        return False
    window._adopt_agent(result.package)
    window._set_status(f"{title}已应用到工程草稿。请保存、重新编译与开局。")
    return True
