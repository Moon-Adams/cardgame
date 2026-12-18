"""M024 对象方法（调用）与能力绑定 —— 调用模型层。

行文：「拟 `native/rules_invocation.py edit_invocation(project,invocation_id,receiver_id,
method_id,bindings)` → `EditResult`；拟 `native/material_capabilities.py
bind_capability(package,definition_id,capability_ids)` → 候选声明及依赖；
规则窗/物料窗分别接方法和能力页。对照 `web/invocationForm.ts editableMethods/
applyInvocationForm`、`web/capacitySelection.ts listCapacityTargets/readCapacitySelection`。」

契约（读 `invocationForm.ts` 与 `rules-v1/0.2.9/method-catalog.json` 后确认）：

- 目录 `methods[]` 每项有 `methodId`、`receiverType`、`parameters[{name,type}]`、
  `allowedSegments`、`preconditions` 等；
- **只列运行端接入的方法**（`editableMethods(catalog, executable)`）：
  列出未接入的会让作者配出"编译期就被拒"的调用；
- **段内产生的参数作者不填**（`segmentParams`）：写进去会被运行端明确拒绝；
- **未提供的键不写**：写 `null` 会把"没填"变成一次清空操作
  （键缺失 = 未提供；JSON `null` = 明确置空，两者不同）；
- 改身份（receiver / method）前要看**事件已保存段的引用**，跨归属要拦。

本模块只做调用（invocation）部分；能力绑定见后续 `material_capabilities.py`。
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from . import material_document as md

OPERATIONS = ("create", "update", "remove")


def _diag(path: str, message: str) -> md.Diagnostic:
    return md.Diagnostic(path, message)


# ── 方法目录 ────────────────────────────────────────────────────────────
def load_catalog() -> dict:
    """读方法目录（`rules-v1/0.2.9/method-catalog.json`）。"""
    import json
    from pathlib import Path
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = (parent / "packages" / "contracts" / "schema" / "rules-v1"
                     / "0.2.9" / "method-catalog.json")
        if candidate.exists():
            return json.loads(candidate.read_text(encoding="utf-8"))
    return {"methods": []}


def editable_methods(catalog: Mapping[str, Any],
                     executable: Iterable[str] | None = None) -> list[dict]:
    """可编辑的方法清单：**只列运行端接入的**。

    `executable` 为 None 时退回"目录里的全部"（此时调用方要自负被编译期拒绝的风险，
    窗口应显式传入运行端清单）。
    """
    allowed = None if executable is None else set(executable)
    found: list[dict] = []
    for one in catalog.get("methods") or []:
        if not isinstance(one, Mapping):
            continue
        if allowed is not None and one.get("methodId") not in allowed:
            continue
        found.append(dict(one))
    return found


def find_method(catalog: Mapping[str, Any], method_id: str) -> dict | None:
    for one in catalog.get("methods") or []:
        if isinstance(one, Mapping) and one.get("methodId") == method_id:
            return dict(one)
    return None


def declared_params(method: Mapping[str, Any] | None) -> list[str]:
    if not isinstance(method, Mapping):
        return []
    return [str(one.get("name")) for one in method.get("parameters") or []
            if isinstance(one, Mapping) and one.get("name")]


def segment_params(method: Mapping[str, Any] | None) -> list[str]:
    """段内产生的参数（作者不填）。

    C378 `QA-M024-PARAM01`：判据要**共用运行侧的段产入口** `segment_produced`，
    不能只看目录里的 `segmentParameters` 字段——真实 0.2.9 目录里
    `Z.SHUFFLE` 的 `permutation` 是由运行段产生的，只有运行侧登记才知道；
    v1 只查测试夹具里的字段，于是把 `permutation` 也列给作者填，
    编译期再拒绝（`COMPILER` 明确不许作者写已产生的值）。
    """
    if not isinstance(method, Mapping):
        return []
    method_id = str(method.get("methodId") or "")
    declared = declared_params(method)
    produced: set[str] = set()
    try:
        from rules_v1.runtime.wiring import segment_produced
    except Exception:                            # noqa: BLE001 - 无运行侧时退回目录
        segment_produced = None                  # type: ignore[assignment]
    if segment_produced is not None:
        produced.update(str(one) for one in segment_produced(method_id))
    listed = method.get("segmentParameters")
    if isinstance(listed, list):
        produced.update(str(one) for one in listed)
    return [one for one in declared if one in produced]


def author_params(method: Mapping[str, Any] | None) -> list[str]:
    """作者要填的参数 = 声明的 − 段内产生的。"""
    produced = set(segment_params(method))
    return [one for one in declared_params(method) if one not in produced]


# ── 读 ──────────────────────────────────────────────────────────────────
def read_invocations(project: Mapping[str, Any]) -> list[dict]:
    """列出调用：id、接收者绑定、方法绑定、参数、流程/事件归属。

    真实记录形状（`author-package.schema.json#/$defs/Invocation`，**先读后写**）：
    `{id, receiverBinding:{instanceId,kind?}, methodBinding:{methodId},
      parameters?, flowId?, eventId?}`；`parameters` 可为对象或数组
    （「形状由方法目录约束」），本模块**原样保留**，不强行归一。
    """
    document = project.get("document") or {}
    found: list[dict] = []
    for one in document.get("invocations") or []:
        if not isinstance(one, Mapping) or "expansionBinding" in one:
            continue
        receiver = one.get("receiverBinding")
        method = one.get("methodBinding")
        parameters = one.get("parameters")
        if isinstance(parameters, Mapping):
            names = sorted(parameters)
        elif isinstance(parameters, list):
            names = [key for item in parameters if isinstance(item, Mapping)
                     for key in item]
        else:
            names = []
        found.append({
            "invocationId": one.get("id"),
            "receiverId": (receiver.get("instanceId")
                           if isinstance(receiver, Mapping) else None),
            "receiverKind": (receiver.get("kind")
                             if isinstance(receiver, Mapping) else None),
            "methodId": (method.get("methodId")
                         if isinstance(method, Mapping) else None),
            "parameterNames": names,
            "flowId": one.get("flowId"),
            "eventId": one.get("eventId"),
        })
    return found


def read_invocation(project: Mapping[str, Any],
                    invocation_id: str) -> dict | None:
    document = project.get("document") or {}
    for one in document.get("invocations") or []:
        if isinstance(one, Mapping) and one.get("id") == invocation_id:
            return md._deep_copy(dict(one))
    return None


# ── 参数值 ──────────────────────────────────────────────────────────────
_PRESENT = object()


def _coerce(name: str, declared_type: str, value: Any,
            where: str) -> tuple[Any, list[md.Diagnostic]]:
    """按目录声明的类型核对一个参数值；返回 `(值, 诊断)`。

    `_PRESENT` 表示**未提供**（键缺失 → 不写，不是写 null）。
    """
    problems: list[md.Diagnostic] = []
    if value is _PRESENT:
        return _PRESENT, problems
    kind = declared_type or ""
    if kind == "locationRef|null" and value is not None:
        if not isinstance(value, Mapping) or not all(
                isinstance(value.get(k), str) and value[k].strip() for k in ("mapId", "locationId")):
            return _PRESENT, [_diag(where, "请填写地图和地点，例如 boardA / port，或选择清除")]
    if kind.startswith(("bounded_set", "list", "array<")):
        if not isinstance(value, (list, tuple)):
            problems.append(_diag(where, f"参数 {name} 需要集合，收到 {type(value).__name__}"))
            return _PRESENT, problems
        return [one for one in value], problems
    if kind in ("integer", "int"):
        if isinstance(value, bool) or not isinstance(value, int):
            problems.append(_diag(where, f"参数 {name} 需要整数"))
            return _PRESENT, problems
        return value, problems
    if kind in ("boolean", "bool"):
        if not isinstance(value, bool):
            problems.append(_diag(where, f"参数 {name} 需要布尔"))
            return _PRESENT, problems
        return value, problems
    if kind == "null":
        if value is not None:
            problems.append(_diag(where, f"参数 {name} 只接受 null"))
            return _PRESENT, problems
        return None, problems
    if kind in ("text", "string"):
        if not isinstance(value, str):
            problems.append(_diag(where, f"参数 {name} 需要文本"))
            return _PRESENT, problems
        return value, problems
    # 引用类（playerRef / regionRef / packageRef / …）或未知类型：只要求有值
    if value is None:
        return None, problems
    return value, problems


def build_parameters(method: Mapping[str, Any],
                     bindings: Mapping[str, Any] | None,
                     where: str = "$.invocations[0].parameters"
                     ) -> tuple[dict, list[md.Diagnostic]]:
    """把作者给的 `bindings` 转成要写入的 `parameters`。

    - **未提供的键不写**（缺失 ≠ null）；
    - **段内产生的参数拒绝**（写进去运行端会拒）；
    - 目录里没声明的参数键拒绝。
    """
    problems: list[md.Diagnostic] = []
    given = dict(bindings or {})
    declared = {str(one.get("name")): str(one.get("type"))
                for one in method.get("parameters") or []
                if isinstance(one, Mapping) and one.get("name")}
    produced = set(segment_params(method))
    for name in sorted(given):
        if name in produced:
            problems.append(_diag(
                f"{where}.{name}",
                f"参数 {name} 由执行段产生，作者不能填（运行端会拒绝）"))
        elif name not in declared:
            problems.append(_diag(
                f"{where}.{name}",
                f"方法 {method.get('methodId')} 没有参数 {name}"))
    if problems:
        return {}, problems
    out: dict[str, Any] = {}
    for name in author_params(method):
        value, trouble = _coerce(name, declared.get(name, ""),
                                 given.get(name, _PRESENT),
                                 f"{where}.{name}")
        problems.extend(trouble)
        if value is not _PRESENT:
            out[name] = value
    return out, problems


# ── 写 ──────────────────────────────────────────────────────────────────
def edit_invocation(project: Mapping[str, Any], invocation_id: str,
                    receiver_id: str, method_id: str,
                    bindings: Mapping[str, Any] | None = None,
                    operation: str = "create",
                    catalog: Mapping[str, Any] | None = None,
                    executable: Iterable[str] | None = None,
                    event_id: str | None = None,
                    ) -> md.EditResult:
    """新建 / 更新 / 删除一条调用。失败整条保旧。"""
    if operation not in OPERATIONS:
        return md.EditResult(None, [_diag(
            "$.operation", f"operation 必须是 {OPERATIONS} 之一")])
    document = project.get("document")
    if not isinstance(document, Mapping):
        return md.EditResult(None, [_diag("$.document", "工程里没有可用的 document")])
    if not isinstance(invocation_id, str) or not invocation_id.strip():
        return md.EditResult(None, [_diag("$.invocationId", "调用 ID 必填")])
    invocation_id = invocation_id.strip()
    candidate = md._deep_copy(dict(project))
    invocations = candidate["document"].setdefault("invocations", [])
    if not isinstance(invocations, list):
        return md.EditResult(None, [_diag("$.document.invocations",
                                          "invocations 不是数组")])
    existing = next((one for one in invocations
                     if isinstance(one, Mapping) and one.get("id") == invocation_id),
                    None)

    if existing is not None and "expansionBinding" in existing:
        return md.EditResult(None, [_diag("$.invocationId", "请在「组合与专属动作」中修改这条调用")])
    if operation == "remove":
        if existing is None:
            return md.EditResult(None, [_diag(
                "$.invocationId", f"没有这条调用：{invocation_id}")])
        blockers = _segment_reference_blockers(candidate["document"],
                                               invocation_id)
        if blockers:
            return md.EditResult(None, [_diag("$.invocationId", blockers[0])])
        invocations[:] = [one for one in invocations
                          if not (isinstance(one, Mapping)
                                  and one.get("id") == invocation_id)]
        return _finish(candidate, {"invocationId": invocation_id})

    if operation == "create" and existing is not None:
        return md.EditResult(None, [_diag(
            "$.invocationId", f"已经有调用 {invocation_id}")])
    if operation == "update" and existing is None:
        return md.EditResult(None, [_diag(
            "$.invocationId", f"没有这条调用：{invocation_id}")])

    catalog = catalog if catalog is not None else load_catalog()
    from rules_v1.domain import relation_actions as relations
    from rules_v1.runtime.wiring import FLOW_RESULT_METHODS, OPENING_METHODS
    if method_id == "T.DESTROY" and not (document.get("schemaVersion") == document.get("semanticVersion") == "0.2.12"):
        return md.EditResult(None, [_diag("$.methodId", "销毁开局卡牌需要 0.2.12 工程")])
    if method_id in OPENING_METHODS and not (document.get("schemaVersion") == document.get("semanticVersion") in ("0.2.11", "0.2.12")):
        return md.EditResult(None, [_diag("$.methodId", "此动作需要 0.2.11 规则和语义版本")])
    if method_id in FLOW_RESULT_METHODS:
        if receiver_id != "$flow":
            return md.EditResult(None, [_diag("$.receiverId", "流程操作请选择当前流程 $flow")])
        if method_id == "F.START_CHILD":
            bindings = dict(bindings or {})
            bindings.setdefault("params", {})
            if not isinstance(bindings["params"], Mapping):
                return md.EditResult(None, [_diag("$.parameters", "请用 名称=值 填写子流程参数")])
    if method_id in relations.TYPES or method_id == "Z.REMOVE":
        catalog = relations.extend_catalog(catalog, removal=method_id == "Z.REMOVE")
        if method_id == "Z.REMOVE":
            candidate["document"].setdefault("initialSetup", {}).setdefault("regionRemoval", dict(relations.REMOVAL))
            bindings = dict(bindings or {})
            bindings.setdefault("disposition", "empty")
            if bindings["disposition"] != "empty":
                return md.EditResult(None, [_diag("$.parameters", "请先移空区域并解除关联")])
    if method_id == "M.CREATE_Z":
        bindings = dict(bindings or {})
        bindings.setdefault("capacities", {})
        if not isinstance(bindings["capacities"], Mapping):
            return md.EditResult(None, [_diag("$.parameters", "请填写容量，例如 members=3")])
    method = find_method(catalog, method_id)
    if method is None:
        return md.EditResult(None, [_diag(
            "$.methodId", f"方法目录里没有 {method_id}")])
    if executable is not None and method_id not in set(executable):
        return md.EditResult(None, [_diag(
            "$.methodId",
            f"方法 {method_id} 尚未被运行端接入；列出它会让作者配出编译期必拒的调用")])
    if not isinstance(receiver_id, str) or not receiver_id.strip():
        return md.EditResult(None, [_diag("$.receiverId", "接收者 ID 必填")])
    expected = method.get("receiverType")
    # C378 `QA-M024-RECEIVER01`：按**实际方法的接收者命名空间**核存在与种类，
    # 不再"只核有没有给"。编译门保留——这里只是把同一判据前移到作者侧。
    receiver_problems = _receiver_problems(
        document, method_id, method, receiver_id.strip())
    if method_id in relations.TYPES:
        setup = candidate["document"].setdefault("initialSetup", {})
        setup.setdefault("relationActions", dict(relations.FLAG))
        expected = relations.kind_of(setup, receiver_id.strip())
        if expected not in ("material", "region"):
            return md.EditResult(None, [_diag("$.receiverId", "先在「归属与控制」设置这个区域或物件")])
        bindings = dict(bindings or {})
        bindings.setdefault("target", {"kind": expected, "instanceId": receiver_id.strip()})
    elif receiver_problems and method_id not in FLOW_RESULT_METHODS:
        return md.EditResult(None, receiver_problems)
    if isinstance(expected, str) and "+" in expected:
        expected = ("material" if receiver_id.strip() in _card_instances(document)
                    else _definition_kinds(document).get(receiver_id.strip()))
    parameters, problems = build_parameters(method, bindings,
                                            f"$.document.invocations[{invocation_id}].parameters")
    if problems:
        return md.EditResult(None, problems)

    changed_identity = existing is not None and (
        (existing.get("receiverBinding") or {}).get("instanceId") != receiver_id.strip()
        or (existing.get("methodBinding") or {}).get("methodId") != method_id)
    if changed_identity:
        blockers = _segment_reference_blockers(candidate["document"],
                                               invocation_id)
        if blockers:
            return md.EditResult(None, [_diag("$.invocationId", blockers[0])])

    # C378 `QA-M024-UPDATE01`：更新是**补丁**，只替换作者明确给出的字段。
    # v1 从零重建记录，于是顶层 `qaMemo`、`receiverBinding.qaReceiver`、
    # `methodBinding.qaMethod` 这些合法扩展字段全丢；只交 `{facing:...}` 时
    # 已保存的必填 `member` 也消失，直到生产编译才报 `parameters.member` 必填。
    if existing is not None:
        record = md._deep_copy(dict(existing))
        record["id"] = invocation_id
        receiver_binding = record.get("receiverBinding")
        if not isinstance(receiver_binding, dict):
            receiver_binding = {}
        receiver_binding["instanceId"] = receiver_id.strip()
        if isinstance(expected, str) and expected:
            receiver_binding["kind"] = expected
        record["receiverBinding"] = receiver_binding
        method_binding = record.get("methodBinding")
        if not isinstance(method_binding, dict):
            method_binding = {}
        method_binding["methodId"] = method_id
        record["methodBinding"] = method_binding
        # 参数按**补丁**合并：没提交的键沿用原值
        record["parameters"] = _merge_parameters(record.get("parameters"),
                                                 parameters)
    else:
        record = {
            "id": invocation_id,
            "receiverBinding": {"instanceId": receiver_id.strip()},
            "methodBinding": {"methodId": method_id},
            "parameters": parameters,
        }
        if isinstance(expected, str) and expected:
            record["receiverBinding"]["kind"] = expected

    # C378 `QA-M024-UPDATE01`：更新走**补丁**语义，未提交的字段沿用原记录，
    # 所以这里不另做"必填齐全"门——那会把本来就缺的历史记录也判成新错，
    # 而补丁本身已经保证不会再把已有的必填值弄丢。完整替换由调用方显式表达。

    if method_id in relations.TYPES or method_id in ("M.SEAT", "P.PARTICIPATE"):
        values = record["parameters"]
        if isinstance(values, list):
            values = {key: value for item in values for key, value in item.items()}
        players = {key for key, value in _definition_kinds(document).items() if value == "player"}
        error = None
        if method_id in relations.TYPES:
            error = relations.problem(method_id, record["receiverBinding"], values, setup, players)
        elif method_id == "M.SEAT":
            seats = values.get("assignments")
            if not (isinstance(seats, Mapping) and seats and all(
                    key in players and isinstance(seat, str) and seat.strip() for key, seat in seats.items())
                    and len(set(seats.values())) == len(seats)):
                error = "请填写玩家和席位，例如 p1=东，p2=西。每人一席，席位各不相同。"
        elif values.get("participation") not in ("playing", "ready", "left"):
            error = "请选择准备、进行中或离开"
        if error:
            return md.EditResult(None, [_diag("$.parameters", error)])
    if event_id:
        matching = [event for event in document.get("events", []) if event.get("id") == event_id]
        if len(matching) != 1 or not matching[0].get("flowId"):
            return md.EditResult(None, [_diag("$.eventId", "请选择已有且设置了流程的事件")])
        if existing and existing.get("eventId") != event_id:
            blockers = _segment_reference_blockers(document, invocation_id)
            if blockers:
                return md.EditResult(None, [_diag("$.eventId", blockers[0])])
        record.update(eventId=event_id, flowId=matching[0]["flowId"])
    if existing is not None:
        invocations[invocations.index(existing)] = record
    else:
        invocations.append(record)
    return _finish(candidate, {"invocationId": invocation_id})


def _merge_parameters(existing: Any, incoming: Any) -> Any:
    """把本次提交的参数**补丁**合进原记录（形状跟原记录走）。

    C408/C409 `QA-M024-UPDATE01`：数组形状里每项是**单键字典**
    （`{"member": "pawnA"}`、`{"facing": "face_down"}`）。v2 的合并在没命中时
    追加成 `{"name": key, "value": ...}`——那是另一种形状，会产生**重复键**
    （`{"facing":"face_down"}` 与 `{"name":"facing","value":"face_up"}` 并存），
    于是保存重开后单步并不翻面。这里改为：**按键匹配原数组项、原位改值**，
    新增项也沿用单键形状。
    """
    fresh = dict(incoming) if isinstance(incoming, Mapping) else {}
    if isinstance(existing, Mapping):
        merged = dict(existing)
        merged.update(fresh)
        return merged
    if isinstance(existing, list):
        items = [dict(one) for one in existing if isinstance(one, Mapping)]
        for key, value in fresh.items():
            for entry in items:
                if key in entry:
                    entry[key] = value          # 原位改值，键名不变
                    break
            else:
                items.append({key: value})      # 新增也走单键形状
        return items
    return fresh


def _missing_required(method: Mapping[str, Any], parameters: Any) -> list[str]:
    """作者要填但记录里没有的参数名。"""
    supplied: set[str] = set()
    if isinstance(parameters, Mapping):
        supplied = {str(key) for key in parameters}
    elif isinstance(parameters, list):
        supplied = {str(one.get("name")) for one in parameters
                    if isinstance(one, Mapping) and one.get("name")}
    return [one for one in author_params(method) if one not in supplied]


# 与编译器 `_CARD_INSTANCE_METHODS` 同向：这些方法的 instanceId 是**卡牌实例**
CARD_INSTANCE_METHODS = frozenset({"T.CARD_FLIP", "T.FORM", "T.DESTROY"})

# 与编译器 `FIXED_MATCH_RECEIVER` 同义：契约里固定的"本局"接收者
FIXED_MATCH_RECEIVER = "$match"


def _definition_kinds(document: Mapping[str, Any]) -> dict[str, str]:
    """定义 id → kind（原文 + 每个物料槽都是 `material`）。"""
    kinds: dict[str, str] = {}
    for one in document.get("definitions") or []:
        if isinstance(one, Mapping) and isinstance(one.get("id"), str):
            kinds[one["id"]] = str(one.get("kind") or "")
    for slot in document.get("materialImports") or []:
        if not isinstance(slot, Mapping):
            continue
        for one in slot.get("materials") or []:
            if isinstance(one, Mapping) and isinstance(one.get("id"), str):
                kinds.setdefault(one["id"], "material")
    return kinds


def _card_instances(document: Mapping[str, Any]) -> dict[str, str]:
    """开局卡实例 id → 模板 definitionId。"""
    found: dict[str, str] = {}
    setup = document.get("initialSetup")
    if isinstance(setup, Mapping):
        for one in setup.get("cards") or []:
            if isinstance(one, Mapping) and isinstance(one.get("id"), str) \
                    and isinstance(one.get("definitionId"), str):
                found[one["id"]] = one["definitionId"]
    return found


def _receiver_problems(document: Mapping[str, Any], method_id: str,
                       method: Mapping[str, Any] | None,
                       receiver_id: str) -> list:
    """按**实际方法的接收者命名空间**核存在与种类（C378 `QA-M024-RECEIVER01`）。

    与编译器 `_check_invocations` 同一口径：

    - 卡牌类方法（`T.CARD_FLIP`/`T.FORM`）的 `instanceId` 指向
      `initialSetup.cards` 的**实例**，种类取其模板定义；
    - 其余方法查**定义表**（原文 + 每个物料槽）；
    - `{$match}` 是固定的"结束"接收者，不在作者定义表里。

    v1 完全没做这一步，于是 `missingRegion`（未定义）与 `token`（物料定义）作
    `Z.FACE` 接收者都能成功返回候选，直到生产编译才报 `COMPILE-001`/`COMPILE-002`。
    """
    problems: list = []
    kinds = _definition_kinds(document)
    cards = _card_instances(document)
    expected = method.get("receiverType") if isinstance(method, Mapping) else None
    # 固定本局接收者：必须**同时**满足 `receiver_id == "$match"` 与
    # `receiverType == "match"`，与编译器 `is_fixed_match_receiver` 同义。
    # C409：v3 把两个条件**分别**豁免，于是 `Z.FACE`（region 方法）填 `$match`
    # 也能登记通过，直到真实编译才报 COMPILE-001。
    if receiver_id == FIXED_MATCH_RECEIVER and expected == "match":
        return problems
    if method_id in CARD_INSTANCE_METHODS or (method_id == "H.WRITE" and receiver_id in cards):
        template = cards.get(receiver_id)
        if template is None:
            problems.append(_diag(
                "$.receiverBinding",
                f"接收者 {receiver_id!r} 不是已声明的卡牌实例"
                f"（{method_id} 按 initialSetup.cards 解析）"))
            return problems
        if kinds.get(template) != "material":
            problems.append(_diag(
                "$.receiverBinding",
                f"接收者 {receiver_id!r} 的模板 {template!r} 不是物料定义"))
        return problems
    # 固定本局接收者已在上面按「名字 + 方法种类」联合豁免；
    # 这里不再按名字单独放行（C409 明确要求移除那个分支）。
    if receiver_id not in kinds:
        problems.append(_diag(
            "$.receiverBinding",
            f"接收者 {receiver_id!r} 未定义（方法 {method_id} 按定义表解析）"))
        return problems
    actual = kinds.get(receiver_id)
    if isinstance(expected, str) and expected and actual not in expected.split("+"):
        problems.append(_diag(
            "$.receiverBinding",
            f"接收者 {receiver_id!r} 的种类是 {actual!r}，"
            f"方法 {method_id} 要求 {expected!r}"))
    return problems


def _segment_reference_blockers(document: Mapping[str, Any],
                                invocation_id: str) -> list[str]:
    """事件已保存段引用该调用时，改身份/删除会让引用跨归属 → 拦。

    C378 `QA-M024-SEGMENT01`：契约里根本没有 `segment.invocationId`。
    `author-package.schema.json#/$defs/EventSegments` 规定的是**两个必填数组**：

    ```
    segments: {paymentInvocationIds: [str], resultInvocationIds: [str]}
    ```

    （`additionalProperties: false`）。v1 去找一个不存在的单值键，所以
    「允许删除被引用的 qaFaceOp、也允许把接收者从 table 改到 discard」——
    拦截形同虚设。这里按**正式形状**逐项定位，诊断指到具体数组与下标。
    """
    found: list[str] = []
    for position, event in enumerate(document.get("events") or []):
        if not isinstance(event, Mapping):
            continue
        segments = event.get("segments")
        if not isinstance(segments, Mapping):
            continue
        for key in ("paymentInvocationIds", "resultInvocationIds"):
            identifiers = segments.get(key)
            if not isinstance(identifiers, list):
                continue
            for slot, one in enumerate(identifiers):
                if str(one) != invocation_id:
                    continue
                found.append(
                    f"调用 {invocation_id} 被事件的已保存段引用"
                    f"（$.events[{position}].segments.{key}[{slot}]）；"
                    f"改接收者/方法或删除会让引用跨归属，先调整事件段")
    return found


def _finish(candidate: dict, detail: dict) -> md.EditResult:
    from . import rules_document as rd
    problems = list(rd.validate_rules_project(candidate))[:8]
    if problems:
        return md.EditResult(None, problems)
    return md.EditResult(candidate, [], detail)
