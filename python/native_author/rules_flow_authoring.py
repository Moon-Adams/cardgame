"""M025 续作：选牌输入轮的作者侧读写（`flows[].inputRounds`）。

**更正一条我先前说错的事**：我在 M025 首交时写过「0.2.9 没有作者侧的输入声明字段」。
那是错的——声明就在**流程**上：`document.flows[].inputRounds[]`，形状是

    {"id": "pick", "stateId": "choose", "mode": "all",
     "participantRefs": ["p1", "p2"],
     "cardChoice": {"inputField": "cardId",
                    "regionByPlayer": {"p1": "tableA", "p2": "tableB"}}}

运行期的 `waitingAt` 是**另一回事**（由 `compile_run_driver` 报出）。把这两者混为一谈，
导致我否定了整个作者侧能力。

判据全部照 `packages/editor/src/rules-v1/pageState.ts::applyInputRound`
（第 2051-2215 行），不是自造：

- `id` 不能空、`stateId` 必选、参与者不能空且不得重复；
- 流程必须存在；
- `cardChoice` **三态**：`undefined`=保留、`null`=明确删除、对象=更新；
- 给对象时：`inputField` 不能空；`regionByPlayer` 的键**恰等**参与者（多一个少一个都报）；
  每个区域必须是**已定义的 region**；
- `mode` 固定 `"all"`（旧网页 `applyInputRound` 就只写这一种）；
- **整轮替换**，只替换同 `id` 的那一轮，**其他轮原样保留**。

本模块只做模型：不弹窗、不改盘。页面在 `rules_flow_dialog.py`。
`rules_flow.py` 归返修（REF01/BIND01），本模块**不导入也不修改**它。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md
from . import rules_document as rd

__all__ = [
    "INPUT_MODE",
    "build_state_query",
    "edit_input_round",
    "find_state_queries",
    "parse_participants",
    "read_input_round",
    "read_input_rounds",
    "rename_state",
]

INPUT_MODE = "all"


def _document(project: Mapping[str, Any]) -> dict:
    document = project.get("document")
    if not isinstance(document, dict):
        raise ValueError("不是原生规则工程：缺 document")
    return document


def _flow(document: Mapping[str, Any], flow_id: str) -> dict:
    for one in document.get("flows") or []:
        if isinstance(one, dict) and one.get("id") == flow_id:
            return one
    available = "、".join(str(one.get("id")) for one in document.get("flows") or []
                          if isinstance(one, dict)) or "（无）"
    raise ValueError(f"没有流程 {flow_id}；可选：{available}")


def parse_participants(text: str) -> list[str]:
    """参与者文本 → 列表。逗号/空白分隔（照 `parseParticipants`）。"""
    if not isinstance(text, str):
        raise ValueError("参与者输入必须是字符串")
    pieces: list[str] = []
    for chunk in text.replace(",", " ").replace("，", " ").split():
        one = chunk.strip()
        if one:
            pieces.append(one)
    return pieces


def _rounds(flow: Mapping[str, Any]) -> list:
    rounds = flow.get("inputRounds")
    if not isinstance(rounds, list):
        rounds = []
        flow["inputRounds"] = rounds
    return rounds


def read_input_rounds(project: Mapping[str, Any], flow_id: str) -> list[dict]:
    """列出选中流程的全部轮（顺序即文档顺序）。"""
    document = _document(project)
    flow = _flow(document, flow_id)
    found = []
    for one in flow.get("inputRounds") or []:
        if isinstance(one, dict):
            found.append(dict(one))
    return found


def read_input_round(project: Mapping[str, Any], flow_id: str,
                     round_id: str) -> dict | None:
    """按 `id` 读选中流程的一轮；没有则 `None`。"""
    for one in read_input_rounds(project, flow_id):
        if one.get("id") == round_id:
            return one
    return None


def _region_ids(document: Mapping[str, Any],
                project: Mapping[str, Any] | None = None) -> list[str]:
    """已定义区域（含物料快照里的定义，口径与 `rules_cards` 一致）。"""
    table: dict[str, dict] = {}

    def consider(one: Any) -> None:
        if isinstance(one, dict) and isinstance(one.get("id"), str):
            table.setdefault(one["id"], one)

    for one in document.get("definitions") or []:
        consider(one)
    for snapshot in (project or {}).get("materialImports") or []:
        if not isinstance(snapshot, dict):
            continue
        for one in snapshot.get("definitions") or []:
            consider(one)
        for one in snapshot.get("materials") or []:
            if isinstance(one, dict):
                consider({"id": one.get("id"), "kind": "material",
                          "body": one.get("body")})
    return [identifier for identifier, one in table.items()
            if one.get("kind") == "region"]


def _fail(project: Mapping[str, Any], problems: list[dict]) -> md.EditResult:
    return md.EditResult(dict(project), problems, {"changed": False})


def edit_input_round(project: Mapping[str, Any],
                     flow_id: str,
                     declaration: Mapping[str, Any]) -> md.EditResult:
    """写一轮声明。**整轮替换**同 id 那一轮，其他轮原样保留。

    `declaration` 的键：

    - `id`（必填）、`stateId`（必填）、`participants`（原文或列表，必填）；
    - `cardChoice`：`None` = **明确删除**该键；**缺省** = 保留同 id 轮已有的配置
      （按新的参与者复核，多余键丢掉）；对象 = `{"inputField", "regionByPlayer"}`。

    失败时**原工程逐字节不变**（与 `pageState.ts` 的 `return {state, diagnostics}` 同义）。
    """
    package = md._deep_copy(dict(project))
    document = _document(package)
    problems: list[dict] = []

    round_id = str(declaration.get("id") or "").strip()
    state_id = str(declaration.get("stateId") or "").strip()
    raw_refs = declaration.get("participants")
    if isinstance(raw_refs, str):
        refs = parse_participants(raw_refs)
    elif isinstance(raw_refs, (list, tuple)):
        refs = [str(one).strip() for one in raw_refs if str(one).strip()]
    else:
        refs = []

    if not round_id:
        problems.append({"code": "ROUND-001", "path": "inputRounds.id",
                         "message": "声明 id 不能为空"})
    if not state_id:
        problems.append({"code": "ROUND-002", "path": "inputRounds.stateId",
                         "message": "必须选择状态"})
    if not refs:
        problems.append({"code": "ROUND-003",
                         "path": "inputRounds.participants",
                         "message": "参与者不能为空"})
    duplicated = sorted({one for one in refs if refs.count(one) > 1})
    if duplicated:
        problems.append({"code": "ROUND-004",
                         "path": "inputRounds.participants",
                         "message": f"参与者重复：{'、'.join(duplicated)}"})

    try:
        flow = _flow(document, flow_id)
    except ValueError as error:
        problems.append({"code": "ROUND-005", "path": "flows",
                         "message": str(error)})
        return _fail(package, problems)

    states = [str(one) for one in flow.get("states") or []]
    if state_id and state_id not in states:
        problems.append({
            "code": "ROUND-006", "path": "inputRounds.stateId",
            "message": f"流程 {flow_id} 没有状态 {state_id}；"
                       f"可选：{'、'.join(states) or '（无）'}"})

    # ── cardChoice 三态 ─────────────────────────────────────────────
    given = "cardChoice" in declaration
    raw_choice = declaration.get("cardChoice")
    choice: dict | None = None
    if given and raw_choice is None:
        choice = None                      # 明确删除
    elif given:
        if not isinstance(raw_choice, Mapping):
            problems.append({"code": "ROUND-007",
                             "path": "inputRounds.cardChoice",
                             "message": "cardChoice 必须是对象或 null"})
        else:
            field = str(raw_choice.get("inputField") or "").strip()
            if not field:
                problems.append({
                    "code": "ROUND-008",
                    "path": "inputRounds.cardChoice.inputField",
                    "message": "选牌要指定输入字段（通常是 cardId）"})
            mapping = raw_choice.get("regionByPlayer") or {}
            if not isinstance(mapping, Mapping):
                problems.append({
                    "code": "ROUND-009",
                    "path": "inputRounds.cardChoice.regionByPlayer",
                    "message": "regionByPlayer 必须是「参与者 → 区域」映射"})
                mapping = {}
            regions = _region_ids(document, package)
            by_player: dict[str, str] = {}
            for player in refs:
                region = str(mapping.get(player) or "").strip()
                if not region:
                    problems.append({
                        "code": "ROUND-010",
                        "path": f"inputRounds.cardChoice.{player}",
                        "message": f"参与者 {player} 还没有选取牌区"})
                    continue
                if region not in regions:
                    problems.append({
                        "code": "ROUND-011",
                        "path": f"inputRounds.cardChoice.{player}",
                        "message": f"没有区域 {region}（参与者 {player}）；"
                                   f"可选：{'、'.join(regions) or '（无）'}"})
                    continue
                by_player[player] = region
            extra = sorted(str(one) for one in mapping if str(one) not in refs)
            if extra:
                problems.append({
                    "code": "ROUND-012", "path": "inputRounds.cardChoice",
                    "message": f"映射里有多余的参与者：{'、'.join(extra)}"
                               f"（本轮参与者只有 {'、'.join(refs)}）"})
            if not problems:
                choice = {"inputField": field, "regionByPlayer": by_player}

    if problems:
        return _fail(package, problems)

    # ── 沿用同 id 轮已有的 cardChoice（缺省时）──────────────────────────
    #
    # **C415 `QA-M025-ROUND01`**：这里原本会**静默收窄**——把不在新参与者里的键
    # 悄悄丢掉。那是错的：作者只改了参与者，配置却在没有诊断的情况下变了。
    # 现在的口径是**先比较**原 `regionByPlayer` 键与新 `participantRefs`：
    # 缺失、多余、或区域为空，**一律具名拒绝并返回原工程**；
    # 只有"键恰好一一对应且区域都合法"才沿用。
    # 显式给完整映射、或显式给 `None`，语义保持不变。
    rounds = _rounds(flow)
    existing = next((one for one in rounds
                     if isinstance(one, dict) and one.get("id") == round_id), None)
    if not given and existing is not None:
        kept = existing.get("cardChoice")
        if isinstance(kept, Mapping):
            kept_field = str(kept.get("inputField") or "")
            kept_map = kept.get("regionByPlayer")
            kept_map = kept_map if isinstance(kept_map, Mapping) else {}
            old_keys = [str(one) for one in kept_map]
            missing = [player for player in refs if player not in old_keys]
            extra = [player for player in old_keys if player not in refs]
            empty = [player for player in refs
                     if not str(kept_map.get(player) or "").strip()]
            regions = _region_ids(document, package)
            unknown = {player: str(kept_map.get(player) or "") for player in refs
                       if str(kept_map.get(player) or "").strip()
                       and str(kept_map.get(player)) not in regions}

            complaints: list[dict] = []
            if missing:
                complaints.append({
                    "code": "ROUND-014",
                    "path": "inputRounds.cardChoice.regionByPlayer",
                    "message": f"参与者 {'、'.join(missing)} 在已有选牌配置里没有"
                               f"取牌区；沿用会凭空多出没有配置的参与者。"
                               f"请显式给出完整映射（或给 null 删除）"})
            if extra:
                complaints.append({
                    "code": "ROUND-015",
                    "path": "inputRounds.cardChoice.regionByPlayer",
                    "message": f"已有选牌配置里有多余的参与者 "
                               f"{'、'.join(extra)}（本轮参与者只有 "
                               f"{'、'.join(refs)}）；"
                               f"静默丢掉会改掉作者的配置。"
                               f"请显式给出完整映射（或给 null 删除）"})
            if empty:
                complaints.append({
                    "code": "ROUND-016",
                    "path": "inputRounds.cardChoice.regionByPlayer",
                    "message": f"参与者 {'、'.join(empty)} 的取牌区为空；"
                               f"请显式给出完整映射（或给 null 删除）"})
            if unknown:
                detail = "、".join(f"{k}→{v}" for k, v in unknown.items())
                complaints.append({
                    "code": "ROUND-017",
                    "path": "inputRounds.cardChoice.regionByPlayer",
                    "message": f"沿用的区域不存在：{detail}"})
            if complaints:
                return _fail(package, complaints)
            if not kept_field:
                return _fail(package, [{
                    "code": "ROUND-018",
                    "path": "inputRounds.cardChoice.inputField",
                    "message": "已有选牌配置没有输入字段，无法沿用；"
                               "请显式给出 cardChoice（或给 null 删除）"}])
            choice = {"inputField": kept_field,
                      "regionByPlayer": {player: str(kept_map.get(player))
                                         for player in refs}}

    entry: dict[str, Any] = {
        "id": round_id,
        "stateId": state_id,
        "mode": INPUT_MODE,
        "participantRefs": refs,
    }
    if choice is not None:
        entry["cardChoice"] = choice

    replaced = False
    for index, one in enumerate(rounds):
        if isinstance(one, dict) and one.get("id") == round_id:
            rounds[index] = entry       # **原位替换**，保住轮顺序
            replaced = True
            break
    if not replaced:
        rounds.append(entry)

    validation = rd.validate_rules_project(package)
    if validation:
        return _fail(package, [{"code": "ROUND-900", "path": "document",
                                "message": "；".join(
                                    str(one) for one in validation[:3])}])
    return md.EditResult(package, [], {"changed": True})


# ── 状态改名（C411-F 第 2 项）────────────────────────────────────────
def rename_state(project: Mapping[str, Any], flow_id: str,
                 old_id: str, new_id: str) -> md.EditResult:
    """改名一个**未被引用**的状态，保持它在 `states` 里的次序。

    - 空名、重名一律拒绝；
    - **在用**状态拒绝，并先用 `rules_flow.state_references`（C414 已修并经 C 签）
      给出引用定位，作者知道该先解除什么；
    - 改名只动 `states[]` 里那一项，流程 id、其它状态、`inputRounds` 都不动。
    """
    package = md._deep_copy(dict(project))
    document = _document(package)
    wanted = str(new_id or "").strip()
    source = str(old_id or "").strip()

    if not wanted:
        return _fail(package, [{"code": "RENAME-001", "path": "states",
                                "message": "新状态名不能为空"}])
    if not source:
        return _fail(package, [{"code": "RENAME-002", "path": "states",
                                "message": "要改名的状态不能为空"}])

    try:
        flow = _flow(document, flow_id)
    except ValueError as error:
        return _fail(package, [{"code": "RENAME-003", "path": "flows",
                                "message": str(error)}])

    states = [str(one) for one in flow.get("states") or []]
    if source not in states:
        return _fail(package, [{
            "code": "RENAME-004", "path": "states",
            "message": f"流程 {flow_id} 没有状态 {source}；"
                       f"可选：{'、'.join(states) or '（无）'}"}])
    if wanted in states:
        return _fail(package, [{
            "code": "RENAME-005", "path": "states",
            "message": f"状态 {wanted} 已存在，改名会撞名"}])

    # **在用**就不改：先给引用定位（复用已签的 state_references）
    from . import rules_flow as rf
    references = rf.state_references(project, flow_id, source)
    if references:
        return _fail(package, [{
            "code": "RENAME-006", "path": f"states[{source}]",
            "message": f"状态 {source} 仍在用，先解除引用："
                       f"{'；'.join(references[:3])}"}])

    flow["states"] = [wanted if one == source else one for one in states]

    validation = rd.validate_rules_project(package)
    if validation:
        return _fail(package, [{"code": "RENAME-900", "path": "document",
                                "message": "；".join(
                                    str(one) for one in validation[:3])}])
    return md.EditResult(package, [], {"changed": True})


# ── 从状态建图（C411-F 第 3 项）──────────────────────────────────────
# 判据全照 `packages/editor/src/rules-v1/queryCreation.ts`：
# `findStateQueries` / `findStateQueriesAcrossCollections` / `buildStateQuery`。
_COLLECTIONS = ("queries", "patterns")


def _entries(document: Mapping[str, Any], collection: str) -> list:
    bag = document.get(collection)
    return bag if isinstance(bag, list) else []


def find_state_queries(project: Mapping[str, Any], flow_id: str,
                       state_id: str,
                       collection: str = "queries") -> dict:
    """该 `flow+state` 上已有的图。**匹配条件**：至少一个出口的
    `flow==flow_id` 且 `state==state_id`（正是 `config_expression_for` 的适用条件）。
    """
    if collection not in _COLLECTIONS:
        raise ValueError(f"未知集合 {collection!r}；可选：{'、'.join(_COLLECTIONS)}")
    document = _document(project)
    if not flow_id or not state_id:
        return {"ids": [], "collections": [], "diagnostics": [{
            "code": "STATEQ-000", "path": "state",
            "message": "需要明确的流程与状态才能查找条件图"}]}
    found: list[str] = []
    for query in _entries(document, collection):
        if not isinstance(query, dict):
            continue
        expression = query.get("expression")
        if not isinstance(expression, dict):
            continue
        for exit_one in expression.get("exits") or []:
            if not isinstance(exit_one, dict):
                continue
            if (str(exit_one.get("flow") or "") == flow_id
                    and str(exit_one.get("state") or "") == state_id):
                found.append(str(query.get("id") or ""))
                break
    return {"ids": found, "collections": [collection] * len(found),
            "diagnostics": []}


def find_state_queries_across(project: Mapping[str, Any], flow_id: str,
                              state_id: str) -> dict:
    """同一状态在**两个集合**里各有哪些图（跨集合查，免得建出竞争图）。"""
    ids: list[str] = []
    collections: list[str] = []
    for collection in _COLLECTIONS:
        one = find_state_queries(project, flow_id, state_id, collection)
        if one["diagnostics"]:
            return one
        ids.extend(one["ids"])
        collections.extend(one["collections"])
    return {"ids": ids, "collections": collections, "diagnostics": []}


def _parse_boolean(text: Any) -> tuple[bool | None, str | None]:
    """只接受 `"true"`/`"false"`（与 `flowCreation.parseBoolean` 同口径）。"""
    raw = str(text if text is not None else "").strip().lower()
    if raw == "true":
        return True, None
    if raw == "false":
        return False, None
    return None, f"初始值只接受 true/false，收到 {text!r}"


def build_state_query(project: Mapping[str, Any], *,
                      query_id: str, flow_id: str, state_id: str,
                      target: str, condition: str,
                      collection: str = "queries") -> md.EditResult:
    """给**已有状态**建首个条件图；**已有图就拒绝并列出**，不建竞争图。

    生成的图与 `buildStateQuery` 完全一致：`basis="committed_state"`、
    布尔常量 `allow`（`literal.type` 是**字符串** `"bool"`）、
    出口 `go(flow,state,target)`。
    """
    package = md._deep_copy(dict(project))
    document = _document(package)
    problems: list[dict] = []

    qid = str(query_id or "").strip()
    fid = str(flow_id or "").strip()
    sid = str(state_id or "").strip()
    tgt = str(target or "").strip()
    for name, value in (("queryId", qid), ("flowId", fid),
                        ("stateId", sid), ("target", tgt)):
        if not value:
            problems.append({"code": "STATEQ-001", "path": name,
                             "message": f"{name} 不能为空"})
    literal, error = _parse_boolean(condition)
    if error:
        problems.append({"code": "STATEQ-002", "path": "condition",
                         "message": error})
    if problems:
        return _fail(package, problems)

    try:
        flow = _flow(document, fid)
    except ValueError:
        return _fail(package, [{"code": "STATEQ-003", "path": "flowId",
                                "message": f"流程不存在：{fid}"}])
    states = [str(one) for one in flow.get("states") or []]
    if sid not in states:
        return _fail(package, [{"code": "STATEQ-004", "path": "stateId",
                                "message": f"流程 {fid} 没有状态 {sid}"}])
    if tgt not in states:
        return _fail(package, [{"code": "STATEQ-005", "path": "target",
                                "message": f"流程 {fid} 没有目标状态 {tgt}"}])

    if collection not in _COLLECTIONS:
        return _fail(package, [{"code": "STATEQ-006", "path": "collection",
                                "message": f"未知集合 {collection!r}；"
                                           f"可选：{'、'.join(_COLLECTIONS)}"}])
    label = "牌型" if collection == "patterns" else "查询"
    if any(isinstance(one, dict) and str(one.get("id") or "") == qid
           for one in _entries(document, collection)):
        return _fail(package, [{"code": "STATEQ-007", "path": "queryId",
                                "message": f"{label} id 已存在：{qid}"}])

    lookup = find_state_queries_across(package, fid, sid)
    if lookup["ids"]:
        listed = "、".join(
            f"{identifier}（{'牌型' if where == 'patterns' else '查询'}）"
            for identifier, where in zip(lookup["ids"],
                                         lookup["collections"]))
        return md.EditResult(
            dict(package),
            [{"code": "STATEQ-008", "path": "stateId",
              "message": f"状态 {fid}/{sid} 已有条件图（{listed}）——"
                         f"请改为编辑该图，不要为同一状态再建竞争图"}],
            {"changed": False, "existing": list(lookup["ids"])})

    expression = {
        "basis": "committed_state",
        "nodes": [{"id": "allow", "kind": "constant",
                   "type": {"type": "bool"},
                   # `literal.type` 是**字符串**（`TypedValue.type`），不是对象
                   "literal": {"type": "bool", "value": bool(literal)}}],
        "exits": [{"id": "go", "flow": fid, "state": sid,
                   "condition": "allow", "target": tgt}],
    }
    bag = document.get(collection)
    if not isinstance(bag, list):
        bag = []
        document[collection] = bag
    bag.append({"id": qid, "expression": expression})

    validation = rd.validate_rules_project(package)
    if validation:
        return _fail(package, [{"code": "STATEQ-900", "path": "document",
                                "message": "；".join(
                                    str(one) for one in validation[:3])}])
    return md.EditResult(package, [], {"changed": True, "collection": collection})
