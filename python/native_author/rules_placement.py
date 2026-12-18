"""M019：开局摆放、朝向与比点示例。

契约与判据来源（**先读实现再写校验**）：

- 生产消费者是 `rules_v1/runtime/init.py::initialize_match`（第 540-577 行）：
  `initialSetup.placements[]` 每条必须有 `member` 与 `region`（都非空字符串），
  `member` 不得重复，`member` 不能是区域 ID，`member` 必须在成员集合里，
  `region` 必须是已定义区域；`facing` 缺省为 `face_up`（R236 的修正：
  作者写什么开局就是什么，不能把 `face_down` 丢掉）。
- `facing` 的合法值只有 `face_up` / `face_down`（`author-package.schema.json`
  第 418-423 行）。
- `initialSetup` 在 schema 里只声明了 `cards`/`materials`，`placements` 是工程里
  既有的扩展字段（`additionalProperties` 未禁扩展），所以本模块**不改 schema**，
  只按上面那个真实消费者的要求写。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md
from . import rules_document as rd

__all__ = [
    "FACINGS",
    "PLACEMENT_OPERATIONS",
    "apply_compare_sample",
    "clear_placement",
    "placement_of",
    "read_placements",
    "set_placement",
]

FACINGS = ("face_up", "face_down")
PLACEMENT_OPERATIONS = ("set", "clear")


def _document(project: Mapping[str, Any]) -> dict:
    document = project.get("document")
    if not isinstance(document, dict):
        raise ValueError("不是原生规则工程：缺 document")
    return document


def _definitions_by_id(document: Mapping[str, Any],
                       project: Mapping[str, Any] | None = None) -> dict:
    """定义表：原文 + `materialImports` 快照两处都收（与 `rules_cards` 同口径）。"""
    table: dict[str, dict] = {}

    def consider(one: Any) -> None:
        if isinstance(one, dict) and isinstance(one.get("id"), str):
            table.setdefault(one["id"], one)

    for one in document.get("definitions") or []:
        consider(one)
    for snapshot in (project or {}).get("materialImports") or []:
        if not isinstance(snapshot, dict):
            continue
        for one in snapshot.get("materials") or []:
            if isinstance(one, dict):
                consider({"kind": "material", "id": one.get("id"),
                          "body": one.get("body")})
    return table


def _region_ids(document: Mapping[str, Any],
                project: Mapping[str, Any] | None = None) -> list[str]:
    definitions = _definitions_by_id(document, project)
    return [identifier for identifier, one in definitions.items()
            if one.get("kind") == "region"]


def _member_ids(document: Mapping[str, Any],
                project: Mapping[str, Any] | None = None) -> list[str]:
    """可被摆放的成员：开局卡实例 + 开局非卡物料实例。

    区域不是成员（`init.py` 明确拒绝 `region in regions` 那种写法）。
    """
    setup = document.get("initialSetup") or {}
    found = []
    for one in setup.get("cards") or []:
        if isinstance(one, dict) and isinstance(one.get("id"), str):
            found.append(one["id"])
    for one in setup.get("materials") or []:
        if isinstance(one, dict) and isinstance(one.get("id"), str):
            found.append(one["id"])
    return found


def region_ids(project: Mapping[str, Any]) -> list[str]:
    """工程里已定义的区域 ID（**公开**入口；窗口应调这个，别调别的模块的私有函数）。"""
    return _region_ids(_document(project), project)


def member_ids(project: Mapping[str, Any]) -> list[str]:
    """可摆放的成员 ID（开局卡实例 + 非卡物料实例）；区域不在其中。"""
    return _member_ids(_document(project), project)


def read_placements(project: Mapping[str, Any]) -> list[dict]:
    """当前工程的摆放条目（原样返回，供窗口展示顺序）。"""
    document = _document(project)
    placements = (document.get("initialSetup") or {}).get("placements") or []
    return [dict(one) for one in placements if isinstance(one, dict)]


def placement_of(project: Mapping[str, Any], member_id: str) -> dict | None:
    for one in read_placements(project):
        if one.get("member") == member_id:
            return one
    return None


def _fail(project: Mapping[str, Any], code: str, path: str,
          message: str) -> md.EditResult:
    return md.EditResult(dict(project),
                         [{"code": code, "path": path, "message": message}],
                         {"changed": False})


def set_placement(project: Mapping[str, Any], member_id: str,
                  region_id: str, facing: str | None = None,
                  operation: str = "set") -> md.EditResult:
    """设置或**清除**一个成员的摆放。失败整条保旧。

    `operation="set"` 写 `{member, region, facing}`；`operation="clear"` 删掉该成员的整条。
    **只动被点的那一个成员**：别的成员的顺序与字段原样保留（M019 验收要求的
    「摆放左牌保右牌未应用 99」就是这一条的直接后果）。

    C396 `QA-M019-KEEP01`：`facing` 省略（`None`）表示**沿用现有条目**的朝向——
    只换区域的背面棋子仍是背面；该成员还没有摆放时，首次摆放默认 `face_up`。
    显式给 `face_up` / `face_down` 才改朝向。
    """
    if operation not in PLACEMENT_OPERATIONS:
        return _fail(project, "PLACE-000", "initialSetup.placements",
                     f"未知操作 {operation!r}；可选：{'、'.join(PLACEMENT_OPERATIONS)}")
    package = md._deep_copy(dict(project))
    document = _document(package)
    setup = document.setdefault("initialSetup", {})
    entries = setup.get("placements")
    if not isinstance(entries, list):
        entries = []
        setup["placements"] = entries

    path = f"initialSetup.placements[{member_id}]"
    if operation == "clear":
        remaining = [one for one in entries
                     if not (isinstance(one, dict) and one.get("member") == member_id)]
        if len(remaining) == len(entries):
            return _fail(package, "PLACE-004", path,
                         f"{member_id} 本来就没有摆放")
        setup["placements"] = remaining
        return _finish(package, changed=True)

    members = _member_ids(document, package)
    if member_id not in members:
        return _fail(package, "PLACE-001", path,
                     f"{member_id} 不是可摆放的成员（开局卡实例或非卡物料实例）；"
                     f"区域不能摆放。可选：{'、'.join(members) or '（无）'}")
    regions = _region_ids(document, package)
    if region_id not in regions:
        return _fail(package, "PLACE-002", path,
                     f"{region_id} 不是已定义区域；可选：{'、'.join(regions) or '（无）'}")
    # 省略 facing -> 沿用现有条目；没有现有条目时首次摆放用 face_up
    existing_facing = None
    for one in entries:
        if isinstance(one, dict) and one.get("member") == member_id:
            candidate = one.get("facing")
            existing_facing = candidate if candidate in FACINGS else None
            break
    effective = facing if facing is not None else (existing_facing or "face_up")
    if effective not in FACINGS:
        return _fail(package, "PLACE-003", path,
                     f"朝向 {effective!r} 不合法；可选：{'、'.join(FACINGS)}")

    entry = {"member": member_id, "region": region_id, "facing": effective}
    replaced = False
    for index, one in enumerate(entries):
        if isinstance(one, dict) and one.get("member") == member_id:
            # 原位替换：**保持这一条在列表里的位置**，不把成员挪到末尾
            entries[index] = entry
            replaced = True
            break
    if not replaced:
        entries.append(entry)
    return _finish(package, changed=True)


def clear_placement(project: Mapping[str, Any], member_id: str) -> md.EditResult:
    """`set_placement(..., operation="clear")` 的显式入口。"""
    return set_placement(project, member_id, "", None, operation="clear")


def _finish(package: dict, changed: bool) -> md.EditResult:
    problems = rd.validate_rules_project(package)
    if problems:
        return md.EditResult(dict(package),
                             [{"code": "PLACE-900", "path": "document",
                               "message": "；".join(str(one)
                                                    for one in problems[:3])}],
                             {"changed": False})
    return md.EditResult(package, [], {"changed": changed})


def compare_fields(project: Mapping[str, Any], card_id: str) -> list[str]:
    """该卡可作比点依据的字段名（模板 `cardAttributes` 里的整数/数值项）。"""
    document = _document(project)
    definitions = _definitions_by_id(document, project)
    for one in (document.get("initialSetup") or {}).get("cards") or []:
        if isinstance(one, dict) and one.get("id") == card_id:
            definition = definitions.get(one.get("definitionId")) or {}
            attributes = (definition.get("body") or {}).get("cardAttributes") or {}
            return sorted(name for name, spec in attributes.items()
                          if isinstance(spec, dict)
                          and spec.get("type") in ("integer", "number"))
    raise ValueError(f"工程里没有卡实例 {card_id}")


def compare_flow_states(project: Mapping[str, Any]) -> dict[str, list[str]]:
    """按作者顺序列出可设置比点出处和去向的流程状态。"""
    return {
        flow["id"]: [state for state in flow.get("states") or []
                     if isinstance(state, str)]
        for flow in _document(project).get("flows") or []
        if isinstance(flow, dict) and isinstance(flow.get("id"), str)
    }


def apply_compare_sample(project: Mapping[str, Any], left_card_id: str,
                         right_card_id: str, field: str, *,
                         query_id: str | None = None, flow_id: str | None = None,
                         state: str | None = None, target: str | None = None,
                         else_target: str | None = None) -> md.EditResult:
    """生成一份**比点示例**：往 `document.queries[]` 写一条比点查询。

    形状**照已发布的前端权威实现**取，不是自造：
    `packages/editor/src/rules-v1/cardForm.ts::applyCardCompare`（第 2344-2449 行）
    —— 两个 `read` 节点分别读左右实例的同一字段，一个 `gt` 工具节点比较，
    出口按流程状态给出 `true`（可选 `else`）。比点是**查询**，不是目录里的方法
    （0.2.9 方法目录 56 项里没有比较方法，所以不能编一个方法 ID）。

    这是**配置候选**，不执行；实际运行归 M033。
    """
    package = md._deep_copy(dict(project))
    document = _document(package)
    setup = document.get("initialSetup") or {}
    cards = {one.get("id")
             for one in setup.get("cards") or [] if isinstance(one, dict)}
    for side, value in (("left", left_card_id), ("right", right_card_id)):
        if value not in cards:
            return _fail(package, "CMP-001", f"queries.{side}",
                         f"{side} 侧实例 {value} 不存在；"
                         f"可选：{'、'.join(sorted(cards))}")
    if left_card_id == right_card_id:
        return _fail(package, "CMP-002", "queries.right",
                     "两侧不能是同一个实例")

    # 字段必须在**两侧定义里都声明**（比点是同字段比较）
    for side, card_id in (("left", left_card_id), ("right", right_card_id)):
        try:
            declared = compare_fields(package, card_id)
        except ValueError as error:
            return _fail(package, "CMP-001", f"queries.{side}", str(error))
        if field not in declared:
            return _fail(package, "CMP-003", f"queries.{side}.field",
                         f"{side} 侧实例 {card_id} 没有可比字段 {field}；"
                         f"可选：{'、'.join(declared) or '（无）'}")

    # 旧调用省略配置时仍取首流程的首状态。
    flows = compare_flow_states(package)
    if not flows:
        return _fail(package, "CMP-004", "flows",
                     "工程没有流程，比点查询无处落点")
    flow_id = next(iter(flows)) if flow_id is None else flow_id
    if flow_id not in flows:
        return _fail(package, "CMP-004", "queries.flow",
                     f"流程 {flow_id!r} 不存在")
    states = flows[flow_id]
    if not states:
        return _fail(package, "CMP-004", f"flows[{flow_id}].states",
                     f"流程 {flow_id} 没有状态，比点查询无处落点")
    state = states[0] if state is None else state
    target = states[0] if target is None else target
    else_target = else_target.strip() if isinstance(else_target, str) else else_target
    for path, label, value in (
        ("state", "起点", state), ("target", "命中目标", target),
        ("elseTarget", "未命中目标", else_target),
    ):
        if path == "elseTarget" and else_target in (None, ""):
            continue
        if value not in states:
            return _fail(package, "CMP-006", f"queries.{path}",
                         f"流程 {flow_id} 没有{label}状态 {value!r}")

    query_id = f"compare-{left_card_id}-{right_card_id}" if query_id is None else query_id.strip()
    if not query_id:
        return _fail(package, "CMP-007", "queries.id", "比点查询 ID 不能为空")
    queries = [one for one in document.get("queries") or []
               if isinstance(one, dict)]
    if any(one.get("id") == query_id for one in queries):
        return _fail(package, "CMP-005", f"queries.{query_id}",
                     f"查询 id {query_id} 已存在")

    condition_id = f"{query_id}_gt"
    exit_scope = {"flow": flow_id, "state": state, "condition": condition_id}
    exits = [{"id": f"{query_id}_true", **exit_scope, "target": target}]
    if else_target:
        exits.append({"id": f"{query_id}_else", **exit_scope,
                      "isElse": True, "target": else_target})

    queries.append({
        "id": query_id,
        "expression": {
            "basis": "committed_state",
            "nodes": [
                {"id": f"{query_id}_l", "kind": "read",
                 "type": {"type": "integer"},
                 "readFrom": left_card_id, "readField": field},
                {"id": f"{query_id}_r", "kind": "read",
                 "type": {"type": "integer"},
                 "readFrom": right_card_id, "readField": field},
                {"id": condition_id, "kind": "tool",
                 "type": {"type": "bool"}, "tool": "gt",
                 "args": [{"param": "a", "from": f"{query_id}_l"},
                          {"param": "b", "from": f"{query_id}_r"}]},
            ],
            "exits": exits,
        },
    })
    document["queries"] = queries
    return _finish(package, changed=True)
