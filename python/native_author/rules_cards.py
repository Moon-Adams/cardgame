"""同模板卡实例与单实例覆盖（M017）。

契约（对照网页端 `cardForm.ts` 与冻结 0.2.9、以及随包 0.2.9 样例的实际写法）：

- 开局实例在 `initialSetup.cards[]`，形状 `{id, definitionId, values?}`。
  **注意**：网页端 UI 模型把这份逐牌覆盖叫 `overrides`，但**文档里的键是 `values`**
  （随包 `examples/assembly-0.2.9.json` 的 `right` 就是 `"values": {...}`），
  所以本模块读写的是 `values`。
- 同一模板可登记多张牌；**一张牌的覆盖不影响另一张**。
- 三种状态必须可区分（行内要求「继承、显式空集合及适用的 null 往返可区分」）：
  - **继承**：`values` 里**没有**该键 → 用模板默认；
  - **显式 null**：键在、值是 `null`；
  - **显式值**：键在、值是给定值（含空集合 `[]` / `{}`）。
  网页端用「空串=清除」做界面简化；本模块用显式 `mode`，避免把
  "空集合" 与 "继承" 混为一谈。
- 批量登记不接受空行/空 ID；至少一个（沿用 `appendInheritedCardInstances`）。

本模块只做模型：不改盘、不弹窗。规则窗的实例/覆盖页按其行文「规则窗实例/覆盖页接」，
页接线待该文件写权（本轮不越权改 `rules_window.py`）。

失败一律 `EditResult(package=None)` 且**不改传入的工程**。
"""
from __future__ import annotations

from typing import Any, Mapping

from . import material_document as md

OPERATIONS = ("append", "remove")
OVERRIDE_MODES = ("inherit", "null", "set")


def _document(project: Mapping[str, Any]) -> Mapping[str, Any] | None:
    document = project.get("document")
    return document if isinstance(document, Mapping) else None


def _cards(document: Mapping[str, Any]) -> list:
    setup = document.get("initialSetup")
    if not isinstance(setup, Mapping):
        return []
    raw = setup.get("cards")
    return list(raw) if isinstance(raw, (list, tuple)) else []


def _index_of_card(cards: list, card_id: str) -> int | None:
    for position, one in enumerate(cards):
        if isinstance(one, Mapping) and one.get("id") == card_id:
            return position
    return None


def _body_of(one: Any) -> Mapping[str, Any] | None:
    if not isinstance(one, Mapping):
        return None
    body = one.get("body")
    return body if isinstance(body, Mapping) else None


def _is_card_template(one: Any) -> bool:
    """**卡牌模板**的判据：物料 body 里声明了 `cardAttributes`。

    C369 `QA-M017-TEMPLATE01`：v1 只要求 `kind == "material"`，于是地图定义
    `route`（`body.materialKind="map"`，只有 `map.locations`）也能被登记成卡实例，
    落盘后初态报 `COMPILE-011`「非卡物料」。卡牌模板以 `cardAttributes` 为标志
    （与编译器 `_check_cards` 要求"该定义必须有 cardAttributes"一致）。
    """
    if not isinstance(one, Mapping) or one.get("kind") != "material":
        return False
    body = _body_of(one)
    if body is None:
        return False
    attributes = body.get("cardAttributes")
    return isinstance(attributes, Mapping)


def _template_ids(document: Mapping[str, Any],
                  project: Mapping[str, Any] | None = None) -> set[str]:
    """可当**卡牌模板**的物料定义 id。

    模板可能来自**两处**（行内：「模板列表读 M002 已有快照」）：
    ① `document.definitions`；② `materialImports[*].materials` 快照里的物料。
    只看 ① 会把"定义已移进快照"的样例判成没有模板（实测踩到）。
    两处都只收 `_is_card_template` 判定的卡牌模板。
    """
    found: set[str] = set()

    def consider(one: Any) -> None:
        if _is_card_template(one):
            identifier = one.get("id")
            if isinstance(identifier, str) and identifier:
                found.add(identifier)

    for one in document.get("definitions") or []:
        consider(one)
    for snapshot in (project or {}).get("materialImports") or []:
        if not isinstance(snapshot, Mapping):
            continue
        for one in snapshot.get("materials") or []:
            consider({"kind": "material", "id": one.get("id"),
                      "body": one.get("body")} if isinstance(one, Mapping)
                     else one)
    return found


