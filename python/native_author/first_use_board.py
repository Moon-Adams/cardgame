"""Prepare a map and its first board through the existing author operations."""
from copy import deepcopy

from PySide6.QtWidgets import QLabel, QCheckBox, QLineEdit, QPlainTextEdit, QSpinBox

from .first_use_seats import player_count
from .host_fields_dialog import _choices
from .host_lifecycle_dialog import _read_id
from .material_document import Diagnostic, EditResult, empty_material_package
from .match_options import match_option_definitions
from .movement_rules import routes
from .pattern_dialog import _FormDialog
from . import material_maps, rules_definitions, rules_material_instances


def board_region_name(board, stop):
    return f"{board}-{stop}"


def _problem(message):
    return EditResult(None, [Diagnostic("$.document", message)])


def _occupied(project):
    setup = project["document"].get("initialSetup") or {}
    return {row["id"] for row in match_option_definitions(project)} | {
        row["id"] for key in ("cards", "materials") for row in setup.get(key, ())
    }


def _local_map(project, board):
    document = project["document"]
    instances = (document.get("initialSetup") or {}).get("materials", ())
    identifier = next((row["definitionId"] for row in instances if row["id"] == board), None)
    matching = [row for row in instances if row["definitionId"] == identifier]
    if len(matching) != 1 or any(row["mapId"] == board for row in routes(project)):
        return None
    return next((row for row in document.get("definitions", ())
                 if row["id"] == identifier and (row.get("body") or {}).get("materialKind") == "map"), None)


def extendable_boards(project):
    setup = project["document"].get("initialSetup") or {}
    return [row["id"] for row in setup.get("materials", ()) if _local_map(project, row["id"]) is not None]


def new_route_regions(project, board, locations):
    occupied = _occupied(project)
    mapping = {}
    for location in locations:
        name = base = board_region_name(board, location)
        suffix = 1
        while name in occupied:
            suffix += 1
            name = f"{base}-{suffix}"
        mapping[location] = name
        occupied.add(name)
    return mapping


def prepare_regions(project, capacities):
    candidate = project
    occupied = _occupied(candidate)
    for name, capacity in capacities.items():
        if name in occupied:
            return _problem(f"地点区域「{name}」已存在。可取消生成区域，稍后在路线中手工选择。")
        region = rules_definitions.edit_definition(candidate, "region", name, {"capacity": capacity})
        if not region.ok:
            return region
        candidate = region.package
        occupied.add(name)
    return EditResult(candidate)


def prepare_board(project, board, locations, *, capacity=None, extend=False):
    try:
        board = _read_id(board, "棋盘名称")
    except ValueError as error:
        return _problem(str(error))

    if extend:
        original = _local_map(project, board)
        if original is None:
            return _problem("只可为此工程中未配置路线、单独使用的棋盘追加地点。")
        template = original["id"]
    else:
        original = None
        if len(locations) < 2:
            return _problem("请至少填写两个地点，才能组成路线。")
        template = f"{board}-模板"
        occupied = _occupied(project)
        if board in occupied or template in occupied:
            return _problem("棋盘名称或生成的模板名已存在，请另取名称。")

    package = empty_material_package("board-materials", None)
    if original is not None:
        package["materials"].append({"id": template, "kind": "material", "body": deepcopy(original["body"])})
    prepared = material_maps.edit_map(package, template, locations, "append" if extend else "create")
    if not prepared.ok:
        return prepared
    candidate = deepcopy(project)
    definitions = candidate["document"]["definitions"]
    definition = prepared.package["materials"][0]
    if original is None:
        definitions.append(definition)
        registered = rules_material_instances.edit_instances(candidate, template, [board], operation="append")
        if not registered.ok:
            return registered
        candidate = registered.package
    else:
        index = next(index for index, row in enumerate(definitions) if row["id"] == template)
        definitions[index]["body"] = definition["body"]

    if capacity is not None:
        regions = prepare_regions(candidate, {board_region_name(board, location): capacity for location in locations})
        if not regions.ok:
            return regions
        candidate = regions.package
    from .rules_document import validate_rules_project
    diagnostics = validate_rules_project(candidate)
    return EditResult(None if diagnostics else candidate, diagnostics, {"mapId": board})


