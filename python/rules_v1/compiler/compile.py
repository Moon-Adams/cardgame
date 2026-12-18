"""I1 编译：草稿装载、引用与类型、对象能力、正常出口约束、事件索引、方法展开
终止、读取计划与来源映射。

输入 AuthorPackage/MethodCatalog/CapabilityProfile，输出 CompiledPackage 或诊断
列表。诊断含 code、severity、source、message，可定位具体配置。
"""
from __future__ import annotations

import hashlib
import json
import pathlib
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Sequence

from rules_v1.model.representations import AuthorPackage, CompiledPackage
from rules_v1.model import expression as expression_model
from rules_v1.model.diagnostic import Diagnostic
from rules_v1.runtime.wiring import segment_produced
# 牌字段值的**共用**校验与判等（默认值、实例覆盖、集合成员服从同一处），
# 以及 0.2.9 物料实例登记与 `materialIndex` 构造。
from rules_v1.compiler import card_values
from rules_v1.compiler.material_index import build_material_index


@dataclass(frozen=True)
class CompileError(Exception):
    pass


def _diag(code: str, severity: str, message: str, definition_id: str = "",
           field_path: str = "") -> Diagnostic:
    source = None
    if definition_id or field_path:
        from rules_v1.model.identity import SourceRef
        source = SourceRef(definitionId=definition_id, fieldPath=field_path or None)
    return Diagnostic(code=code, severity=severity, message=message, source=source)


#: **87 / 0.2.11**：`autoChainStepLimit` 省略时的编译缺省。
AUTO_CHAIN_DEFAULT_LIMIT = 1000
#: 承载这个字段的版本（同一条纪律：旧版本出现该字段要**显式升级**）。
AUTO_CHAIN_VERSIONS = frozenset({"0.2.11"})


def _auto_chain_step_limit(author_package: Any) -> int | None:
    """取有效步数上限：省略 → `1000`；非 0.2.11 → `None`（不带这个语义）。

    只在**校验通过之后**调用（非法值已被 `_check_auto_chain_budget` 报错，
    编译不会继续到这一步）。
    """
    version = str(getattr(author_package, "schemaVersion", "") or "")
    if version not in AUTO_CHAIN_VERSIONS:
        return None
    raw = getattr(author_package, "autoChainStepLimit", None)
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1:
        return raw
    return AUTO_CHAIN_DEFAULT_LIMIT


def _check_auto_chain_budget(author_package: Any,
                             diagnostics: list[Any]) -> None:
    """`autoChainStepLimit` 的**形状与版本门**。

    - 省略合法（编译补 1000）；
    - 必须是**正整数**：`0`、负数、布尔、字符串、分数都给**字段诊断**；
    - 旧版本（非 0.2.11）出现该字段 → **显式升级**错误，不静默忽略。
    """
    version = str(getattr(author_package, "schemaVersion", "") or "")
    allowed_here = version in AUTO_CHAIN_VERSIONS
    raw = getattr(author_package, "autoChainStepLimit", None)
    if raw is None:
        return
    if not allowed_here:
        diagnostics.append(_diag(
            "COMPILE-008", "error",
            f"旧契约 {version} 不能承载自动步数（autoChainStepLimit），"
            f"请显式升级到 0.2.11",
            field_path="autoChainStepLimit"))
        return
    # **显式 `null`**：与「缺键」是两回事 —— 契约要求它按字段报错。
    # 原始输入层用哨兵标出来（见 `tools/compile_run_driver.py`）。
    if type(raw).__name__ == "ExplicitNull":
        diagnostics.append(_diag(
            "COMPILE-008", "error",
            "autoChainStepLimit 不能是 null（省略该键表示使用缺省 1000；"
            "显式 null 不是合法值）",
            field_path="autoChainStepLimit"))
        return
    if isinstance(raw, bool) or not isinstance(raw, int):
        diagnostics.append(_diag(
            "COMPILE-008", "error",
            f"autoChainStepLimit 必须是正整数，实际 {type(raw).__name__}"
            f"（{raw!r}）",
            field_path="autoChainStepLimit"))
        return
    if raw < 1:
        diagnostics.append(_diag(
            "COMPILE-008", "error",
            f"autoChainStepLimit 必须是正整数（至少 1），实际 {raw}",
            field_path="autoChainStepLimit"))


def _author_digest(author_package: AuthorPackage) -> str:
    """固定输入摘要：规范化序列化完整语义输入（含定义正文）后 SHA-256。"""
    payload = {
        "schemaVersion": author_package.schemaVersion,
        "semanticVersion": author_package.semanticVersion,
        "packageId": author_package.packageId,
        "revision": author_package.revision,
        "definitions": [dict(d) if isinstance(d, Mapping) else asdict(d)
                        for d in author_package.definitions],
        "flows": list(author_package.flows),
        "events": list(author_package.events),
        "invocations": list(author_package.invocations),
        "queries": list(author_package.queries),
        "patterns": list(author_package.patterns),
        "initialSetup": author_package.initialSetup,
    }
    # **87 / 0.2.11**：预算不同的两份工程是**不同的输入**，摘要必须区分。
    # 只在承载该字段的版本里加入 —— 旧版本没有这个语义，
    # 加了会改掉它们原有的身份（PLAN 要求保留旧版原有身份行为）。
    if author_package.schemaVersion == "0.2.12":
        payload["actionExpansion"] = author_package.actionExpansion
    if author_package.schemaVersion in AUTO_CHAIN_VERSIONS or author_package.schemaVersion == "0.2.12":
        raw = getattr(author_package, "autoChainStepLimit", None)
        # 用**有效值**而不是原样：省略与显式 1000 语义相同，摘要也应相同。
        payload["autoChainStepLimit"] = (
            raw if isinstance(raw, int) and not isinstance(raw, bool)
            else AUTO_CHAIN_DEFAULT_LIMIT)
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return "sha256-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _def_attr(one: object, name: str) -> object:
    """**R263 / C 247**：定义可能是 **Mapping**（原始 JSON）或 **`Definition` 对象**。

    `_check_cards` 里的 `_field_of` 早就两种都吃，但本文件的
    `_collect_definition_ids` / `_def_kind` **只认对象属性** —— 于是
    **一份 definitions 是原始 dict 的工程，在走到 `_check_invocations`
    时会 `AttributeError: 'dict' object has no attribute 'id'` 而崩溃**。
    这正是 C 247 报的「**0.2.2 工程包含一个有效事件段调用时编译抛异常**」。
    """
    if isinstance(one, Mapping):
        return one.get(name)
    return getattr(one, name, None)


def _collect_definition_ids(author_package: AuthorPackage) -> set[str]:
    return {str(_def_attr(d, "id") or "") for d in author_package.definitions}


def _def_kind(author_package: AuthorPackage, definition_id: str) -> str | None:
    for d in author_package.definitions:
        if str(_def_attr(d, "id") or "") == definition_id:
            return str(_def_attr(d, "kind") or "")
    return None


def _kind_matches(receiver_kind: str | None, receiver_type: str) -> bool:
    """receiver.kind 与方法目录 receiverType 匹配（material 展开为具体物料 kind）。"""
    if receiver_kind is None or not receiver_type or receiver_type == "none":
        return True
    allowed = set(receiver_type.split("+"))
    if "material" in allowed:
        allowed |= {"card", "map", "pawn", "site_piece", "die", "marker", "resource"}
    return receiver_kind in allowed


_MATERIAL_KINDS = {"card", "map", "pawn", "site_piece", "die", "marker", "resource"}


#: 结束绑定的固定接收者（`match-end-binding-v1.json`）。
#:
#: `instanceId="$match"` + `kind="match"` 表示"本局"，由开局解析成当前 match_id，
#: **不是**作者定义表里的条目 —— 所以不参与"receiver 是否已定义"的判定。
#: 只认这一个组合：`$match` 当别的 kind 用、或别的 id 挂 match，都仍然照常校验。
FIXED_MATCH_RECEIVER = "$match"


def is_fixed_match_receiver(receiver_instance: str | None,
                            receiver_kind: str | None) -> bool:
    """是不是契约里那个固定的"本局"接收者。"""
    return (receiver_instance == FIXED_MATCH_RECEIVER
            and (receiver_kind or "").strip() == "match")


def _kind_consistent(def_kind: str | None, receiver_kind: str | None) -> bool:
    """作者定义 kind 与运行引用 kind 是否一致（material 视为具体物料父类）。"""
    if def_kind is None or receiver_kind is None:
        return True
    if def_kind == receiver_kind:
        return True
    return def_kind == "material" and receiver_kind in _MATERIAL_KINDS


def _check_invocation_links(author_package: AuthorPackage, diagnostics: list[Diagnostic]) -> None:
    """R8-01：调用声明的 flowId/eventId 与事件的入口/目标状态必须构成完整联系。

    仅校验显式声明了 flowId 或 eventId 的调用；未声明的历史配置保持原支持范围。
    缺少或指向未定义对象时给出字段诊断，不选择任意首流程/首事件补缺。
    """
    flows = {fl.get("id"): fl for fl in author_package.flows if isinstance(fl, Mapping)}
    events = {ev.get("id"): ev for ev in author_package.events if isinstance(ev, Mapping)}
    for inv in author_package.invocations:
        if not isinstance(inv, Mapping):
            continue
        inv_id = inv.get("id", "")
        flow_id = inv.get("flowId")
        event_id = inv.get("eventId")
        if not flow_id and not event_id:
            continue
        flow = flows.get(flow_id)
        if flow is None:
            diagnostics.append(_diag(
                "COMPILE-001", "error",
                f"调用 {inv_id} 的 flowId={flow_id} 未定义",
                definition_id=inv_id, field_path="flowId"))
            continue
        states = list(flow.get("states") or [])
        event = events.get(event_id)
        if event is None:
            diagnostics.append(_diag(
                "COMPILE-001", "error",
                f"调用 {inv_id} 的 eventId={event_id} 未定义",
                definition_id=inv_id, field_path="eventId"))
            continue
        binding = event.get("binding")
        entry_state = binding.get("state") if isinstance(binding, Mapping) else None
        if entry_state is not None and entry_state not in states:
            diagnostics.append(_diag(
                "COMPILE-002", "error",
                f"事件 {event_id} 的入口状态 {entry_state} 不在流程 {flow_id} 的状态中",
                definition_id=str(event_id), field_path="binding.state"))
        control = event.get("control")
        transition = control.get("transition") if isinstance(control, Mapping) else None
        if transition is not None and transition not in states:
            diagnostics.append(_diag(
                "COMPILE-002", "error",
                f"事件 {event_id} 的目标状态 {transition} 不在流程 {flow_id} 的状态中",
                definition_id=str(event_id), field_path="control.transition"))



#: 接收者是**卡牌实例**的方法（0.2.9 `ReceiverBinding` 原文：
#: "T.CARD_FLIP resolves a card instance; existing region methods resolve their
#: region definition"）。`H.WRITE` 对卡牌同样走实例绑定（R266 工单明确）。
_CARD_INSTANCE_METHODS = frozenset({"T.CARD_FLIP", "T.FORM"})


def _card_instance_definition(author_package: AuthorPackage,
                              instance_id: str) -> object:
    """`initialSetup.cards` 里该实例的 `definitionId`；不是卡牌实例则返回 None。

    这是"这个 id 是定义还是实例"的**唯一**判定处，编译期各处共用。
    """
    if not isinstance(instance_id, str) or instance_id == "":
        return None
    setup = getattr(author_package, "initialSetup", None)
    cards = setup.get("cards") if isinstance(setup, Mapping) else None
    if not isinstance(cards, (list, tuple)):
        return None
    for card in cards:
        if isinstance(card, Mapping) and card.get("id") == instance_id:
            definition_id = card.get("definitionId")
            return definition_id if isinstance(definition_id, str) else None
    return None


def _receiver_instance_id(invocation: Mapping[str, Any]) -> str:
    """取 `receiverBinding.instanceId`（缺失给空串）。"""
    binding = invocation.get("receiverBinding")
    if not isinstance(binding, Mapping):
        return ""
    value = binding.get("instanceId")
    return value if isinstance(value, str) else ""


def _omitted_card_params(method: Mapping[str, Any],
                         provided: Mapping[str, Any]) -> set[str]:
    """该调用下**必须省略**的参数名（目录 `omitForCardOperation`）。

    只有 `H.WRITE` 且本调用是**卡牌实例**、`operation` 命中时才生效；
    其余情况返回空集（不做任何放宽）。
    """
    if str(method.get("methodId")) != "H.WRITE":
        return set()
    operation = provided.get("operation")
    out: set[str] = set()
    for param in (method.get("parameters") or []):
        if not isinstance(param, Mapping):
            continue
        when = param.get("omitForCardOperation")
        name = param.get("name")
        if isinstance(when, str) and isinstance(name, str) and when == operation:
            out.add(name)
    return out

def _check_invocations(author_package: AuthorPackage, method_catalog: Mapping[str, Any],
                       diagnostics: list[Diagnostic], source_calls=frozenset(), instance_calls=frozenset()) -> None:
    """引用可解析 + receiver 类型匹配 + 方法运行端已接入。"""
    from rules_v1.runtime.wiring import is_executable
    def_ids = _collect_definition_ids(author_package)
    from ..domain import relation_actions as relations
    from ..runtime import wiring
    flows = {f.get("id"): f for f in author_package.flows if isinstance(f, Mapping)}
    events = {e.get("id"): e for e in author_package.events if isinstance(e, Mapping)}
    materials = {_def_attr(d, "id"): _def_attr(d, "body") or {} for d in author_package.definitions
                 if _def_attr(d, "kind") == "material"}
    setup = author_package.initialSetup or {}
    active = relations.enabled(author_package.schemaVersion, author_package.semanticVersion, setup)
    removal = (author_package.schemaVersion == author_package.semanticVersion == "0.2.11"
               and setup.get("regionRemoval") == relations.REMOVAL)
    if active or removal:
        method_catalog = relations.extend_catalog(method_catalog, removal=removal, relations=active)
    if "regionRemoval" in setup and not removal:
        diagnostics.append(_diag("COMPILE-002", "error", "清理空区需要 0.2.11 的 region-removal/1",
                                 field_path="initialSetup.regionRemoval"))
    if not active and "relationActions" in setup:
        diagnostics.append(_diag("COMPILE-002", "error", "归属与控制动作需要 0.2.11 的 relation-actions/1",
                                 field_path="initialSetup.relationActions"))
    method_by_id = {m["methodId"]: m for m in method_catalog.get("methods", [])}
    for inv in author_package.invocations:
        if not isinstance(inv, Mapping):
            diagnostics.append(_diag("COMPILE-001", "error", "invocation 不是对象"))
            continue
        inv_id = inv.get("id", "")
        # receiver 引用解析
        receiver = inv.get("receiverBinding") or {}
        receiver_instance = receiver.get("instanceId") if isinstance(receiver, Mapping) else None
        receiver_kind = receiver.get("kind") if isinstance(receiver, Mapping) else None
        # R36-03：0.2.0 的正式形状必须有 `instanceId`。缺它时**编译期就报**，
        # 不能等到运行时 `unknown receiver region None`——那时产物已经生成，
        # 作者拿到的是一份"编译通过、跑不起来"的包。
        if isinstance(receiver, Mapping) and not receiver_instance:
            legacy = receiver.get("fixed")
            if isinstance(legacy, Mapping) and legacy.get("region"):
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"调用 {inv_id} 的 receiverBinding 用了旧 fixed 形状；"
                    f"请改为 {{instanceId, kind}}",
                    definition_id=inv_id, field_path="receiverBinding"))
            else:
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"调用 {inv_id} 的 receiverBinding 缺 instanceId",
                    definition_id=inv_id, field_path="receiverBinding"))
        # **R266-90：按方法解析接收者命名空间。**
        # `T.CARD_FLIP`/`T.FORM`（以及卡牌上的 `H.WRITE`）的 instanceId 是
        # `initialSetup.cards` 里的**卡牌实例**，不是定义 id；其余方法仍查定义表。
        method_id_for_receiver = (
            (inv.get("methodBinding") or {}).get("methodId")
            if isinstance(inv.get("methodBinding"), Mapping) else None)
        card_definition = _card_instance_definition(author_package, receiver_instance)
        wants_card_instance = (
            method_id_for_receiver in _CARD_INSTANCE_METHODS
            or (method_id_for_receiver == "H.WRITE" and card_definition is not None))
        if inv_id in instance_calls:
            # The host-fields compiler checked the actual instance, flow and state.
            pass
        elif method_id_for_receiver in wiring.FLOW_RESULT_METHODS:
            if receiver_instance != "$flow" or receiver_kind != "flow":
                diagnostics.append(_diag("COMPILE-002", "error", "流程动作应绑定当前流程",
                                         definition_id=inv_id, field_path="receiverBinding"))
        elif method_id_for_receiver in relations.TYPES:
            if not active:
                diagnostics.append(_diag("COMPILE-003", "error", "归属与控制动作需要开启 relation-actions/1",
                                         definition_id=inv_id, field_path="methodBinding"))
        elif wants_card_instance:
            if card_definition is None:
                diagnostics.append(_diag(
                    "COMPILE-001", "error",
                    f"调用 {inv_id} 的 receiver {receiver_instance} 不是已声明的卡牌实例"
                    f"（{method_id_for_receiver} 按 initialSetup.cards 解析）",
                    definition_id=inv_id, field_path="receiverBinding"))
            else:
                card_kind = _def_kind(author_package, str(card_definition))
                if card_kind != "material":
                    diagnostics.append(_diag(
                        "COMPILE-001", "error",
                        f"调用 {inv_id} 的 receiver {receiver_instance} 的模板 "
                        f"{card_definition} 不是物料定义",
                        definition_id=inv_id, field_path="receiverBinding"))
        elif (receiver_instance and receiver_instance not in def_ids
              # **298**：`{kind:"match", instanceId:"$match"}` 是结束绑定的固定
              # 接收者，由开局解析成本局 match_id，不在作者定义表里。
              and not is_fixed_match_receiver(
                  receiver_instance, 
                  (inv.get("receiverBinding") or {}).get("kind")
                  if isinstance(inv.get("receiverBinding"), Mapping) else None)):
            diagnostics.append(_diag("COMPILE-001", "error",
                                     f"调用 {inv_id} 的 receiver {receiver_instance} 未定义",
                                     definition_id=inv_id, field_path="receiverBinding"))
        # 真实类型解析：卡牌实例取其模板定义，其余按定义表（QA-R3-04 / QA-R5-01）
        def_kind = (str(_def_kind(author_package, str(card_definition)))
                    if wants_card_instance and card_definition is not None
                    else (_def_kind(author_package, receiver_instance)
                          if receiver_instance else None))
        if inv_id not in instance_calls and not _kind_consistent(def_kind, receiver_kind):
            diagnostics.append(_diag("COMPILE-002", "error",
                                     f"调用 {inv_id} 的 receiver 自报 kind={receiver_kind} 与定义 {receiver_instance} 的 kind={def_kind} 不一致",
                                     definition_id=inv_id, field_path="receiverBinding"))
        # 方法引用解析 + receiver 类型匹配
        method_id = (inv.get("methodBinding") or {}).get("methodId") if isinstance(inv.get("methodBinding"), Mapping) else None
        method = method_by_id.get(method_id) if method_id else None
        if method_id and method is None:
            diagnostics.append(_diag("COMPILE-001", "error",
                                     f"调用 {inv_id} 的方法 {method_id} 不在方法目录",
                                     definition_id=inv_id, field_path="methodBinding"))
        # **接收者类型必须与方法声明匹配。**
        # R42-01：这段曾被上一版的参数检查写成 `elif`，条件被 `if method is not None`
        # 完全覆盖，于是**永远不可达**——把 receiver 改成 player、方法仍是 Z.FACE
        # 也能编译通过且无诊断。两个检查是**独立**的，不能串成 if/elif。
        if method is not None and receiver_kind is not None:
            receiver_type = method.get("receiverType", "")
            if not _kind_matches(receiver_kind, receiver_type):
                diagnostics.append(_diag("COMPILE-002", "error",
                                         f"调用 {inv_id} 的 receiver kind={receiver_kind} 不匹配方法 {method_id} 的 receiverType={receiver_type}",
                                         definition_id=inv_id, field_path="receiverBinding"))
        # **作者必填参数必须齐全。**
        # R42-01：上一版只查可空参数，理由是「避免改动旧运行期测试」——
        # 但那是拿削弱编译语义去保住测试路径，方向错了。能力03§3 要求
        # 「参数齐全、类型适配」，缺 `facing` 的 FACE 不该编译通过。
        # 需要测运行期拒绝的用例，应显式构造旧的/无效的编译记录，不能反向放松编译。
        if method is not None:
            # **R268-1**：`parameters` 在已发布样例里是**对象**，历史写法是对象数组。
            # 编译期必须两种都读，否则合法作者包会被判"缺少参数 facing"。
            provided: set[str] = set()
            #: 参数名 → 值（`operation` 的判定要用**值**，不是名字）。
            provided_values: dict[str, Any] = {}
            raw_params = inv.get("parameters")
            if isinstance(raw_params, Mapping):
                provided.update(raw_params.keys())
                provided_values.update(dict(raw_params))
            else:
                for entry in (raw_params or []):
                    if isinstance(entry, Mapping):
                        provided.update(entry.keys())
                        provided_values.update(dict(entry))
            if (any(isinstance(v, Mapping) and "$source" in v for v in provided_values.values())
                    and inv_id not in source_calls):
                diagnostics.append(_diag("COMPILE-003", "error", "动态参数需要 0.2.12 玩家动作",
                                         definition_id=inv_id, field_path="parameters"))
            if method_id in wiring.OPENING_METHODS and not (
                    author_package.schemaVersion == author_package.semanticVersion == "0.2.11"):
                diagnostics.append(_diag("COMPILE-003", "error", "此动作需要 0.2.11 规则和语义版本",
                                         definition_id=inv_id, field_path="methodBinding"))
            if method_id in ("M.CREATE_T", "M.CREATE_Z"):
                key = provided_values.get("definitionId")
                capacities = provided_values.get("capacities")
                region = provided_values.get("regionId")
                valid = (isinstance(key, str) and is_fixed_match_receiver(receiver_instance, receiver_kind))
                if method_id == "M.CREATE_Z":
                    valid = (valid and _def_kind(author_package, key) == "region"
                             and isinstance(capacities, Mapping)
                             and all(isinstance(k, str) and k.strip() and type(v) is int and v >= 0
                                     for k, v in capacities.items()))
                else:
                    valid = valid and key in materials and (region is None or _def_kind(author_package, region) == "region")
                if not valid:
                    diagnostics.append(_diag("COMPILE-002", "error", "请检查本局对象、模板、放入区域或容量",
                                             definition_id=inv_id, field_path="parameters"))
            if method_id == "Z.REMOVE" and (not removal or provided_values != {"disposition": "empty"}):
                diagnostics.append(_diag("COMPILE-002", "error", "请使用清理空区动作，先移走物件并解除关联",
                                         definition_id=inv_id, field_path="parameters"))
            if method_id in ("Z.QUANTITY", "Z.STOCK"):
                cash = method_id == "Z.QUANTITY"
                key = provided_values.get("resource" if cash else "definition")
                count = provided_values.get("quantity" if cash else "count")
                target = provided_values.get("target")
                if not (isinstance(key, str) and key in materials and
                        (not cash or materials[key].get("materialKind") == "resource") and
                        type(count) is int and count > 0 and isinstance(target, Mapping) and
                        _def_kind(author_package, target.get("region")) == "region"):
                    diagnostics.append(_diag("COMPILE-002", "error", "请选择有效的资源或库存、正整数数量和目标区域",
                                             definition_id=inv_id, field_path="parameters"))
            if method_id in wiring.FLOW_RESULT_METHODS:
                from ..domain.flow_actions import control_problem
                msg = control_problem(inv, method_id, provided_values, flows, events, setup)
                if msg:
                    diagnostics.append(_diag("COMPILE-004", "error", msg, definition_id=inv_id,
                                             field_path="methodBinding"))
            if active and method_id in relations.TYPES:
                players = {_def_attr(d, "id") for d in author_package.definitions if _def_attr(d, "kind") == "player"}
                error = relations.problem(method_id, receiver if isinstance(receiver, Mapping) else {},
                                          provided_values, setup, players, from_actor=inv_id in source_calls)
                if error:
                    diagnostics.append(_diag("COMPILE-002", "error", error, definition_id=inv_id,
                                             field_path="parameters"))
            if method_id in ("M.SEAT", "P.PARTICIPATE") and author_package.schemaVersion == "0.2.11":
                from ..model.instance import PLAYER_PARTICIPATION_STATES
                if method_id == "M.SEAT":
                    seats = provided_values.get("assignments")
                    valid = (is_fixed_match_receiver(receiver_instance, receiver_kind)
                             and isinstance(seats, Mapping) and bool(seats)
                             and all(_def_kind(author_package, player) == "player" and
                                     isinstance(seat, str) and seat.strip() for player, seat in seats.items())
                             and len(set(seats.values())) == len(seats))
                    path, msg = "assignments", "请为已定义的玩家分配各不相同的席位"
                else:
                    value = provided_values.get("participation")
                    valid = (receiver_kind == "player" and isinstance(value, str)
                             and value in PLAYER_PARTICIPATION_STATES)
                    path, msg = "participation", "参与状态请选择准备、进行中或离开"
                if not valid:
                    diagnostics.append(_diag("COMPILE-002", "error", f"调用 {inv_id} 的{msg}",
                                             definition_id=inv_id, field_path=f"parameters.{path}"))
            produced = segment_produced(str(method_id))
            # **段内参数不接受作者绑定。**
            # R44-01：上一版只在缺失时用 `produced` 跳过必填，但已提供的名字
            # 先被 `continue` 跳过，于是作者显式写 `permutation=[c,b,a]`
            # 也能编译通过、并在保存时被静默丢弃。**既然运行端不采信作者值，
            # 编译期就要明确拒绝**，不能让它「看起来配好了」。
            for name in sorted(provided & produced):
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"调用 {inv_id} 的参数 {name} 由执行段产生，不接受作者绑定；"
                    f"请从 parameters 中移除 {name}",
                    definition_id=inv_id, field_path=f"parameters.{name}"))
            # **R271-1**：目录里 `omitForCardOperation` 的参数（`H.WRITE.value`）
            # 在**卡牌实例 + 该操作**时必须**省略**，其余操作仍必填。
            # 之前把它一律当必填，于是合法的 `reset` 被判"缺少 value"，
            # 而带着 value 的 `reset` 反而通过 —— 判定被反过来了。
            omitted_for = _omitted_card_params(method, provided_values)
            for name in sorted(provided & omitted_for):
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"调用 {inv_id} 的 operation={provided_values.get('operation')!r} "
                    f"不接受参数 {name}；该操作下应省略它",
                    definition_id=inv_id, field_path=f"parameters.{name}"))
            for param in (method.get("parameters") or []):
                name = param.get("name")
                if not name or name in provided:
                    continue
                # 段内由执行段产生、作者本就不填的参数
                if name in produced:
                    continue
                if name in omitted_for:
                    continue
                param_type = str(param.get("type", ""))
                hint = ("可空参数的缺键不等于清空，要清空请显式传 null"
                        if "null" in param_type.split("|")
                        else f"参数 {name} 是必填项")
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"调用 {inv_id} 缺少参数 {name}（{param_type}）；{hint}",
                    definition_id=inv_id, field_path=f"parameters.{name}"))

        # **R267-1**：`T.CARD_FLIP` 的 `facing` 与运行期共用 `wiring.CARD_FACINGS`。
        # 编译期就拒绝 `sideways` 这类值，错误定位到 `parameters.facing`。
        if method_id == "T.CARD_FLIP":
            from rules_v1.runtime import wiring as _wiring
            for entry in (inv.get("parameters") or []):
                if isinstance(entry, Mapping) and "facing" in entry:
                    if not _wiring.is_card_facing(entry.get("facing")):
                        diagnostics.append(_diag(
                            "COMPILE-013", "error",
                            f"调用 {inv_id} 的 parameters.facing={entry.get('facing')!r} 不在允许面 "
                            f"{list(_wiring.CARD_FACINGS)} 内",
                            definition_id=inv_id, field_path="parameters.facing"))

        # R35-03：**可达但运行端接不了** 必须在编译期报出来。
        # 只校验"方法在目录里"会让产物声称可执行、运行时必然 not wired。
        # 只针对**可达调用**（本循环里出现的调用），不阻止保存不完整草稿，
        # 也不影响目录本身的完整性。
        # **R271-1**：判定要带**接收者上下文**。`H.WRITE` 的 `receiverType` 是
        # `match+player+material+region+flow`，运行端目前只接了**卡牌实例**这一种宿主；
        # 其他宿主仍按原支持范围（不因为它在目录里就声称可执行）。
        receiver_ok = True
        if method_id in ("T.RECYCLE", "H.TIMER", "H.REGISTER", "T.MOVE", "T.PLACE", "T.RELOCATE", "T.MAP_FIELD", "F.STEP", "T.ROLL", "T.SET_FACE", "H.GRANT", "T.MARKER_COUNT", "T.MARKER_REMOVE", "T.REATTACH", "T.DESTROY"):
            receiver_ok = inv_id in instance_calls
        if str(method_id) == "H.WRITE" and inv_id not in instance_calls:
            receiver_ok = _card_instance_definition(
                author_package, _receiver_instance_id(inv)) is not None
        if method_id and method is not None and (
                not is_executable(str(method_id)) or not receiver_ok):
            why = ("该方法在目录中但运行端尚未接入"
                   if not is_executable(str(method_id))
                   else "该方法的这种宿主运行端尚未接入"
                        "（请检查规则版本和接收者）")
            diagnostics.append(_diag(
                "COMPILE-003", "error",
                f"调用 {inv_id}：{why}；请改用已接入的方法或删除该调用",
                definition_id=inv_id, field_path="methodBinding"))


