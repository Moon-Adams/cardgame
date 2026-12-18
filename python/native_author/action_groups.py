"""Author operations for 0.2.12 action definitions and event placements."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping

from . import material_document as md
from . import rules_document as rd

VERSION = "0.2.12"
SEGMENTS = {"payment": "paymentInvocationIds", "result": "resultInvocationIds"}
DEFINITION_KINDS = {"compose": "组合动作", "special": "牌专属动作"}


def _failure(path: str, message: str) -> md.EditResult:
    return md.EditResult(None, [md.Diagnostic(path, message)])


def preview_upgrade(project: Mapping[str, Any]) -> md.EditResult:
    """Prepare a new candidate without modifying the old project or its file."""
    doc = project.get("document", {})
    if (doc.get("schemaVersion"), doc.get("semanticVersion")) != ("0.2.11", "0.2.11"):
        return _failure("$.document.schemaVersion", "只支持从 0.2.11 规则与语义版本升级")
    diagnostics = rd.validate_rules_project(project)
    if diagnostics:
        return md.EditResult(None, diagnostics)
    prior_problem = rd._final_candidate_problem(project)
    if prior_problem:
        return _failure("$", prior_problem)
    candidate = deepcopy(dict(project))
    candidate["document"].update(schemaVersion=VERSION, semanticVersion=VERSION)
    return _finish(candidate)


def save_upgrade_copy(project: Mapping[str, Any], source_path: str | Path | None,
                      target_path: str | Path) -> md.EditResult:
    """Save a validated migration to a separate file."""
    try:
        if source_path and Path(source_path).resolve() == Path(target_path).resolve():
            return _failure("$file", "请选择新文件名，保留原 0.2.11 工程")
        if (source_path and Path(source_path).exists() and Path(target_path).exists()
                and Path(target_path).samefile(source_path)):
            return _failure("$file", "目标与原工程是同一文件，请选择新文件名")
    except (OSError, RuntimeError) as error:
        return _failure("$file", str(error))
    upgraded = _action_candidate(project)
    candidate = (_finish(upgraded, validate_actions=True) if upgraded is not None
                 else preview_upgrade(project))
    if not candidate.ok:
        return candidate
    saved = rd.save_rules_project(candidate.package, target_path)
    if not saved.ok:
        return md.EditResult(None, saved.diagnostics)
    candidate.detail["targetPath"] = str(target_path)
    return candidate


def definitions(project: Mapping[str, Any]) -> list[dict]:
    return (project["document"].get("actionExpansion") or {}).get("definitions", [])


def segment_rows(project: Mapping[str, Any], event_id: str, segment: str,
                 excluding: str | None = None) -> list[str]:
    document = project["document"]
    event = next((one for one in document.get("events", []) if one["id"] == event_id), None)
    if event is None:
        return []
    segments = event.get("segments") or {}
    return [key for key in segments.get(SEGMENTS[segment], []) if key != excluding]


def insertion_limit(project: Mapping[str, Any], ids: list[str]) -> int:
    """Leave an ordinary terminal instruction in its current final position."""
    if ids:
        invocation = next((one for one in project["document"].get("invocations", [])
                           if one["id"] == ids[-1]), {})
        if (invocation.get("methodBinding") or {}).get("methodId") in ("F.TRANSITION", "M.END"):
            return len(ids) - 1
    return len(ids)


def edit_definition(project: Mapping[str, Any], definition_id: str, *,
                    definition: Mapping[str, Any] | None) -> md.EditResult:
    """Create or replace a definition at its existing ID. None removes it."""
    candidate = _action_candidate(project)
    if candidate is None:
        return _failure("$.document.schemaVersion", "请先升级为 0.2.12")
    document = candidate["document"]
    groups = document.setdefault("actionExpansion", {
        "version": "action-expansion/1", "definitions": [],
    })["definitions"]
    position = next((i for i, one in enumerate(groups) if one["id"] == definition_id), None)
    path = "$.document.actionExpansion.definitions"
    if definition is None:
        if position is None:
            return _failure(path, f"找不到动作 {definition_id}")
        for one in document.get("invocations", []):
            if (one.get("expansionBinding") or {}).get("definitionId") == definition_id:
                return _failure(path, f"请先从事件 {one['eventId']} 拆除挂载 {one['id']}")
        for group in groups:
            if group["id"] != definition_id and any(
                step.get("definitionId") == definition_id for step in group["steps"]
            ):
                return _failure(path, f"动作 {group['id']} 内仍有引用")
        groups.pop(position)
        if not groups:
            del document["actionExpansion"]
    else:
        replacement = deepcopy(dict(definition))
        replacement["id"] = definition_id
        if position is None:
            groups.append(replacement)
        else:
            groups[position] = replacement
    return _finish(candidate, validate_actions=True)


def edit_mount(project: Mapping[str, Any], mount_id: str, *,
               binding: Mapping[str, Any] | None, event_id: str | None = None,
               segment: str = "result", position: int | None = None) -> md.EditResult:
    """Atomically edit a binding and its unique event slot, or remove both.

    Position is the zero-based insertion index after removing any old binding.
    """
    candidate = _action_candidate(project)
    if candidate is None:
        return _failure("$.document.schemaVersion", "请先升级为 0.2.12")
    document = candidate["document"]
    path = "$.document.invocations"
    invocations = document.setdefault("invocations", [])
    index = next((i for i, one in enumerate(invocations) if one["id"] == mount_id), None)
    previous = invocations[index] if index is not None else None
    if previous is not None and "expansionBinding" not in previous:
        return _failure(path, f"调用 {mount_id} 已存在，是普通动作")
    if previous is None and binding is None:
        return _failure(path, f"找不到挂载 {mount_id}")

    if previous is not None:
        for event in document.get("events", []):
            segments = event.get("segments") or {}
            for list_key in SEGMENTS.values():
                if list_key in segments:
                    segments[list_key] = [key for key in segments[list_key] if key != mount_id]
    if binding is None:
        invocations.pop(index)
        return _finish(candidate, validate_actions=True)

    event = next((one for one in document.get("events", []) if one["id"] == event_id), None)
    if event is None or segment not in SEGMENTS:
        return _failure("$.document.events", "请选择已有的事件和支付段或结果段")
    key = SEGMENTS[segment]
    segments = event.setdefault("segments", {
        "paymentInvocationIds": [],
        "resultInvocationIds": [],
    })
    ids = segments.setdefault(key, [])
    limit = insertion_limit(candidate, ids)
    if position is None:
        position = limit
    if not isinstance(position, int) or not 0 <= position <= limit:
        return _failure(f"$.document.events.{event_id}.{key}",
                        "请选择有效的位置，保留末尾控制在最后")
    ids.insert(position, mount_id)
    replacement = {
        "id": mount_id, "eventId": event_id, "flowId": event["flowId"],
        "expansionBinding": deepcopy(dict(binding)),
    }
    if index is None:
        invocations.append(replacement)
    else:
        invocations[index] = replacement
    return _finish(candidate, validate_actions=True)


def _action_candidate(project: Mapping[str, Any]) -> dict | None:
    document = project.get("document", {})
    if document.get("schemaVersion") == document.get("semanticVersion") == VERSION:
        return deepcopy(dict(project))
    return None


def _finish(candidate: dict, *, validate_actions: bool = False) -> md.EditResult:
    diagnostics = rd.validate_rules_project(candidate)
    if not diagnostics and validate_actions and definitions(candidate):
        diagnostics = _expansion_diagnostics(candidate)
    return md.EditResult(None if diagnostics else candidate, diagnostics)


def _expansion_diagnostics(candidate: dict) -> list[md.Diagnostic]:
    from .rules_assembly import assemble_project
    from rules_v1.compiler.action_expansion import Rejected, lower

    assembled = assemble_project(candidate, include_dependencies=True)
    if not assembled.ok:
        return assembled.diagnostics
    try:
        lower(assembled.document)
    except Rejected as error:
        message = {
            "ARGUMENTS": "参数与动作定义不匹配，请检查挂载或先拆除旧挂载",
            "CONTROL": "流程控制必须保留在结果段末尾",
            "CYCLE": "动作之间存在循环调用",
            "OWNER": "接收牌与专属动作的所属牌模板不匹配",
            "RECEIVER": "请选择真实且类型匹配的接收对象",
            "TYPE": "参数值或形参类型不匹配",
            "UNWIRED": "此动作尚未接入组合执行",
        }.get(error.code, "组合动作配置无效")
        return [md.Diagnostic(f"$.document.{error.path}", f"{message}（{error.code}）")]
    return []

