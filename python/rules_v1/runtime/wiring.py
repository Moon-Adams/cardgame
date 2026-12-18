"""方法可执行能力登记：单一事实来源（跑完即删）。

问题（round35 QA-EC06-03）：方法目录有 14 个 `Z.*`，运行端只接了 7 个。
编译器只校验「方法在目录里」，于是 `Z.SHUFFLE` 能编译出**无诊断产物**，
但运行时必然 `not wired` —— 产物说"可执行"，实际跑不了。

REVIEW 要求：「可执行能力登记需与分派目录一致，未接入可达方法在启动前诊断。
拒绝范围应限于可达调用，不阻止保存不完整草稿或列出完整目录。」

因此：登记表是唯一来源，`_method_handlers` 与编译期诊断都读它。
"""
from __future__ import annotations

from typing import Any, Mapping

# ---------------------------------------------------------------------------
# 段内产生参数（round41 R41-02⑤ 的**唯一来源**）
# ---------------------------------------------------------------------------
# 有些方法的参数**由执行段自己生成**，作者不该填：
#   - `Z.SHUFFLE` 的 `permutation`：作者只选 `members`，排列由本局随机源产生；
#   - `T.ROLL` 的 `rng`：作者给权重，随机值由随机源产生。
#
# 依据是冻结目录的前置条件 `rng_candidate`（可信随机候选由本段产生），
# 但目录没有表达「哪条前置对应哪个参数」，所以这张表由 B 声明。
#
# **这张表是唯一的。** 前端与编译期都从这里读：页面经 `/api/method-catalog`
# 取，编译期直接 import。早先前端和 Python 各写一份，两处一旦不同步，
# 作者会在表单里被要求填一个运行端不会采信的值——正是 round41 第⑤条的问题。
SEGMENT_PRODUCED: dict[str, frozenset[str]] = {
    "Z.SHUFFLE": frozenset({"permutation"}),
    "T.ROLL": frozenset({"rng"}),
}


def segment_produced(method_id: str) -> frozenset[str]:
    """该方法哪些参数由执行段产生（作者不填）。"""
    return SEGMENT_PRODUCED.get(method_id, frozenset())


def author_parameters(method: dict) -> list[dict]:
    """方法目录项里**由作者提供**的参数。"""
    produced = segment_produced(str(method.get("methodId", "")))
    return [item for item in (method.get("parameters") or [])
            if item.get("name") not in produced]


PLAYER_STATE_METHODS = frozenset({"M.SEAT", "P.PARTICIPATE"})
RELATION_METHODS = frozenset({"O.OWNER", "O.CONTROL"})
REGISTRATION_METHODS = frozenset({"M.CREATE_Z", "M.CREATE_T"})


FLOW_RESULT_METHODS = frozenset({"F.ENTER", "F.TRANSITION", "F.START_CHILD", "F.FINISH"})
OPENING_METHODS = (PLAYER_STATE_METHODS | RELATION_METHODS | FLOW_RESULT_METHODS
                   | REGISTRATION_METHODS | {"Z.QUANTITY", "Z.STOCK", "Z.REMOVE"})


def executable_methods(schema_version):
    if schema_version == "0.2.12":
        return EXECUTABLE_METHODS
    methods = EXECUTABLE_METHODS - {"T.RECYCLE", "H.TIMER", "H.REGISTER", "T.MOVE", "T.PLACE", "T.RELOCATE", "T.MAP_FIELD", "F.STEP", "T.ROLL", "T.SET_FACE", "H.GRANT", "T.MARKER_COUNT", "T.MARKER_REMOVE", "T.REATTACH", "T.DESTROY"}
    return methods if schema_version == "0.2.11" else methods - OPENING_METHODS