def _card_attributes(document: Mapping[str, Any],
                     project: Mapping[str, Any] | None,
                     definition_id: str) -> dict | None:
    """按定义 ID 取该模板的 `cardAttributes` 声明（文档优先，其次快照）。

    同一 ID 两处都在时与 `assemble_project` 同向：**快照那份才是实际供给**。
    """
    found: dict | None = None
    for one in document.get("definitions") or []:
        if isinstance(one, Mapping) and one.get("id") == definition_id \
                and _is_card_template(one):
            found = dict(_body_of(one) or {})
    for snapshot in (project or {}).get("materialImports") or []:
        if not isinstance(snapshot, Mapping):
            continue
        for one in snapshot.get("materials") or []:
            if not isinstance(one, Mapping) or one.get("id") != definition_id:
                continue
            candidate = {"kind": "material", "id": one.get("id"),
                         "body": one.get("body")}
            if _is_card_template(candidate):
                found = dict(_body_of(candidate) or {})
    if found is None:
        return None
    attributes = found.get("cardAttributes")
    return dict(attributes) if isinstance(attributes, Mapping) else None


def card_template_ids(project: Mapping[str, Any]) -> list[str]:
    """**前向窗口用**的公开读取口：当前工程里可当卡模板的定义 ID（排序后）。

    C375：「候选取当前工程原文与快照中的合格卡模板，显示并保留完整 ID，route 不在列表中。
    若需共享模型接口，由返修在 `rules_cards.py` 提供模板 ID 读取，前向只调用。」
    只返回 ID 字符串；判据与 `edit_cards` 完全同一处（`_is_card_template`），
    避免窗口自建一份口径。
    """
    document = _document(project)
    if document is None:
        return []
    return sorted(_template_ids(document, project))


def read_cards(project: Mapping[str, Any]) -> list[dict[str, Any]]:
    """列出开局卡实例：ID、模板、以及**逐键**的覆盖值与状态。"""
    document = _document(project)
    if document is None:
        return []
    found: list[dict[str, Any]] = []
    for one in _cards(document):
        if not isinstance(one, Mapping):
            continue
        values = one.get("values")
        overrides: dict[str, Any] = {}
        if isinstance(values, Mapping):
            for key, value in values.items():
                overrides[str(key)] = value
        found.append({
            "cardId": str(one.get("id")),
            "definitionId": str(one.get("definitionId")),
            "overrides": overrides,
        })
    return found


def read_override(project: Mapping[str, Any], card_id: str,
                  field: str) -> dict[str, Any] | None:
    """单字段状态：`{"mode": "inherit"|"null"|"set", "value": ...}`。"""
    document = _document(project)
    if document is None:
        return None
    index = _index_of_card(_cards(document), card_id)
    if index is None:
        return None
    material = _cards(document)[index]
    values = material.get("values")
    if not isinstance(values, Mapping) or field not in values:
        return {"mode": "inherit", "value": None}
    value = values.get(field)
    if value is None:
        return {"mode": "null", "value": None}
    return {"mode": "set", "value": value}


