"""玩家与区域定义（M015）。

契约（对照网页端 `definitionForm.ts` / `capacitySelection.ts` 与冻结 0.2.9）：

- 玩家：`{ kind: "player", id, fields: [...] }` —— `fields` 是**字段名字符串数组**
  （网页端 `FIELD_TARGET_KINDS` 含 `player`）。
- 区域：`{ kind: "region", id, fields: ["members"], body: { capacities: { members } } }`；
  成员容量在 `body.capacities.members`，口径是**非负安全整数**，`0` 有意义。
- 容量**缺失**时：不补默认值（`capacitySelection.ts` 明确"本片不补默认值"）。
- 容量**原值非法**时：不修正（"本片不修正非法原值"），在列表里标不可编辑并给原因。
- `id`：非空、不含空白（沿用网页端 `parseId`）；唯一性交调用方的既有检查。
- **可见性**：0.2.9 冻结契约里**没有**区域可见性字段（`visible` 只出现在
  presentation 相关模块），所以本模块**不发明**该字段。

本模块只做模型：不改盘、不弹窗。规则窗的页控件按其行文「待规则窗取得写权接入」，
本轮不越权改 `rules_window.py`。

失败一律 `EditResult(package=None)` 且**不改传入的工程**。
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from . import material_document as md
from .definition_references import direct_references

DEFINITION_KINDS = ("player", "region")
OPERATIONS = ("create", "rename", "set_capacity", "remove")
REGION_MEMBER_FIELD = "members"
SAFE_INTEGER = md.SAFE_INTEGER
# 旧网页用 `Number(text)` 解析容量：十进制字面量、十六进制 `0x10`、二进制/八进制前缀
# 都接受，下划线（`1_0`）是 NaN。
_CAPACITY_LITERAL = re.compile(
    r"[+-]?(?:0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+"
    r"|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)")


def _document(project: Mapping[str, Any]) -> Mapping[str, Any] | None:
    document = project.get("document")
    return document if isinstance(document, Mapping) else None


def _definitions(document: Mapping[str, Any]) -> list:
    raw = document.get("definitions")
    return list(raw) if isinstance(raw, (list, tuple)) else []


def _index_of(document: Mapping[str, Any], definition_id: str) -> int | None:
    for position, one in enumerate(_definitions(document)):
        if isinstance(one, Mapping) and one.get("id") == definition_id:
            return position
    return None


def capacity_of(definition: Mapping[str, Any]) -> tuple[int | None, str | None]:
    """读区域成员容量：`(值, 不可用原因)`。缺失与非法**都不补默认**。"""
    body = definition.get("body")
    capacities = body.get("capacities") if isinstance(body, Mapping) else None
    if not isinstance(capacities, Mapping) or \
            REGION_MEMBER_FIELD not in capacities:
        return None, "该区域没有容量成员数（members 缺失）——本片不补默认值"
    value = capacities.get(REGION_MEMBER_FIELD)
    if isinstance(value, bool) or not isinstance(value, int):
        return None, f"容量成员数不是非负安全整数（原值 {value!r}）——本片不修正非法原值"
    if value < 0 or value > SAFE_INTEGER:
        return None, f"容量成员数不是非负安全整数（原值 {value!r}）——本片不修正非法原值"
    return value, None


def read_definitions(project: Mapping[str, Any],
                     kind: str | None = None) -> list[dict[str, Any]]:
    """列出玩家与区域定义（保持文档顺序）；给了 `kind` 只列该类。"""
    document = _document(project)
    if document is None:
        return []
    found: list[dict[str, Any]] = []
    for one in _definitions(document):
        if not isinstance(one, Mapping):
            continue
        current = one.get("kind")
        if current not in DEFINITION_KINDS:
            continue
        if kind is not None and current != kind:
            continue
        record: dict[str, Any] = {
            "definitionId": str(one.get("id")),
            "kind": current,
        }
        fields = one.get("fields")
        if isinstance(fields, (list, tuple)):
            record["fields"] = [one_ for one_ in fields
                                if isinstance(one_, str)]
        if current == "region":
            value, reason = capacity_of(one)
            record["capacity"] = value
            record["capacityEditable"] = reason is None
            if reason is not None:
                record["capacityReason"] = reason
        found.append(record)
    return found


def usage_of(project: Mapping[str, Any], definition_id: str) -> list[str]:
    """返回本地玩家或区域定义的直接引用位置。"""
    document = _document(project)
    if document is None:
        return []
    index = _index_of(document, definition_id)
    if index is None:
        return []
    kind = document["definitions"][index].get("kind")
    if kind not in DEFINITION_KINDS:
        return []
    return [ref.path for ref in direct_references(project, kind, definition_id)]


def _parse_id(raw: Any) -> tuple[str | None, list[md.Diagnostic]]:
    text = raw if isinstance(raw, str) else ""
    text = text.strip()
    if text == "":
        return None, [md.Diagnostic("$.id", "id 不能为空")]
    if any(character.isspace() for character in text):
        return None, [md.Diagnostic("$.id", f"id 不能含空白：{text!r}")]
    return text, []


def _parse_capacity(raw: Any) -> tuple[int | None, list[md.Diagnostic]]:
    """容量口径：非负安全整数；空/非整数/负数都拒（0 合法）。

    C369 `QA-M015-CAP01`：对齐旧网页 `editRegionMemberCapacity`
    （`Number(trimmed)` + `Number.isFinite/isSafeInteger` + `>= 0`，不截断不四舍五入）。
    - 接受整值小数与指数：`3.0` → 3、`1e3` → 1000；
    - 拒绝下划线数字：`1_0`（Python 的 `int()/float()` 会当 10，网页是 NaN）；
    - 拒绝 `1.5`、`NaN`、`Infinity`、超安全整数与空串。
    """
    if isinstance(raw, bool):
        return None, [md.Diagnostic(
            "$.capacity", f"容量必须是非负安全整数，收到 {raw!r}")]
    if isinstance(raw, int):
        number = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if text == "":
            return None, [md.Diagnostic(
                "$.capacity", "区域容量不能为空（可以是 0）")]
        # 网页 `Number()` 只认十进制字面量：下划线、十六进制、空白夹字符都不接受
        if _CAPACITY_LITERAL.fullmatch(text) is None:
            return None, [md.Diagnostic(
                "$.capacity", f"容量必须是非负安全整数，收到 {text!r}")]
        try:
            parsed = Decimal(text)
        except InvalidOperation:
            # 十六进制/二进制/八进制：`Number()` 认，`Decimal` 不认
            try:
                number = int(text, 0)
            except ValueError:
                return None, [md.Diagnostic(
                    "$.capacity", f"容量必须是非负安全整数，收到 {text!r}")]
        else:
            if not parsed.is_finite() or parsed != parsed.to_integral_value():
                return None, [md.Diagnostic(
                    "$.capacity",
                    f"容量必须是非负安全整数（不截断、不四舍五入），收到 {text!r}")]
            number = int(parsed)
    else:
        return None, [md.Diagnostic(
            "$.capacity", f"容量必须是非负安全整数，收到 {raw!r}")]
    if number < 0:
        return None, [md.Diagnostic(
            "$.capacity", f"容量必须是非负安全整数，收到 {number}")]
    if number > SAFE_INTEGER:
        return None, [md.Diagnostic(
            "$.capacity", f"容量超过安全整数上界，收到 {number}")]
    return number, []


def edit_definition(project: Mapping[str, Any], kind: str, definition_id: str,
                    draft: Mapping[str, Any] | None = None,
                    operation: str = "create") -> md.EditResult:      # noqa: C901
    """新增 / 改名 / 设容量 / 移除一个玩家或区域定义。

    `draft` 按操作取用：
    - `create`：`{"id": ..., "fields": [...], "capacity": <区域用>}`
    - `rename`：`{"toId": ...}`
    - `set_capacity`：`{"capacity": ...}`
    - `remove`：不使用
    """
    if operation not in OPERATIONS:
        return md.EditResult(None, [md.Diagnostic(
            "$.operation", f"不支持的定义操作：{operation!r}（可用 {OPERATIONS}）")])
    if kind not in DEFINITION_KINDS:
        return md.EditResult(None, [md.Diagnostic(
            "$.kind", f"类别必须是 {DEFINITION_KINDS} 之一（当前 {kind!r}）")])
    document = _document(project)
    if document is None:
        return md.EditResult(None, [md.Diagnostic(
            "$.document", "工程里没有可用的 document")])
    draft = draft if isinstance(draft, Mapping) else {}

    if operation == "create":
        return _create(project, document, kind, definition_id, draft)
    index = _index_of(document, (definition_id or "").strip())
    if index is None:
        return md.EditResult(None, [md.Diagnostic(
            "$.definitions.id", f"找不到定义：{definition_id!r}")])
    existing = document["definitions"][index]
    if existing.get("kind") != kind:
        return md.EditResult(None, [md.Diagnostic(
            f"$.definitions[{index}].kind",
            f"定义 {definition_id} 是 {existing.get('kind')}，不能按 {kind} 编辑")])
    if operation == "rename":
        return _rename(project, document, index, draft)
    if operation == "set_capacity":
        return _set_capacity(project, document, index, definition_id, kind, draft)
    return _remove(project, document, index, definition_id)


def _create(project: Mapping[str, Any], document: Mapping[str, Any], kind: str,
            definition_id: str, draft: Mapping[str, Any]) -> md.EditResult:
    wanted, problems = _parse_id(definition_id)
    if problems:
        return md.EditResult(None, problems)
    if _index_of(document, wanted) is not None:
        return md.EditResult(None, [md.Diagnostic(
            "$.definitions.id", f"定义 ID 已存在：{wanted}")])
    definition: dict[str, Any] = {"kind": kind, "id": wanted}
    raw_fields = draft.get("fields")
    if raw_fields is not None:
        if not isinstance(raw_fields, (list, tuple)) or \
                not all(isinstance(one, str) and one.strip() for one in raw_fields):
            return md.EditResult(None, [md.Diagnostic(
                "$.fields", "fields 必须是非空字符串数组")])
        definition["fields"] = list(raw_fields)
    if kind == "region":
        value, problems = _parse_capacity(draft.get("capacity"))
        if problems:
            return md.EditResult(None, problems)
        definition.setdefault("fields", [REGION_MEMBER_FIELD])
        definition["body"] = {"capacities": {REGION_MEMBER_FIELD: value}}
    candidate = md._deep_copy(dict(project))
    candidate["document"]["definitions"].append(definition)
    return _finish(project, candidate, wanted)


def _rename(project: Mapping[str, Any], document: Mapping[str, Any], index: int,
            draft: Mapping[str, Any]) -> md.EditResult:
    to_id, problems = _parse_id(draft.get("toId"))
    if problems:
        return md.EditResult(None, problems)
    current = document["definitions"][index].get("id")
    if to_id == current:
        return md.EditResult(None, [md.Diagnostic(
            "$.toId", "新旧 id 相同，无需改名")])
    # 先查新 ID 冲突：冲突时整份工程保持不变
    if _index_of(document, to_id) is not None:
        return md.EditResult(None, [md.Diagnostic(
            "$.toId", f"定义 ID 已存在：{to_id}")])
    candidate = md._deep_copy(dict(project))
    definition = candidate["document"]["definitions"][index]
    references = list(direct_references(candidate, definition["kind"], current))
    for ref in references:
        path = ref.path if ref.path.startswith(("materialImports[", "document.")) \
            else f"document.{ref.path}"
        if ref.frozen:
            problems.append(md.Diagnostic(
                f"$.{path}", f"导入快照引用了 {current}，请更新来源工程和快照后再改名"))
        elif ref.conflicts_with(to_id):
            problems.append(md.Diagnostic(
                f"$.{path}", f"该位置已包含新 ID {to_id}，不能用改名覆盖已有引用"))
    if problems:
        return md.EditResult(None, problems)
    for ref in references:
        ref.rename(to_id)
    definition["id"] = to_id
    return _finish(project, candidate, to_id,
                   detail={"renamed": [ref.path for ref in references]})


def _set_capacity(project: Mapping[str, Any], document: Mapping[str, Any],
                  index: int, definition_id: str, kind: str,
                  draft: Mapping[str, Any]) -> md.EditResult:
    if kind != "region":
        return md.EditResult(None, [md.Diagnostic(
            "$.kind", "只有区域有成员容量；玩家没有容量字段")])
    current = document["definitions"][index]
    _, reason = capacity_of(current)
    # 缺失/非法原值**不修正**：作者要先修好原值，本片不替他猜
    if reason is not None:
        return md.EditResult(None, [md.Diagnostic(
            f"$.definitions[{index}].body.capacities.{REGION_MEMBER_FIELD}",
            reason)])
    value, problems = _parse_capacity(draft.get("capacity"))
    if problems:
        return md.EditResult(None, [md.Diagnostic(
            f"$.definitions[{index}].body.capacities.{REGION_MEMBER_FIELD}",
            str(problems[0])[len(problems[0].path) + 2:]
            if hasattr(problems[0], "path") else str(problems[0]))])
    candidate = md._deep_copy(dict(project))
    target = candidate["document"]["definitions"][index]
    target.setdefault("body", {}).setdefault("capacities", {})[
        REGION_MEMBER_FIELD] = value
    return _finish(project, candidate, definition_id)


def _remove(project: Mapping[str, Any], document: Mapping[str, Any], index: int,
            definition_id: str) -> md.EditResult:
    usage = usage_of(project, document["definitions"][index]["id"])
    if usage:
        return md.EditResult(None, [md.Diagnostic(
            f"$.definitions[{index}].id",
            f"定义 {definition_id} 正被使用，不能移除："
            + "、".join(usage[:5]))])
    candidate = md._deep_copy(dict(project))
    del candidate["document"]["definitions"][index]
    return _finish(project, candidate, definition_id)


def _finish(original: Mapping[str, Any], candidate: dict,
            definition_id: str,
            detail: Mapping[str, Any] | None = None) -> md.EditResult:
    """改完走一次正式校验；失败**不留半成品**。"""
    from . import rules_document as rd
    problems = rd.validate_rules_project(candidate)
    if problems:
        return md.EditResult(None, list(problems)[:8])
    payload = {"definitionId": definition_id}
    if detail:
        payload.update(detail)
    return md.EditResult(candidate, [], payload)