def _check_event_triggers(author_package: AuthorPackage,
                          diagnostics: list[Diagnostic]) -> None:
    """R195-83：`event.trigger` 的**形状、来源引用与版本门**。

    契约（0.2.3 候选，B 已发布，DS 不改协议）：
    `trigger = {kind:"region_segment_committed", eventId, segment:"payment"|"result"}`，
    三个字段必填、`additionalProperties:false`；**缺 trigger = 未配置**；
    `null`/`false`/空对象/未知字段都要**拒绝**，不能静默当未配置。

    版本纪律：`trigger` 只在 0.2.3 合法；**旧版本出现 trigger 给显式升级错误**，
    不能靠旧 schema 的 `additionalProperties` 放行新语义。

    接收范围仍由既有 `flowId`/`binding.state` 决定；本检查**不新增**
    match/record/source 实例等运行字段。
    """
    version = str(getattr(author_package, "schemaVersion", "") or "")
    allowed_here = version in _TRIGGER_VERSIONS
    event_ids = set()
    for event in author_package.events or []:
        if isinstance(event, Mapping):
            event_id = event.get("id", "")
            if isinstance(event_id, str) and event_id != "":
                event_ids.add(event_id)

    for event in author_package.events or []:
        if not isinstance(event, Mapping):
            continue
        event_id = event.get("id", "")
        where = f"事件 {event_id}"
        if "trigger" not in event:
            continue
        raw = event.get("trigger")
        # **旧版本出现 trigger**：显式升级错误
        if not allowed_here:
            diagnostics.append(_diag(
                "COMPILE-007", "error",
                f"{where}: 旧契约 {version} 不能承载事件发生订阅（trigger），"
                f"请显式升级到 0.2.3",
                field_path="trigger",
                definition_id=str(event_id)))
            continue
        # **null / 非对象**：拒绝（不是"未配置"）
        if not isinstance(raw, Mapping):
            diagnostics.append(_diag(
                "COMPILE-007", "error",
                f"{where}: trigger 必须是对象；未配置请**省略字段**，"
                f"不能写 null/false（收到 {type(raw).__name__}）",
                field_path="trigger",
                definition_id=str(event_id)))
            continue
        # **空对象**：缺必填 → 由下面的必填检查具名报出
        unknown = sorted(set(str(k) for k in raw) - {"kind", "eventId", "segment"})
        if unknown:
            diagnostics.append(_diag(
                "COMPILE-007", "error",
                f"{where}: trigger 含未知字段 {'、'.join(unknown)}；"
                f"只允许 kind/eventId/segment",
                field_path="trigger",
                definition_id=str(event_id)))
            continue
        missing = [k for k in ("kind", "eventId", "segment") if k not in raw]
        if missing:
            diagnostics.append(_diag(
                "COMPILE-007", "error",
                f"{where}: trigger 缺必填字段 {'、'.join(missing)}",
                field_path="trigger",
                definition_id=str(event_id)))
            continue
        kind = raw.get("kind")
        if kind != "region_segment_committed":
            diagnostics.append(_diag(
                "COMPILE-007", "error",
                f"{where}: trigger.kind 只支持 \"region_segment_committed\"，"
                f"收到「{kind}」",
                field_path="trigger.kind",
                definition_id=str(event_id)))
            continue
        segment = raw.get("segment")
        if segment not in ("payment", "result"):
            diagnostics.append(_diag(
                "COMPILE-007", "error",
                f"{where}: trigger.segment 只支持 \"payment\"/\"result\"，"
                f"收到「{segment}」",
                field_path="trigger.segment",
                definition_id=str(event_id)))
            continue
        source_id = raw.get("eventId")
        if not isinstance(source_id, str) or source_id == "":
            diagnostics.append(_diag(
                "COMPILE-007", "error",
                f"{where}: trigger.eventId 必须是非空字符串",
                field_path="trigger.eventId",
                definition_id=str(event_id)))
            continue
        # **来源事件必须存在**（自订阅允许：本批只看匹配、不自动执行）
        if source_id not in event_ids:
            diagnostics.append(_diag(
                "COMPILE-007", "error",
                f"{where}: trigger.eventId 指向的来源事件「{source_id}」不存在",
                field_path="trigger.eventId",
                definition_id=str(event_id)))
            continue


def _rounds_by_flow(author_package: AuthorPackage) -> dict[str, tuple[str, ...]]:
    """从流程的**真实声明**里收集输入轮 id（按 flow 分组）。

    只读作者写下的 `inputRounds` —— **不推断**、不按名字猜。
    """
    grouped: dict[str, list[str]] = {}
    for flow in getattr(author_package, "flows", ()) or ():
        if not isinstance(flow, Mapping):
            continue
        flow_id = str(flow.get("id", "") or "")
        rounds: list[str] = []
        raw = flow.get("inputRounds")
        if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
            for one in raw:
                if isinstance(one, str) and one:
                    rounds.append(one)
                elif isinstance(one, Mapping):
                    identifier = one.get("id")
                    if isinstance(identifier, str) and identifier:
                        rounds.append(identifier)
        if rounds:
            grouped[flow_id] = rounds
    return {key: tuple(value) for key, value in grouped.items()}


def _all_declared_rounds(author_package: AuthorPackage) -> set[str]:
    """全部已声明的轮 id（各 flow 取并集，供无 flow 限定时兜底）。"""
    out: set[str] = set()
    for rounds in _rounds_by_flow(author_package).values():
        out.update(rounds)
    return out


def _check_event_quotas(author_package: AuthorPackage,
                        diagnostics: list[Diagnostic],
                        *,
                        known_expressions: set[str] | None = None,
                        declared_rounds: set[str] | None = None,
                        flow_rounds: Mapping[str, Sequence[str]] | None = None,
                        ) -> None:
    """R211-86：`event.quota` 的**形状与版本门**。

    契约（0.2.4 候选，B 已发布 `frozen=false`，DS 不改 schema）：

        quota = { "max": <非负整数>,
                  "period"?: "state"|"flow"|"match"|{"roundId": <id>},
                  "owner"?:  "actor"|"proposer"
                             |{"playerExpr": <表达式ID>}
                             |{"playersExpr": <表达式ID>} }

    - `quota` **可省**：省略 = **不限次**（不是 0）；
    - `max` 必填、**非负整数**；`0` 合法但**始终超限**；
    - `period` 省略 = 状态事件取**本实状态实例**、全局事件取**本局**；
    - `owner` 省略 = 本事件**共享**额度。

    **版本纪律**：`quota` 只在 0.2.4 合法；**旧版本出现 quota 给显式升级错误**
    —— 不能靠旧 schema 的 `additionalProperties` 把新语义**静默执行**。

    本函数只核**形状与版本**；周期/归属能否从真实来源解析，属于运行期裁决
    （PLAN 86 第 2 步），不在这里假装能判定。
    """
    version = str(getattr(author_package, "schemaVersion", "") or "")
    allowed_here = version in _QUOTA_VERSIONS
    events = getattr(author_package, "events", ()) or ()
    for event in events:
        if not isinstance(event, Mapping):
            continue
        # **省略 = 不限次**：没这个键就什么都不用核
        if "quota" not in event:
            continue
        event_id = str(event.get("id", "") or "")
        where = f"事件 {event_id}" if event_id else "事件"
        raw = event.get("quota")
        if not allowed_here:
            diagnostics.append(_diag(
                "COMPILE-009", "error",
                f"{where}: 旧契约 {version} 不能承载限次配置（quota），"
                f"请显式升级到 0.2.4",
                definition_id=event_id, field_path="quota"))
            continue
        # **显式 null 不是"省略"**
        if not isinstance(raw, Mapping):
            diagnostics.append(_diag(
                "COMPILE-009", "error",
                f"{where}: quota 必须是对象；不限次请**省略字段**",
                definition_id=event_id, field_path="quota"))
            continue
        unknown = sorted(set(raw) - {"max", "period", "owner"})
        if unknown:
            diagnostics.append(_diag(
                "COMPILE-009", "error",
                f"{where}: quota 含未知字段 {'、'.join(unknown)}；"
                f"只允许 max/period/owner",
                definition_id=event_id, field_path="quota"))
        # --- max：必填、非负整数（`bool` 是 `int` 子类，必须显式拒）---
        if "max" not in raw:
            diagnostics.append(_diag(
                "COMPILE-009", "error",
                f"{where}: quota 缺必填字段 max",
                definition_id=event_id, field_path="quota.max"))
        else:
            max_value = raw.get("max")
            if isinstance(max_value, bool) or not isinstance(max_value, int):
                diagnostics.append(_diag(
                    "COMPILE-009", "error",
                    f"{where}: quota.max 必须是整数，实际 {type(max_value).__name__}",
                    definition_id=event_id, field_path="quota.max"))
            elif max_value < 0:
                diagnostics.append(_diag(
                    "COMPILE-009", "error",
                    f"{where}: quota.max 必须非负，实际 {max_value}",
                    definition_id=event_id, field_path="quota.max"))
        # --- period ---
        if "period" in raw:
            period = raw.get("period")
            if isinstance(period, str):
                if period not in ("state", "flow", "match"):
                    diagnostics.append(_diag(
                        "COMPILE-009", "error",
                        f"{where}: quota.period 只支持 state/flow/match "
                        f"或 roundId 对象，实际 {period!r}",
                        definition_id=event_id, field_path="quota.period"))
            elif isinstance(period, Mapping):
                unknown_period = sorted(set(period) - {"roundId"})
                if unknown_period:
                    diagnostics.append(_diag(
                        "COMPILE-009", "error",
                        f"{where}: quota.period 含未知字段 "
                        f"{'、'.join(unknown_period)}",
                        definition_id=event_id, field_path="quota.period"))
                elif not isinstance(period.get("roundId"), str) \
                        or period.get("roundId") == "":
                    diagnostics.append(_diag(
                        "COMPILE-009", "error",
                        f"{where}: quota.period.roundId 必须是非空字符串",
                        definition_id=event_id, field_path="quota.period.roundId"))
            else:
                diagnostics.append(_diag(
                    "COMPILE-009", "error",
                    f"{where}: quota.period 必须是字符串或 roundId 对象",
                    definition_id=event_id, field_path="quota.period"))
        # --- owner ---
        if "owner" in raw:
            owner = raw.get("owner")
            if isinstance(owner, str):
                if owner not in ("actor", "proposer"):
                    diagnostics.append(_diag(
                        "COMPILE-009", "error",
                        f"{where}: quota.owner 只支持 actor/proposer 或 "
                        f"playerExpr/playersExpr，实际 {owner!r}",
                        definition_id=event_id, field_path="quota.owner"))
            elif isinstance(owner, Mapping):
                keys = set(owner)
                if keys not in ({"playerExpr"}, {"playersExpr"}):
                    diagnostics.append(_diag(
                        "COMPILE-009", "error",
                        f"{where}: quota.owner 必须**恰好**是 "
                        f"playerExpr 或 playersExpr 之一",
                        definition_id=event_id, field_path="quota.owner"))
                else:
                    key = next(iter(keys))
                    if not isinstance(owner.get(key), str) or owner.get(key) == "":
                        diagnostics.append(_diag(
                            "COMPILE-009", "error",
                            f"{where}: quota.owner.{key} 必须是非空表达式 ID",
                            definition_id=event_id, field_path=f"quota.owner.{key}"))
            else:
                diagnostics.append(_diag(
                    "COMPILE-009", "error",
                    f"{where}: quota.owner 必须是字符串或对象",
                    definition_id=event_id, field_path="quota.owner"))

        # --- **R212-QUOTAREF01**：引用检查 ---
        #
        # 形状合法还不够：`roundId` 必须是**真实声明**的轮，
        # `playerExpr`/`playersExpr` 必须指向**真实存在**的表达式。
        # 只核"能核的" —— 缺少可识别结果绑定的图由调用方另给具名诊断。
        if declared_rounds is not None and isinstance(raw.get("period"), Mapping):
            round_id = raw["period"].get("roundId")
            if isinstance(round_id, str) and round_id:
                event_flow = str(event.get("flowId", "") or "")
                # **R213-QUOTAREF01**：作用域纪律 ——
                #
                # 有 `flowId` 的事件**只查该 flow 的 `inputRounds`**：
                # 该 flow 没声明轮就是**空集合**（合法空表返回空集合），
                # **禁止回退到"所有流程的并集"**（那会让别条流程的轮
                # 悄悄通过校验，等于放宽了作用域）。
                if event_flow != "" and flow_rounds is not None:
                    scope_rounds = set(flow_rounds.get(event_flow, ()))
                elif event_flow != "":
                    # 调用方没给分组信息时也**不并集**：只认 global 集合
                    scope_rounds = set(declared_rounds)
                else:
                    # **没有 flowId**（全局事件）才用全部声明
                    scope_rounds = set(declared_rounds)
                if round_id not in scope_rounds:
                    where_scope = (
                        f"流程 {event_flow} 内" if event_flow != "" else "本包内")
                    diagnostics.append(_diag(
                        "COMPILE-010", "error",
                        f"{where}: quota.period.roundId「{round_id}」"
                        f"不是该事件作用域内声明的轮（{where_scope}）",
                        definition_id=event_id,
                        field_path="quota.period.roundId"))
        if known_expressions is not None:
            owner = raw.get("owner")
            if isinstance(owner, Mapping):
                for key in ("playerExpr", "playersExpr"):
                    value = owner.get(key)
                    if not isinstance(value, str) or value == "":
                        continue
                    if value not in known_expressions:
                        diagnostics.append(_diag(
                            "COMPILE-010", "error",
                            f"{where}: quota.owner.{key}「{value}」"
                            f"不是已声明的表达式",
                            definition_id=event_id,
                            field_path=f"quota.owner.{key}"))
                    else:
                        # **R214-QUOTAREF01**：**存在一个表达式** ≠ **有玩家值输出**。
                        #
                        # 编译器真正编译的是条件/查询的**布尔正常出口**
                        # （`_check_expressions` 只绑定条件与状态流转），
                        # **不产生"一名玩家"或"玩家集合"这样的值**。
                        # 所以现阶段对 `playerExpr`/`playersExpr` **一律具名拒绝** ——
                        # 不能因为条目里有个 `expression` 载荷就当成玩家来源，
                        # 更不能猜某个节点是玩家。
                        #
                        # 等 B 在同后续作者协议里发布**显式结果节点绑定**后，
                        # 这里才按真实绑定核验（单玩家 vs 玩家集合分别核）。
                        want = ("一名玩家" if key == "playerExpr" else "玩家集合")
                        diagnostics.append(_diag(
                            "COMPILE-010", "error",
                            f"{where}: quota.owner.{key}「{value}」"
                            f"尚无玩家值输出绑定 —— 当前 0.2.4 的表达式只产出"
                            f"**布尔条件结果**，无法给出{want}；"
                            f"该能力待作者协议发布后接入",
                            definition_id=event_id,
                            field_path=f"quota.owner.{key}"))