# 已验证可执行的方法 → 处理器名（在 MatchRuntime 上）。
# 加方法：先写处理器与 domain，再在这里登记；否则编译期就会拒绝可达调用。
EXECUTABLE_METHODS: frozenset[str] = frozenset({
    "Z.TRANSFER",
    "Z.FLIP_BATCH",
    "Z.ORDER",
    "Z.ADJUST",
    "Z.QUANTITY",
    "Z.STOCK",
    "Z.SPATIAL",
    "Z.INSERT",
    "Z.EXCHANGE",
    "Z.FACE",
    # Z.SHUFFLE：round37 曾因缺 `rng_candidate` 收口为 partial；现已按冻结目录
    # 补齐——排列来自本局随机源（`getstate`/`setstate` 可捕获），
    # 区域顺序、revision、随机游标与抽取记录**同段提交**，段内失败一并回滚。
    "Z.SHUFFLE",
    # R266-90：`T.CARD_FLIP` 按**卡牌实例**接收者翻单张牌，委托同一 `flip_batch`
    # 原语（`region_method_plan.plan_card_flip`）。未接入前编译期会报 COMPILE-003。
    "T.CARD_FLIP",
    # R267-2：`T.FORM` 切形态并写入该转换声明的字段（`plan_card_form`），
    # 只改目标实例的 `cardForms` 与 `cardValues`。
    "T.FORM",
    # R271-1：`H.WRITE` 的 `receiverType` 是 `match+player+material+region+flow`，
    # 运行端目前只接**卡牌实例**这一种宿主（`plan_card_write`）。其它宿主由
    # 编译期按接收者上下文拒绝（COMPILE-003），不在这里假装已接。
    "H.WRITE",
    # **298**：末尾结束控制。处理器 `_method_match_end` 调
    # `host_end.finish_match`（domain 早已存在），接收者固定为契约里的
    # `{kind:"match", instanceId:"$match"}`；别的接收者由处理器显式拒绝，
    # 不在编译期假装接得上。
    "M.END",
    *PLAYER_STATE_METHODS,
    *RELATION_METHODS,
    *FLOW_RESULT_METHODS,
    *REGISTRATION_METHODS,
    "T.RECYCLE", "H.TIMER", "H.REGISTER", "T.MOVE", "T.PLACE", "T.RELOCATE", "T.MAP_FIELD", "F.STEP", "T.ROLL", "T.SET_FACE", "H.GRANT", "T.MARKER_COUNT", "T.MARKER_REMOVE", "T.REATTACH", "T.DESTROY",
    "Z.REMOVE",
})


#: `T.CARD_FLIP` 允许的显式面（R267-1：编译与 `plan_card_flip` **共用这一处**，
#: 不接受目录里物件定义的其他面；`sideways` 之类一律拒绝）。
#: 段层可执行的**卡牌实例**方法（R267-3）：接收者是 `initialSetup.cards` 里的牌实例，
#: 与区域方法同一道门、同一分派。
CARD_INSTANCE_METHODS: frozenset[str] = frozenset(
    {"T.CARD_FLIP", "T.FORM", "H.WRITE"})

CARD_FACINGS: tuple[str, ...] = ("face_up", "face_down")


def is_card_facing(value: object) -> bool:
    """是否为允许的牌面值（非字符串、空串、未列入者一律否）。"""
    return isinstance(value, str) and value in CARD_FACINGS



def declared_parameters(binding: Mapping[str, Any]) -> dict[str, Any]:
    """把调用的固定参数绑定摊平成字典（**全项目唯一实现**）。

    **R269-1**：已发布样例的 `parameters` 是**对象**（`{"facing": "face_down"}`），
    历史写法是**对象数组**。两种都要读；数组**按原顺序**覆盖合并
    （后者覆盖前者，保持历史语义）。

    注意：对对象直接 `for entry in parameters` 迭代到的是**键**，不是值——
    这正是之前对象形式被读成空字典的原因。
    """
    declared: dict[str, Any] = {}
    parameters = binding.get("parameters") if isinstance(binding, Mapping) else None
    if isinstance(parameters, Mapping):
        declared.update(dict(parameters))
    elif isinstance(parameters, (list, tuple)):
        for entry in parameters:
            if isinstance(entry, Mapping):
                declared.update(dict(entry))
    return declared

def is_executable(method_id: str) -> bool:
    """该方法是否有运行端处理器。"""
    return method_id in EXECUTABLE_METHODS


def unwired_methods(catalog_ids) -> tuple[str, ...]:
    """目录里有、但运行端接不了的 `Z.*` 方法（诊断用，按字典序）。"""
    return tuple(sorted(mid for mid in catalog_ids
                        if mid.startswith("Z.") and mid not in EXECUTABLE_METHODS))


__all__ = ["CARD_FACINGS", "CARD_INSTANCE_METHODS", "EXECUTABLE_METHODS", "PLAYER_STATE_METHODS",
           "RELATION_METHODS", "REGISTRATION_METHODS", "declared_parameters",
           "is_card_facing", "is_executable", "unwired_methods"]