class BoardSetupDialog(_FormDialog):
    def __init__(self, project, parent, *, append_to=None):
        self.project, self.extending = project, append_to is not None
        title = "追加棋盘地点" if self.extending else "创建棋盘和地点"
        super().__init__(title, "棋盘是开局时在桌上使用的一张地图。按棋子经过的顺序填写地点，每行一个。",
                         parent, width=535, height=510, accept="暂存地点" if self.extending else "暂存棋盘")
        if self.extending:
            self.board = _choices({})
            self.board.addItems(append_to)
            self.board.currentTextChanged.connect(self._preview)
        else:
            self.board = QLineEdit()
            self.board.setPlaceholderText("例如 主棋盘")
            self.board.textChanged.connect(self._preview)
        self.board.setAccessibleName("棋盘名称")
        self.form.addRow("棋盘名称", self.board)
        self.locations = QPlainTextEdit()
        self.locations.setAccessibleName("地图地点")
        self.locations.setPlaceholderText('起点\n中转站\n终点')
        self.locations.setMaximumHeight(120)
        self.locations.setTabChangesFocus(True)
        self.locations.textChanged.connect(self._preview)
        self.form.addRow("地点（每行一个）", self.locations)
        self.regions = QCheckBox("为新地点创建各自的区域")
        self.regions.setChecked(True)
        self.regions.toggled.connect(self._preview)
        self.form.addRow(self.regions)
        self.capacity = QSpinBox()
        self.capacity.setRange(1, 2**31 - 1)
        self.capacity.setValue(max(1, player_count(project)))
        self.capacity.valueChanged.connect(self._preview)
        self.form.addRow("每个区域可容纳的物料数", self.capacity)
        self.template_hint = QLabel()
        self.template_hint.setWordWrap(True)
        self.form.addRow(self.template_hint)
        self.region_preview = QPlainTextEdit()
        self.region_preview.setAccessibleName("将创建的区域名称")
        self.region_preview.setReadOnly(True)
        self.region_preview.setMaximumHeight(90)
        self.region_preview.setTabChangesFocus(True)
        self.form.addRow("将创建的区域", self.region_preview)
        self._preview()

    def _board_name(self):
        return (self.board.currentText() if self.extending else self.board.text()).strip()

    def _locations(self):
        return [line.strip() for line in self.locations.toPlainText().splitlines() if line.strip()]

    def _preview(self):
        name = self._board_name()
        self.form.setRowVisible(self.capacity, self.regions.isChecked())
        self.form.setRowVisible(self.region_preview, self.regions.isChecked())
        self.region_preview.setPlainText('\n'.join(board_region_name(name, stop) for stop in self._locations())
                                         if name else "")
        if self.extending:
            self.template_hint.setText("新地点追加在现有地点之后。原地点及导入的地图模板保持原样。")
        elif name:
            self.template_hint.setText(f"将在本工程创建模板「{name}-模板」和一张棋盘「{name}」。")
        else:
            self.template_hint.clear()

    def accept(self):
        result = prepare_board(self.project, self._board_name(), self._locations(),
                               capacity=self.capacity.value() if self.regions.isChecked() else None,
                               extend=self.extending)
        if not result.ok:
            self.notice.setText(result.diagnostics[0].message)
            self.notice.setToolTip(str(result.diagnostics[0]))
            return
        self.value = result
        super().accept()

class RouteRegionDialog(_FormDialog):
    def __init__(self, project, board, locations, parent):
        super().__init__("补齐地点区域", "每个缺少区域的地点会分配一个新区域。已选区域与到达事件会保留。",
                         parent, width=505, height=345, accept="暂存并分配区域")
        self.mapping = new_route_regions(project, board, locations)
        self.preview = QPlainTextEdit(chr(10).join(f"{location} → {name}" for location, name in self.mapping.items()))
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName("地点与将创建的区域")
        self.preview.setTabChangesFocus(True)
        self.form.addRow(self.preview)
        self.capacity = QSpinBox()
        self.capacity.setRange(1, 2**31 - 1)
        self.capacity.setValue(max(1, player_count(project)))
        self.form.addRow("每个区域可容纳的物料数", self.capacity)

    def accept(self):
        self.value = self.capacity.value()
        super().accept()