def _check_events(author_package: AuthorPackage, diagnostics: list[Diagnostic]) -> None:
    """事件形状与引用：**不能因为还没配 invocation 就绕过**（R176-74③）。

    核：**唯一非空 id**、显式 `flowId`/`binding.state`/`control.transition` 的
    **形状与真实 flow/状态引用**、`priority` 的**真实数值有限性**（保 `0`）。

    **旧版未声明绑定的历史事件不擅自要求补全**：只有 `0.2.2`（本表单创建的受支持范围）
    才要求完整；更低版本只保留原有「含跳转须有 priority」这一条。
    """
    version = str(getattr(author_package, "schemaVersion", "") or "")
    strict = version in _STRICT_EVENT_VERSIONS

    # 流程与状态（按声明读，不推断）。
    #
    # **用 dict[str, list] 记全部同名声明**：原来直接覆盖成 `flow_states[id]`，
    # 重名流程会互相覆盖，`flow_states.get(flow_id)` 永远拿得到最后一个 ——
    # 于是**重名根本不可能被发现**（R179-BINDING01 点名的正是这一条）。
    flow_declarations: dict[str, list[list[str]]] = {}
    for fl in author_package.flows:
        if not isinstance(fl, Mapping):
            continue
        fl_id = fl.get("id", "")
        if isinstance(fl_id, str) and fl_id != "":
            raw_states = fl.get("states")
            states = ([str(s) for s in raw_states]
                      if isinstance(raw_states, (list, tuple)) else [])
            flow_declarations.setdefault(fl_id, []).append(states)

    # **重名要能被发现**：记次数而不是 dict 覆盖
    id_counts: dict[str, int] = {}
    for ev in author_package.events:
        if isinstance(ev, Mapping):
            ev_id = ev.get("id", "")
            if isinstance(ev_id, str) and ev_id != "":
                id_counts[ev_id] = id_counts.get(ev_id, 0) + 1

    for ev in author_package.events:
        if not isinstance(ev, Mapping):
            diagnostics.append(_diag("COMPILE-004", "error", "event 不是对象"))
            continue
        ev_id = ev.get("id", "")
        if not isinstance(ev_id, str) or ev_id == "":
            diagnostics.append(_diag("COMPILE-004", "error",
                                     "event 缺少非空 id", field_path="id"))
            continue
        if id_counts.get(ev_id, 0) > 1:
            # **不通过 dict 覆盖隐藏重名**
            diagnostics.append(_diag(
                "COMPILE-004", "error",
                f"事件 id {ev_id} 重复 {id_counts[ev_id]} 次，无法确定身份",
                definition_id=ev_id, field_path="id"))
            continue

        control = ev.get("control")
        has_transition = isinstance(control, Mapping) and bool(control.get("transition"))
        priority = ev.get("priority")
        if has_transition and priority is None:
            diagnostics.append(_diag("COMPILE-004", "error",
                                     f"事件 {ev_id} 含跳转但未填优先级", definition_id=ev_id,
                                     field_path="priority"))

        # **priority 的真实数值有限性**（保有效 0）。
        # 注意：`bool` 是 `int` 的子类，必须**先挡掉**，否则 `True` 会被当成 1。
        if priority is not None:
            if isinstance(priority, bool) or not isinstance(priority, (int, float)):
                diagnostics.append(_diag(
                    "COMPILE-004", "error",
                    f"事件 {ev_id} 的优先级必须是数值",
                    definition_id=ev_id, field_path="priority"))
            else:
                try:
                    finite = priority == priority and abs(float(priority)) != float("inf")
                except (OverflowError, ValueError):
                    finite = False
                if not finite:
                    diagnostics.append(_diag(
                        "COMPILE-004", "error",
                        f"事件 {ev_id} 的优先级必须是有限数值",
                        definition_id=ev_id, field_path="priority"))

        # ------- **统一流程解析（所有版本同一份）** -------
        #
        # 先解析，**再**按版本分流 —— 不在旧版/022 各写一份，
        # 否则又是一次"只修一边"（R179 遗漏原因）。
        ev_flow = ev.get("flowId")
        flow_declared = isinstance(ev_flow, str) and ev_flow != ""
        flow_matches: list[list[str]] = []
        if flow_declared:
            flow_matches = flow_declarations.get(ev_flow, [])
            if not flow_matches:
                diagnostics.append(_diag(
                    "COMPILE-004", "error",
                    f"事件 {ev_id} 的流程 {ev_flow} 在文档里不存在",
                    definition_id=ev_id, field_path="flowId"))
                continue
            if len(flow_matches) > 1:
                diagnostics.append(_diag(
                    "COMPILE-004", "error",
                    f"事件 {ev_id} 的流程 {ev_flow} 重复 {len(flow_matches)} 次，"
                    "无法确定归属",
                    definition_id=ev_id, field_path="flowId"))
                continue
        # **只有唯一匹配才有 states 可用**
        states = flow_matches[0] if (flow_declared and len(flow_matches) == 1) else None

        if not strict:
            # ------- 旧版：**不要求补缺字段**，但**已给的形状与引用仍须合法** -------
            if flow_declared and states is not None:
                binding = ev.get("binding")
                if binding is not None and not isinstance(binding, Mapping):
                    diagnostics.append(_diag(
                        "COMPILE-004", "error",
                        f"事件 {ev_id} 的 binding 必须是对象",
                        definition_id=ev_id, field_path="binding"))
                elif isinstance(binding, Mapping):
                    given = binding.get("state")
                    if isinstance(given, str) and given != "" and given not in states:
                        diagnostics.append(_diag(
                            "COMPILE-004", "error",
                            f"事件 {ev_id} 的源状态 {given} 不在流程 {ev_flow} 的状态里",
                            definition_id=ev_id, field_path="binding.state"))
                ctrl = ev.get("control")
                if ctrl is not None and not isinstance(ctrl, Mapping):
                    diagnostics.append(_diag(
                        "COMPILE-004", "error",
                        f"事件 {ev_id} 的 control 必须是对象",
                        definition_id=ev_id, field_path="control"))
                elif isinstance(ctrl, Mapping):
                    given = ctrl.get("transition")
                    if isinstance(given, str) and given != "" and given not in states:
                        diagnostics.append(_diag(
                            "COMPILE-004", "error",
                            f"事件 {ev_id} 的目标状态 {given} 不在流程 {ev_flow} 的状态里",
                            definition_id=ev_id, field_path="control.transition"))
            # **旧版没有 flow 上下文的既有历史事件保持原支持，不强补字段**
            continue

        # ------- 0.2.2：受支持事件必须完整 -------
        # **流程的存在性/唯一性已在上面的统一解析里判过**，这里只要求"必须声明"
        if not flow_declared:
            diagnostics.append(_diag(
                "COMPILE-004", "error", f"事件 {ev_id} 缺少 flowId",
                definition_id=ev_id, field_path="flowId"))
            continue
        if states is None:
            # 理论不可达（上面已 continue）；保底防御，避免无 states 继续往下
            continue
        flow_id = ev_flow
        binding = ev.get("binding")
        source = binding.get("state") if isinstance(binding, Mapping) else None
        if not isinstance(source, str) or source == "":
            diagnostics.append(_diag(
                "COMPILE-004", "error", f"事件 {ev_id} 缺少源状态",
                definition_id=ev_id, field_path="binding.state"))
        elif source not in states:
            diagnostics.append(_diag(
                "COMPILE-004", "error",
                f"事件 {ev_id} 的源状态 {source} 不在流程 {flow_id} 的状态里",
                definition_id=ev_id, field_path="binding.state"))
        target = control.get("transition") if isinstance(control, Mapping) else None
        if not isinstance(target, str) or target == "":
            diagnostics.append(_diag(
                "COMPILE-004", "error", f"事件 {ev_id} 缺少末尾目标",
                definition_id=ev_id, field_path="control.transition"))
        elif target not in states:
            diagnostics.append(_diag(
                "COMPILE-004", "error",
                f"事件 {ev_id} 的目标状态 {target} 不在流程 {flow_id} 的状态里",
                definition_id=ev_id, field_path="control.transition"))


def _is_match_end(inv: Mapping[str, Any]) -> bool:
    """这条调用是不是末尾结束控制（`M.END` + 固定本局接收者）。"""
    method = inv.get("methodBinding")
    if not isinstance(method, Mapping):
        return False
    if str(method.get("methodId") or "") != "M.END":
        return False
    return is_fixed_match_receiver(
        str(inv.get("receiverInstance") or
            (inv.get("receiverBinding") or {}).get("instanceId")
            if isinstance(inv.get("receiverBinding"), Mapping) else ""),
        str((inv.get("receiverBinding") or {}).get("kind") or "")
        if isinstance(inv.get("receiverBinding"), Mapping) else "")


def _check_match_end_referenced(author_package: AuthorPackage,
                                diagnostics: list[Diagnostic]) -> None:
    """每条 `M.END` 必须被**它所属事件**的结果段引用（QA-SETTLE-COMPILE01）。

    原来只沿段里的 id 走，于是"声明了但没挂进任何段"的结束调用**根本走不到**——
    它能编译通过，却永远不会被调度。
    """
    # 事件 → 该事件结果段引用集
    result_of_event: dict[str, set[str]] = {}
    for ev in author_package.events:
        if not isinstance(ev, Mapping):
            continue
        ev_id = ev.get("id")
        if not isinstance(ev_id, str) or ev_id == "":
            continue
        segments = ev.get("segments")
        if not isinstance(segments, Mapping):
            continue
        ids = segments.get("resultInvocationIds")
        result_of_event[ev_id] = ({str(one) for one in ids}
                                  if isinstance(ids, list) else set())

    for inv in author_package.invocations:
        if not isinstance(inv, Mapping) or not _is_match_end(inv):
            continue
        inv_id = inv.get("id")
        if not isinstance(inv_id, str) or inv_id == "":
            continue
        owner = inv.get("eventId")
        owner = str(owner) if isinstance(owner, str) and owner != "" else ""
        if owner == "":
            diagnostics.append(_diag(
                "COMPILE-004", "error",
                f"调用 {inv_id} 是结束本局（M.END），但没有声明所属事件；"
                "结束调用必须挂在某个事件的结果段末项",
                definition_id=inv_id, field_path="eventId"))
            continue
        if inv_id not in result_of_event.get(owner, set()):
            diagnostics.append(_diag(
                "COMPILE-004", "error",
                f"调用 {inv_id} 是结束本局（M.END），但事件 {owner} 的"
                "结果段没有引用它；结束调用必须是该事件结果段的末项",
                definition_id=owner,
                field_path="segments.resultInvocationIds"))


def _check_match_end_placement(author_package: AuthorPackage,
                               diagnostics: list[Diagnostic]) -> None:
    """`M.END` 的位置与归属（执行单第 1 步四条）。

    全部按**作者能看错**的方式报，指到具体那一条调用：
    - 非末项 / 出现在支付段 → 事件级诊断，说明它在哪一段第几位；
    - 同事件又有 `control.transition` → 互斥冲突；
    - `source` 与所属事件不一致 → 该调用的 `parameters.source`。
    """
    inv_by_id: dict[str, Mapping[str, Any]] = {}
    for inv in author_package.invocations:
        if not isinstance(inv, Mapping):
            continue
        inv_id = inv.get("id")
        if isinstance(inv_id, str) and inv_id != "":
            inv_by_id[inv_id] = inv

    for ev in author_package.events:
        if not isinstance(ev, Mapping):
            continue
        ev_id = ev.get("id")
        if not isinstance(ev_id, str) or ev_id == "":
            continue
        segments = ev.get("segments")
        if not isinstance(segments, Mapping):
            continue
        result_ids = segments.get("resultInvocationIds")
        payment_ids = segments.get("paymentInvocationIds")
        result_ids = result_ids if isinstance(result_ids, list) else []
        payment_ids = payment_ids if isinstance(payment_ids, list) else []

        # ① 支付段不许出现
        for index, inv_id in enumerate(payment_ids):
            inv = inv_by_id.get(str(inv_id))
            if inv is not None and _is_match_end(inv):
                diagnostics.append(_diag(
                    "COMPILE-004", "error",
                    f"事件 {ev_id} 的支付段第 {index} 项是 M.END；"
                    "结束本局属于结果段，且必须是末项",
                    definition_id=ev_id,
                    field_path=f"segments.paymentInvocationIds[{index}]"))

        # ② 结果段里必须是**末项**
        ends = [index for index, inv_id in enumerate(result_ids)
                if _is_match_end(inv_by_id.get(str(inv_id)) or {})]
        if len(ends) > 1:
            diagnostics.append(_diag(
                "COMPILE-004", "error",
                f"事件 {ev_id} 的结果段有 {len(ends)} 个 M.END；"
                "一轮结束只能有一个末尾结束控制",
                definition_id=ev_id, field_path="segments.resultInvocationIds"))
        if ends:
            last_index = ends[-1]
            if last_index != len(result_ids) - 1:
                diagnostics.append(_diag(
                    "COMPILE-004", "error",
                    f"事件 {ev_id} 的 M.END 是结果段第 {last_index} 项，"
                    f"不是末项（末项是 {result_ids[-1] if result_ids else '（空）'}）",
                    definition_id=ev_id,
                    field_path=f"segments.resultInvocationIds[{last_index}]"))
            # ③ 同事件又跳转 → 互斥
            control = ev.get("control")
            transition = (control.get("transition")
                          if isinstance(control, Mapping) else None)
            if transition:
                diagnostics.append(_diag(
                    "COMPILE-004", "error",
                    f"事件 {ev_id} 既有 control.transition={transition} 又有 M.END；"
                    "两者互斥，删掉其中一条",
                    definition_id=ev_id, field_path="control.transition"))

        # ④ reason/source 必须有效且来源是本事件
        #
        # **QA-SETTLE-COMPILE01**：这里原来自己判 `isinstance(params, list)` ——
        # 只认对象数组，**对象形式直接跳过**，于是 null 来源、空原因都被放过。
        # `wiring.declared_parameters` 是**全项目唯一**的参数摊平实现，两种写法都读；
        # 它的 docstring 恰好写了"对象形式被读成空字典"这个坑，我又踩了一次。
        from rules_v1.runtime import wiring as _wiring
        for inv_id in result_ids + payment_ids:
            inv = inv_by_id.get(str(inv_id))
            if inv is None or not _is_match_end(inv):
                continue
            values = _wiring.declared_parameters(inv)
            reason = values.get("reason")
            if not isinstance(reason, str) or reason.strip() == "":
                diagnostics.append(_diag(
                    "COMPILE-004", "error",
                    f"调用 {inv_id} 的 M.END.reason={reason!r} 不是有效原因；"
                    "结束本局必须给出非空 reason（样例为 normal）",
                    definition_id=str(inv_id),
                    field_path="parameters.reason"))
            source = values.get("source")
            if not isinstance(source, str) or source.strip() == "":
                diagnostics.append(_diag(
                    "COMPILE-004", "error",
                    f"调用 {inv_id} 的 M.END.source={source!r} 不是有效来源；"
                    f"结束来源必须是本事件 {ev_id}",
                    definition_id=str(inv_id),
                    field_path="parameters.source"))
            elif source != ev_id:
                diagnostics.append(_diag(
                    "COMPILE-004", "error",
                    f"调用 {inv_id} 的 M.END.source={source} 与所属事件 {ev_id} 不一致；"
                    "结束来源必须是本事件",
                    definition_id=str(inv_id),
                    field_path="parameters.source"))


def _check_event_segments(author_package: AuthorPackage,
                          diagnostics: list[Diagnostic]) -> None:
    """保存的事件段（候选契约 0.2.2 的 `event.segments`）。

    核：**形状**（两段字符串数组、可空）、**事件/调用唯一**、
    **引用存在**、**同 event/flow** 及**明确方法绑定**。
    诊断一律 `COMPILE-004`，`fieldPath` 指到**具体那一条**，
    **不用索引覆盖掩盖重名**。
    """
    # 调用 id → 声明（重复 id 要能被发现，所以记列表而不是字典覆盖）
    declared: dict[str, list[Mapping[str, Any]]] = {}
    for inv in author_package.invocations:
        if not isinstance(inv, Mapping):
            continue
        inv_id = inv.get("id", "")
        if isinstance(inv_id, str) and inv_id != "":
            declared.setdefault(inv_id, []).append(inv)

    # 事件 id → 出现次数（重名要报，不能静默取一个）
    event_counts: dict[str, int] = {}
    for ev in author_package.events:
        if isinstance(ev, Mapping):
            ev_id = ev.get("id", "")
            if isinstance(ev_id, str) and ev_id != "":
                event_counts[ev_id] = event_counts.get(ev_id, 0) + 1

    for ev in author_package.events:
        if not isinstance(ev, Mapping):
            continue
        ev_id = ev.get("id", "")
        if not isinstance(ev_id, str) or ev_id == "":
            continue
        if event_counts.get(ev_id, 0) > 1:
            diagnostics.append(_diag(
                "COMPILE-004", "error",
                f"事件 id {ev_id} 重复 {event_counts[ev_id]} 次，无法确定事件段归属",
                definition_id=ev_id, field_path="id"))
            continue
        if "segments" not in ev:
            # **缺失 = 尚未配置**，不是错误
            continue
        segments = ev["segments"]
        if not isinstance(segments, Mapping):
            diagnostics.append(_diag(
                "COMPILE-004", "error",
                f"事件 {ev_id} 的 segments 必须是对象（显式 null/false 非法）",
                definition_id=ev_id, field_path="segments"))
            continue
        ev_flow = ev.get("flowId", "")
        for key in ("paymentInvocationIds", "resultInvocationIds"):
            field_path_base = f"segments.{key}"
            if key not in segments:
                diagnostics.append(_diag(
                    "COMPILE-004", "error",
                    f"事件 {ev_id} 的 {field_path_base} 缺失",
                    definition_id=ev_id, field_path=field_path_base))
                continue
            ids = segments[key]
            if not isinstance(ids, (list, tuple)):
                diagnostics.append(_diag(
                    "COMPILE-004", "error",
                    f"事件 {ev_id} 的 {field_path_base} 必须是字符串数组",
                    definition_id=ev_id, field_path=field_path_base))
                continue
            for index, inv_id in enumerate(ids):
                field_path = f"{field_path_base}[{index}]"
                if not isinstance(inv_id, str) or inv_id == "":
                    diagnostics.append(_diag(
                        "COMPILE-004", "error",
                        f"事件 {ev_id} 的 {field_path} 必须是非空字符串",
                        definition_id=ev_id, field_path=field_path))
                    continue
                matches = declared.get(inv_id, [])
                if not matches:
                    diagnostics.append(_diag(
                        "COMPILE-004", "error",
                        f"事件 {ev_id} 的 {field_path} 引用不存在的调用 {inv_id}",
                        definition_id=ev_id, field_path=field_path))
                    continue
                if len(matches) > 1:
                    # **不静默取第一个**
                    diagnostics.append(_diag(
                        "COMPILE-004", "error",
                        f"事件 {ev_id} 的 {field_path} 引用 {inv_id}，"
                        f"但该 id 声明了 {len(matches)} 次，无法确定用哪一个",
                        definition_id=ev_id, field_path=field_path))
                    continue
                inv = matches[0]
                if inv.get("eventId") != ev_id:
                    diagnostics.append(_diag(
                        "COMPILE-004", "error",
                        f"事件 {ev_id} 的 {field_path} 引用 {inv_id}，"
                        f"但该调用属于事件 {inv.get('eventId')}",
                        definition_id=ev_id, field_path=field_path))
                elif ev_flow and inv.get("flowId") != ev_flow:
                    diagnostics.append(_diag(
                        "COMPILE-004", "error",
                        f"事件 {ev_id} 的 {field_path} 引用 {inv_id}，"
                        f"但该调用属于流程 {inv.get('flowId')}",
                        definition_id=ev_id, field_path=field_path))
                method = inv.get("methodBinding")
                method_id = (method.get("methodId")
                             if isinstance(method, Mapping) else None)
                if not isinstance(method_id, str) or method_id == "":
                    diagnostics.append(_diag(
                        "COMPILE-004", "error",
                        f"事件 {ev_id} 的 {field_path} 引用的 {inv_id} 没有明确方法绑定",
                        definition_id=ev_id, field_path=field_path))


