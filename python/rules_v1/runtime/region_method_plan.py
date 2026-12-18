"""R167 后置 66：三个区域方法的**纯规划**（Z.TRANSFER / Z.FACE / Z.ADJUST）。

PLAN 66 的动机（源码已核）：
- `_method_transfer` 校流程/目标后调 `match_domain.transfer_members`，再 `_commit`；
- `_method_face` 校成员/区域/facing 后调 `flip_batch`，再 `_commit`；
- `_method_adjust` 校 kind/key/delta 后 `region_domain.adjust_quantity` 生成替换 state，再 `_commit`。

`_commit` **一次发布 state/revision 并执行现有控制**。
为了让**同段后续方法能读前序计划结果**，先把**候选计算**从这三个真实消费者提出来，
**不在每个方法内部提前提交**。

PLAN 66①：
> 拟建 `plan_region_method(state, method_id, receiver_id, params) -> MatchState`，
> **仅支持** Z.TRANSFER/Z.FACE/Z.ADJUST；内部**直接复用现有 domain 原语**。
> `state` 为**显式传入候选**，成员/所属/容量/类型前提都以该 state 检查，
> **禁止回读运行态旧 `self.state`**。未知方法明确 `BusinessFailure`，
> **其他既有方法仍走原 handler，不缩减批准能力**。

PLAN 66②：
> 参数意义保持：TRANSFER 固定 `members` 非空字符串列表 + `target.region`；
> FACE `member`/`facing` **不补默认**；ADJUST `kind=balance|stock`、`key` 非空、
> `delta` 为**非 bool 整数**，余额/容量由 domain 保持。
> 只搬**当前验证与候选计算**，**不增加 trim/去重/宽松转换**，
> **不更新任何 revision/flow/input/receipt/random/index 外部持有者**。

R185 后置78①：加入 `Z.ORDER`（区域**成员重排**，无随机）。
以 `params.order` 为**唯一正式参数**（旧单调用路径的 `members` 兼容留在原 handler）；
直接复用 `region_domain.reorder`，**只推进该区域的 `order_version`**，
不改成员集合、不重写 placements、不碰 placement 的位置戳/朝向。

R186 后置79①：加入 `Z.EXCHANGE`（**双向区域交换**）。
两侧成员各自显式给出（`members` / `peerMembers`），`peerRegion` 必须存在且不是接收者；
**直接调 `match_domain.exchange`**（不拆成两次 TRANSFER），
由 domain 统一判重复/归属/**双方最终净容量**。

R187 后置80①：加入 `Z.FLIP_BATCH`（**区域成员批量翻面**）。
`members` 是**此次显式名单**（不扩成全区），`facing` 是**显式非空字符串**；
直接复用 `match_domain.flip_batch`，由 domain 核重复与归属，并递增该区域
`facing_version`；**不改 `membership_revision`**。
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

from rules_v1.domain import match as match_domain
from rules_v1.domain import region as region_domain
from rules_v1.domain import runtime_registration as registration
from rules_v1.domain.errors import BusinessFailure
from rules_v1.model.identity import LocationRef, NON_CARD_MATERIAL_KINDS, ObjectRef
from rules_v1.model.instance import MatchState
from rules_v1.runtime import wiring

#: 本规划器支持的区域方法（其他方法仍走原 handler）。
#:
#: R185-78①：加入 **Z.ORDER**（无随机区域重排）。
#: R186-79①：加入 **Z.EXCHANGE**（双向区域交换）。
#: R187-80①：加入 **Z.FLIP_BATCH**（区域成员批量翻面）。
SUPPORTED_METHODS = (
    "Z.TRANSFER", "Z.FACE", "Z.ORDER", "Z.EXCHANGE", "Z.FLIP_BATCH", "Z.ADJUST",
    "Z.INSERT", "Z.SHUFFLE", "Z.SPATIAL", "Z.QUANTITY", "Z.STOCK", "Z.REMOVE",
)

__all__ = ["CARD_WRITE_OPERATIONS", "SUPPORTED_METHODS",
           "plan_card_flip", "plan_card_form", "plan_card_write",
           "plan_region_method", "plan_player_state_method", "plan_relation_method",
           "plan_registration_method"]


def _require_region(state: MatchState, receiver_id: str) -> str:
    """接收者必须是该 state 里真实存在的区域。"""
    if not isinstance(receiver_id, str) or receiver_id == "":
        raise BusinessFailure("BUSINESS-001", f"unknown receiver region {receiver_id!r}")
    if receiver_id not in state.regions:
        raise BusinessFailure("BUSINESS-001", f"unknown receiver region {receiver_id!r}")
    return receiver_id


def _require_members(state: MatchState, params: Mapping[str, Any]) -> tuple[str, ...]:
    """TRANSFER 的 `members`：**非空字符串列表**，每项都必须是已放置对象。

    与 `_members_from` 同样**不做 trim / 去重**：只判「明确不存在」。
    """
    raw = params.get("members")
    if not isinstance(raw, (list, tuple)) or len(raw) == 0:
        raise BusinessFailure("BUSINESS-001", "transfer needs a non-empty member list")
    members: list[str] = []
    for member in raw:
        if not isinstance(member, str) or member == "":
            raise BusinessFailure("BUSINESS-001", f"unknown member reference {member!r}")
        if member not in state.placements:
            raise BusinessFailure("BUSINESS-001", f"unknown member reference {member!r}")
        members.append(member)
    return tuple(members)


def _require_target_region(state: MatchState, params: Mapping[str, Any]) -> str:
    """TRANSFER 的 `target.region`：**非空字符串**且**必须在该候选 state 里存在**。

    R169-TARGET01：这里原来只验字符串，**误以为 domain 会拒绝不存在的目标**——
    实际 `MatchState.region` 抛的是 `KeyError`，而 `submit_invocation` **只捕
    `BusinessFailure`**，于是异常外逸、且接纳记录已登记却没有协调结果。
    存在的目标必须在**纯规划的实际消费者**这里就被挡住，不能留给 domain。
    """
    target = params.get("target")
    region_value = target.get("region") if isinstance(target, Mapping) else None
    if not isinstance(region_value, str) or region_value == "":
        raise BusinessFailure("BUSINESS-001", "transfer needs target.region")
    if region_value not in state.regions:
        raise BusinessFailure("BUSINESS-001", f"unknown target region {region_value}")
    return region_value


def _require_order(state: MatchState, region: str,
                   params: Mapping[str, Any]) -> tuple[str, ...]:
    """`Z.ORDER` 的 `order`：**必须与当前区域成员完整一一对应**的字符串序列。

    PLAN 78① 的硬要求：
    - **显式列表/元组**（字符串、`dict`、`None` 都不是"顺序"）；
    - 成员是**原字符串**，**不 trim / 不去重 / 不排序后保存**；
    - 未知 / 缺失 / 重复 / 坏形状 → `BusinessFailure`，**不改入参**；
    - **空 `order` 只在当前区域为空时合法**。
    """
    raw = params.get("order")
    if not isinstance(raw, (list, tuple)):
        raise BusinessFailure("BUSINESS-001", "order needs an explicit list of members")

    wanted: list[str] = []
    for member in raw:
        # **不做 trim/转换**：非字符串就是坏形状
        if not isinstance(member, str):
            raise BusinessFailure(
                "BUSINESS-001", f"order entries must be strings, got {member!r}")
        if member == "":
            raise BusinessFailure("BUSINESS-001", "order entries must not be empty")
        wanted.append(member)

    current = tuple(state.regions[region].members)

    # **重复**：同一成员出现两次
    if len(set(wanted)) != len(wanted):
        seen: set[str] = set()
        duplicated = [one for one in wanted
                      if one in seen or seen.add(one)]  # type: ignore[func-returns-value]
        raise BusinessFailure(
            "BUSINESS-001", f"order repeats members: {duplicated!r}")

    # **空区域空排列**：只有当前区域为空才允许空 order
    if len(wanted) == 0:
        if len(current) != 0:
            raise BusinessFailure(
                "BUSINESS-001",
                f"order is empty but region {region} has {len(current)} members")
        return ()

    # **完整一一对应**：长度相同、集合相同
    if len(wanted) != len(current) or set(wanted) != set(current):
        missing = [one for one in current if one not in set(wanted)]
        unknown = [one for one in wanted if one not in set(current)]
        raise BusinessFailure(
            "BUSINESS-001",
            f"order must be a complete permutation of region {region}"
            f"（missing={missing!r}, unknown={unknown!r}）")
    return tuple(wanted)


def _require_peer_region(state: MatchState, region: str,
                         params: Mapping[str, Any]) -> str:
    """`Z.EXCHANGE` 的 `peerRegion`：**原字符串、存在、且不是接收者本身**。"""
    peer = params.get("peerRegion")
    if not isinstance(peer, str) or peer == "":
        raise BusinessFailure("BUSINESS-001", "exchange needs a peerRegion")
    if peer not in state.regions:
        raise BusinessFailure("BUSINESS-001", f"unknown peer region {peer}")
    if peer == region:
        raise BusinessFailure(
            "BUSINESS-001",
            f"exchange peer region must differ from the receiver {region}")
    return peer


def _require_side_members(state: MatchState, region: str, key: str,
                          params: Mapping[str, Any]) -> tuple[str, ...]:
    """`Z.EXCHANGE` 一侧的成员表：**显式非空 list/tuple**，每项来自**本侧当前成员**。

    **不 trim / 不去重 / 不排序 / 不补默认** —— 重复交给 domain 拒。
    """
    raw = params.get(key)
    if not isinstance(raw, (list, tuple)) or len(raw) == 0:
        raise BusinessFailure(
            "BUSINESS-001", f"exchange needs a non-empty {key} list")
    current = tuple(state.regions[region].members)
    members: list[str] = []
    for member in raw:
        if not isinstance(member, str) or member == "":
            raise BusinessFailure(
                "BUSINESS-001", f"unknown member reference {member!r}")
        if member not in current:
            raise BusinessFailure(
                "BUSINESS-001",
                f"member {member} is not in region {region}")
        members.append(member)
    return tuple(members)


def _require_facing(params: Mapping[str, Any]) -> str:
    """`Z.FLIP_BATCH` 的 `facing`：**显式非空字符串**。

    PLAN 80① 的硬要求：**不 trim、不转换、不补默认**、**不把可选面硬编码成两个值** ——
    规则允许 `face_up`/`face_down` 及物件定义的其他面。
    """
    facing = params.get("facing")
    if not isinstance(facing, str) or facing == "":
        raise BusinessFailure("BUSINESS-001", "flip_batch needs a facing value")
    return facing


def _require_batch_members(state: MatchState, region: str,
                           params: Mapping[str, Any]) -> tuple[str, ...]:
    """`Z.FLIP_BATCH` 的 `members`：**显式非空 list/tuple**，每项是**本区域当前成员**。

    **只用此次显式名单，不扩展为全区**；重复交给 domain 拒。
    """
    raw = params.get("members")
    if not isinstance(raw, (list, tuple)) or len(raw) == 0:
        raise BusinessFailure(
            "BUSINESS-001", "flip_batch needs a non-empty member list")
    current = tuple(state.regions[region].members)
    members: list[str] = []
    for member in raw:
        if not isinstance(member, str) or member == "":
            raise BusinessFailure(
                "BUSINESS-001", f"unknown member reference {member!r}")
        if member not in current:
            raise BusinessFailure(
                "BUSINESS-001", f"member {member} is not in region {region}")
        members.append(member)
    return tuple(members)





#: 卡牌字段允许的写入操作（0.2.9 `H.WRITE` 的 `operation` 取值）。
CARD_WRITE_OPERATIONS: tuple[str, ...] = ("set", "add", "subtract", "reset")



def _card_value_problem(declaration: Mapping[str, Any], value: Any,
                        kind_table: Mapping[str, Any] | None = None,
                        material_index: Mapping[str, Any] | None = None) -> str | None:
    """按**字段声明的真实形状**核一个值；复用 `card_values` 的既有规则。

    **R271-2**：不能给标量检查固定传 `null_allowed=True` 和空索引 ——
    那样 nullable 失效、引用类的实例/物料上下文也丢了。这里：
    - `nullable` **随声明**；
    - 集合沿既有成员类型/数量/去重规则；
    - 引用用**实际**的实例/物料上下文；
    - **按返回的诊断拒绝**；校验过程抛异常**不算合法**（如实报为问题）。
    """
    from rules_v1.compiler.card_values import scalar_field_problem

    nullable = declaration.get("nullable") is True
    kind = declaration.get("type")
    if kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            return f"需要整数，收到 {value!r}"
        low = declaration.get("integerMin")
        high = declaration.get("integerMax")
        if isinstance(low, int) and value < low:
            return f"{value} 低于下限 {low}"
        if isinstance(high, int) and value > high:
            return f"{value} 高于上限 {high}"
        return None
    if kind == "bool":
        return None if isinstance(value, bool) else f"需要布尔，收到 {value!r}"
    if kind == "enum":
        # **非 nullable 的枚举不接受 null**（R271-2 明确要求）。
        if value is None:
            return None if nullable else "该枚举不接受 null"
        choices = declaration.get("enumValues")
        if isinstance(choices, (list, tuple)) and value not in choices:
            return f"{value!r} 不在允许值 {list(choices)} 内"
        return None
    if kind == "bounded_set":
        if not isinstance(value, (list, tuple)):
            return f"需要数组，收到 {value!r}"
        items = list(value)
        maximum = declaration.get("maxCount")
        if isinstance(maximum, int) and len(items) > maximum:
            return f"成员数 {len(items)} 超过上限 {maximum}"
        if len(set(map(str, items))) != len(items):
            return "成员不能重复"
        # 成员按声明的成员类型逐个核（引用类用真实索引）。
        item_decl = dict(declaration)
        item_decl["type"] = declaration.get("itemType") or "ref"
        item_decl.pop("maxCount", None)
        for one in items:
            problem = _card_value_problem(item_decl, one, kind_table,
                                          material_index)
            if problem is not None:
                return f"成员 {one!r}：{problem}"
        return None
    # 其余（ref 等）交给既有规则；**异常不当作合法**。
    try:
        problem = scalar_field_problem(
            declaration, value, material_index=dict(material_index or {}),
            kind_table=dict(kind_table or {}), null_allowed=nullable)
    except Exception as error:  # noqa: BLE001 - 校验自身出错必须如实报
        return f"无法校验该值（{type(error).__name__}: {error}）"
    return problem




def _kind_table_of(card_index: Mapping[str, Any] | None) -> dict[str, Any]:
    """产物 → **`refKind` → 本局 ID 集合**（校验器 `ref_target_problem` 要的形状）。

    **R275-1**：原来生成的是"实例 → 模板"，而 `card_values.ref_target_problem`
    是按 `refKind` 查"种类 → ID 集合"（`table = kind_table.get(ref_kind)`），
    两者对不上，于是卡牌引用永远校验不过。

    这里从**真实** `cardIndex.instances` 取本局的卡牌实例 id 集合：
    `refKind == "card"` 时校验的就是"这个 id 是不是本局的一张牌"。
    """
    if not isinstance(card_index, Mapping):
        return {}
    instances = card_index.get("instances")
    if not isinstance(instances, Mapping):
        return {}
    cards = {
        instance for instance in instances
        if isinstance(instance, str) and instance != ""
    }
    return {"card": cards} if cards else {}


def _material_table_of(card_index: Mapping[str, Any] | None,
                       material_index: Mapping[str, Any] | None,
                       definition_id: str | None,
                       ) -> dict[str, Any]:
    """校验用的物料表：优先用传入的 `material_index`，否则从产物取该定义。

    **只做"当前包的目标索引"**：不发明新结构，把已有的表按校验器的形状交过去。
    """
    if isinstance(material_index, Mapping) and material_index:
        return dict(material_index)
    if not isinstance(definition_id, str) or definition_id == "":
        return {}
    if not isinstance(card_index, Mapping):
        return {}
    definitions = card_index.get("definitions")
    if not isinstance(definitions, Mapping):
        return {}
    one = definitions.get(definition_id)
    return {definition_id: dict(one)} if isinstance(one, Mapping) else {}

def plan_card_write(state: MatchState, instance_id: str,
                    params: Mapping[str, Any],
                    declaration: Mapping[str, Any] | None,
                    reset_value: object = None,
                    *,
                    card_index: Mapping[str, Any] | None = None,
                    material_index: Mapping[str, Any] | None = None,
                    definition_id: str | None = None) -> MatchState:
    """卡牌 `H.WRITE` 的**纯候选计算**：改一张牌的**一个**字段。

    契约（0.2.9 `H.WRITE`）：`directWrites` 为 `host.fields`；`operation` 对卡牌
    **必填**，`value` 在 `reset` 时**省略**——`reset` 的取值来自字段声明
    `resets[调用 id]`，由调用方查好传入 `reset_value`。

    规则（R268-2）：
    - **合法零值**（`0`、`false`、空串）必须照写，不能当"没给值"跳过；
    - `add`/`subtract` 只接受**非 bool 整数**，并检查结果仍在安全整数范围；
    - 只改目标实例的该字段；其他字段与其他牌原样。
    """
    if not isinstance(instance_id, str) or instance_id == "":
        raise BusinessFailure("BUSINESS-001", "H.WRITE needs a card instance receiver")
    given = params if isinstance(params, Mapping) else {}
    field_name = given.get("fieldPath")
    if not isinstance(field_name, str) or field_name == "":
        raise BusinessFailure("BUSINESS-001", "H.WRITE needs a fieldPath")
    operation = given.get("operation")
    if operation not in CARD_WRITE_OPERATIONS:
        raise BusinessFailure(
            "BUSINESS-001",
            f"H.WRITE operation must be one of {list(CARD_WRITE_OPERATIONS)}, "
            f"got {operation!r}")

    # **R270-2**：`writes` 授权。字段必须显式授权该操作，不能靠"方法可调"推出来。
    granted = (declaration or {}).get("writes") if isinstance(declaration, Mapping) else None
    allowed = granted.get("H.WRITE") if isinstance(granted, Mapping) else None
    if not isinstance(allowed, (list, tuple)) or operation not in allowed:
        raise BusinessFailure(
            "BUSINESS-001",
            f"field {field_name} is not authorized for H.WRITE {operation} "
            f"(granted: {list(allowed) if isinstance(allowed, (list, tuple)) else []})")

    values = getattr(state, "cardValues", None) or {}
    mine = dict(values.get(instance_id) or {})
    if field_name not in mine:
        raise BusinessFailure(
            "BUSINESS-001",
            f"card {instance_id} has no field {field_name}")

    if operation == "reset":
        if reset_value is None:
            raise BusinessFailure(
                "BUSINESS-001",
                f"H.WRITE reset for {field_name} needs a declared reset value")
        mine[field_name] = reset_value
    elif operation in ("add", "subtract"):
        delta = given.get("value")
        if isinstance(delta, bool) or not isinstance(delta, int):
            raise BusinessFailure(
                "BUSINESS-001",
                f"H.WRITE {operation} needs an integer value, got {delta!r}")
        current = mine[field_name]
        if isinstance(current, bool) or not isinstance(current, int):
            raise BusinessFailure(
                "BUSINESS-001",
                f"card {instance_id} field {field_name} is not an integer")
        result = current + delta if operation == "add" else current - delta
        if abs(result) > 9007199254740991:
            raise BusinessFailure(
                "BUSINESS-001",
                f"H.WRITE result {result} is outside the safe integer range")
        mine[field_name] = result
    else:
        # `set`：值必须在场。**`0`/`false` 是合法值**，只排除"键不存在"。
        if "value" not in given:
            raise BusinessFailure(
                "BUSINESS-001",
                f"H.WRITE set for {field_name} needs a value (0/false are legal)")
        mine[field_name] = given["value"]

    # **R270-2**：用**既有**字段值规则核最终候选值（类型/值域/引用），
    # 不新写一套。`set` 写 `false`、`add` 越上限都在这里被挡。
    if isinstance(declaration, Mapping):
        # **R274-1**：**命名参数**交值。原来把 `state` 当第三个位置参数
        # （`kind_table`），于是 "MatchState 不可迭代" ——怎么传都错。
        # 这里传**真实的** `cardIndex` / `materialIndex` 与已解析的目标身份。
        problem = _card_value_problem(
            declaration,
            mine[field_name],
            kind_table=_kind_table_of(card_index),
            material_index=_material_table_of(card_index, material_index,
                                              definition_id),
        )
        if problem is not None:
            raise BusinessFailure(
                "BUSINESS-001",
                f"H.WRITE result rejected for {field_name}: {problem}")

    next_values = {key: (dict(value) if isinstance(value, Mapping) else value)
                   for key, value in values.items()}
    next_values[instance_id] = mine
    return replace(state, cardValues=next_values)

def plan_card_form(state: MatchState, form_rules: Mapping[str, Any],
                   definition_id: str, instance_id: str,
                   params: Mapping[str, Any]) -> MatchState:
    """`T.FORM` 的**纯候选计算**：把一张牌切到目标形态，并写入该转换声明的字段。

    与 `plan_card_flip` 同一风格：**不读运行态、不提交**，前提全以传入 `state` 为准。

    契约（0.2.9 `T.FORM`）：`directWrites` 为 `material.currentForm` 与
    `material.fields`，即**只改目标实例**的形态与获准字段；`readPhase`/`allowedSegments`
    为 `segment`。

    规则（R267-2/R267-3）：
    - 当前形态从**本段候选** `state.cardForms[instance]` 取；缺失即拒绝（不猜默认形态）；
    - 转换必须存在于该定义的 `formRules.transitions`，按 `(from, to)` 精确匹配；
    - `set` 的字段只写**这一张牌**的 `cardValues`，其他实例与其他字段原样保留；
    - 转换没有 `set` 时，形态照切、字段不动。
    """
    if not isinstance(instance_id, str) or instance_id == "":
        raise BusinessFailure("BUSINESS-001", "T.FORM needs a card instance receiver")
    target = (params if isinstance(params, Mapping) else {}).get("form")
    if not isinstance(target, str) or target == "":
        raise BusinessFailure("BUSINESS-001", "T.FORM needs a target form")

    current_forms = getattr(state, "cardForms", None) or {}
    current = current_forms.get(instance_id) if isinstance(current_forms, Mapping) else None
    if not isinstance(current, str) or current == "":
        raise BusinessFailure(
            "BUSINESS-001",
            f"card {instance_id} has no current form; T.FORM needs a declared form")

    rules = form_rules.get(definition_id) if isinstance(form_rules, Mapping) else None
    if not isinstance(rules, Mapping):
        raise BusinessFailure(
            "BUSINESS-001",
            f"definition {definition_id} has no cardForms rules")
    transitions = rules.get("transitions")
    if not isinstance(transitions, (list, tuple)):
        transitions = ()

    matched = None
    for one in transitions:
        if (isinstance(one, Mapping)
                and one.get("from") == current and one.get("to") == target):
            matched = one
            break
    if matched is None:
        raise BusinessFailure(
            "BUSINESS-001",
            f"card {instance_id} has no transition {current}→{target} "
            f"in definition {definition_id}")

    # 形态：只改目标实例的那一项。
    next_forms = dict(current_forms)
    next_forms[instance_id] = target

    # 字段：只改目标实例，且只改本转换声明的那几个字段。
    next_values = {key: dict(value) if isinstance(value, Mapping) else value
                   for key, value in (getattr(state, "cardValues", None) or {}).items()}
    written = matched.get("set")
    if isinstance(written, Mapping) and written:
        mine = dict(next_values.get(instance_id) or {})
        for field_name, value in written.items():
            mine[str(field_name)] = value
        next_values[instance_id] = mine

    return replace(state, cardForms=next_forms, cardValues=next_values)

def plan_card_flip(state: MatchState, instance_id: str,
                   params: Mapping[str, Any]) -> MatchState:
    """`T.CARD_FLIP` 的**纯候选计算**：按牌**实际所在区域**翻这一张牌。

    与 `plan_region_method` 同样**不读运行态、不提交**，前提全以传入的 `state` 为准。

    契约（0.2.7 `T.CARD_FLIP`）：接收者是**卡牌实例**而非区域；`runtimeWrites` 为
    `placement.facing` 与 `region.facingVersion`；`directWrites` 为空，即**只改这一张牌
    的放置朝向**，不动区域成员、不重写 `membership_revision`、不碰其他牌。

    区域来源按[翻转绑定](../../../reports/codex/workflow/20261128-card-flip-contract/implementation.md)
    第 3 条：从同局最新候选状态取该牌的放置记录，用**记录里的真实区域**，
    并核该区域成员确实包含这张牌。**未放置则拒绝**（本段状态原样）。
    """
    if not isinstance(instance_id, str) or instance_id == "":
        raise BusinessFailure("BUSINESS-001",
                              f"card flip needs an instance receiver, got {instance_id!r}")
    record = state.placements.get(instance_id)
    if record is None:
        # 未放置：明确拒绝，不猜区域、不默认朝向。
        raise BusinessFailure(
            "BUSINESS-001",
            f"card {instance_id} is not placed; face needs an actual region")
    region_id = record.region_id
    if not isinstance(region_id, str) or region_id not in state.regions:
        raise BusinessFailure(
            "BUSINESS-001",
            f"card {instance_id} points at unknown region {region_id!r}")
    if instance_id not in state.regions[region_id].members:
        # 放置记录与区域成员不一致：以"不在接收区域"拒绝，让作者看到真实冲突。
        raise BusinessFailure(
            "BUSINESS-001",
            f"member {instance_id} is not in its recorded region {region_id}")
    given = params if isinstance(params, Mapping) else {}
    facing = given.get("facing")
    # R267-1：允许面与编译期**共用** `wiring.CARD_FACINGS`；`sideways` 等一律拒绝，
    # 且因为全部检查在构造候选**之前**完成，拒绝时本段状态保持原样。
    if not wiring.is_card_facing(facing):
        raise BusinessFailure(
            "BUSINESS-001",
            f"T.CARD_FLIP facing must be one of {list(wiring.CARD_FACINGS)}, "
            f"got {facing!r}")
    # 复用 Z.FACE / Z.FLIP_BATCH 同一原语：只改这一张牌的朝向并递增该区域 facing_version。
    return match_domain.flip_batch(state, region_id, (instance_id,), facing)

def plan_player_state_method(state: MatchState, method_id: str, receiver_id: str,
                             params: Mapping[str, Any]) -> MatchState:
    if state.lifecycle not in ("active", "running"):
        raise BusinessFailure("BUSINESS-001", "席位或参与状态只能在活跃对局修改")
    if method_id == "M.SEAT":
        if receiver_id != "$match":
            raise BusinessFailure("BUSINESS-001", "M.SEAT 需要本局接收者 $match")
        assignments = params.get("assignments")
        if not isinstance(assignments, Mapping):
            raise BusinessFailure("BUSINESS-001", "M.SEAT 的 assignments 必须是席位映射")
        return match_domain.arrange_seats(state, assignments)
    if method_id == "P.PARTICIPATE":
        return match_domain.set_participation(state, receiver_id, params.get("participation"))
    raise BusinessFailure("BUSINESS-001", f"unsupported player state method {method_id}")


def plan_relation_method(state: MatchState, method_id: str, receiver_id: str,
                         params: Mapping[str, Any], *, receiver_kind: str | None) -> MatchState:
    if not state.relation_actions:
        raise BusinessFailure("BUSINESS-001", "归属与控制方法需要 relation-actions/1")
    if state.lifecycle not in ("active", "running"):
        raise BusinessFailure("BUSINESS-001", "归属与控制只能在活跃对局修改")
    if receiver_kind not in ("region", "material"):
        raise BusinessFailure("BUSINESS-001", "归属与控制需要区域或物料实例接收者")
    target = (receiver_kind, receiver_id)
    if params.get("target") != {"kind": receiver_kind, "instanceId": receiver_id}:
        raise BusinessFailure("BUSINESS-001", "target 必须等于本次调用的实际接收者")
    if method_id == "O.OWNER":
        if "owner" not in params:
            raise BusinessFailure("BUSINESS-001", "O.OWNER 缺少 owner，解除时请明确传 null")
        return match_domain.set_owner(state, target, params["owner"])
    if method_id == "O.CONTROL":
        controllers = params.get("controllers")
        if not isinstance(controllers, (list, tuple)):
            raise BusinessFailure("BUSINESS-001", "O.CONTROL 的 controllers 必须是玩家数组")
        return match_domain.set_controllers(state, target, controllers)
    raise BusinessFailure("BUSINESS-001", f"unsupported relation method {method_id}")


def plan_registration_method(state: MatchState, method_id: str, receiver_id: str,
                             params: Mapping[str, Any], *,
                             card_index: Mapping[str, Any] | None = None,
                             material_index: Mapping[str, Any] | None = None) -> MatchState:
    if not state.registration_enabled:
        raise BusinessFailure("BUSINESS-001", "运行登记需要 0.2.11/0.2.11 规则")
    if receiver_id != "$match" or state.lifecycle not in ("active", "running"):
        raise BusinessFailure("BUSINESS-001", "运行登记需要接收调用的活跃对局 $match")
    definition = params.get("definitionId")
    if not isinstance(definition, str) or not definition.strip():
        raise BusinessFailure("BUSINESS-001", f"{method_id} 需要定义 ID")
    if method_id == "M.CREATE_Z":
        capacities = params.get("capacities")
        if not isinstance(capacities, Mapping):
            raise BusinessFailure("BUSINESS-001", "M.CREATE_Z 的 capacities 必须是容量映射")
        return registration.create_runtime_region(state, definition, capacities)
    if method_id != "M.CREATE_T":
        raise BusinessFailure("BUSINESS-001", f"unsupported registration method {method_id}")
    region = params.get("regionId")
    if "regionId" not in params or (region is not None and not isinstance(region, str)):
        raise BusinessFailure("BUSINESS-001", "M.CREATE_T 的 regionId 须为本局区域 ID 或 null")
    cards = (card_index or {}).get("definitions") or {}
    if definition in cards:
        from rules_v1.runtime.init import registered_card_defaults

        values, form = registered_card_defaults(card_index, definition, state.match_id, material_index)
        return registration.create_runtime_material(
            state, definition, "card", region, card_values=values, card_form=form)
    definitions = (material_index or {}).get("definitions") or {}
    kind = (definitions.get(definition) or {}).get("kind")
    if kind not in NON_CARD_MATERIAL_KINDS:
        raise BusinessFailure("BUSINESS-001", f"物料定义 {definition!r} 未声明")
    return registration.create_runtime_material(state, definition, kind, region)


def _compiled_material_type(index: Mapping[str, Any] | None, member: str) -> str | None:
    if not isinstance(index, Mapping):
        return None
    instance = (index.get("instances") or {}).get(member)
    definition = (index.get("definitions") or {}).get(instance)
    return definition.get("kind") if isinstance(definition, Mapping) else None


def _insert(state: MatchState, region: str, params: Mapping[str, Any],
            card_index: Mapping[str, Any] | None,
            material_index: Mapping[str, Any] | None) -> MatchState:
    member = params.get("member")
    if not isinstance(member, str) or not member:
        raise BusinessFailure("BUSINESS-001", "Z.INSERT needs a material instance")
    placement = state.placements.get(member)
    live_kind = state.member_kinds.get(member)
    card = live_kind == "card" or member in ((card_index or {}).get("instances") or {})
    material = live_kind or _compiled_material_type(material_index, member)
    if placement is None and not card and material not in NON_CARD_MATERIAL_KINDS:
        raise BusinessFailure("BUSINESS-001", f"unknown material instance {member!r}")
    facing = _require_facing(params)
    if card and not wiring.is_card_facing(facing):
        raise BusinessFailure("BUSINESS-001", f"invalid card facing {facing!r}")
    return match_domain.insert_unplaced(state, member, region, facing=facing)


def _shuffle(state: MatchState, region: str, params: Mapping[str, Any],
             candidate_rng: Any) -> MatchState:
    members = _require_batch_members(state, region, params)
    if params.get("permutation") not in (None, (), []):
        raise BusinessFailure("BUSINESS-001", "Z.SHUFFLE permutation is generated by the match RNG")
    if candidate_rng is None:
        raise BusinessFailure("BUSINESS-001", "Z.SHUFFLE needs a capturable match RNG")
    selected = set(members)
    if len(selected) != len(members):
        raise BusinessFailure("BUSINESS-001", "Z.SHUFFLE 成员不能重复")
    permutation = list(members)
    candidate_rng.shuffle(permutation)
    shuffled = iter(permutation)
    current = state.region(region)
    order = [next(shuffled) if item in selected else item for item in current.members]
    return state.with_region(region_domain.reorder(current, order))


def _space_ref(state: MatchState, params: Mapping[str, Any],
               index: Mapping[str, Any] | None) -> LocationRef | None:
    if "spaceRef" not in params:
        raise BusinessFailure("BUSINESS-001", "Z.SPATIAL 缺少 spaceRef，清除请明确传 null")
    value = params["spaceRef"]
    if value is None:
        return None
    if isinstance(value, LocationRef):
        map_ref = value.mapRef
        if map_ref.matchId != state.match_id or map_ref.kind != "map":
            raise BusinessFailure("RUNTIME-003", "space map belongs to another match or is not a map")
        map_id, location_id = map_ref.instanceId, value.locationId
    elif isinstance(value, Mapping) and set(value) == {"mapId", "locationId"}:
        map_id, location_id = value["mapId"], value["locationId"]
    else:
        raise BusinessFailure("BUSINESS-001", "spaceRef needs a declared map and location or null")
    if not isinstance(map_id, str) or not isinstance(location_id, str):
        raise BusinessFailure("BUSINESS-001", "spaceRef needs mapId and locationId")
    definitions = (index or {}).get("definitions") or {}
    instances = (index or {}).get("instances") or {}
    definition = definitions.get(state.material_instances.get(map_id) or instances.get(map_id)) or {}
    locations = (definition.get("map") or {}).get("locations") or ()
    if definition.get("kind") != "map" or location_id not in locations:
        raise BusinessFailure("BUSINESS-001", f"unknown map location {map_id}/{location_id}")
    return LocationRef(ObjectRef(state.match_id, "map", map_id), location_id)


def _plan_quantity_transfer(state: MatchState, method_id: str, region: str,
                            params: Mapping[str, Any],
                            card_index: Mapping[str, Any] | None,
                            material_index: Mapping[str, Any] | None) -> MatchState:
    target = _require_target_region(state, params)
    definitions = (material_index or {}).get("definitions") or {}
    if method_id == "Z.QUANTITY":
        kind, field, quantity = "balance", "resource", "quantity"
        identifier = params.get(field)
        declared = isinstance(identifier, str) and (
            (definitions.get(identifier) or {}).get("kind") == "resource")
    else:
        kind, field, quantity = "stock", "definition", "count"
        identifier = params.get(field)
        cards = (card_index or {}).get("definitions") or {}
        declared = isinstance(identifier, str) and (identifier in definitions or identifier in cards)
    if not declared:
        raise BusinessFailure("BUSINESS-001", f"{method_id} {field} 必须是已声明的定义 ID")
    return region_domain.transfer_quantity(
        state, state.region(region), state.region(target), kind, identifier, params.get(quantity))


def plan_region_method(state: MatchState, method_id: str,
                       receiver_id: str, params: Mapping[str, Any], *,
                       card_index: Mapping[str, Any] | None = None,
                       material_index: Mapping[str, Any] | None = None,
                       candidate_rng: Any = None) -> MatchState:
    """在**显式候选 state** 上规划一次区域方法，返回**新的候选 state**。

    - **不读任何运行态**（不碰 `self.state`、不碰 revision/flow/input/receipt/random/index）；
    - **不提交**：调用方拿返回的候选去 `_commit`；
    - 前提（成员/所属/容量/类型）全部以传入的 `state` 为准，
      所以**同段内先 TRANSFER 再把结果传给 FACE** 能看到前一步的结果；
    - 未知方法**明确拒绝**（其他方法仍走原 handler，能力不缩减）。
    """
    if method_id not in SUPPORTED_METHODS:
        raise BusinessFailure(
            "BUSINESS-001",
            f"method {method_id} is not planned here; it keeps its own handler")

    region = _require_region(state, receiver_id)
    given = params if isinstance(params, Mapping) else {}

    if method_id == "Z.REMOVE":
        if not state.region_removal_enabled or state.lifecycle not in ("active", "running"):
            raise BusinessFailure("BUSINESS-001", "移除区域需要活跃对局及 region-removal/1")
        if dict(given) != {"disposition": "empty"}:
            raise BusinessFailure("BUSINESS-001", "Z.REMOVE 只接收 disposition=empty")
        return registration.remove_empty_region(state, region, card_index)

    if method_id in ("Z.QUANTITY", "Z.STOCK"):
        return _plan_quantity_transfer(state, method_id, region, given, card_index, material_index)

    if method_id == "Z.INSERT":
        return _insert(state, region, given, card_index, material_index)

    if method_id == "Z.SHUFFLE":
        return _shuffle(state, region, given, candidate_rng)

    if method_id == "Z.SPATIAL":
        reference = _space_ref(state, given, material_index)
        if reference == state.region(region).space_ref:
            return state
        return match_domain.set_region_space(state, region, reference)

    if method_id == "Z.TRANSFER":
        members = _require_members(state, given)
        target_region = _require_target_region(state, given)
        return match_domain.transfer_members(state, region, target_region, members)

    if method_id == "Z.FACE":
        # 与 `_method_face` 同一套检查：**不补默认朝向**。
        member = given.get("member")
        if not isinstance(member, str) or member not in state.placements:
            raise BusinessFailure("BUSINESS-001",
                                  f"unknown member reference {member!r}")
        if member not in state.regions[region].members:
            raise BusinessFailure(
                "BUSINESS-001",
                f"member {member} is not in receiver region {region}")
        facing = given.get("facing")
        if not isinstance(facing, str) or not facing:
            raise BusinessFailure("BUSINESS-001", "face needs a facing value")
        return match_domain.flip_batch(state, region, (member,), facing)

    if method_id == "Z.ORDER":
        # R185-78①：**无随机区域重排**。只推进该区域 order_version。
        order = _require_order(state, region, given)
        new_region = region_domain.reorder(state.regions[region], order)
        return replace(state, regions={**state.regions, region: new_region})

    if method_id == "Z.EXCHANGE":
        # R186-79①：**双向区域交换**。直接调 domain，不拆成两次 TRANSFER。
        peer = _require_peer_region(state, region, given)
        members = _require_side_members(state, region, "members", given)
        peer_members = _require_side_members(state, peer, "peerMembers", given)
        return match_domain.exchange(state, region, peer, members, peer_members)

    if method_id == "Z.FLIP_BATCH":
        # R187-80①：**批量翻面**。成员只认此次显式名单，朝向沿用作者给的字符串。
        members = _require_batch_members(state, region, given)
        facing = _require_facing(given)
        return match_domain.flip_batch(state, region, members, facing)

    # Z.ADJUST
    kind = given.get("kind")
    key = given.get("key")
    delta = given.get("delta")
    if kind not in ("balance", "stock"):
        raise BusinessFailure("BUSINESS-001", f"unsupported kind {kind!r}")
    if not isinstance(key, str) or not key:
        raise BusinessFailure("BUSINESS-001", "adjust needs a non-empty key")
    if not isinstance(delta, int) or isinstance(delta, bool):
        raise BusinessFailure("BUSINESS-001", "adjust delta must be an integer")
    state_region = state.regions[region]
    new_region = region_domain.adjust_quantity(state_region, str(kind), key, delta,
                                               attachments=state.attachments)
    return replace(state, regions={**state.regions, region: new_region})