def edit_cards(project: Mapping[str, Any], definition_id: str,
               instance_ids: list[str],
               operation: str = "append") -> md.EditResult:
    """按模板批量登记 / 移除开局卡实例。

    - `append`：为每个 ID 建 `{id, definitionId}`（不写 `values`，即全部**继承**）；
    - `remove`：删掉这些实例（同时清掉指向它们的摆放）。
    """
    if operation not in OPERATIONS:
        return md.EditResult(None, [md.Diagnostic(
            "$.operation", f"不支持的卡实例操作：{operation!r}（可用 {OPERATIONS}）")])
    document = _document(project)
    if document is None:
        return md.EditResult(None, [md.Diagnostic(
            "$.document", "工程里没有可用的 document")])
    template = (definition_id or "").strip()
    if template == "":
        return md.EditResult(None, [md.Diagnostic(
            "$.initialSetup.cards", "先选一个卡牌模板")])
    if template not in _template_ids(document, project):
        return md.EditResult(None, [md.Diagnostic(
            "$.definitionId", f"没有这个物料定义：{template!r}（不能当卡牌模板）")])
    if not isinstance(instance_ids, (list, tuple)):
        return md.EditResult(None, [md.Diagnostic(
            "$.instanceIds", "实例 ID 必须是一个字符串数组")])

    wanted: list[str] = []
    for position, raw in enumerate(instance_ids):
        text = raw.strip() if isinstance(raw, str) else ""
        if text == "":
            return md.EditResult(None, [md.Diagnostic(
                f"$.instanceIds[{position}]",
                f"第 {position + 1} 行是空的：批量登记不接受空行/空 ID")])
        if any(character.isspace() for character in text):
            return md.EditResult(None, [md.Diagnostic(
                f"$.instanceIds[{position}]", f"实例 ID 不能含空白：{text!r}")])
        wanted.append(text)
    if not wanted:
        return md.EditResult(None, [md.Diagnostic(
            "$.instanceIds", "至少写一个实例 ID")])

    existing = _cards(document)
    known = {one.get("id") for one in existing if isinstance(one, Mapping)}
    # C369 `QA-M017-ID01`：**同批内**重复也要拒（v1 只查已存在，`newcard,newcard`
    # 会登记两张同 ID，落盘后初态报 COMPILE-011 重复 ID）。
    seen_in_batch: set[str] = set()
    repeated_in_batch: list[str] = []
    for one in wanted:
        if one in seen_in_batch and one not in repeated_in_batch:
            repeated_in_batch.append(one)
        seen_in_batch.add(one)
    if operation == "append" and repeated_in_batch:
        return md.EditResult(None, [md.Diagnostic(
            "$.instanceIds",
            "同一批里这些实例 ID 重复：" + "、".join(repeated_in_batch[:5]))])
    duplicated = [one for one in wanted if one in known]
    if operation == "append" and duplicated:
        return md.EditResult(None, [md.Diagnostic(
            "$.instanceIds", "这些实例 ID 已存在：" + "、".join(duplicated[:5]))])
    if operation == "remove":
        missing = [one for one in wanted if one not in known]
        if missing:
            return md.EditResult(None, [md.Diagnostic(
                "$.instanceIds", "这些实例 ID 不存在：" + "、".join(missing[:5]))])

    candidate = md._deep_copy(dict(project))
    setup = candidate["document"].setdefault("initialSetup", {})
    cards = setup.setdefault("cards", [])
    if operation == "append":
        for one in wanted:
            cards.append({"id": one, "definitionId": template})
    else:
        targets = set(wanted)
        setup["cards"] = [one for one in cards
                          if not (isinstance(one, Mapping)
                                  and one.get("id") in targets)]
        placements = setup.get("placements")
        if isinstance(placements, (list, tuple)):
            setup["placements"] = [
                one for one in placements
                if not (isinstance(one, Mapping)
                        and one.get("member") in targets)]
    return _finish(project, candidate)


def _kind_table(project: Mapping[str, Any],
                document: Mapping[str, Any]) -> dict[str, set[str]]:
    """按种类分开的对象 ID 集合，与编译器 `_check_cards` 的 `target_ids` 同源。

    C376：`ref_target_problem` 对**未传入的种类表**只做形状检查，所以 `table`
    （错误种类）与 `absent-player`（不存在）都能通过编辑器。编译器建的是四类集合：
    - `card` ← `initialSetup.cards[].id`（实例 ID）；
    - `flow` ← `document.flows[].id`；
    - `player` / `region` ← 对应种类的**定义 ID**。
    每个受支持的种类都要给出集合，即使是空集合。
    """
    table: dict[str, set[str]] = {"card": set(), "flow": set(),
                                  "player": set(), "region": set()}
    setup = document.get("initialSetup")
    if isinstance(setup, Mapping):
        for one in setup.get("cards") or []:
            if isinstance(one, Mapping) and isinstance(one.get("id"), str):
                table["card"].add(one["id"])
    for one in document.get("flows") or []:
        if isinstance(one, Mapping) and isinstance(one.get("id"), str):
            table["flow"].add(one["id"])
    for one in document.get("definitions") or []:
        if not isinstance(one, Mapping):
            continue
        kind = one.get("kind")
        identifier = one.get("id")
        if kind in ("player", "region") and isinstance(identifier, str) \
                and identifier:
            table[kind].add(identifier)
    return table