def presence_problems(graph, definitions, setup, flows, event=None, *, version="0.2.11"):
    """编辑与编译共用同一声明范围，锁定输入取适用出口的共同参与者。"""
    tests = [node for node in graph.nodes if node.kind == "tool" and node.tool == "present"]
    from ..query.field_presence import allowed_presence_fields, check_presence
    issues = []
    modern = version in ("0.2.11", "0.2.12")
    if modern and graph.basis in ("committed_state", "locked_input", "history", "plan_state"):
        from ..query.field_presence import _get_definition_field
        regions = {_get_definition_field(row, "id") for row in definitions
                   if _get_definition_field(row, "kind") == "region"}
        fields = allowed_presence_fields(definitions, setup, "committed_state")
        for node in graph.nodes:
            if node.kind != "read":
                continue
            if graph.basis in ("committed_state", "locked_input") and (
                    not isinstance(node.read_from, str) or node.read_from not in regions):
                continue
            if (not isinstance(node.read_from, str) or node.read_field != "members"
                    or "members" not in fields.get(("region", node.read_from), ())):
                issues.append(f"节点 {node.id}：本阶段只可选已声明并公开的区域成员")
            elif node.type.type != "bounded_set" or (
                    node.type.itemType != "text"
                    and not (graph.basis in ("committed_state", "locked_input") and node.type.itemType == "ref")):
                issues.append(f"节点 {node.id}：区域成员应为文本标识列表")
    if modern and event is None and isinstance(setup, Mapping):
        cards = {row.get("id") for row in setup.get("cards") or () if isinstance(row, Mapping)}
        policies = ((setup.get("matchOptions") or {}).get("regions") or {})
        for item in setup.get("placements") or ():
            if not isinstance(item, Mapping) or item.get("member") not in cards:
                continue
            visibility = (policies.get(item.get("region")) or {}).get("visibility") or {}
            if (item.get("facing", "face_up") != "face_up" or
                    any(visibility.get(key, "public") != "public" for key in ("existence", "identity", "front"))):
                for node in graph.nodes:
                    if node.kind == "read" and node.read_from == item["member"]:
                        issues.append(f"节点 {node.id}：公开出口不能读取隐藏牌的属性")
    locked = {}
    if graph.basis == "locked_input":
        scopes = {(row.flow, row.state) for row in graph.exits}
        if event:
            scopes.add((event.get("flowId"), (event.get("binding") or {}).get("state")))
        from ..query.field_presence import locked_fields_for
        locked = locked_fields_for(definitions, flows, scopes)
        if modern and scopes:
            from ..query.field_presence import _get_definition_field
            players = {_get_definition_field(row, "id") for row in definitions
                       if _get_definition_field(row, "kind") == "player"}
            for node in graph.nodes:
                if (node.kind == "read" and isinstance(node.read_from, str)
                        and node.read_from in players and node.read_field not in locked.get(node.read_from, ())):
                    issues.append(f"节点 {node.id}：请选择该状态输入轮的参与玩家和已声明字段")
    if not tests:
        return issues
    allowed = allowed_presence_fields(definitions, setup, graph.basis, locked_fields=locked)
    return issues + [issue for node in tests for issue in check_presence(graph, node, allowed)]


def _check_event_conditions(author_package: AuthorPackage,
                            diagnostics: list[Diagnostic],
                            *,
                            card_instances: Mapping[str, Any] | None = None,
                            card_instance_fields: Mapping[str, Any] | None = None
                            ) -> None:
    """事件资格图（`events[].condition.graph`）的形状与引用校验（后置76）。

    **与 queries/patterns 的表达式分开**：
    - 复用同一套 `expression_model.from_dict`/`validate` 与包版本 `_tools_for`；
    - 但**不**进 `expressions`、**不**进 `exit_owners` ——
      事件资格图不是"正常出口"，同一 flow/state 上多个事件各自有图是合法的；
    - **也不**把事件的 `priority` 换成正常出口的固定优先级。

    **缺 `condition` 或只有元数据（无 `graph`）仍合法**；合法旧图/`basis` 保持兼容。
    """
    version = str(getattr(author_package, "schemaVersion", "") or "")
    if _is_legacy_version(version):
        # 旧契约没有 capacity 承载事件条件图；**有图**才拒绝，没图不管
        # **键存在**就算"有显式图"（哪怕值是 null/false/list —— 那也是显式声明）
        has_graph = any(
            isinstance(ev, Mapping)
            and isinstance(ev.get("condition"), Mapping)
            and "graph" in (ev.get("condition") or {})
            for ev in author_package.events
        )
        if has_graph:
            diagnostics.append(_diag(
                "COMPILE-008", "error",
                f"旧契约 {version} 不能承载事件条件图，请显式升级到 0.2.2",
                field_path="condition.graph"))
        return

    definitions = {str(_def_attr(d, "id") or ""): d
                   for d in author_package.definitions}
    flow_states = _flow_states(author_package)
    flow_ids = {str((flow or {}).get("id", "")) for flow in
                (author_package.flows or []) if isinstance(flow, Mapping)}

    for event in author_package.events:
        if not isinstance(event, Mapping):
            continue
        event_id = event.get("id", "")
        if not isinstance(event_id, str) or event_id == "":
            continue
        condition = event.get("condition")
        if condition is None:
            continue
        if not isinstance(condition, Mapping):
            diagnostics.append(_diag(
                "COMPILE-007", "error", f"事件 {event_id} 的 condition 必须是对象",
                definition_id=event_id, field_path="condition"))
            continue
        # **缺键 = 未配置（合法）**；键存在但值坏 = **显式坏形状（必须拒）**。
        # 原来用 `payload is None` 一并跳过，把 `graph: null` 也当成"没配置"了。
        if "graph" not in condition:
            # **只有元数据：合法**
            continue
        payload = condition["graph"]
        if not isinstance(payload, Mapping):
            kind = ("null" if payload is None
                    else "false" if payload is False
                    else "true" if payload is True
                    else "list" if isinstance(payload, (list, tuple))
                    else type(payload).__name__)
            diagnostics.append(_diag(
                "COMPILE-007", "error",
                f"事件 {event_id} 的 condition.graph 显式声明为 {kind}，"
                "必须是对象（未配置请直接省略 graph 键）",
                definition_id=event_id, field_path="condition.graph"))
            continue

        where = f"事件 {event_id} 的条件"
        try:
            graph = expression_model.from_dict(dict(payload))
        except (KeyError, TypeError, ValueError) as failure:
            diagnostics.append(_diag(
                "COMPILE-007", "error",
                f"{where} 无法解析: {failure}",
                definition_id=event_id, field_path="condition.graph"))
            continue

        # **"根是 bool"不用单独判**：存储形状里没有根节点，
        # 出口的 `condition` 必须指向一个 bool 类型节点 —— `validate` 已经在管这件事
        # （`exit condition must be bool`）。这里不重复判，也不发明字段。

        for problem in expression_model.validate(
                graph, tools=_tools_for(author_package.schemaVersion, author_package.initialSetup)):
            diagnostics.append(_diag(
                "COMPILE-007", "error", f"{where}: {problem}",
                definition_id=event_id, field_path="condition.graph"))

        for problem in presence_problems(graph, author_package.definitions, author_package.initialSetup,
                                         author_package.flows, event, version=author_package.schemaVersion):
            diagnostics.append(_diag("COMPILE-006", "error", f"{where}: {problem}",
                                     definition_id=event_id, field_path="condition.graph"))

        # 读取对象与字段（沿现有约定：空声明不是通配）
        # **R225/89**：`readFrom` 也可以指向**卡牌实例 id**（与 `_check_expressions`
        # 同一条纪律 —— 511 只改了那边，事件内联读取漏了，C 225 报的正是这条）。
        card_inst = dict(card_instances or {})
        card_fields = dict(card_instance_fields or {})
        for node in graph.nodes:
            if node.kind != "read":
                continue
            # **89**：`readFrom` 是对象来源时**先按对象核**；`str()` 成字典的 repr
            # 再报"未定义"会把一个合法写法报成未定义。
            selected = selected_card_source(node)
            if selected is not None:
                player, field_name = selected
                binding_of_event = _field_of(event, "binding")
                refs, declared_field = _round_choice_declaration(
                    author_package,
                    str(_field_of(event, "flow_id", "flowId") or ""),
                    str(_field_of(binding_of_event, "state") or ""))
                if not refs:
                    diagnostics.append(_diag(
                        "COMPILE-007", "error",
                        f"{where}: 用了选牌来源，但该流程/状态没有输入轮声明",
                        definition_id=event_id,
                        field_path=f"condition.graph.{node.id}.readFrom"))
                elif player not in refs:
                    diagnostics.append(_diag(
                        "COMPILE-007", "error",
                        f"{where}: 选牌来源的参与者 {player} 不在本轮 "
                        f"participantRefs {sorted(refs)} 里",
                        definition_id=event_id,
                        field_path=f"condition.graph.{node.id}.readFrom"))
                elif declared_field and field_name != declared_field:
                    diagnostics.append(_diag(
                        "COMPILE-007", "error",
                        f"{where}: 选牌来源的输入字段 {field_name} 与本轮声明 "
                        f"{declared_field} 不符",
                        definition_id=event_id,
                        field_path=f"condition.graph.{node.id}.readFrom"))
                continue
            target = str(node.read_from or "")
            field = str(node.read_field or "")
            if target not in definitions and target in card_inst:
                instance_def = str(
                    card_inst[target].get("definitionId", "") or "")
                if instance_def not in definitions:
                    diagnostics.append(_diag(
                        "COMPILE-007", "error",
                        f"{where}: 读取对象 {target} 的实例指向未知定义 "
                        f"{instance_def}",
                        definition_id=event_id,
                        field_path=f"condition.graph.{node.id}.readFrom"))
                    continue
                if field and field not in set(card_fields.get(target) or ()):
                    diagnostics.append(_diag(
                        "COMPILE-006", "error",
                        f"{where}: 读取实例 {target} 未声明字段 {field}",
                        definition_id=event_id,
                        field_path=f"condition.graph.{node.id}.readField"))
                continue
            if target not in definitions:
                diagnostics.append(_diag(
                    "COMPILE-007", "error",
                    f"{where}: 读取对象 {target} 未定义",
                    definition_id=event_id,
                    field_path=f"condition.graph.{node.id}.readFrom"))
                continue
            declared_fields = {f for f in (definitions[target].fields or [])
                               if isinstance(f, str)}
            if field and field not in declared_fields:
                diagnostics.append(_diag(
                    "COMPILE-006", "error",
                    f"{where}: 读取未声明字段 {target}.{field}",
                    definition_id=event_id,
                    field_path=f"condition.graph.{node.id}.readField"))

        # 出口的流程与状态引用
        for exit_ in graph.exits:
            flow_id = str(exit_.flow or "")
            if flow_id not in flow_states and flow_id not in flow_ids:
                diagnostics.append(_diag(
                    "COMPILE-007", "error",
                    f"{where}: 出口 {exit_.id} 的流程 {flow_id} 未定义",
                    definition_id=event_id,
                    field_path=f"condition.graph.exit.{exit_.id}"))
                continue
            states = flow_states.get(flow_id)
            if states is not None:
                for label, value in (("state", exit_.state), ("target", exit_.target)):
                    if value and str(value) not in states:
                        diagnostics.append(_diag(
                            "COMPILE-007", "error",
                            f"{where}: 出口 {exit_.id} 的 {label} {value} "
                            f"不属于流程 {flow_id} 的已声明实状态",
                            definition_id=event_id,
                            field_path=f"condition.graph.exit.{exit_.id}.{label}"))


def _check_flow_entry(author_package: AuthorPackage, diagnostics: list[Diagnostic]) -> None:
    """叶状态入口：flow 至少声明一个 state（入口实状态可进入）。"""
    for fl in author_package.flows:
        if not isinstance(fl, Mapping):
            diagnostics.append(_diag("COMPILE-002", "error", "flow 不是对象"))
            continue
        states = fl.get("states")
        if not states:
            diagnostics.append(_diag("COMPILE-002", "error",
                                     f"flow {fl.get('id', '')} 未声明入口状态",
                                     definition_id=fl.get("id", ""), field_path="states"))


def _check_card_choice(
    raw: Any, flow_id: str, where: str, *,
    refs: Sequence[Any], region_ids: set[str], participants: set[str],
    diagnostics: list[Diagnostic],
) -> None:
    """一轮选牌配置的引用控制（PLAN 第 1 条三条）。

    形状按 B 的 `input-round-card-choice-v1`：
    `{inputField: 非空字符串, regionByPlayer: {玩家: 区域}}`。
    错误一律给到**作者实际写的那个字段**（`where` 指到轮次 + 具体键）。
    """
    path = f"{where}.cardChoice"
    if not isinstance(raw, Mapping):
        diagnostics.append(_diag(
            "COMPILE-002", "error",
            f"flow {flow_id} 的 {path} 必须是对象"
            f"（实际 {type(raw).__name__}）",
            definition_id=flow_id, field_path=path))
        return

    field_name = raw.get("inputField")
    if not isinstance(field_name, str) or not field_name:
        diagnostics.append(_diag(
            "COMPILE-002", "error",
            f"flow {flow_id} 的 {path}.inputField 必须是非空字符串",
            definition_id=flow_id, field_path=f"{path}.inputField"))

    by_player = raw.get("regionByPlayer")
    if not isinstance(by_player, Mapping) or not by_player:
        diagnostics.append(_diag(
            "COMPILE-002", "error",
            f"flow {flow_id} 的 {path}.regionByPlayer 必须是非空对象",
            definition_id=flow_id, field_path=f"{path}.regionByPlayer"))
        return

    # ① 键**恰等**参与者：多一个、少一个都报，并指出是哪个键
    for key in by_player:
        if str(key) not in participants:
            diagnostics.append(_diag(
                "COMPILE-002", "error",
                f"flow {flow_id} 的 {path}.regionByPlayer 里有非本轮参与者 "
                f"{key}（本轮参与者只有 {sorted(participants)}）",
                definition_id=flow_id,
                field_path=f"{path}.regionByPlayer.{key}"))
    for player in sorted(participants):
        if player not in {str(one) for one in by_player}:
            diagnostics.append(_diag(
                "COMPILE-002", "error",
                f"flow {flow_id} 的 {path}.regionByPlayer 缺参与者 {player} 的取牌区",
                definition_id=flow_id,
                field_path=f"{path}.regionByPlayer.{player}"))

    # ② 区域**确实存在**且是 region
    for player, region in by_player.items():
        region_text = str(region)
        region_path = f"{path}.regionByPlayer.{player}"
        if not isinstance(region, str) or not region_text:
            diagnostics.append(_diag(
                "COMPILE-002", "error",
                f"flow {flow_id} 的 {region_path} 必须是非空字符串",
                definition_id=flow_id, field_path=region_path))
            continue
        if region_text not in region_ids:
            diagnostics.append(_diag(
                "COMPILE-002", "error",
                f"flow {flow_id} 的 {region_path}={region_text} 不是已定义的区域",
                definition_id=flow_id, field_path=region_path))

    # ③ 未知键（形状纪律：`additionalProperties:false`）
    for key in raw:
        if str(key) not in ("inputField", "regionByPlayer"):
            diagnostics.append(_diag(
                "COMPILE-002", "error",
                f"flow {flow_id} 的 {path} 不接受字段 {key}",
                definition_id=flow_id, field_path=f"{path}.{key}"))


def _check_input_rounds(author_package: AuthorPackage,
                        diagnostics: list[Diagnostic], collections=frozenset()) -> None:
    """输入收集声明：`flow.inputRounds` 的形状与引用校验（COMPILE-002）。

    声明挂在流程上（`FlowDefinition` 允许附加字段），不改 `states` 形状、
    不新增作者包顶层字段，因此**不需要新 schema 版本**。
    本函数只做编译期**完整性**校验；参与者是否真能提交属运行期**有效性**。
    """
    player_ids = {
        d.id for d in author_package.definitions
        if (str(_def_attr(d, "kind") or "")) == "player"
    }
    # **89**：选牌区必须是**已定义的区域**（别的 kind 也不行 —— 那会让候选永远是空）。
    region_ids = {
        str(_def_attr(d, "id") or "") for d in author_package.definitions
        if (str(_def_attr(d, "kind") or "")) == "region"
    }
    for fl in author_package.flows:
        if not isinstance(fl, Mapping):
            continue
        flow_id = str(fl.get("id", ""))
        # R59-02：**键缺省**表示「这个流程没有输入声明」，合法、跳过；
        # **显式 null** 是作者写了这个字段但写错，必须拒绝——
        # 两者在 `fl.get(...)` 下都是 None，不区分就会把错配置静默放过。
        if "inputRounds" not in fl:
            continue
        raw = fl["inputRounds"]
        if not isinstance(raw, list):
            shown = "null" if raw is None else type(raw).__name__
            diagnostics.append(_diag(
                "COMPILE-002", "error",
                f"flow {flow_id} 的 inputRounds 必须是数组（实际 {shown}）",
                definition_id=flow_id, field_path="inputRounds"))
            continue
        states = [str(s) for s in (fl.get("states") or [])]
        seen_ids: set[str] = set()
        seen_states: set[str] = set()
        for index, declaration in enumerate(raw):
            where = f"inputRounds[{index}]"
            if not isinstance(declaration, Mapping):
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"flow {flow_id} 的 {where} 必须是对象",
                    definition_id=flow_id, field_path=where))
                continue

            round_id = declaration.get("id")
            if not isinstance(round_id, str) or not round_id:
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"flow {flow_id} 的 {where}.id 必须是非空字符串",
                    definition_id=flow_id, field_path=f"{where}.id"))
            elif round_id in seen_ids:
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"flow {flow_id} 的 inputRounds id 重复：{round_id}",
                    definition_id=flow_id, field_path=f"{where}.id"))
            else:
                seen_ids.add(round_id)

            mode = declaration.get("mode")
            if "collection" in declaration and isinstance(round_id, str) and round_id in collections:
                pass
            elif mode != "all" or "collection" in declaration:
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"flow {flow_id} 的 {where}.mode 只接受 all（实际 {mode!r}）",
                    definition_id=flow_id, field_path=f"{where}.mode"))

            state_id = declaration.get("stateId")
            if not isinstance(state_id, str) or not state_id:
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"flow {flow_id} 的 {where}.stateId 必须是非空字符串",
                    definition_id=flow_id, field_path=f"{where}.stateId"))
            elif state_id not in states:
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"flow {flow_id} 的 {where}.stateId={state_id} 不在 states 中",
                    definition_id=flow_id, field_path=f"{where}.stateId"))
            elif state_id in seen_states:
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"flow {flow_id} 的 state {state_id} 挂了多个输入声明",
                    definition_id=flow_id, field_path=f"{where}.stateId"))
            else:
                seen_states.add(state_id)

            refs = declaration.get("participantRefs")
            if not isinstance(refs, list) or not refs:
                diagnostics.append(_diag(
                    "COMPILE-002", "error",
                    f"flow {flow_id} 的 {where}.participantRefs 必须是非空数组",
                    definition_id=flow_id, field_path=f"{where}.participantRefs"))
                continue
            seen_refs: set[str] = set()
            for ref_index, ref in enumerate(refs):
                ref_where = f"{where}.participantRefs[{ref_index}]"
                if not isinstance(ref, str) or not ref:
                    diagnostics.append(_diag(
                        "COMPILE-002", "error",
                        f"flow {flow_id} 的 {ref_where} 必须是非空字符串",
                        definition_id=flow_id, field_path=ref_where))
                    continue
                if ref in seen_refs:
                    diagnostics.append(_diag(
                        "COMPILE-002", "error",
                        f"flow {flow_id} 的 {where} 参与者重复：{ref}",
                        definition_id=flow_id, field_path=ref_where))
                    continue
                seen_refs.add(ref)
                if ref not in player_ids:
                    diagnostics.append(_diag(
                        "COMPILE-002", "error",
                        f"flow {flow_id} 的 {ref_where}={ref} 不是已定义的 player",
                        definition_id=flow_id, field_path=ref_where))

            # ---- **89**：`cardChoice` 的三条引用控制 ----
            #
            # 只在作者**写了**这个键时校验（省略 = 这一轮不是选牌轮，
            # 既有行为一字不变）。
            if "cardChoice" in declaration:
                _check_card_choice(
                    declaration.get("cardChoice"), flow_id, where,
                    refs=refs, region_ids=region_ids,
                    participants=seen_refs, diagnostics=diagnostics)


# 合法宿主 kind（R4 允许挂靠能力的运行对象）。
HOST_KINDS = {"match", "player", "region", "flow", "real_state",
              "card", "map", "pawn", "site_piece", "die", "marker", "resource"}


def _check_host_refs(author_package: AuthorPackage, diagnostics: list[Diagnostic]) -> None:
    """非法宿主：能力定义的 hostRef.kind 必须在合法宿主枚举。"""
    for d in author_package.definitions:
        body = _def_attr(d, "body") or {}
        host_ref = body.get("hostRef")
        if host_ref is None:
            continue
        kind = host_ref.get("kind") if isinstance(host_ref, Mapping) else None
        if kind is not None and kind not in HOST_KINDS:
            diagnostics.append(_diag("COMPILE-003", "error",
                                     f"定义 {_def_attr(d, 'id')} 的宿主 kind={kind} 不合法",
                                     definition_id=str(_def_attr(d, "id") or ""),
                    field_path="body.hostRef"))


def _check_delegation_cycles(method_catalog: Mapping[str, Any],
                             diagnostics: list[Diagnostic]) -> None:
    """可能循环展开：委托项必须是对象且目标存在，委托链无环（三色 DFS）。

    区分当前递归路径与已完成节点：菱形共享子图（A→B/C，B/C→D）不是环，
    只有当前路径上的回边才算环。字符串委托项或未知目标明确拒绝。
    """
    methods = method_catalog.get("methods", [])
    method_ids = {m.get("methodId", "") for m in methods}
    delegates: dict[str, set[str]] = {}
    for m in methods:
        mid = m.get("methodId", "")
        for d in m.get("delegatedCalls", []):
            if not isinstance(d, Mapping):
                diagnostics.append(_diag("COMPILE-001", "error",
                                         f"方法 {mid} 的 delegatedCalls 含非对象委托项",
                                         definition_id=mid, field_path="delegatedCalls"))
                continue
            target = d.get("methodId")
            if not target:
                diagnostics.append(_diag("COMPILE-001", "error",
                                         f"方法 {mid} 的委托项缺 methodId",
                                         definition_id=mid, field_path="delegatedCalls"))
                continue
            if target not in method_ids:
                diagnostics.append(_diag("COMPILE-001", "error",
                                         f"方法 {mid} 的委托目标 {target} 不存在",
                                         definition_id=mid, field_path="delegatedCalls"))
                continue
            delegates.setdefault(mid, set()).add(target)

    color: dict[str, int] = {}  # 0=white, 1=gray(当前路径), 2=black(已完成)

    def dfs(node: str) -> bool:
        color[node] = 1
        for nxt in delegates.get(node, set()):
            if color.get(nxt, 0) == 1:
                return True  # 回边 → 环
            if color.get(nxt, 0) == 0:
                if dfs(nxt):
                    return True
        color[node] = 2
        return False

    for mid in delegates:
        if color.get(mid, 0) == 0 and dfs(mid):
            diagnostics.append(_diag("COMPILE-005", "error",
                                     f"方法 {mid} 的委托展开存在环", definition_id=mid))
            return


