"""只读查看试跑回执及该次运行所用的作者规则。"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit,
    QSplitter, QVBoxLayout, QWidget,
)


@dataclass(frozen=True)
class Source:
    path: str
    value: object


@dataclass(frozen=True)
class Receipt:
    label: str
    path: str
    value: object
    sources: tuple[Source, ...]


def _mapping(value):
    return value if isinstance(value, Mapping) else {}


def _entries(value):
    if isinstance(value, (list, tuple)):
        yield from ((i, item) for i, item in enumerate(value) if isinstance(item, Mapping))


def _by_id(items, parent, identifier):
    if not isinstance(identifier, str) or not identifier:
        return None
    matches = [Source(f"{parent}[{i}]", item) for i, item in _entries(items)
               if item.get("id") == identifier]
    return matches[0] if len(matches) == 1 else None


def _named(document, collection, identifier):
    return _by_id(document.get(collection), collection, identifier)


def _exit(document, flow_id, state, identifier):
    if not identifier or not flow_id:
        return None
    matches = []
    for collection in ("queries", "patterns"):
        for i, item in _entries(document.get(collection)):
            for j, exit_ in _entries(_mapping(item.get("expression")).get("exits")):
                if (exit_.get("flow") == flow_id and exit_.get("id") == identifier
                        and (state is None or exit_.get("state") == state)):
                    matches.append(Source(f"{collection}[{i}].expression.exits[{j}]", exit_))
    return matches[0] if len(matches) == 1 else None


def _round(document, flow_id, reply):
    # 普通试玩的所有提交使用同一流程。历史回包未带 stateId 时，只解析唯一声明。
    flow = _named(document, "flows", flow_id)
    if flow is None or reply.get("status") != "accepted":
        return None
    rounds = list(_entries(flow.value.get("inputRounds")))
    if reply.get("stateId"):
        rounds = [(i, item) for i, item in rounds if item.get("stateId") == reply["stateId"]]
    if len(rounds) != 1:
        return None
    i, declaration = rounds[0]
    if reply.get("player") not in (declaration.get("participantRefs") or []):
        return None
    return Source(f"{flow.path}.inputRounds[{i}]", declaration)


def _placement(document, identifier):
    setup = _mapping(document.get("initialSetup"))
    matches = [Source(f"initialSetup.placements[{i}]", value)
               for i, value in _entries(setup.get("placements"))
               if value.get("member") == identifier]
    return matches[0] if len(matches) == 1 else None


def _region(document, identifier):
    definition = _named(document, "definitions", identifier)
    return definition if definition and definition.value.get("kind") == "region" else None


def _segment(event, segment, plan_source):
    if event is None or plan_source != "author" or segment not in ("payment", "result"):
        return None
    key = f"{segment}InvocationIds"
    fields = _mapping(event.value.get("segments"))
    if key not in fields:
        return None
    return Source(f"{event.path}.segments.{key}", fields[key])


def build_receipts(document, result):
    """保留原始记录位置，只将可唯一确认的快照位置作为来源。"""
    rows = []

    def add(label, path, value, *sources):
        unique = {source.path: source for source in sources if source is not None}
        rows.append(Receipt(label, path, value, tuple(unique.values())))

    def flow_steps(steps, path, flow_id, state):
        for i, item in _entries(steps):
            conflicts = item.get("conflicted")
            ids = [item.get("exitId")]
            if isinstance(conflicts, (list, tuple)):
                ids.extend(conflicts)
            sources = [_exit(document, flow_id, state, identifier) for identifier in ids]
            add(f"流程步骤 · {path}[{i}]", f"{path}[{i}]", item, *sources)
            # 普通步骤获选后，下一步的源态是这个唯一出口的目标。
            # 输入操作可在两段路径之间另行推进，遇到停止步骤后清空已知状态。
            selected = item.get("selected")
            if (item.get("kind") == "awarded" and isinstance(selected, (list, tuple))
                    and ids[0] in selected and sources[0]):
                state = sources[0].value.get("target")
            else:
                state = None

    result = _mapping(result)
    run = _mapping(result.get("run"))
    if run:
        flow_id = run.get("flowId")
        flow_steps(run.get("path"), "run.path", flow_id, run.get("before"))
        for i, turn in _entries(run.get("turns")):
            flow_steps(turn.get("steps"), f"run.turns[{i}].steps", flow_id, turn.get("before"))
        for i, reply in _entries(run.get("invocations")):
            identifier = reply.get("invocationSpecId")
            invocation = _named(document, "invocations", identifier)
            event = _named(document, "events", invocation.value.get("eventId")) if invocation else None
            add(f"方法回执 · {identifier or i}", f"run.invocations[{i}]", reply, invocation, event)
        for i, reply in _entries(run.get("inputReplies")):
            add(f"输入回执 · {reply.get('player') or i}", f"run.inputReplies[{i}]", reply,
                _round(document, reply.get("flowId") or flow_id, reply))
        for i, batch in _entries(run.get("inputBatches")):
            executed = batch.get("executed")
            event_ids = executed if isinstance(executed, (list, tuple)) else ()
            add(f"输入封印后执行 · {i}", f"run.inputBatches[{i}]", batch,
                *(_named(document, "events", identifier) for identifier in event_ids))

        if isinstance(run.get("beforeRegions"), Mapping) and isinstance(run.get("regions"), Mapping):
            for group, label in (("regions", "区域"), ("placements", "摆放")):
                before = run["beforeRegions"].get(group)
                after = run["regions"].get(group)
                if not isinstance(before, Mapping) or not isinstance(after, Mapping):
                    continue
                for identifier in dict.fromkeys((*before, *after)):
                    if identifier in before and identifier in after and before[identifier] == after[identifier]:
                        continue
                    key = json.dumps(identifier, ensure_ascii=False)
                    paths = (f"run.beforeRegions.{group}[{key}]", f"run.regions.{group}[{key}]")
                    delta = {path: side[identifier] for path, side in zip(paths, (before, after))
                             if identifier in side}
                    source = (_region(document, identifier) if group == "regions"
                              else _placement(document, identifier))
                    add(f"{label}差量 · {identifier}", " ↔ ".join(paths), delta, source)

    executions = {item.get("itemId"): item for _, item in _entries(result.get("executions"))}
    for i, item in _entries(result.get("executions")):
        event = _named(document, "events", item.get("eventId"))
        commits = [record for _, record in _entries(result.get("regionCommitRecords"))
                   if record.get("itemId") == item.get("itemId")]
        paths = []
        stages = {}
        diagnostic = _mapping(item.get("diagnostic"))
        for phase, name in (("payment", "支付"), ("result", "结果")):
            segment = _segment(event, phase, result.get("planSource"))
            if segment is None:
                continue
            paths.append(segment)
            committed = next((r for r in commits if r.get("segment") == phase), None)
            if committed:
                stages[name] = "已提交 · " + committed["id"]
            elif diagnostic.get("segment") == phase or item.get("segmentStatus") == phase + "_error":
                stages[name] = "失败 · " + str(diagnostic.get("reason") or item["segmentStatus"])
            else:
                stages[name] = "未提交" if segment.value else "无动作"
            for identifier in segment.value or ():
                call = _named(document, "invocations", identifier)
                if call:
                    paths.append(call)
                    ref = _mapping(call.value.get("expansionBinding")).get("definitionId")
                    if ref:
                        paths.append(_by_id(_mapping(document.get("actionExpansion")).get("definitions"),
                                            "actionExpansion.definitions", ref))
        outcome = "成功" if item.get("phase") == "completed" else "失败"
        add(f"玩家执行 · {item['eventId']} · {outcome} · {item['executionRef']}", f"executions[{i}]",
            {**stages, **item}, *paths, event)
    trace_key = "traceAll" if isinstance(result.get("traceAll"), (list, tuple)) else "trace"
    for i, item in _entries(result.get(trace_key)):
        identifier = item.get("eventId")
        event = _named(document, "events", identifier)
        add(f"事件执行 · {identifier or i} / {item.get('phase') or '未提供阶段'}",
            f"{trace_key}[{i}]", item, _segment(event, item.get("phase"), result.get("planSource")), event)
    for i, record in _entries(result.get("regionCommitRecords")):
        identifier = record.get("eventId")
        event = _named(document, "events", identifier)
        segment = _segment(event, record.get("segment"), result.get("planSource"))
        execution = executions.get(record.get("itemId"))
        if execution:
            record = dict(record, executionRef=execution["executionRef"])
        add(f"区域提交 · {identifier or i}", f"regionCommitRecords[{i}]", record, segment, event)
        for j, change in _entries(record.get("regions")):
            region_id = change.get("regionId")
            add(f"区域差量 · {region_id or j}", f"regionCommitRecords[{i}].regions[{j}]", change,
                segment, event, _region(document, region_id))
    return rows


class ReceiptSourceDialog(QDialog):
    def __init__(self, document, result, parent=None):
        super().__init__(parent)
        self.setWindowTitle("运行记录与规则来源")
        self.resize(750, 570)
        self._receipts = build_receipts(deepcopy(dict(_mapping(document))), deepcopy(dict(_mapping(result))))
        layout = QVBoxLayout(self)
        self.records = QComboBox()
        self.records.setAccessibleName("运行记录")
        for receipt in self._receipts:
            self.records.addItem(receipt.label)
        if not self._receipts:
            self.records.addItem("此回包没有可查看的运行记录")
            self.records.setEnabled(False)
        layout.addWidget(self.records)

        panels = QSplitter(Qt.Orientation.Vertical)
        layout.addWidget(panels, 1)
        raw_panel = QWidget()
        raw_layout = QVBoxLayout(raw_panel)
        self.record_path = QLabel()
        self.record_path.setTextFormat(Qt.TextFormat.PlainText)
        self.record_path.setWordWrap(True)
        self.record_value = QPlainTextEdit(readOnly=True)
        self.record_value.setAccessibleName("记录原值")
        raw_layout.addWidget(self.record_path)
        raw_layout.addWidget(self.record_value)
        panels.addWidget(raw_panel)

        source_panel = QWidget()
        source_layout = QVBoxLayout(source_panel)
        source_layout.addWidget(QLabel("本次运行使用的规则快照"))
        self.source_paths = QComboBox()
        self.source_paths.setAccessibleName("规则快照中的位置")
        source_layout.addWidget(self.source_paths)
        self.source_value = QPlainTextEdit(readOnly=True)
        self.source_value.setAccessibleName("规则快照原值")
        source_layout.addWidget(self.source_value)
        panels.addWidget(source_panel)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.records.currentIndexChanged.connect(self._select_record)
        self.source_paths.currentIndexChanged.connect(self._select_source)
        self._select_record(self.records.currentIndex())

    def _select_record(self, index):
        self.source_paths.clear()
        if not 0 <= index < len(self._receipts):
            self.source_paths.setEnabled(False)
            return
        receipt = self._receipts[index]
        self.record_path.setText(receipt.path)
        self.record_value.setPlainText(json.dumps(receipt.value, ensure_ascii=False, indent=2))
        self.source_paths.setEnabled(bool(receipt.sources))
        for source in receipt.sources:
            self.source_paths.addItem(source.path, json.dumps(source.value, ensure_ascii=False, indent=2))
        if not receipt.sources:
            self.source_paths.addItem("此记录无法在规则快照中唯一定位")
        self._select_source(self.source_paths.currentIndex())

    def _select_source(self, index):
        self.source_value.setPlainText(self.source_paths.itemData(index) or "")