def _material_index(project: Mapping[str, Any],
                    document: Mapping[str, Any]) -> dict:
    """按编译产物 `materialIndex` 的形状给出引用目标索引。

    C375：`ValueRules` 必须用**与编译器相同的**物料/地图/身份索引初始化，否则
    「引用目标不存在」（如未知地点）查不出来。形状与 `compiler.material_index` 一致：
    `definitions[id] = {kind, map.locations}`、`instances[id] = definitionId`；
    定义来源与装配同向——原文 + 各物料槽（快照覆盖原文）。
    """
    definitions: dict[str, dict] = {}
    for one in document.get("definitions") or []:
        if not isinstance(one, Mapping):
            continue
        identifier = one.get("id")
        body = one.get("body")
        if not isinstance(identifier, str) or not identifier:
            continue
        entry: dict = {}
        if isinstance(body, Mapping):
            material_kind = body.get("materialKind")
            if isinstance(material_kind, str):
                entry["kind"] = material_kind
            block = body.get("map")
            if isinstance(block, Mapping) and isinstance(block.get("locations"), list):
                entry["map"] = {"locations": list(block["locations"])}
        definitions[identifier] = entry
    for snapshot in project.get("materialImports") or []:
        if not isinstance(snapshot, Mapping):
            continue
        for one in snapshot.get("materials") or []:
            if not isinstance(one, Mapping):
                continue
            identifier = one.get("id")
            body = one.get("body")
            if not isinstance(identifier, str) or not identifier:
                continue
            entry = {}
            if isinstance(body, Mapping):
                material_kind = body.get("materialKind")
                if isinstance(material_kind, str):
                    entry["kind"] = material_kind
                block = body.get("map")
                if isinstance(block, Mapping) \
                        and isinstance(block.get("locations"), list):
                    entry["map"] = {"locations": list(block["locations"])}
            definitions[identifier] = entry
    instances: dict[str, str] = {}
    setup = document.get("initialSetup")
    if isinstance(setup, Mapping):
        for one in setup.get("materials") or []:
            if not isinstance(one, Mapping):
                continue
            identifier = one.get("id")
            template = one.get("definitionId")
            if isinstance(identifier, str) and isinstance(template, str):
                instances[identifier] = template
    return {"definitions": definitions, "instances": instances}


def _override_problems(declaration: Mapping[str, Any], mode: str,
                       value: Any, where: str, material_index: dict,
                       kind_table: dict | None = None) -> list[md.Diagnostic]:
    """一个覆盖是否满足模板声明（复用 0.2.9 的值语义）。

    C369 `QA-M017-DECL01`：v1 只写键、不校验，于是 `cost` 能写成字符串或显式
    null、还能加未声明的新键（`cots`），都要等初态才报错。这里在**编辑阶段**拦：
    字段必须已声明；`set` 按类型/引用/枚举/整数区间/集合上下界判；`null` 只在
    `nullable: true` 时允许；`inherit` 不校验值（它只是删本实例的键）。
    """
    if mode == "inherit":
        return []
    from rules_v1.compiler.card_values import ValueRules

    source = str(declaration.get("source") or "instance")
    if source in ("fixed", "derived"):
        return [md.Diagnostic(
            where, f"该字段的 source 是 {source}，不接受开局覆盖")]
    nullable = declaration.get("nullable") is True
    if mode == "null":
        return [] if nullable else [md.Diagnostic(
            where, "该字段未声明 nullable: true，不能写显式 null")]
    rules = ValueRules(material_index=material_index, kind_table=kind_table)
    kind = declaration.get("type")
    if kind == "bounded_set":
        if not isinstance(value, (list, tuple)):
            return [md.Diagnostic(where, f"必须是集合（数组），收到 {value!r}")]
        problems: list[md.Diagnostic] = []
        min_count = declaration.get("minCount")
        max_count = declaration.get("maxCount")
        if isinstance(min_count, int) and not isinstance(min_count, bool) \
                and len(value) < min_count:
            problems.append(md.Diagnostic(
                where, f"只有 {len(value)} 项，少于 minCount {min_count}"))
        if isinstance(max_count, int) and not isinstance(max_count, bool) \
                and len(value) > max_count:
            problems.append(md.Diagnostic(
                where, f"有 {len(value)} 项，超过 maxCount {max_count}"))
        for item in value:
            reason = rules.member_problem(declaration, item,
                                          null_allowed=nullable)
            if reason:
                problems.append(md.Diagnostic(where, f"成员 {item!r}：{reason}"))
        return problems
    if value is None:
        return [] if nullable else [md.Diagnostic(
            where, "该字段未声明 nullable: true，不能是 null")]
    reason = rules.field_problem(declaration, value, null_allowed=nullable)
    return [md.Diagnostic(where, f"值不适用：{reason}")] if reason else []