_CARD_MAX = 9007199254740991          # JS 安全整数上限（与契约一致）


def _card_reset_matches(author_package, definition_id, field_name,
                        invocation_id, allowed):
    """**R273 / C 249 工单第 1 条**：`resets` 的调用必须**真的绑定本字段的重置**。

    只看"段里有没有这个 id"不够 —— **移牌调用可以冒充重置**。要同时成立：
    唯一 invocation；`methodBinding.methodId` 为 **`H.WRITE`**；
    `receiverBinding.kind` 为 **`material`** 且 `instanceId` 经 `initialSetup.cards`
    **唯一解析到本定义**；`parameters.fieldPath` 命中字段、`operation` 为 **`reset`**；
    字段 `writes["H.WRITE"]` 含 `reset`；该调用所属事件的支付/结果段**实际列出**该 id。
    """
    calls = [i for i in (getattr(author_package, "invocations", None) or ())
             if isinstance(i, Mapping) and i.get("id") == invocation_id]
    if len(calls) != 1:
        return False
    call = calls[0]
    mb, rb = call.get("methodBinding"), call.get("receiverBinding")
    if (not isinstance(mb, Mapping) or not isinstance(rb, Mapping)
            or rb.get("kind") != "material"
            or not isinstance(allowed, Mapping)):
        return False
    method = mb.get("methodId")
    receiver = rb.get("instanceId")
    setup = getattr(author_package, "initialSetup", None) or {}
    cards = setup.get("cards") if isinstance(setup, Mapping) else None
    if not isinstance(cards, (list, tuple)):
        return False
    hosts = [card for card in cards
             if isinstance(card, Mapping) and card.get("id") == receiver]
    params = call.get("parameters")
    if not (method == "H.WRITE" and isinstance(params, Mapping)
            and params.get("operation") == "reset"
            and params.get("fieldPath") == field_name
            and "reset" in (allowed.get(method) or ())
            and len(hosts) == 1
            and hosts[0].get("definitionId") == definition_id):
        return False
    for event in (getattr(author_package, "events", None) or ()):
        if not isinstance(event, Mapping):
            continue
        if (event.get("id"), event.get("flowId")) != (call.get("eventId"),
                                                      call.get("flowId")):
            continue
        segments = event.get("segments")
        if not isinstance(segments, Mapping):
            continue
        for key in ("paymentInvocationIds", "resultInvocationIds"):
            ids = segments.get(key)
            if isinstance(ids, (tuple, list)) and invocation_id in ids:
                return True
    return False



def _card_form_ids(definition) -> set[str]:
    """该物料定义 `body.appearance.forms[].formId` 的集合（形态命名的唯一来源）。"""
    body = _def_attr(definition, "body")
    if not isinstance(body, Mapping):
        return set()
    appearance = body.get("appearance")
    if not isinstance(appearance, Mapping):
        return set()
    forms = appearance.get("forms")
    if not isinstance(forms, (list, tuple)):
        return set()
    out: set[str] = set()
    for one in forms:
        if isinstance(one, Mapping):
            form_id = one.get("formId")
            if isinstance(form_id, str) and form_id != "":
                out.add(form_id)
    return out


def _check_card_forms(author_package: AuthorPackage,
                      definitions,
                      cards,
                      rules,
                      diagnostics: list[Diagnostic],
                      ) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """校验 `body.cardForms`，产出 `formRules` 与每实例的 `initialForm`。

    契约：0.2.9 `author-package.schema.json` `$defs.CardFormRules`
    （`initial` 与 `transitions` 均必填，transition 只允许 from/to/set）；
    编译产物落点见 0.2.9 `compiled-package.schema.json` L238
    `cardIndex.formRules`（值即 `CardFormRules`）与 L225
    `cardIndex.instances[instanceId].initialForm`。

    规则（按 R266 工单与 plan 第 1、2 条）：
    - `initial`/`from`/`to` 必须是**本定义** `appearance.forms` 里的 formId；
    - 同一 `(from, to)` 只允许一项；**同一起点可以去不同目标**（因此按二元组判重）；
    - `set` 的字段必须是本定义声明过的字段，且该字段 `writes["T.FORM"]` 含 `set`；
    - 实例 `initialForm` 沿 `initialSetup.cards[].initialForm`，否则用定义 `cardForms.initial`。
    """
    form_rules: dict[str, dict[str, Any]] = {}
    instance_initial: dict[str, str] = {}
    if not isinstance(cards, (list, tuple)):
        cards = ()
    # id→定义：实例 `initialForm` 校验要再看一次该定义的 `appearance.forms`。
    by_id: dict[str, object] = {}
    for one in definitions:
        key = str(_def_attr(one, "id") or "")
        if key != "":
            by_id[key] = one

    for definition in definitions:
        if str(_def_attr(definition, "kind") or "") != "material":
            continue
        definition_id = str(_def_attr(definition, "id") or "")
        if definition_id == "":
            continue
        body = _def_attr(definition, "body")
        if not isinstance(body, Mapping):
            continue
        raw = body.get("cardForms")
        if raw is None:
            continue
        base = f"definitions.{definition_id}.body.cardForms"
        if not isinstance(raw, Mapping):
            diagnostics.append(_diag(
                "COMPILE-012", "error",
                f"定义 {definition_id} 的 cardForms 必须是对象",
                definition_id=definition_id, field_path=base))
            continue
        form_ids = _card_form_ids(definition)
        initial = raw.get("initial")
        if not isinstance(initial, str) or initial == "":
            diagnostics.append(_diag(
                "COMPILE-012", "error",
                f"定义 {definition_id} 的 cardForms 缺少 initial 形态",
                definition_id=definition_id, field_path=f"{base}.initial"))
            continue
        if initial not in form_ids:
            diagnostics.append(_diag(
                "COMPILE-012", "error",
                f"定义 {definition_id} 的初始形态 {initial} 不在 appearance.forms 里",
                definition_id=definition_id, field_path=f"{base}.initial"))
            continue
        transitions_raw = raw.get("transitions")
        if not isinstance(transitions_raw, (list, tuple)):
            diagnostics.append(_diag(
                "COMPILE-012", "error",
                f"定义 {definition_id} 的 cardForms.transitions 必须是数组",
                definition_id=definition_id, field_path=f"{base}.transitions"))
            continue
        seen: set[tuple[str, str]] = set()
        transitions: list[dict[str, Any]] = []
        # 字段声明与写入授权都从定义本身读（`body.cardAttributes[field].writes`），
        # 不另建一份与 `attr_index` 并行的结构。
        attrs_here = body.get("cardAttributes")
        fields_here = attrs_here if isinstance(attrs_here, Mapping) else {}
        for index, one in enumerate(transitions_raw):
            here = f"{base}.transitions[{index}]"
            if not isinstance(one, Mapping):
                diagnostics.append(_diag(
                    "COMPILE-012", "error",
                    f"定义 {definition_id} 的第 {index} 条转换必须是对象",
                    definition_id=definition_id, field_path=here))
                continue
            source, target = one.get("from"), one.get("to")
            if not isinstance(source, str) or not isinstance(target, str):
                diagnostics.append(_diag(
                    "COMPILE-012", "error",
                    f"定义 {definition_id} 的第 {index} 条转换缺少 from/to",
                    definition_id=definition_id, field_path=here))
                continue
            bad = False
            for label, value in (("from", source), ("to", target)):
                if value not in form_ids:
                    diagnostics.append(_diag(
                        "COMPILE-012", "error",
                        f"定义 {definition_id} 的转换 {label}={value} 不在 appearance.forms 里",
                        definition_id=definition_id, field_path=f"{here}.{label}"))
                    bad = True
            if bad:
                continue
            # 同一 (from,to) 只允许一项；同一起点到不同目标合法。
            if (source, target) in seen:
                diagnostics.append(_diag(
                    "COMPILE-012", "error",
                    f"定义 {definition_id} 的转换 {source}→{target} 重复",
                    definition_id=definition_id, field_path=here))
                continue
            seen.add((source, target))
            item: dict[str, Any] = {"from": source, "to": target}
            set_raw = one.get("set")
            if set_raw is not None:
                if not isinstance(set_raw, Mapping):
                    diagnostics.append(_diag(
                        "COMPILE-012", "error",
                        f"定义 {definition_id} 的转换 {source}→{target} 的 set 必须是对象",
                        definition_id=definition_id, field_path=f"{here}.set"))
                    continue
                allowed: dict[str, Any] = {}
                for field_name, value in set_raw.items():
                    field_key = str(field_name)
                    if field_key not in fields_here:
                        diagnostics.append(_diag(
                            "COMPILE-012", "error",
                            f"定义 {definition_id} 的转换 {source}→{target} 写入未声明字段 {field_key}",
                            definition_id=definition_id, field_path=f"{here}.set.{field_key}"))
                        continue
                    writes = fields_here[field_key].get("writes")
                    granted = writes.get("T.FORM") if isinstance(writes, Mapping) else None
                    if not isinstance(granted, (list, tuple)) or "set" not in granted:
                        diagnostics.append(_diag(
                            "COMPILE-012", "error",
                            f"定义 {definition_id} 的字段 {field_key} 未授权 T.FORM 的 set",
                            definition_id=definition_id,
                            field_path=f"{here}.set.{field_key}"))
                        continue
                    # **R267-1**：值按 `card_values` 的字段值规则核（声明来源、
                    # 类型、值域）。`false` 与 `0` 是**合法值**，不能因为假值就跳过；
                    # 越界或类型不符要报到 `transitions[i].set.<field>`。
                    decl = fields_here[field_key]
                    problem = rules.field_problem(decl, value)
                    if problem is not None:
                        diagnostics.append(_diag(
                            "COMPILE-012", "error",
                            f"定义 {definition_id} 的 "
                            f"transitions[{index}].set.{field_key} 值不合法：{problem}",
                            definition_id=definition_id,
                            field_path=f"{here}.set.{field_key}"))
                        continue
                    allowed[field_key] = value
                if allowed:
                    item["set"] = allowed
            transitions.append(item)
        form_rules[definition_id] = {"initial": initial, "transitions": transitions}

    # 实例起始形态：沿实例覆盖，否则用定义的 initial。
    for card in cards:
        if not isinstance(card, Mapping):
            continue
        card_id = card.get("id")
        definition_id = card.get("definitionId")
        if not isinstance(card_id, str) or not isinstance(definition_id, str):
            continue
        rules = form_rules.get(definition_id)
        if rules is None:
            continue
        explicit = card.get("initialForm")
        if isinstance(explicit, str) and explicit != "":
            if explicit not in _card_form_ids(by_id.get(definition_id)):
                diagnostics.append(_diag(
                    "COMPILE-012", "error",
                    f"卡牌实例 {card_id} 的 initialForm {explicit} 不属于定义 {definition_id} 的形态",
                    definition_id=card_id,
                    field_path=f"initialSetup.cards.{card_id}.initialForm"))
                continue
            instance_initial[card_id] = explicit
        else:
            instance_initial[card_id] = str(rules["initial"])
    return form_rules, instance_initial

