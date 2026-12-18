"""Read-only, in-memory route trials for the author material workspace."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QGridLayout, QHBoxLayout, QLabel,
    QListWidget, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from rules_v1.domain import match as match_domain
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.instance import MatchState
from rules_v1.query.map import MapState
from rules_v1.runtime.movement import (
    StepWork, advance, begin_move, is_complete, location_work_key,
)

from .card_ui import apply_theme, tone
from .material_maps import _raw_locations, material_kind_of
from .material_profile import PROFILE_KEY, ROUTES

MAX_STEPS = 256
_ACTOR = "author-trial"


@dataclass
class _Run:
    start: str
    steps: int
    direction: str = "next"
    targets: tuple[str, ...] = ()
    moved: int = 0

    @property
    def active(self) -> bool:
        return 0 < self.moved < len(self.targets)


@dataclass
class _Board:
    route: MapState
    caption: str
    state: MatchState
    runs: dict[str, _Run] = field(default_factory=dict)

    def ensure_region(self, state: MatchState, location: str) -> MatchState:
        if location in state.regions:
            return state
        return match_domain.create_region(state, location, "trial-location")

    def place(self, pawn: str, location: str) -> None:
        candidate = self.ensure_region(self.state, location)
        current = candidate.placements.get(pawn)
        if current is None:
            candidate = match_domain.insert_unplaced(candidate, pawn, location)
        elif current.region_id != location:
            candidate = match_domain.transfer_members(candidate, current.region_id, location, (pawn,))
        self.state = candidate


def _profile(body: Mapping[str, Any]) -> Mapping[str, Any]:
    value = body.get(PROFILE_KEY)
    return value if isinstance(value, Mapping) else {}


class MapTrial(QWidget):
    """Try template movement without executing game events or editing the package."""

    def __init__(self, package: Mapping[str, Any], selected_id: str | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("mapTrial")
        self._boards: dict[str, _Board] = {}
        self._map_problems: dict[str, str] = {}
        self._defaults: dict[str, int] = {}
        self._invalid_defaults: set[str] = set()
        self._board: _Board | None = None
        self._run: _Run | None = None
        self._painted_position: str | None = None
        self._locations = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)

        inputs = QGridLayout()
        self._map = self._combo("trialMap")
        self._pawn = self._combo("trialPawn")
        self._start = self._combo("trialStart")
        self._direction = self._combo("trialDirection")
        self._direction.addItem("正向", "next")
        self._direction.addItem("反向", "prev")
        self._steps = QSpinBox()
        self._steps.setObjectName("trialSteps")
        self._steps.setRange(0, MAX_STEPS)
        self._steps.setToolTip(f"每次最多试走 {MAX_STEPS} 步。")
        for row, column, name, widget in (
            (0, 0, "地图", self._map),
            (0, 2, "棋子", self._pawn),
            (1, 0, "起点", self._start),
            (1, 2, "方向", self._direction),
            (2, 0, "步数", self._steps),
        ):
            label = QLabel(name)
            label.setBuddy(widget)
            widget.setAccessibleName(name)
            inputs.addWidget(label, row, column)
            inputs.addWidget(widget, row, column + 1)
        inputs.setColumnStretch(1, 1)
        inputs.setColumnStretch(3, 1)
        layout.addLayout(inputs)

        overview = QHBoxLayout()
        route_panel = QVBoxLayout()
        self._route_label = self._label("地点顺序", "section")
        route_panel.addWidget(self._route_label)
        self._route = QListWidget()
        self._route.setObjectName("trialRoute")
        self._route.setAccessibleName("按正向顺序排列的地点")
        self._route.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._route.setMinimumHeight(76)
        route_panel.addWidget(self._route, 1)
        overview.addLayout(route_panel, 1)

        progress_panel = QVBoxLayout()
        progress_panel.addWidget(self._label("试走进度", "section"))
        self._progress = self._label("", "trialProgress")
        self._history = self._label("", "trialHistory")
        progress_panel.addWidget(self._progress)
        progress_panel.addWidget(self._history)
        progress_panel.addStretch(1)
        overview.addLayout(progress_panel, 1)
        layout.addLayout(overview, 1)

        self._message = self._label("", "trialMessage")
        layout.addWidget(self._message)
        actions = QHBoxLayout()
        self._reset = QPushButton("复位")
        self._step = QPushButton("走一步")
        self._finish = QPushButton("走完")
        self._finish.setProperty("accent", True)
        for button, name in (
            (self._reset, "trialReset"), (self._step, "trialStep"), (self._finish, "trialFinish"),
        ):
            button.setObjectName(name)
        actions.addWidget(self._reset)
        actions.addWidget(self._step)
        actions.addWidget(self._finish)
        inputs.addLayout(actions, 2, 2, 1, 2)

        for material in package.get("materials") or ():
            if not isinstance(material, Mapping):
                continue
            key = material.get("id")
            body = material.get("body")
            if not isinstance(key, str) or not key or not isinstance(body, Mapping):
                continue
            kind = material_kind_of(body)
            if kind == "map":
                self._add_map(key, body)
            elif kind == "pawn":
                steps = _profile(body).get("moveSteps", 1)
                if type(steps) is not int or not 0 <= steps <= MAX_STEPS:
                    self._invalid_defaults.add(key)
                    steps = 0
                self._defaults[key] = steps
                self._pawn.addItem(key, key)

        for combo in (self._map, self._pawn):
            index = combo.findData(selected_id) if selected_id is not None else -1
            if index >= 0:
                combo.setCurrentIndex(index)
        self._map.currentIndexChanged.connect(self._select)
        self._pawn.currentIndexChanged.connect(self._select)
        self._start.currentIndexChanged.connect(self._reset_run)
        self._direction.currentIndexChanged.connect(self._update_inputs)
        self._steps.valueChanged.connect(self._update_inputs)
        self._reset.clicked.connect(self._reset_run)
        self._step.clicked.connect(lambda: self._move(one_step=True))
        self._finish.clicked.connect(lambda: self._move(one_step=False))
        if parent is None:
            apply_theme(self)
        self._select()

    @staticmethod
    def _label(text: str, name: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    @staticmethod
    def _combo(name: str) -> QComboBox:
        combo = QComboBox()
        combo.setObjectName(name)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(8)
        return combo

    def _add_map(self, key: str, body: Mapping[str, Any]) -> None:
        self._map.addItem(key, key)
        locations, problems = _raw_locations(body, "map")
        if problems:
            self._map_problems[key] = "请在地图中设置至少一个非空且不重复的地点，地点需为文本。"
            return
        route_type = _profile(body).get("routeType")
        if route_type is None:
            caption = "直线（默认）"
        elif isinstance(route_type, str) and route_type in ROUTES:
            caption = ROUTES[route_type]
        else:
            self._map_problems[key] = "请将地图的路线类型改为直线或环形。"
            return
        route = MapState(key, tuple(locations), is_ring=route_type == "loop")
        state = MatchState(match_id="author-map-trial", package_ref="local-trial",
                           semantic_version="1.0.0")
        self._boards[key] = _Board(route, caption, state)

    def _select(self) -> None:
        board = self._boards.get(self._map.currentData())
        pawn = self._pawn.currentData()
        self._board = board
        self._run = None
        if board and pawn:
            if pawn not in board.runs:
                start = board.route.locations[0]
                board.place(pawn, start)
                board.runs[pawn] = _Run(start, self._defaults[pawn])
            self._run = board.runs[pawn]

        self._start.blockSignals(True)
        self._direction.blockSignals(True)
        self._steps.blockSignals(True)
        self._start.clear()
        self._route.clear()
        self._locations.clear()
        self._painted_position = None
        if board:
            suffix = " · 末地点接回首地点" if board.route.is_ring else ""
            self._route_label.setText(f"{board.caption}{suffix}")
            for index, location in enumerate(board.route.locations):
                self._start.addItem(location, location)
                title = f"{index + 1}. {location}"
                self._route.addItem(title)
                self._locations[location] = (self._route.item(index), title)
        else:
            self._route_label.setText("地点顺序")
        if self._run:
            self._start.setCurrentIndex(self._start.findData(self._run.start))
            self._direction.setCurrentIndex(self._direction.findData(self._run.direction))
            self._steps.setValue(self._run.steps)
        else:
            self._steps.setValue(0)
        self._steps.blockSignals(False)
        self._direction.blockSignals(False)
        self._start.blockSignals(False)

        self._update_view()
        self._show_message(self._guide())

    def _guide(self) -> str:
        if self._map.count() == 0:
            return "请先在物料编辑器中新建地图并添加地点。"
        if self._board is None:
            return self._map_problems.get(self._map.currentData(), "请选择可用的地图。")
        if self._pawn.count() == 0:
            return "请先在物料编辑器中新建棋子模板。"
        if len(self._board.route.locations) == 1:
            return "请添加另一个地点后再试走。"
        if self._run.active:
            return "可以继续走，或复位回到所选起点。"
        if self._run.steps == 0:
            if self._pawn.currentData() in self._invalid_defaults:
                return f"模板的默认步数超出试走范围。请输入 1 至 {MAX_STEPS} 步。"
            return "请输入至少 1 步。"
        return "选择起点、方向和步数后开始试走。"

    def _update_inputs(self) -> None:
        run = self._run
        if run is None or run.active:
            return
        if run.steps != self._steps.value() or run.direction != self._direction.currentData():
            run.targets = ()
            run.moved = 0
        run.steps = self._steps.value()
        run.direction = self._direction.currentData()
        self._update_view()
        self._show_message(self._guide())

    def _reset_run(self) -> None:
        if self._run is None:
            return
        self._run.start = self._start.currentData()
        self._run.targets = ()
        self._run.moved = 0
        self._board.place(self._pawn.currentData(), self._run.start)
        self._update_view()
        self._show_message("已复位到所选起点。")

    def set_roll(self, total: int) -> None:
        """Use an explicitly chosen roll as the step count without moving a pawn."""
        if type(total) is not int or total <= 0:
            self._show_message("掷骰结果须为正整数才能用于试走。", error=True)
            return
        if total > MAX_STEPS:
            self._show_message(f"掷骰结果超过试走上限 {MAX_STEPS} 步。", error=True)
            return
        if self._run is None or len(self._board.route.locations) < 2:
            self._show_message(self._guide(), error=True)
            return
        if self._run.active:
            self._show_message("请走完当前路线或先复位，再使用掷骰结果。", error=True)
            return
        self._run.targets = ()
        self._run.moved = 0
        self._steps.setValue(total)
        self._update_view()
        self._show_message(f"已采用掷骰结果 {total} 步，点击试走按钮开始。")

    def _move(self, *, one_step: bool) -> None:
        board, run = self._board, self._run
        if board is None or run is None or run.steps == 0 or len(board.route.locations) < 2:
            return
        pawn = self._pawn.currentData()
        state = board.state
        if run.active:
            targets, moved = run.targets, run.moved
        else:
            source = state.placements[pawn].region_id
            try:
                targets = tuple(board.route.walk(source, run.direction, run.steps))
            except BusinessFailure:
                self._show_message("当前方向的剩余地点不足。请减少步数、调整方向或复位。", error=True)
                return
            moved = 0
        destination = moved + 1 if one_step else len(targets)
        try:
            for target in targets[moved:destination]:
                state = board.ensure_region(state, target)
                # One adjacent target per kernel move preserves intentional ring laps.
                progress = begin_move(state, pawn, board.route, target, {pawn: _ACTOR}, _ACTOR,
                                      uuid4().hex)
                state, progress, work = advance(state, progress, StepWork())
                work = work.settle(location_work_key(progress))
                if not is_complete(progress, work):
                    raise BusinessFailure("BUSINESS-001", "trial step did not complete")
        except BusinessFailure:
            self._show_message("移动未完成，位置和进度已保留。请检查路线后重试。", error=True)
            return
        board.state = state
        run.targets = targets
        run.moved = destination
        self._update_view()
        if run.active:
            self._show_message(self._guide())
        else:
            self._show_message("本次试走已完成。再次试走将从当前位置出发。")

    def _update_view(self) -> None:
        board, run = self._board, self._run
        can_move = run is not None and len(board.route.locations) >= 2
        active = run is not None and run.active
        self._map.setEnabled(self._map.count() > 0)
        self._pawn.setEnabled(self._pawn.count() > 0)
        self._start.setEnabled(run is not None and not active)
        self._direction.setEnabled(can_move and not active)
        self._steps.setEnabled(can_move and not active)
        self._reset.setEnabled(run is not None)
        self._step.setEnabled(can_move and run.steps > 0)
        self._finish.setEnabled(can_move and run.steps > 0)
        if run is None:
            self._progress.setText("请选择地图和棋子。")
            self._history.clear()
            return

        position = board.state.placements[self._pawn.currentData()].region_id
        if position != self._painted_position:
            if self._painted_position in self._locations:
                previous, title = self._locations[self._painted_position]
                previous.setText(title)
            current, title = self._locations[position]
            current.setText(f"当前 · {title}")
            self._route.scrollToItem(current)
            self._painted_position = position
        remaining = (len(run.targets) - run.moved) if run.targets else run.steps
        self._progress.setText(f"当前位置  {position}\n已走  {run.moved} 步   剩余  {remaining} 步")
        if run.moved == 0:
            self._history.clear()
        else:
            recent = run.targets[max(run.moved - 6, 0):run.moved]
            title = "最近经过" if run.moved > len(recent) else "经过地点"
            self._history.setText(f"{title}  {' → '.join(recent)}")

    def _show_message(self, message: str, *, error: bool = False) -> None:
        self._message.setText(message)
        tone(self._message, "error" if error else "")


__all__ = ["MapTrial"]