def edit_override(project: Mapping[str, Any], card_id: str, field: str,
                  mode: str, value: Any = None) -> md.EditResult:
    """设置一张牌的**单个字段**覆盖，三种状态可区分。

    - `inherit`：**删掉该键** → 回到模板默认；
    - `null`：键在、值为 `null`（与"继承"不是一回事）；
    - `set`：键在、值为 `value`（空集合 `[]`/`{}` 是**显式值**，不是继承）。

    C369 `QA-M017-DECL01`：值按**该实例模板的声明**校验（声明来自
    `definitionId` 对应的文档/快照模板）；未声明的字段直接拒。
    """
    if mode not in OVERRIDE_MODES:
        return md.EditResult(None, [md.Diagnostic(
            "$.mode", f"覆盖模式必须是 {OVERRIDE_MODES} 之一（当前 {mode!r}）")])
    document = _document(project)
    if document is None:
        return md.EditResult(None, [md.Diagnostic(
            "$.document", "工程里没有可用的 document")])
    name = (field or "").strip()
    if name == "":
        return md.EditResult(None, [md.Diagnostic("$.field", "字段名必填")])
    index = _index_of_card(_cards(document), card_id)
    if index is None:
        return md.EditResult(None, [md.Diagnostic(
            f"$.initialSetup.cards.{card_id}",
            f"实例 {card_id} 不存在（不能就地新建）")])

    target_card = _cards(document)[index]
    template = target_card.get("definitionId")
    template = template if isinstance(template, str) else ""
    where = f"$.initialSetup.cards[{index}].values.{name}"

    # C375：`inherit` **先移除该实例已存在的旧覆盖**，且不受模板声明当前状态限制
    # （否则旧文件里已写坏的 `cots` 之类的键就永远清不掉）。
    if mode == "inherit":
        candidate = md._deep_copy(dict(project))
        target = candidate["document"]["initialSetup"]["cards"][index]
        values = target.get("values")
        if isinstance(values, dict):
            values.pop(name, None)
            if not values:
                target.pop("values", None)
        return _finish(project, candidate)

    declarations = _card_attributes(document, project, template)
    if declarations is None:
        return md.EditResult(None, [md.Diagnostic(
            f"$.initialSetup.cards[{index}].definitionId",
            f"实例 {card_id} 的模板 {template!r} 找不到卡牌声明，不能编辑覆盖")])
    declaration = declarations.get(name)
    if not isinstance(declaration, Mapping):
        return md.EditResult(None, [md.Diagnostic(
            where,
            f"字段 {name!r} 未在模板 {template} 的 cardAttributes 里声明")])
    problems = _override_problems(
        declaration, mode, value, where,
        _material_index(project, document), _kind_table(project, document))
    if problems:
        return md.EditResult(None, problems)

    candidate = md._deep_copy(dict(project))
    cards = candidate["document"]["initialSetup"]["cards"]
    target = cards[index]
    values = target.get("values")
    if not isinstance(values, dict):
        values = {}
        target["values"] = values
    if mode == "null":
        values[name] = None
    else:
        values[name] = md._deep_copy(value)
    return _finish(project, candidate)


def _finish(original: Mapping[str, Any], candidate: dict) -> md.EditResult:
    from . import rules_document as rd
    problems = rd.validate_rules_project(candidate)
    if problems:
        return md.EditResult(None, list(problems)[:8])
    return md.EditResult(candidate, [])