def _check_cards(author_package: AuthorPackage,
                 diagnostics: list[Diagnostic],
                 method_catalog: Mapping[str, Any] | None = None,
                 material_index: Mapping[str, Any] | None = None,
                 ) -> dict[str, object]:
    """检查模板字段与单牌覆盖，返回用于建局的卡牌索引。"""
    version = str(getattr(author_package, "schemaVersion", "") or "")
    accepts_cards = version in _CARD_VERSIONS

    # 定义可能是 **Mapping**（原始 JSON）也可能是 **`Definition` 对象** ——
    # 编译器两种都要吃得下（既有测试构造的是对象）。
    definitions = [one for one in (getattr(author_package, "definitions", ()) or ())
                   if isinstance(one, Mapping)
                   or hasattr(one, "id")]
    material_ids = {
        str(_def_attr(one, "id") or "")
        for one in definitions
        if str(_def_attr(one, "kind") or "") == "material"
        and str(_def_attr(one, "id") or "") != ""
    }
    all_definition_ids = {
        str(_def_attr(one, "id") or "")
        for one in definitions if str(_def_attr(one, "id") or "") != ""
    }
    # **定义 id 必须唯一**（C225 第 1 条同句「实例与定义不能同名」的另一半）。
    #
    # 实测：复制一份 `playingCard` 定义之后，编译器**无诊断放行**，
    # 而编辑器（`applyCardInstances`）已经拒绝 —— 同一份工程"编辑不了、试玩却能跑"。
    # 更糟的是 `material_ids` 是 `Set`，重复 id 直接合并成一个，
    # 于是"这个 id 到底指哪条定义"取决于遍历顺序。
    _seen_definition_ids: dict[str, int] = {}
    for _index, _one in enumerate(definitions):
        _one_id = str(_def_attr(_one, "id") or "")
        if _one_id == "":
            continue
        if _one_id in _seen_definition_ids:
            diagnostics.append(_diag(
                "COMPILE-011", "error",
                f"定义 id {_one_id} 重复（已在 definitions 里出现过，"
                f"同名的定义无法唯一解析）",
                definition_id=_one_id,
                field_path=f"definitions[{_index}].id"))
        else:
            _seen_definition_ids[_one_id] = _index

    # **`cardAttributes` 只归 `material`**（C225 第 1 条）。
    #
    # 上面 `material_ids` 已经是"能不能建卡牌实例"的唯一口径；这里补的是**另一半**：
    # 一个**不是** `material` 的定义，自己却声明了 `body.cardAttributes` 时，
    # 它既进不了 `material_ids`（建不了牌），字段又不该归它 ——
    # 原来编译器对这种情况**一句不说**，作者只看到"这个定义有字段，却用不了"。
    for one in definitions:
        one_id = str(_def_attr(one, "id") or "")
        one_kind = str(_def_attr(one, "kind") or "")
        if one_id == "" or one_kind == "material":
            continue
        one_body = _def_attr(one, "body")
        one_body = one_body if isinstance(one_body, Mapping) else {}
        if isinstance(one_body.get("cardAttributes"), Mapping):
            diagnostics.append(_diag(
                "COMPILE-011", "error",
                f"定义 {one_id} 是 {one_kind or '未声明 kind'}，"
                f"却声明了 body.cardAttributes（牌字段只归 material）",
                definition_id=one_id,
                field_path=f"definitions[{one_id}].body.cardAttributes"))

    # 先登记实例和座位，模板默认与单牌覆盖使用同一张目标表。
    setup = author_package.initialSetup
    cards = setup.get("cards") if isinstance(setup, Mapping) else None
    target_ids = {"card": set(), "flow": set(), "player": set(), "region": set()}
    if isinstance(cards, (list, tuple)):
        target_ids["card"].update(card["id"] for card in cards
                                  if isinstance(card, Mapping) and isinstance(card.get("id"), str))
    for flow in author_package.flows or ():
        if isinstance(flow, Mapping) and isinstance(flow.get("id"), str):
            target_ids["flow"].add(flow["id"])
    for definition in definitions:
        kind = _def_attr(definition, "kind")
        if kind in ("player", "region"):
            target_ids[kind].add(str(_def_attr(definition, "id") or ""))

    # 字段值判定**只在这一处绑定上下文**：之后的四处（集合默认、单值默认、
    # 集合覆盖、单值覆盖）都用这个对象，不再各自传 `material_index` / `target_ids`。
    rules = card_values.ValueRules(material_index, target_ids)

    # ---- ① 属性声明 ----
    attr_index: dict[str, dict[str, dict[str, object]]] = {}
    catalog_method_ids: set[str] = set()
    for _m in ((method_catalog or {}).get("methods") or ()):
        if isinstance(_m, Mapping):
            _mid = _m.get("methodId")
            if isinstance(_mid, str):
                catalog_method_ids.add(_mid)
    for one in definitions:
        body = _def_attr(one, "body")
        if not isinstance(body, Mapping):
            continue
        raw = body.get("cardAttributes")
        if raw is None:
            continue
        definition_id = str(_def_attr(one, "id") or "")
        where = f"定义 {definition_id}"
        if not accepts_cards:
            diagnostics.append(_diag(
                "COMPILE-011", "error",
                f"{where}: 旧契约 {version or '（未标）'} 不能承载卡牌属性"
                f"（body.cardAttributes），请显式升级到 0.2.5",
                definition_id=definition_id,
                field_path="body.cardAttributes"))
            continue
        if not isinstance(raw, Mapping):
            diagnostics.append(_diag(
                "COMPILE-011", "error",
                f"{where}: body.cardAttributes 必须是对象",
                definition_id=definition_id, field_path="body.cardAttributes"))
            continue
        fields: dict[str, dict[str, object]] = {}
        for name, decl in raw.items():
            field_name = str(name)
            path = f"body.cardAttributes.{field_name}"
            if not isinstance(decl, Mapping):
                diagnostics.append(_diag(
                    "COMPILE-011", "error",
                    f"{where}: 属性 {field_name} 必须是 {{type, default}}",
                    definition_id=definition_id, field_path=path))
                continue
            rich = version in _RICH_FIELD_VERSIONS
            allowed_keys = (_RICH_FIELD_KEYS if rich
                            else ("type", "default"))
            unknown = [key for key in decl if key not in allowed_keys]
            if unknown:
                diagnostics.append(_diag(
                    "COMPILE-011", "error",
                    f"{where}: 属性 {field_name} 含未知字段 "
                    f"{'、'.join(sorted(unknown))}；只允许 "
                    f"{'/'.join(allowed_keys)}",
                    definition_id=definition_id, field_path=path))
            type_name = decl.get("type")
            supported = (_RICH_FIELD_TYPES if rich else ("integer",))
            if type_name not in supported:
                diagnostics.append(_diag(
                    "COMPILE-011", "error",
                    f"{where}: 属性 {field_name} 类型只支持 "
                    f"{'/'.join(supported)}，收到 {type_name!r}",
                    definition_id=definition_id, field_path=f"{path}.type"))
                continue
            default = decl.get("default")
            nullable_present = "nullable" in decl
            nullable_flag = decl.get("nullable")
            if nullable_present and not isinstance(nullable_flag, bool):
                shown = ("null" if nullable_flag is None
                         else repr(nullable_flag))
                diagnostics.append(_diag(
                    "COMPILE-011", "error",
                    f"{where}: 属性 {field_name} 的 nullable 必须是布尔，"
                    f"收到 {shown}（显式 null 不等于没写）",
                    definition_id=definition_id,
                    field_path=f"{path}.nullable"))
                continue
            if "default" in decl and decl.get("default") is None:
                if nullable_flag is not True and str(
                        decl.get("source") or "instance") != "derived":
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 default 显式为 null，"
                        f"但没有声明 nullable: true（显式 null 需要显式允许无选择）",
                        definition_id=definition_id,
                        field_path=f"{path}.default"))
                    continue
            if ("default" not in decl
                    and str(decl.get("source") or "instance") != "derived"):
                diagnostics.append(_diag(
                    "COMPILE-011", "error",
                    f"{where}: 属性 {field_name} 缺少 default —— "
                    f"所有非派生字段都必须有 default",
                    definition_id=definition_id,
                    field_path=f"{path}.default"))
                continue
            source = decl.get("source") if rich else None
            if source is None:
                source = "instance"
            if source not in ("fixed", "instance", "derived"):
                diagnostics.append(_diag(
                    "COMPILE-011", "error",
                    f"{where}: 属性 {field_name} 的 source 只支持 "
                    f"fixed/instance/derived，收到 {source!r}",
                    definition_id=definition_id, field_path=f"{path}.source"))
                continue
            if source == "derived" and isinstance(decl.get("derive"), Mapping):
                derive = decl["derive"]
                nodes = derive.get("nodes")
                result_id = derive.get("result")
                if (not isinstance(nodes, Sequence)
                        or isinstance(nodes, (str, bytes)) or not nodes):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name}（derived）的 derive.nodes "
                        f"必须是非空数组",
                        definition_id=definition_id,
                        field_path=f"{path}.derive.nodes"))
                    continue
                node_ids: list[str] = []
                structure_bad = False
                for idx, node in enumerate(nodes):
                    if not isinstance(node, Mapping):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: 属性 {field_name} 的 derive.nodes[{idx}] "
                            f"必须是对象",
                            definition_id=definition_id,
                            field_path=f"{path}.derive.nodes[{idx}]"))
                        structure_bad = True
                        break
                    node_id = node.get("id")
                    if not isinstance(node_id, str) or node_id.strip() == "":
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: 属性 {field_name} 的 derive.nodes[{idx}] "
                            f"缺少非空 id",
                            definition_id=definition_id,
                            field_path=f"{path}.derive.nodes[{idx}].id"))
                        structure_bad = True
                        break
                    node_ids.append(node_id)
                if structure_bad:
                    continue
                if len(set(node_ids)) != len(node_ids):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 derive.nodes 有重复 id",
                        definition_id=definition_id,
                        field_path=f"{path}.derive.nodes"))
                    continue
                if not isinstance(result_id, str) or result_id.strip() == "":
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 derive.result 必须是非空字符串",
                        definition_id=definition_id,
                        field_path=f"{path}.derive.result"))
                    continue
                if result_id not in node_ids:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 derive.result {result_id!r} "
                        f"没有对应的节点（结果不可达）",
                        definition_id=definition_id,
                        field_path=f"{path}.derive.result"))
                    continue
                # **neverDeclared**：`readFrom: self` 的节点若写了 `readField`，
                # 那个字段必须**在本定义里声明过** —— 否则就是引用了从未声明的名字。
                declared_names = set(str(k) for k in raw.keys())
                never_bad = None
                for node in nodes:
                    if str(node.get("readFrom") or "") != "self":
                        continue
                    read_field = node.get("readField")
                    if read_field is None:
                        continue
                    if str(read_field) not in declared_names:
                        never_bad = (str(node.get("id")), str(read_field))
                        break
                if never_bad is not None:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 derive 节点 {never_bad[0]!r} "
                        f"读取字段 {never_bad[1]!r}，但本定义从未声明该字段",
                        definition_id=definition_id,
                        field_path=f"{path}.derive.nodes"))
                    continue
                node_by_id = {str(n.get("id")): n for n in nodes}
                result_node = node_by_id.get(result_id)

                def _scalar_type(node: object) -> str:
                    if not isinstance(node, Mapping):
                        return ""
                    raw = node.get("type")
                    if isinstance(raw, Mapping):
                        return str(raw.get("type") or "")
                    if isinstance(raw, str):
                        return raw
                    return ""

                expect_type = {"integer": "integer", "bool": "bool",
                               "enum": "enum"}.get(str(type_name))
                result_type = _scalar_type(result_node)
                if (expect_type is not None
                        and result_type != expect_type):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name}（声明为 {type_name}）的 "
                        f"derive.result {result_id!r} 类型为 {result_type!r}，"
                        f"与字段声明类型不符（应为 {expect_type!r}）",
                        definition_id=definition_id,
                        field_path=f"{path}.derive.result"))
                    continue
                literal_bad = None
                for node in nodes:
                    if str(node.get("kind")) != "literal":
                        continue
                    if "literal" not in node:
                        continue
                    lit = node.get("literal")
                    # 正式 `TypedValue`：`{"type": ..., "value": ...}`；
                    # 也接受旧的裸值（早先夹具这么写），此时类型取节点声明。
                    if isinstance(lit, Mapping) and "value" in lit:
                        payload = lit.get("value")
                        lit_type = str(lit.get("type") or "") or _scalar_type(node)
                    else:
                        payload = lit
                        lit_type = _scalar_type(node)
                    ok_lit = True
                    if lit_type == "integer":
                        ok_lit = (isinstance(payload, int)
                                  and not isinstance(payload, bool))
                    elif lit_type == "bool":
                        ok_lit = isinstance(payload, bool)
                    elif lit_type in ("text", "enum"):
                        ok_lit = isinstance(payload, str)
                    if not ok_lit:
                        literal_bad = (str(node.get("id")), lit_type,
                                       repr(payload))
                        break
                edges: dict[str, list[str]] = {}
                for node in nodes:
                    nid = str(node.get("id"))
                    outs: list[str] = []
                    for arg in (node.get("args") or ()):
                        if not isinstance(arg, Mapping):
                            continue
                        src = arg.get("from")
                        if isinstance(src, str):
                            outs.append(src)
                    edges[nid] = outs
                cycle_path: list[str] = []
                VISITING, DONE = 1, 2
                state: dict[str, int] = {}
                stack: list[str] = []

                def _visit(cur: str) -> bool:
                    """返回 True 表示找到了环（cycle_path 已填）。"""
                    state[cur] = VISITING
                    stack.append(cur)
                    for nxt in edges.get(cur, ()):
                        if nxt not in edges:
                            continue      # 指向未知节点，属另一条校验
                        if state.get(nxt) == VISITING:
                            at = stack.index(nxt)
                            cycle_path.extend(stack[at:] + [nxt])
                            return True
                        if state.get(nxt) != DONE and _visit(nxt):
                            return True
                    stack.pop()
                    state[cur] = DONE
                    return False

                found = False
                for start in edges:
                    if state.get(start) is None and _visit(start):
                        found = True
                        break
                if found:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 derive 依赖含环："
                        f"{' -> '.join(cycle_path)}",
                        definition_id=definition_id,
                        field_path=f"{path}.derive.nodes"))
                    continue
                if literal_bad is not None:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 derive 字面量节点 "
                        f"{literal_bad[0]!r} 声明类型 {literal_bad[1]!r}，"
                        f"但 literal 值为 {literal_bad[2]}",
                        definition_id=definition_id,
                        field_path=f"{path}.derive.nodes"))
                    continue
            if source == "derived" and not isinstance(decl.get("derive"), Mapping):
                diagnostics.append(_diag(
                    "COMPILE-011", "error",
                    f"{where}: 属性 {field_name}（derived）需要 derive 对象"
                    f"（nodes + result 节点 ID）；求值尚未接",
                    definition_id=definition_id,
                    field_path=f"{path}.derive"))
                continue
            if source in ("derived", "fixed"):
                forbidden = ["default"] if source == "derived" else []
                forbidden += ["writes", "resets"]
                present = [key for key in forbidden if key in decl]
                if present:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 声明为 {source}，"
                        f"不能同时声明 {'、'.join(present)}"
                        f"（{'派生值不可写、也不接受初值' if source == 'derived' else '固定值不可写'}）",
                        definition_id=definition_id,
                        field_path=f"{path}.{present[0]}"))
                    continue
            if str(decl.get("source") or "instance") == "derived":
                derived_meta: dict[str, object] = {
                    "type": type_name, "source": "derived"}
                if type_name == "enum":
                    choices_d = decl.get("enumValues")
                    if (not isinstance(choices_d, list) or not choices_d
                            or any(not isinstance(c, str) or c == ""
                                   for c in choices_d)
                            or len(set(choices_d)) != len(choices_d)):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: 属性 {field_name}（enum）需要非空且不重复的 "
                            f"enumValues 字符串数组",
                            definition_id=definition_id,
                            field_path=f"{path}.enumValues"))
                        continue
                    derived_meta["enumValues"] = list(choices_d)
                try:
                    _dumped = json.dumps(
                        decl["derive"], ensure_ascii=False, sort_keys=True)
                except (TypeError, ValueError):
                    _dumped = None
                derived_meta["deriveJson"] = _dumped
                derived_meta["derive"] = (
                    json.loads(_dumped) if isinstance(_dumped, str) else None)
                fields[field_name] = derived_meta
                continue
            if (nullable_flag is True and "default" in decl
                    and decl.get("default") is None
                    and type_name != "ref"):
                diagnostics.append(_diag(
                    "COMPILE-011", "error",
                    f"{where}: 属性 {field_name}（{type_name}）的 default 显式为 "
                    f"null，但 {type_name} 不许可显式空（只有 ref 许可）",
                    definition_id=definition_id,
                    field_path=f"{path}.default"))
                continue
            if nullable_flag is True and "default" in decl and decl.get("default") is None:
                meta: dict[str, object] = {"type": type_name,
                                           "nullable": True,
                                           "default": None}
                if rich:
                    meta["source"] = source
                if type_name == "ref":
                    ref_kind = decl.get("refKind")
                    if ref_kind not in _REF_KINDS:
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: 属性 {field_name}（ref）需要合法 refKind，"
                            f"收到 {ref_kind!r}；允许 "
                            f"{'/'.join(_REF_KINDS)}",
                            definition_id=definition_id,
                            field_path=f"{path}.refKind"))
                        continue
                    meta["refKind"] = str(ref_kind)
                if type_name == "enum":
                    choices_n = decl.get("enumValues")
                    if (not isinstance(choices_n, list) or not choices_n
                            or any(not isinstance(c, str) or c == ""
                                   for c in choices_n)
                            or len(set(choices_n)) != len(choices_n)):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: 属性 {field_name}（enum）需要非空且不重复的 "
                            f"enumValues 字符串数组",
                            definition_id=definition_id,
                            field_path=f"{path}.enumValues"))
                        continue
                    meta["enumValues"] = list(choices_n)
                fields[field_name] = meta
                continue
            # --- integer ---
            if type_name == "integer":
                if isinstance(default, bool) or not isinstance(default, int):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 default 必须是整数",
                        definition_id=definition_id,
                        field_path=f"{path}.default"))
                    continue
                if abs(int(default)) > _CARD_MAX:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 default 超出安全整数范围",
                        definition_id=definition_id,
                        field_path=f"{path}.default"))
                    continue
                lo = decl.get("integerMin")
                hi = decl.get("integerMax")
                if lo is not None and (isinstance(lo, bool)
                                       or not isinstance(lo, int)):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 integerMin 必须是整数",
                        definition_id=definition_id,
                        field_path=f"{path}.integerMin"))
                    continue
                if hi is not None and (isinstance(hi, bool)
                                       or not isinstance(hi, int)):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 integerMax 必须是整数",
                        definition_id=definition_id,
                        field_path=f"{path}.integerMax"))
                    continue
                if lo is not None and hi is not None and int(lo) > int(hi):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的上下界顺序颠倒"
                        f"（integerMin {int(lo)} > integerMax {int(hi)}）",
                        definition_id=definition_id,
                        field_path=f"{path}.integerMin"))
                    continue
                if (lo is not None and int(default) < int(lo)) or (
                        hi is not None and int(default) > int(hi)):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 default {int(default)} "
                        f"不在声明范围 "
                        f"[{'' if lo is None else int(lo)}, "
                        f"{'' if hi is None else int(hi)}] 内",
                        definition_id=definition_id,
                        field_path=f"{path}.default"))
                    continue
                fields[field_name] = {"type": "integer", "default": int(default)}
                if rich:
                    fields[field_name]["source"] = source
                    if lo is not None:
                        fields[field_name]["integerMin"] = int(lo)
                    if hi is not None:
                        fields[field_name]["integerMax"] = int(hi)
                # **R270-2**：`writes` 与 `unit` 必须进产物 —— 运行端
                # `plan_card_write` 按 `writes["H.WRITE"]` 判授权、按 `unit`
                # 判 add/subtract 单位；不带上就等于运行期永远未授权。
                declared_writes = decl.get("writes")
                if isinstance(declared_writes, dict):
                    fields[field_name]["writes"] = declared_writes
                declared_unit = decl.get("unit")
                if isinstance(declared_unit, str):
                    fields[field_name]["unit"] = declared_unit
                continue
            # --- bool ---
            if type_name == "bool":
                if not isinstance(default, bool):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name}（bool）的 default 必须是布尔",
                        definition_id=definition_id,
                        field_path=f"{path}.default"))
                    continue
                fields[field_name] = {"type": "bool", "default": bool(default),
                                  "source": source}   # bool 仅 0.2.6 可达
                continue
            # --- enum ---
            if type_name == "enum":
                choices = decl.get("enumValues")
                if (not isinstance(choices, list) or not choices
                        or any(not isinstance(c, str) or c == "" for c in choices)
                        or len(set(choices)) != len(choices)):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name}（enum）需要非空且不重复的 "
                        f"enumValues 字符串数组",
                        definition_id=definition_id,
                        field_path=f"{path}.enumValues"))
                    continue
                if not isinstance(default, str) or default not in choices:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name}（enum）的 default 必须是 "
                        f"{choices} 之一",
                        definition_id=definition_id,
                        field_path=f"{path}.default"))
                    continue
                fields[field_name] = {"type": "enum", "default": default,
                                      "enumValues": list(choices),
                                      "source": source}   # enum 仅 0.2.6 可达
            if type_name == "bounded_set":
                item_type = decl.get("itemType")
                if item_type not in ("integer", "bool", "enum", "ref"):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name}（bounded_set）的 itemType 只支持 "
                        f"integer/bool/enum/ref，收到 {item_type!r}",
                        definition_id=definition_id,
                        field_path=f"{path}.itemType"))
                    continue
                if item_type == "ref" and decl.get("refKind") not in _REF_KINDS:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 itemType 是 ref，"
                        f"需要合法 refKind，收到 {decl.get('refKind')!r}；允许 "
                        f"{'/'.join(_REF_KINDS)}",
                        definition_id=definition_id,
                        field_path=f"{path}.refKind"))
                    continue
                max_count = decl.get("maxCount")
                if isinstance(max_count, bool) or not isinstance(max_count, int):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name}（bounded_set）必须声明 "
                        f"整数 maxCount",
                        definition_id=definition_id,
                        field_path=f"{path}.maxCount"))
                    continue
                if int(max_count) < 0:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 maxCount 不能为负",
                        definition_id=definition_id,
                        field_path=f"{path}.maxCount"))
                    continue
                min_count = decl.get("minCount")
                if min_count is not None:
                    if isinstance(min_count, bool) or not isinstance(min_count, int):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: 属性 {field_name} 的 minCount 必须是整数",
                            definition_id=definition_id,
                            field_path=f"{path}.minCount"))
                        continue
                    if int(min_count) < 0 or int(min_count) > int(max_count):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: 属性 {field_name} 的 minCount "
                            f"{int(min_count)} 不合法（0 ≤ minCount ≤ maxCount "
                            f"{int(max_count)}）",
                            definition_id=definition_id,
                            field_path=f"{path}.minCount"))
                        continue
                if not isinstance(default, list):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name}（bounded_set）的 default "
                        f"必须是数组",
                        definition_id=definition_id,
                        field_path=f"{path}.default"))
                    continue
                if (isinstance(min_count, int) and not isinstance(min_count, bool)
                        and len(default) < int(min_count)):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 default 只有 {len(default)} 项，"
                        f"少于 minCount {int(min_count)}",
                        definition_id=definition_id,
                        field_path=f"{path}.default"))
                    continue
                if len(default) > int(max_count):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 default 有 {len(default)} 项，"
                        f"超过 maxCount {int(max_count)}",
                        definition_id=definition_id,
                        field_path=f"{path}.default"))
                    continue
                # 判重按**值**而不是 `str()`：位置的键序不参与相等判断，
                # 否则 `{mapId,locationId}` 与 `{locationId,mapId}` 会被当成两个位置。
                if rules.has_duplicate(list(default)):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 default 有重复成员"
                        f"（集合成员必须唯一）",
                        definition_id=definition_id,
                        field_path=f"{path}.default"))
                    continue
                bad_items = []
                reasons: list[str] = []
                for item in default:
                    problem = rules.member_problem(
                        decl, item,
                        null_allowed=bool(decl.get("nullable")))
                    if problem is not None:
                        bad_items.append(item)
                        reasons.append(problem)
                if bad_items:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 default 含类型不符成员 "
                        f"{bad_items!r}（itemType 为 {item_type}）："
                        f"{reasons[0]}",
                        definition_id=definition_id,
                        field_path=f"{path}.default"))
                    continue
                meta: dict[str, object] = {
                    "type": "bounded_set",
                    "default": list(default),
                    "itemType": item_type,
                    "maxCount": int(max_count),
                }
                if isinstance(min_count, int) and not isinstance(min_count, bool):
                    meta["minCount"] = int(min_count)
                if "nullable" in decl:
                    meta["nullable"] = bool(decl.get("nullable"))
                if item_type == "ref":
                    meta["refKind"] = str(decl.get("refKind"))
                if rich:
                    meta["source"] = source
                if item_type == "enum":
                    choices_i2 = decl.get("enumValues")
                    if (not isinstance(choices_i2, list) or not choices_i2
                            or any(not isinstance(c, str) or c == ""
                                   for c in choices_i2)
                            or len(set(choices_i2)) != len(choices_i2)):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: 属性 {field_name}（bounded_set/enum）需要"
                            f"非空且不重复的 enumValues 字符串数组",
                            definition_id=definition_id,
                            field_path=f"{path}.enumValues"))
                        continue
                    meta["enumValues"] = list(choices_i2)
                fields[field_name] = meta
                continue

            if type_name == "ref":
                ref_kind2 = decl.get("refKind")
                if ref_kind2 not in _REF_KINDS:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name}（ref）需要合法 refKind，"
                        f"收到 {ref_kind2!r}；允许 {'/'.join(_REF_KINDS)}",
                        definition_id=definition_id,
                        field_path=f"{path}.refKind"))
                    continue
                target = decl.get("default")
                if target is not None:
                    problem = rules.scalar_problem(decl, target)
                    if problem is not None:
                        diagnostics.append(_diag(
                            "COMPILE-011", "error", f"{where}: 属性 {field_name} 的默认引用{problem}",
                            definition_id=definition_id, field_path=f"{path}.default"))
                        continue
                ref_meta: dict[str, object] = {
                    "type": "ref", "refKind": str(ref_kind2)}
                if "default" in decl:
                    ref_meta["default"] = decl.get("default")
                if "nullable" in decl:
                    ref_meta["nullable"] = bool(decl.get("nullable"))
                if rich:
                    ref_meta["source"] = source
                fields[field_name] = ref_meta
                continue
        for field_name, decl in list(raw.items()):
            if not isinstance(decl, Mapping):
                continue

            type_name = str(decl.get("type"))
            default = decl.get("default")

            path = f"body.cardAttributes.{field_name}"
            writes = decl.get("writes")
            if writes is not None:
                if not rich:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 writes 只在 0.2.6 允许，"
                        f"当前 {version}",
                        definition_id=definition_id,
                        field_path=f"{path}.writes"))
                    continue
                if not isinstance(writes, Mapping):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 writes 必须是对象",
                        definition_id=definition_id,
                        field_path=f"{path}.writes"))
                    continue
                for method_id, ops in writes.items():
                    method_key = str(method_id)
                    op_path = f"{path}.writes.{method_key}"
                    if method_key.strip() == "" or any(
                            ch.isspace() for ch in method_key):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: writes 的方法 id {method_key!r} "
                            f"不能为空或含空白",
                            definition_id=definition_id,
                            field_path=op_path))
                        continue
                    if (catalog_method_ids
                            and method_key not in catalog_method_ids):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: 属性 {field_name} 的 writes 引用方法 "
                            f"{method_key!r}，但**方法目录里没有该方法**"
                            f"（当前目录有 {sorted(catalog_method_ids)}）",
                            definition_id=definition_id,
                            field_path=op_path))
                        continue
                    if (not isinstance(ops, Sequence)
                            or isinstance(ops, (str, bytes)) or not ops):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: 属性 {field_name} 的 "
                            f"writes[{method_key}] 必须是非空数组",
                            definition_id=definition_id,
                            field_path=op_path))
                        continue
                    bad_ops = [str(op) for op in ops
                               if str(op) not in ("set", "add", "subtract",
                                                  "reset")]
                    if bad_ops:
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: 属性 {field_name} 的 "
                            f"writes[{method_key}] 含不支持的操作 "
                            f"{'、'.join(bad_ops)}；只允许 set/add/subtract/reset",
                            definition_id=definition_id,
                            field_path=op_path))
                        continue
                    if len({str(op) for op in ops}) != len(list(ops)):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: 属性 {field_name} 的 "
                            f"writes[{method_key}] 操作重复",
                            definition_id=definition_id,
                            field_path=op_path))
                        continue
                    uses_delta = any(str(op) in ("add", "subtract")
                                     for op in ops)
                    if uses_delta:
                        declared_w = fields.get(field_name)
                        if not isinstance(declared_w, Mapping):
                            continue      # 声明本身已报错，别重复报
                        if str(declared_w.get("type")) != "integer":
                            diagnostics.append(_diag(
                                "COMPILE-011", "error",
                                f"{where}: 属性 {field_name} 的 "
                                f"writes[{method_key}] 用了 add/subtract，"
                                f"但它声明为 {declared_w.get('type')}；"
                                f"add/subtract 只用于整数",
                                definition_id=definition_id,
                                field_path=op_path))
                            continue
                        unit_w = decl.get("unit")
                        if not isinstance(unit_w, str) or unit_w.strip() == "":
                            diagnostics.append(_diag(
                                "COMPILE-011", "error",
                                f"{where}: 属性 {field_name} 的 "
                                f"writes[{method_key}] 用了 add/subtract，"
                                f"但没声明 unit；add/subtract 只用于**同单位**整数",
                                definition_id=definition_id,
                                field_path=op_path))
            # **C504**：校验通过的 `writes` 必须**留在产物**里 ——
            # `plan_card_write` 按实际编译声明查授权，缺了这一笔，
            # 作者在物料包里声明过的 H.WRITE 就在编译后丢失，
            # 运行期提交被当成「未授权」拒绝。
            #
            # **C505 收窄**：C504 只要求恢复**引用类**字段的授权。
            # v1 那一版无条件落盘，把 bool / enum / 整数集合也从未投影
            # 变成了投影 H.WRITE，扩大了 C504 的范围。这里按声明类型限定：
            # 只处理 `ref`（含初值 null 的分支）与 `bounded_set` + `itemType=ref`。
            # 整数等标量字段在第一轮已存（见 `declared_writes` 段），不受影响。
            declared_type = str(decl.get("type") or "")
            is_reference_field = (
                declared_type == "ref"
                or (declared_type == "bounded_set"
                    and str(decl.get("itemType") or "") == "ref"))
            if is_reference_field and isinstance(decl.get("writes"), Mapping):
                declared_field = fields.get(field_name)
                if (isinstance(declared_field, Mapping)
                        and "writes" not in declared_field):
                    declared_field["writes"] = dict(decl["writes"])
            resets = decl.get("resets")
            if resets is not None:
                if not rich:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 resets 只在 0.2.6 允许，"
                        f"当前 {version}",
                        definition_id=definition_id,
                        field_path=f"{path}.resets"))
                    continue
                if not isinstance(resets, Mapping):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"{where}: 属性 {field_name} 的 resets 必须是对象",
                        definition_id=definition_id,
                        field_path=f"{path}.resets"))
                    continue
                for invocation_id in resets:
                    key = str(invocation_id)
                    if key.strip() == "" or any(ch.isspace() for ch in key):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"{where}: resets 的调用 id {key!r} "
                            f"不能为空或含空白",
                            definition_id=definition_id,
                            field_path=f"{path}.resets.{key}"))
                        continue

                    declared_here = fields.get(field_name)
                    if not isinstance(declared_here, Mapping):
                        continue          # 该字段声明本身已报错，别重复报
                    reset_value = resets[invocation_id]
                    decl_type = str(declared_here.get("type"))
                    where_reset = f"{path}.resets.{key}"
                    if decl_type == "integer":
                        if (isinstance(reset_value, bool)
                                or not isinstance(reset_value, int)):
                            diagnostics.append(_diag(
                                "COMPILE-011", "error",
                                f"{where}: 属性 {field_name} 的 resets[{key}] "
                                f"必须是整数",
                                definition_id=definition_id,
                                field_path=where_reset))
                            continue
                        lo_r = declared_here.get("integerMin")
                        hi_r = declared_here.get("integerMax")
                        if ((isinstance(lo_r, int) and not isinstance(lo_r, bool)
                             and int(reset_value) < int(lo_r))
                                or (isinstance(hi_r, int)
                                    and not isinstance(hi_r, bool)
                                    and int(reset_value) > int(hi_r))):
                            diagnostics.append(_diag(
                                "COMPILE-011", "error",
                                f"{where}: 属性 {field_name} 的 "
                                f"resets[{key}] = {int(reset_value)} "
                                f"不在声明范围 [{lo_r}, {hi_r}] 内",
                                definition_id=definition_id,
                                field_path=where_reset))
                    elif decl_type == "bool":
                        if not isinstance(reset_value, bool):
                            diagnostics.append(_diag(
                                "COMPILE-011", "error",
                                f"{where}: 属性 {field_name} 的 resets[{key}] "
                                f"必须是布尔（声明为 bool）",
                                definition_id=definition_id,
                                field_path=where_reset))
                    elif decl_type == "enum":
                        choices_r = declared_here.get("enumValues") or []
                        if (not isinstance(reset_value, str)
                                or reset_value not in choices_r):
                            diagnostics.append(_diag(
                                "COMPILE-011", "error",
                                f"{where}: 属性 {field_name} 的 resets[{key}] "
                                f"必须是 {list(choices_r)} 之一（声明为 enum）",
                                definition_id=definition_id,
                                field_path=where_reset))
                    if not _card_reset_matches(
                            author_package, definition_id, field_name,
                            key, decl.get("writes", {})):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"调用 {key} 未绑定本字段的重置操作",
                            definition_id=definition_id,
                            field_path=where_reset))
                        continue
                    # **R272-1**：校验通过的 resets 必须**留在产物**里 ——
                    # `export_compiled`、直接调用与段运行都读同一份声明；
                    # 以前只校验不落盘，运行期查不到 resets，`reset` 就退化成原值。
                    kept = declared_here.setdefault("resets", {})
                    kept[key] = reset_value
        attr_index[definition_id] = fields


    field_deps: dict[tuple[str, str], list[tuple[str, str]]] = {}
    field_paths: dict[tuple[str, str], str] = {}
    for def_id, fields in attr_index.items():
        for fname, decl in fields.items():
            if not isinstance(decl, Mapping):
                continue
            if str(decl.get("source") or "instance") != "derived":
                continue
            raw = decl.get("deriveJson")
            if not isinstance(raw, str) or not raw:
                continue
            try:
                node_graph = json.loads(raw)
            except ValueError:
                continue
            outs: list[tuple[str, str]] = []
            for node in (node_graph.get("nodes") or ()):
                if not isinstance(node, Mapping):
                    continue
                if str(node.get("readFrom") or "") != "self":
                    continue
                rf = node.get("readField")
                if isinstance(rf, str):
                    outs.append((def_id, rf))
            field_deps[(def_id, fname)] = outs
            field_paths[(def_id, fname)] = (
                f"body.cardAttributes.{fname}")

    VISITING, DONE = 1, 2
    fstate: dict[tuple[str, str], int] = {}
    fstack: list[tuple[str, str]] = []
    cycle_fields: list[str] = []

    def _walk_field(node_key: tuple[str, str]) -> bool:
        fstate[node_key] = VISITING
        fstack.append(node_key)
        for nxt in field_deps.get(node_key, ()):
            if nxt not in field_deps:
                continue          # 不是别的派生字段（普通/固定字段），不算环
            if fstate.get(nxt) == VISITING:
                at = fstack.index(nxt)
                cycle_fields.extend(str(one[1]) for one in fstack[at:] + [nxt])
                return True
            if fstate.get(nxt) != DONE and _walk_field(nxt):
                return True
        fstack.pop()
        fstate[node_key] = DONE
        return False

    for start in field_deps:
        if fstate.get(start) is None and _walk_field(start):
            diagnostics.append(_diag(
                "COMPILE-011", "error",
                f"派生字段存在**字段级**依赖环："
                f"{' -> '.join(cycle_fields)}",
                definition_id=start[0],
                field_path=field_paths.get(start, "body.cardAttributes")))
            break
    # ---- ② 开局实例 ----
    setup = getattr(author_package, "initialSetup", None)
    raw_cards: object = None
    if isinstance(setup, Mapping):
        raw_cards = setup.get("cards")
    instances: dict[str, dict[str, object]] = {}
    if raw_cards is not None:
        if not accepts_cards:
            diagnostics.append(_diag(
                "COMPILE-011", "error",
                f"旧契约 {version or '（未标）'} 不能承载开局卡牌"
                f"（initialSetup.cards），请显式升级到 0.2.5",
                field_path="initialSetup.cards"))
            raw_cards = None
        elif not isinstance(raw_cards, Sequence) or isinstance(raw_cards, (str, bytes)):
            diagnostics.append(_diag(
                "COMPILE-011", "error", "initialSetup.cards 必须是数组",
                field_path="initialSetup.cards"))
            raw_cards = None
    for index, one in enumerate(list(raw_cards or ())):
        base = f"initialSetup.cards[{index}]"
        if not isinstance(one, Mapping):
            diagnostics.append(_diag(
                "COMPILE-011", "error", f"{base} 必须是对象", field_path=base))
            continue
        card_id = str(one.get("id", "") or "")
        definition_id = str(one.get("definitionId", "") or "")
        if card_id == "":
            diagnostics.append(_diag(
                "COMPILE-011", "error", f"{base}.id 必填", field_path=f"{base}.id"))
            continue
        if definition_id == "":
            diagnostics.append(_diag(
                "COMPILE-011", "error", f"{base}.definitionId 必填",
                definition_id=card_id, field_path=f"{base}.definitionId"))
            continue
        # **悬空引用**：定义必须存在，且必须是 material
        if definition_id not in all_definition_ids:
            diagnostics.append(_diag(
                "COMPILE-011", "error",
                f"卡牌实例 {card_id} 引用的定义 {definition_id} 不存在"
                f"（悬空引用）",
                definition_id=card_id, field_path=f"{base}.definitionId"))
            continue
        if definition_id not in material_ids:
            diagnostics.append(_diag(
                "COMPILE-011", "error",
                f"卡牌实例 {card_id} 引用的定义 {definition_id} 不是 material"
                f"（卡牌只能建在 material 定义上）",
                definition_id=card_id, field_path=f"{base}.definitionId"))
            continue
        if card_id in instances:
            diagnostics.append(_diag(
                "COMPILE-011", "error",
                f"卡牌实例 id {card_id} 重复（重名实例无法唯一取值）",
                definition_id=card_id, field_path=f"{base}.id"))
            continue
        declared = attr_index.get(definition_id)
        if declared is None:
            diagnostics.append(_diag(
                "COMPILE-011", "error",
                f"定义 {definition_id} 没有声明任何卡牌属性，"
                f"不能建实例 {card_id}",
                definition_id=card_id, field_path=f"{base}.definitionId"))
            continue
        initial: dict[str, object] = {
            name: decl["default"] for name, decl in declared.items()
            if str(decl.get("source", "instance")) == "instance"
            and "default" in decl
        }
        values = one.get("values")
        if values is not None:
            if not isinstance(values, Mapping):
                diagnostics.append(_diag(
                    "COMPILE-011", "error",
                    f"{base}.values 必须是 {{字段名: 整数}}",
                    definition_id=card_id, field_path=f"{base}.values"))
                continue
            bad = False
            for name, value in values.items():
                field_name = str(name)
                if field_name not in declared:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"卡牌实例 {card_id} 的覆盖字段 {field_name} "
                        f"未在定义 {definition_id} 声明",
                        definition_id=card_id,
                        field_path=f"{base}.values.{field_name}"))
                    bad = True
                    continue
                decl_source = str(declared[field_name].get("source", "instance"))
                if decl_source in ("fixed", "derived"):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"卡牌实例 {card_id} 不能覆盖字段 {field_name}："
                        f"它是 {decl_source}（{'始终取定义 default' if decl_source == 'fixed' else '由派生求值'}），"
                        f"开局只能覆盖 instance 字段",
                        definition_id=card_id,
                        field_path=f"{base}.values.{field_name}"))
                    bad = True
                    continue
                field_type = str(declared[field_name].get("type"))
                if field_type == "bounded_set":
                    decl_bs = declared[field_name]
                    item_t = str(decl_bs.get("itemType"))
                    max_c = decl_bs.get("maxCount")
                    min_c = decl_bs.get("minCount")
                    ok_bs = isinstance(value, list)
                    if ok_bs and isinstance(max_c, int) and len(value) > int(max_c):
                        ok_bs = False
                    if (ok_bs and isinstance(min_c, int)
                            and not isinstance(min_c, bool)
                            and len(value) < int(min_c)):
                        ok_bs = False
                    # 判重按**值**：位置的键序不参与相等判断（与字段默认值同一判据）。
                    if ok_bs and rules.has_duplicate(list(value)):
                        ok_bs = False
                    if ok_bs:
                        # 成员校验与**字段默认值**共用一处（`set_member_problem`）。
                        # 这里已有 `_KIND_TABLE`，所以非位置的引用目标存在性也一并核。
                        for item in value:
                            problem = rules.member_problem(
                                decl_bs, item,
                                null_allowed=bool(decl_bs.get("nullable")))
                            if problem is not None:
                                ok_bs = False
                                break
                    if not ok_bs:
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"卡牌实例 {card_id} 的覆盖值 {field_name} 不是合法的 "
                            f"{item_t} 集合（须唯一、{min_c}—{max_c} 项、类型匹配）",
                            definition_id=card_id,
                            field_path=f"{base}.values.{field_name}"))
                        bad = True
                        continue
                    initial[field_name] = list(value)
                    continue
                if field_type == "bool":
                    if not isinstance(value, bool):
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"卡牌实例 {card_id} 的覆盖值 {field_name} "
                            f"必须是布尔（声明为 bool）",
                            definition_id=card_id,
                            field_path=f"{base}.values.{field_name}"))
                        bad = True
                        continue
                    initial[field_name] = bool(value)
                    continue
                if field_type == "enum":
                    choices = declared[field_name].get("enumValues") or []
                    if not isinstance(value, str) or value not in choices:
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"卡牌实例 {card_id} 的覆盖值 {field_name} "
                            f"必须是 {list(choices)} 之一（声明为 enum）",
                            definition_id=card_id,
                            field_path=f"{base}.values.{field_name}"))
                        bad = True
                        continue
                    initial[field_name] = value
                    continue
                if field_type == "ref":
                    ref_kind4 = str(declared[field_name].get("refKind"))
                    if value is None:
                        if not declared[field_name].get("nullable"):
                            diagnostics.append(_diag(
                                "COMPILE-011", "error",
                                f"卡牌实例 {card_id} 的覆盖值 {field_name} 是 null，"
                                f"但该引用声明为**非可空**（未写 nullable: true）",
                                definition_id=card_id,
                                field_path=f"{base}.values.{field_name}"))
                            bad = True
                            continue
                        initial[field_name] = None
                        continue
                    problem = rules.scalar_problem(declared[field_name], value)
                    if problem is not None:
                        diagnostics.append(_diag(
                            "COMPILE-011", "error",
                            f"卡牌实例 {card_id} 的覆盖值 {field_name}"
                            f"（ref/{ref_kind4}）{problem}",
                            definition_id=card_id,
                            field_path=f"{base}.values.{field_name}"))
                        bad = True
                        continue
                    pair = rules.location_pair(value)
                    initial[field_name] = (
                        {"mapId": pair[0], "locationId": pair[1]}
                        if pair is not None else value)
                    continue
                if isinstance(value, bool) or not isinstance(value, int):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"卡牌实例 {card_id} 的覆盖值 {field_name} 必须是整数",
                        definition_id=card_id,
                        field_path=f"{base}.values.{field_name}"))
                    bad = True
                    continue
                if abs(int(value)) > _CARD_MAX:
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"卡牌实例 {card_id} 的覆盖值 {field_name} "
                        f"超出安全整数范围",
                        definition_id=card_id,
                        field_path=f"{base}.values.{field_name}"))
                    bad = True
                    continue
                decl_min = declared[field_name].get("integerMin")
                decl_max = declared[field_name].get("integerMax")
                if ((isinstance(decl_min, int) and not isinstance(decl_min, bool)
                     and int(value) < int(decl_min))
                        or (isinstance(decl_max, int)
                            and not isinstance(decl_max, bool)
                            and int(value) > int(decl_max))):
                    diagnostics.append(_diag(
                        "COMPILE-011", "error",
                        f"卡牌实例 {card_id} 的覆盖值 {field_name} = {int(value)} "
                        f"不在声明范围 [{decl_min}, {decl_max}] 内",
                        definition_id=card_id,
                        field_path=f"{base}.values.{field_name}"))
                    bad = True
                    continue
                initial[field_name] = int(value)
        instances[card_id] = {"definitionId": definition_id,
                              "initialValues": initial}
    # R266-90：形态规则与每实例起始形态。产物落点按 0.2.9
    # `compiled-package.schema.json` L238 `cardIndex.formRules`（值即 `CardFormRules`）
    # 与 L225 `cardIndex.instances[instanceId].initialForm`。
    form_rules, instance_initial = _check_card_forms(
        author_package, definitions, cards, rules, diagnostics)
    for card_id, form_id in instance_initial.items():
        one = instances.get(card_id)
        if isinstance(one, dict):
            one["initialForm"] = form_id
    return {"definitions": attr_index, "instances": instances,
            "formRules": form_rules}


def _check_field_reads(author_package: AuthorPackage, diagnostics: list[Diagnostic]) -> None:
    """信息读取违规：读取目标必须存在，且字段必须在定义中声明。"""
    declared: dict[str, set[str]] = {}
    for d in author_package.definitions:
        declared[str(_def_attr(d, "id") or "")] = {
            f for f in (_def_attr(d, "fields") or []) if isinstance(f, str)}
    for q in author_package.queries:
        if not isinstance(q, Mapping):
            continue
        for read in q.get("reads", []):
            if not isinstance(read, Mapping):
                continue
            target_id = read.get("definitionId", "")
            field = read.get("field", "")
            if target_id and target_id not in declared:
                diagnostics.append(_diag("COMPILE-001", "error",
                                         f"查询读取目标 {target_id} 未定义",
                                         definition_id=target_id, field_path=f"reads.{field}"))
            elif target_id in declared and field and field not in declared[target_id]:
                diagnostics.append(_diag("COMPILE-006", "error",
                                         f"查询读取未声明字段 {target_id}.{field}",
                                         definition_id=target_id, field_path=f"reads.{field}"))


def _flow_states(author_package: AuthorPackage) -> dict[str, set[str]]:
    """取每个 Flow 声明的实状态定义 id 集合；未声明 states 的 Flow 记为 None。"""
    declared: dict[str, set[str]] = {}
    for flow in getattr(author_package, "flows", []) or []:
        if not isinstance(flow, Mapping):
            continue
        flow_id = str(flow.get("id", "") or "")
        states = flow.get("states")
        if flow_id and isinstance(states, (list, tuple)):
            declared[flow_id] = {str(item) for item in states}
    return declared


def _is_legacy_version(version: str) -> bool:
    """旧契约（0.1.x）没有 expressions 字段；不能把新字段塞进旧产物。"""
    try:
        major, minor = (int(part) for part in str(version).split(".")[:2])
    except (ValueError, TypeError):
        return True
    return (major, minor) < (0, 2)


def _tools_for(schema_version: str, setup=None) -> dict[str, dict[str, object]]:
    """按包版本取工具目录；该版本没有独立目录时用缺省目录。

    未知/旧版本（0.1.x）沿既有缺省行为，不因本功能改变旧包语义。
    """
    try:
        if (isinstance(setup, Mapping)
                and setup.get("typedArithmetic") == {"version": "typed-arithmetic/1"}):
            return expression_model.load_tools(schema_version, arithmetic=True)
        return expression_model.load_tools(schema_version)
    except ValueError:
        return expression_model.TOOLS


def _check_expressions(author_package: AuthorPackage,
                       diagnostics: list[Diagnostic],
                       *,
                       card_instances: Mapping[str, Any] | None = None,
                       card_instance_fields: Mapping[str, Any] | None = None
                       ) -> tuple[
                           list[dict[str, object]], list[dict[str, object]],
                           dict[str, object]]:
    """把查询／牌型里的判定配置编成**可执行图**并校验引用（EC-04-R1—R3）。

    返回 (expressions, readPlans, sourceMap)：这些会进入编译产物，运行端从产物取图，
    不依赖任何私有全局计数。
    """
    definitions = {str(_def_attr(d, "id") or ""): d
                   for d in author_package.definitions}
    flow_states = _flow_states(author_package)
    # **R224/89**：卡牌实例表（`initialSetup.cards`）。`readFrom` 指向实例 id 时
    # 按该实例的 `definitionId` 与其已声明字段核验。
    card_inst = dict(card_instances or {})
    card_fields = dict(card_instance_fields or {})
    expressions: list[dict[str, object]] = []
    read_plans: list[dict[str, object]] = []
    exit_owners: dict[tuple[str, str], str] = {}
    source_map: dict[str, object] = {}

    for collection_name in ("queries", "patterns"):
        for entry in getattr(author_package, collection_name, []) or []:
            if not isinstance(entry, Mapping):
                continue
            payload = entry.get("expression")
            if payload is None:
                continue
            entry_id = str(entry.get("id", "") or "")
            where = f"{collection_name} {entry_id}"
            try:
                graph = expression_model.from_dict(dict(payload))
            except (KeyError, TypeError, ValueError) as failure:
                diagnostics.append(_diag(
                    "COMPILE-007", "error",
                    f"{where} 的判定配置无法解析: {failure}",
                    definition_id=entry_id, field_path="expression"))
                continue

            # EC-NEXT-07 07-2：按**包自己的 schemaVersion** 取工具目录再校验，
            # 不改全局 TOOLS。旧版本（0.1.x / 0.2.0）取到的仍是原目录。
            problems = expression_model.validate(
                graph, tools=_tools_for(author_package.schemaVersion, author_package.initialSetup))
            problems.extend(presence_problems(graph, author_package.definitions,
                                               author_package.initialSetup, author_package.flows,
                                               version=author_package.schemaVersion))
            for problem in problems:
                diagnostics.append(_diag("COMPILE-007", "error", f"{where}: {problem}",
                                         definition_id=entry_id, field_path="expression"))

            # 读取对象必须是已声明定义且字段存在（旧 query.reads 检查未覆盖新节点）
            for node in graph.nodes:
                if node.kind != "read":
                    continue
                target = str(node.read_from or "")
                field = str(node.read_field or "")
                # **R224/89**：`readFrom` 可以指向**卡牌实例 id**（`initialSetup.cards`），
                # 那时按该实例的 `definitionId` 与已声明字段校验。
                # 原来只认定义 id，于是**合法比点文件**（readFrom=left/right）
                # 被当成"读取对象未定义"拒绝（C 224 报的这条）。
                if target not in definitions and target in card_inst:
                    instance_def = str(
                        card_inst[target].get("definitionId", "") or "")
                    if instance_def not in definitions:
                        diagnostics.append(_diag(
                            "COMPILE-007", "error",
                            f"{where}: 读取对象 {target} 的实例指向未知定义 "
                            f"{instance_def}",
                            definition_id=entry_id,
                            field_path=f"expression.{node.id}.readFrom"))
                        continue
                    instance_fields = set(
                        card_fields.get(target) or ())
                    if field and field not in instance_fields:
                        diagnostics.append(_diag(
                            "COMPILE-006", "error",
                            f"{where}: 读取实例 {target} 未声明字段 {field}",
                            definition_id=entry_id,
                            field_path=f"expression.{node.id}.readField"))
                    read_plans.append({
                        "expressionId": entry_id,
                        "collection": collection_name,
                        "nodeId": node.id,
                        "definitionId": instance_def,
                        "instanceId": target,
                        "field": field,
                    })
                    continue
                if target not in definitions:
                    diagnostics.append(_diag(
                        "COMPILE-007", "error",
                        f"{where}: 读取对象 {target} 未定义",
                        definition_id=entry_id, field_path=f"expression.{node.id}.readFrom"))
                    continue
                # 空声明表示**没有**任何字段可读，不作通配
                declared_fields = {f for f in (definitions[target].fields or [])
                                   if isinstance(f, str)}
                field = str(node.read_field or "")
                if field and field not in declared_fields:
                    diagnostics.append(_diag(
                        "COMPILE-006", "error",
                        f"{where}: 读取未声明字段 {target}.{field}",
                        definition_id=entry_id, field_path=f"expression.{node.id}.readField"))
                read_plans.append({
                    "expressionId": entry_id,
                    "collection": collection_name,
                    "nodeId": node.id,
                    "definitionId": target,
                    "field": field,
                })

            # 出口必须属于已声明 Flow，且目标在其实状态集合内
            for exit_ in graph.exits:
                flow_id = str(exit_.flow or "")
                states = flow_states.get(flow_id)
                if flow_id not in flow_states and flow_id not in {
                        str((flow or {}).get("id", "")) for flow in
                        (author_package.flows or []) if isinstance(flow, Mapping)}:
                    diagnostics.append(_diag(
                        "COMPILE-007", "error",
                        f"{where}: 出口 {exit_.id} 的流程 {flow_id} 未定义",
                        definition_id=entry_id, field_path=f"expression.exit.{exit_.id}"))
                    continue
                if states is not None:
                    for label, value in (("state", exit_.state), ("target", exit_.target)):
                        if value and str(value) not in states:
                            diagnostics.append(_diag(
                                "COMPILE-007", "error",
                                f"{where}: 出口 {exit_.id} 的 {label} {value} "
                                f"不属于流程 {flow_id} 的已声明实状态",
                                definition_id=entry_id,
                                field_path=f"expression.exit.{exit_.id}.{label}"))

            if _is_legacy_version(author_package.schemaVersion):
                # 旧契约没有该字段；带表达式必须明确拒绝，不能静默丢图
                diagnostics.append(_diag(
                    "COMPILE-008", "error",
                    f"{where}: 旧契约 {author_package.schemaVersion} "
                    f"不能承载判定表达式，请显式升级到 0.2.0",
                    definition_id=entry_id, field_path="expression"))
                continue

            # R26-02a：同一 flow/state 的正常出口必须先集中在一张图；
            # 分散到多图时编译期明确定位，不能由运行端静默取第一张图。
            for exit_ in graph.exits:
                key = (str(exit_.flow), str(exit_.state))
                owner = exit_owners.get(key)
                if owner is not None and owner != entry_id:
                    diagnostics.append(_diag(
                        "COMPILE-009", "error",
                        f"{where}: 流程 {exit_.flow}/{exit_.state} 的正常出口"
                        f"已由 {owner} 声明，本片要求集中在一张表达式图",
                        definition_id=entry_id,
                        field_path=f"expression.exit.{exit_.id}"))
                elif owner is None:
                    exit_owners[key] = entry_id

            expressions.append({
                "id": entry_id,
                "collection": collection_name,
                "basis": graph.basis,
                "graph": expression_model.to_dict(graph),
            })
            for node in graph.nodes:
                if node.source.document or node.source.line is not None:
                    source_map[f"{collection_name}.{entry_id}.{node.id}"] = {
                        "document": node.source.document,
                        "line": node.source.line,
                        "column": node.source.column,
                    }
    return expressions, read_plans, source_map


_SUPPORTED_VERSIONS = {"0.1.0", "0.1.1", "0.1.2", "0.1.3", "0.1.4", "0.1.5",
                     "0.1.6", "0.1.7", "0.1.8", "0.1.9", "0.2.0", "0.2.1",
                     # 0.2.2 是**候选**（status=candidate、frozen=false）：
                     # 只多出事件段字段，旧版本行为不变。
                     "0.2.2",
                 # 0.2.3（R195 候选）：只多出可选 `event.trigger`。
                     # 旧版本一旦出现 trigger 必须**显式升级**，不能靠
                     # additionalProperties 放行新语义。
                     "0.2.3",
                     # 0.2.4（R211-86 候选，B 发布 frozen=false）：只多出可选
                     # `event.quota`。同一条纪律：旧版本出现 quota 必须显式升级。
                     "0.2.4",
                     # 0.2.5（R223 候选，B 发布 frozen=false）：多出**物料属性**
                     # `definition.body.cardAttributes` 与开局卡牌
                     # `initialSetup.cards`。同一条纪律：旧版本出现这两个字段
                     # 必须显式升级，不静默执行。
                     "0.2.5",
                     # 0.2.6（R241 候选，B 发布 frozen=false）：卡牌字段从
                     # `{"type":"integer","default":<int>}` 扩成**有类型的字段声明**
                     # （`source` fixed/instance/derived、bool/enum/ref/bounded_set、
                     # integerMin/Max、enumValues…）。契约第 4 条明确：
                     # **显式把 0.2.5 的包版本改成 0.2.6 即可保留既有整数声明与开局行为**，
                     # 所以这里只放行版本，不改 0.2.5 的既有语义。
                     # 0.2.9（B 发布 frozen-for-implementation，status=candidate）：
                     # 多出物料类别 `body.materialKind`、地图地点
                     # `body.map.locations` 与开局物料实例 `initialSetup.materials`，
                     # 产物多出 `materialIndex`。继承 0.2.5/0.2.6 的卡牌与事件能力。
                     "0.2.6", "0.2.9",
                     # **87 / 0.2.11**：事件链自动步数上限。作者可省略
                     # （编译补 1000）；产物的 `autoChainStepLimit` 是**必填**。
                     "0.2.11", "0.2.12",
}

# 要求**完整事件形状**的版本集合（0.2.2 起）。
# **R232**：0.2.5 **继承** 0.2.4 的事件形状/触发/限次能力（它只多出物料属性与开局卡牌）。
# 漏掉 0.2.5 会让「带订阅或限次的 0.2.5 文件」被编译**误拒**（C 232 报的这条）。
# **R241**：0.2.6 同样继承 0.2.4/0.2.5 的事件形状/触发/限次能力
# （它只多出卡牌字段声明），漏掉会误拒带订阅/限次的 0.2.6 文件。
_STRICT_EVENT_VERSIONS = frozenset(
    {"0.2.2", "0.2.3", "0.2.4", "0.2.5", "0.2.6", "0.2.9"})

# `event.trigger` 能承载的版本 —— **从 B 发布的共享声明读取**。
#
# **EC-NEXT-R288-TRIGGER**：原来是这里一份硬编码、JS 服务一份、TS 表单一份、
# 项目模型一份，四处各写一遍；我因为只改了一部分而反复返工
# （0.2.5 / 0.2.6 / 0.2.9 / 0.2.11 各犯一次）。
# 现在唯一来源是 `packages/contracts/schema/rules-v1/event-trigger-versions.json`，
# 本模块**直接读它**（TS 侧是镜像 + 漂移测试，见
# `packages/project-model/src/rules-v1/eventTriggerVersions.ts`）。
def selected_card_source(node: Any) -> tuple[str, str] | None:
    """把读取节点的**对象来源**识别成 `(playerRef, inputField)`；否则 None。

    `readFrom` 有两种合法形状（B 的选牌契约 `input-round-card-choice-v1`）：
    - **字符串**：定义/实例 id（旧义）；
    - **对象**：`{"selectedCardOf": "p1", "inputField": "cardId"}`。

    解析器把对象**原样**放进 `read_from`（标注写的是 `str | None`，
    运行期拿到 dict），所以这里按 `Mapping` 判断。
    """
    raw = getattr(node, "read_from", None)
    if not isinstance(raw, Mapping):
        return None
    player = raw.get("selectedCardOf")
    field_name = raw.get("inputField")
    if not isinstance(player, str) or player == "":
        return None
    if not isinstance(field_name, str) or field_name == "":
        return None
    return player, field_name


def _field_of(one: Any, name: str, camel: str = "") -> Any:
    """从**字典或对象**取字段（两种形状都认）。

    作者包里的 `flows` / `events` 是**字典**（`AuthorPackage` 只对顶层做了
    结构化），而别处传进来的可能是对象。`getattr` 读字典会静默得到 `None` ——
    这个坑我自己踩过三次，所以堵在一个地方。
    """
    if isinstance(one, Mapping):
        if name in one:
            return one[name]
        if camel and camel in one:
            return one[camel]
        return None
    value = getattr(one, name, None)
    if value is None and camel:
        value = getattr(one, camel, None)
    return value


def _round_choice_declaration(author_package: AuthorPackage,
                              flow_id: str, state_id: str) -> tuple[
                                  frozenset[str], str]:
    """按 `flowId` + `stateId` 找本轮声明，返回 `(参与者集合, 输入字段名)`。

    找不到就给空集合与空串 —— 调用方据此报"没有可用的选牌声明"，而不是放行。
    """
    flows = (author_package.flows or ())
    if isinstance(flows, Mapping):
        flows = list(flows.values())
    for flow in flows:
        if str(_field_of(flow, "id") or "") != flow_id:
            continue
        rounds = _field_of(flow, "input_rounds", "inputRounds") or ()
        for raw in rounds:
            if not isinstance(raw, Mapping):
                continue
            if str(raw.get("stateId") or "") != state_id:
                continue
            refs = frozenset(str(one)
                             for one in (raw.get("participantRefs") or ()))
            choice = raw.get("cardChoice")
            field_name = (str(choice.get("inputField") or "")
                          if isinstance(choice, Mapping) else "")
            return refs, field_name
    return frozenset(), ""


def _load_trigger_versions() -> frozenset[str]:
    declaration = (pathlib.Path(__file__).resolve().parents[3]
                   / "packages" / "contracts" / "schema" / "rules-v1"
                   / "event-trigger-versions.json")
    data = json.loads(declaration.read_text(encoding="utf-8"))
    versions = data.get("eventTrigger")
    if not isinstance(versions, list) or not versions:
        raise RuntimeError(
            f"{declaration} 里 eventTrigger 不是非空数组；"
            "共享能力声明损坏，不猜")
    return frozenset(str(one) for one in versions)


_TRIGGER_VERSIONS = _load_trigger_versions()

# `event.quota` 只在这些版本里合法（0.2.4 起）。
_QUOTA_VERSIONS = frozenset({"0.2.4", "0.2.5", "0.2.6", "0.2.9", "0.2.11"})

# 能承载卡牌属性/开局卡牌的版本（0.2.5 起；0.2.6/0.2.9 继承）。
_CARD_VERSIONS = frozenset({"0.2.5", "0.2.6", "0.2.9", "0.2.11"})

# **R242 / 89 第 4 项**：能承载**有类型字段声明**的版本（0.2.6 起）。
_RICH_FIELD_VERSIONS = frozenset({"0.2.6", "0.2.9", "0.2.11"})

# 0.2.6 `CardField` 允许的键（照 author-package.schema.json 的 `$defs.CardField`）。
_RICH_FIELD_KEYS = (
    "type", "label", "description", "source", "default",
    "enumValues", "integerMin", "integerMax", "unit",
    "itemType", "refKind", "minCount", "maxCount", "nullable",
    "derive", "writes", "resets",
)

# 本轮已**接实现并验证**的类型。`ref` / `bounded_set` 尚未接（见交接未做项）：
# 它们需要跨定义引用解析与集合元素校验，不是本片范围。
_RICH_FIELD_TYPES = ("integer", "bool", "enum", "bounded_set", "ref")
# **R258 / C 245**：`refKind` 的合法取值（来自 0.2.6 schema 的枚举）。
_REF_KINDS = ("match", "player", "region", "flow", "real_state", "card",
              "map", "pawn", "site_piece", "die", "marker", "resource",
              "location")


def _check_envelope(author_package: AuthorPackage, diagnostics: list[Diagnostic]) -> None:
    """包封套校验：schemaVersion 支持、revision 非负、必填标识非空。"""
    if author_package.schemaVersion not in _SUPPORTED_VERSIONS:
        diagnostics.append(_diag("SCHEMA-002", "error",
                                 f"不支持的 schemaVersion {author_package.schemaVersion}",
                                 field_path="schemaVersion"))
    if author_package.revision < 0:
        diagnostics.append(_diag("SCHEMA-001", "error",
                                 f"revision 必须非负，实际 {author_package.revision}",
                                 field_path="revision"))
    if not author_package.packageId:
        diagnostics.append(_diag("SCHEMA-001", "error", "packageId 为空", field_path="packageId"))


def compile_package(author_package: AuthorPackage, method_catalog: Mapping[str, Any],
                    capability_profile: Mapping[str, Any],
                    compiler_version: str = "0.1.2") -> tuple[CompiledPackage | None, list[Diagnostic]]:
    """I1 编译；返回 (CompiledPackage | None, diagnostics)。diagnostics 非空则产物为 None。"""
    if author_package.schemaVersion == "0.2.12":
        from .expanded_package import compile_expanded_package
        return compile_expanded_package(author_package, method_catalog, capability_profile, compiler_version)
    return _compile_ordinary(author_package, method_catalog, capability_profile, compiler_version)


def _compile_ordinary(author_package, method_catalog, capability_profile, compiler_version,
                      source_calls=frozenset(), instance_calls=frozenset(), collections=frozenset()):
    if isinstance(author_package.initialSetup, Mapping) and "resultOrder" in author_package.initialSetup:
        return None, [_diag("COMPILE-001", "error", "结算顺序需要 0.2.12", field_path="initialSetup.resultOrder")]
    if isinstance(author_package.initialSetup, Mapping) and "facilityDice" in author_package.initialSetup:
        return None, [_diag("COMPILE-001", "error", "设施和骰子需要 0.2.12", field_path="initialSetup.facilityDice")]
    if isinstance(author_package.initialSetup, Mapping) and "movementRules" in author_package.initialSetup:
        return None, [_diag("COMPILE-001", "error", "移动路线需要 0.2.12", field_path="initialSetup.movementRules")]
    if isinstance(author_package.initialSetup, Mapping) and ({"markerRules","markerSelectors","responseRules","observerRules","endRules","branchRules","voteRules","compareRules","penaltyRules","tradeRules","roleRules"} & author_package.initialSetup.keys()):
        return None, [_diag("COMPILE-001", "error", "标记、响应和视角规则需要 0.2.12", field_path="initialSetup.markerRules")]
    if isinstance(author_package.initialSetup, Mapping) and "hostLifecycle" in author_package.initialSetup:
        return None, [_diag("COMPILE-001", "error", "此版本暂不执行计时和寄存", field_path="initialSetup.hostLifecycle")]
    if isinstance(author_package.initialSetup, Mapping) and "resourceRules" in author_package.initialSetup:
        return None, [_diag("COMPILE-001", "error", "资源初值需要 0.2.12", field_path="initialSetup.resourceRules")]
    if any(isinstance(row, Mapping) and (row.get("kind") in ("host-field/1", "collectionPipeline", "round-score/1", "hand-score/1")
                                               or row.get("version") == "collection-pipeline/1")
           for row in author_package.queries):
        return None, [_diag("COMPILE-001", "error", "请使用支持该查询的规则版本", field_path="queries")]
    if any(isinstance(row, Mapping) and row.get("kind") == "pattern-dictionary/1"
           for row in author_package.patterns):
        return None, [_diag("COMPILE-001", "error", "牌型字典需要 0.2.12 工程", field_path="patterns")]
    if any(isinstance(event, Mapping) and "subscriptionScope" in event for event in author_package.events):
        return None, [_diag("COMPILE-001", "error", "本局订阅需要 0.2.12 规则版本",
                            field_path="events.subscriptionScope")]
    if author_package.actionExpansion is not None or any(
            isinstance(call, Mapping) and "expansionBinding" in call for call in author_package.invocations):
        return None, [_diag("COMPILE-001", "error", "组合动作需要 0.2.12 规则版本",
                            field_path="actionExpansion")]
    diagnostics: list[Diagnostic] = []
    setup = author_package.initialSetup
    if isinstance(setup, Mapping) and "tableSetup" in setup:
        from ..domain.table_setup import check_table_setup

        def ids(kind):
            return [_def_attr(d, "id") for d in author_package.definitions
                    if _def_attr(d, "kind") == kind]

        for path, reason in check_table_setup(author_package.schemaVersion, setup,
                                              ids("player"), ids("region")):
            diagnostics.append(_diag("COMPILE-001", "error", reason, field_path=path))
    if isinstance(setup, Mapping) and "matchOptions" in setup:
        from ..domain.match_options import check_match_options
        for path, reason in check_match_options(author_package.schemaVersion, setup,
                                                author_package.definitions):
            diagnostics.append(_diag("COMPILE-001", "error", reason, field_path=path))
    if isinstance(setup, Mapping) and "typedArithmetic" in setup and not (
            author_package.schemaVersion == author_package.semanticVersion == "0.2.11"
            and setup["typedArithmetic"] == {"version": "typed-arithmetic/1"}):
        diagnostics.append(_diag("COMPILE-002", "error", "整数运算要求 0.2.11 与 typed-arithmetic/1",
                                 field_path="initialSetup.typedArithmetic"))
    if isinstance(setup, Mapping) and "attachedCapacity" in setup:
        from ..domain.attached_capacity import check_attached_capacity
        for path, reason in check_attached_capacity(author_package.schemaVersion, setup,
                                                     author_package.definitions,
                                                     semantic_version=author_package.semanticVersion):
            diagnostics.append(_diag("COMPILE-001", "error", reason, field_path=path))
    if isinstance(setup, Mapping) and "flowStart" in setup:
        from ..runtime.flow_start import check_flow_start
        players = [_def_attr(d, "id") for d in author_package.definitions
                   if _def_attr(d, "kind") == "player"]
        for path, reason in check_flow_start(author_package.schemaVersion, author_package.semanticVersion,
                                             setup, author_package.flows, author_package.events, players):
            diagnostics.append(_diag("COMPILE-001", "error", reason, field_path=path))
    from .card_cycle import check as check_cycle
    for index, flow in enumerate(author_package.flows):
        if isinstance(flow, Mapping) and "cardCycle" in flow:
            try:
                problem = check_cycle(author_package, flow)
            except (TypeError, AttributeError, KeyError, IndexError):
                problem = "循环发牌所引用的声明不完整"
            if problem:
                diagnostics.append(_diag("COMPILE-001", "error", problem,
                                         field_path=f"flows[{index}].cardCycle"))
    _check_envelope(author_package, diagnostics)
    _check_invocations(author_package, method_catalog, diagnostics, source_calls, instance_calls)
    _check_invocation_links(author_package, diagnostics)
    _check_events(author_package, diagnostics)
    # R195-83：`event.trigger` 的形状/来源/版本门（只在事件形状核完之后）
    _check_event_triggers(author_package, diagnostics)
    # R211-86：`event.quota` 的形状/版本门（同一条纪律：旧版不静默执行）
    # R212-QUOTAREF01 / R213 修正：`playerExpr`/`playersExpr` 必须指向**真实可执行**的表达式。
    #
    # **只收真的被编译器当作表达式编译的条目** —— 即 `queries`/`patterns` 里
    # **带 `expression` 载荷**的那些。C 明确要求：不能把 `queries[].id` 的**存在**
    # 当作"有表达式结果"（查询的 `graph` 不是编译器读取的 expression，
    # 正常出口的布尔结果也不代表玩家）。
    _declared_expression_ids: set[str] = set()
    for collection_name in ("queries", "patterns"):
        for one in getattr(author_package, collection_name, ()) or ():
            if not isinstance(one, Mapping):
                continue
            if one.get("expression") is None:
                # **没有 expression 载荷** → 不是可执行表达式，不纳入
                continue
            identifier = one.get("id")
            if isinstance(identifier, str) and identifier:
                _declared_expression_ids.add(identifier)
    _check_event_quotas(
        author_package, diagnostics,
        known_expressions=_declared_expression_ids,
        # **轮声明**：取流程里真实出现的 `inputRounds`（按 flow 分组，
        # 事件只在自己作用域内找 —— 同名歧义不任选）。
        declared_rounds=_all_declared_rounds(author_package),
        flow_rounds=_rounds_by_flow(author_package))
    # **87 / 0.2.11**：自动步数上限的形状与版本门
    _check_auto_chain_budget(author_package, diagnostics)
    _check_event_segments(author_package, diagnostics)
    # **298**：末尾结束控制的位置与归属（末项 / 支付段 / 互斥 / 来源）
    _check_match_end_placement(author_package, diagnostics)
    # **QA-SETTLE-COMPILE01**：脱离结果段的结束调用也要拒
    _check_match_end_referenced(author_package, diagnostics)
    # **R223/89**：卡牌属性与开局实例的**编译期**核验 + 产物 `cardIndex`。
    #
    # 写入侧（页面/`cardForm`）已经核过一遍，但**编译期必须独立再核** ——
    # 作者包可能被手改、也可能来自别的工具，编译是最后一道门。
    # **89 / 0.2.9**：**先登记实例再查引用**。物料定义与开局实例在这里一次性
    # 校验并产出 `materialIndex`；字段与实例的值校验随后用它核目标存在性。
    def _report_material(code: str, message: str,
                         definition_id: str = "", field_path: str = "") -> None:
        diagnostics.append(_diag(code, "error", message,
                                 definition_id=definition_id,
                                 field_path=field_path))

    material_index = build_material_index(author_package, _report_material)
    card_index = _check_cards(author_package, diagnostics,
                            method_catalog=method_catalog,
                            material_index=material_index)
    # **R224/89**：把同一份卡牌实例表交给表达式/事件条件核验 ——
    # 否则 `readFrom` 指向实例 id（left/right）会被当成"读取对象未定义"。
    _card_instances = dict(card_index.get("instances") or {})
    _card_fields = {
        card_id: tuple((card_index.get("definitions") or {})
                       .get(str(one.get("definitionId", "") or ""), {}) or {})
        for card_id, one in _card_instances.items()
    }
    _check_event_conditions(author_package, diagnostics,
                            card_instances=_card_instances,
                            card_instance_fields=_card_fields)
    _check_flow_entry(author_package, diagnostics)
    _check_input_rounds(author_package, diagnostics, collections)
    _check_host_refs(author_package, diagnostics)
    _check_delegation_cycles(method_catalog, diagnostics)
    _check_field_reads(author_package, diagnostics)
    expressions, read_plans, expression_sources = _check_expressions(
        author_package, diagnostics,
        card_instances=_card_instances,
        card_instance_fields=_card_fields)

    if diagnostics:
        return None, diagnostics

    compiled = CompiledPackage(
        schemaVersion=author_package.schemaVersion,
        semanticVersion=author_package.semanticVersion,
        packageId=author_package.packageId,
        authorDigest=_author_digest(author_package),
        compilerVersion=compiler_version,
        # **87 / 0.2.11**：有效步数上限（缺省已补成 1000）。
        autoChainStepLimit=_auto_chain_step_limit(author_package),
        capabilityProfile=dict(capability_profile),
        definitionIndex={str(_def_attr(d, "id") or ""):
                             _def_attr(d, "kind")
                             for d in author_package.definitions},
        methodBindings=list(author_package.invocations),
        flowIndex={fl.get("id"): fl for fl in author_package.flows if isinstance(fl, Mapping)},
        eventIndex={ev.get("id"): ev for ev in author_package.events if isinstance(ev, Mapping)},
        readPlans=read_plans,
        budgets={"autoChain": 1000},
        sourceMap=expression_sources,
        expressions=expressions,
        cardIndex=card_index,
        materialIndex=material_index,
    )
    return compiled, diagnostics


__all__ = ["compile_package"]
