"""四种程序表示与 S07 视图/布局的 Python 类型（P1）。

与 packages/project-model/src/rules-v1/types.ts 及冻结 schema 对齐；只读数据类，
用于类型化程序表示，运行时输入输出形状由 schema 校验。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .identity import DefinitionRef, ObjectRef


@dataclass(frozen=True)
class Definition:
    kind: str
    id: str
    name: str | None = None
    fields: tuple[Any, ...] = field(default_factory=tuple)
    body: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Asset:
    assetId: str
    mediaType: str
    contentDigest: str
    packagePath: str


@dataclass(frozen=True)
class Element:
    id: str
    kind: str
    x: float
    y: float
    width: float
    height: float
    zIndex: int
    binding: Mapping[str, Any] | None = None
    style: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class Presentation:
    canvas: Mapping[str, Any]
    elements: tuple[Element, ...] = field(default_factory=tuple)
    actorVisibility: tuple[Any, ...] = field(default_factory=tuple)
    objectBindings: tuple[Any, ...] = field(default_factory=tuple)
    resultBindings: tuple[Any, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class AuthorPackage:
    schemaVersion: str
    semanticVersion: str
    packageId: str
    revision: int
    metadata: Mapping[str, Any] | None = None
    definitions: tuple[Definition, ...] = field(default_factory=tuple)
    flows: tuple[Any, ...] = field(default_factory=tuple)
    events: tuple[Any, ...] = field(default_factory=tuple)
    invocations: tuple[Any, ...] = field(default_factory=tuple)
    queries: tuple[Any, ...] = field(default_factory=tuple)
    patterns: tuple[Any, ...] = field(default_factory=tuple)
    assets: tuple[Asset, ...] = field(default_factory=tuple)
    presentation: Presentation | None = None
    initialSetup: Mapping[str, Any] | None = None
    resultViews: tuple[Any, ...] = field(default_factory=tuple)
    #: **87 / 0.2.11**：一次自动派生链连续处理的**最大完整事项尝试数**。
    #: 作者**可省略**（省略时编译补 `1000`）；compiled 侧是**必填**。
    #: 与已有的 `CompiledPackage.budgets`（编译预算表）不是一回事。
    autoChainStepLimit: int | None = None
    actionExpansion: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class CompiledPackage:
    schemaVersion: str
    semanticVersion: str
    packageId: str
    authorDigest: str
    compilerVersion: str
    capabilityProfile: Mapping[str, Any] | None = None
    definitionIndex: Mapping[str, Any] | None = None
    #: **87 / 0.2.11**：编译后的有效步数上限（缺省已被补成 1000）。
    #: 0.2.11 的 compiled schema 把它列为 **required**。
    autoChainStepLimit: int | None = None
    methodBindings: tuple[Any, ...] = field(default_factory=tuple)
    flowIndex: Mapping[str, Any] | None = None
    eventIndex: Mapping[str, Any] | None = None
    readPlans: tuple[Any, ...] = field(default_factory=tuple)
    budgets: Mapping[str, Any] | None = None
    sourceMap: Mapping[str, Any] | None = None
    # EC-04-R1 候选字段：可执行的判定图随产物返回，运行端从这里取图求值，
    # 不使用任何私有全局计数（计数无法用于运行）。
    expressions: tuple[Any, ...] = field(default_factory=tuple)
    # **R223/89**：卡牌属性声明与开局实例（0.2.5 才有内容）。
    # 形状见 `0.2.5/compiled-package.schema.json` 的 `cardIndex`：
    # `{"definitions": {defId: {field: {type, default}}},
    #   "instances":   {cardId: {definitionId, initialValues}}}`。
    cardIndex: Mapping[str, Any] | None = None
    # **89 / 0.2.9**：非卡物料的定义与开局实例索引（牌仍走 `cardIndex`）。
    # `{"definitions": {定义ID: {"kind": <materialKind>, "map": {"locations": [...],
    # "isRing": false}}}, "instances": {实例ID: 定义ID}}`。
    # 运行端用它把作者写的稳定地址（如 `{mapId: "boardA", locationId: "port"}`）
    # 解析成本局实例；编译器用它核位置与物料引用的目标存在性。
    materialIndex: Mapping[str, Any] | None = None
    actionExpansionIndex: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class MatchSnapshot:
    matchId: str
    packageRef: Mapping[str, Any]
    semanticVersion: str
    revision: int
    lifecycle: str
    players: tuple[Any, ...] = field(default_factory=tuple)
    objects: tuple[Any, ...] = field(default_factory=tuple)
    regions: tuple[Any, ...] = field(default_factory=tuple)
    flows: tuple[Any, ...] = field(default_factory=tuple)
    capabilities: tuple[Any, ...] = field(default_factory=tuple)
    scheduler: Mapping[str, Any] | None = None
    rngState: Mapping[str, Any] | None = None
    receiptIndex: tuple[Any, ...] = field(default_factory=tuple)
    termination: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class RuntimeRecord:
    id: str
    matchId: str
    revision: int
    kind: str
    source: Mapping[str, Any] | None = None
    occurrenceId: str | None = None
    segmentId: str | None = None
    payload: Mapping[str, Any] | None = None
    disclosure: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class PlayerView:
    matchId: str
    observerRef: ObjectRef
    revision: int
    viewGeneration: int
    phase: str | None = None
    visibleObjects: tuple[Any, ...] = field(default_factory=tuple)
    visibleRegions: tuple[Any, ...] = field(default_factory=tuple)
    availableInvocations: tuple[Any, ...] = field(default_factory=tuple)
    publicReceipts: tuple[Any, ...] = field(default_factory=tuple)
    visibleRecords: tuple[Any, ...] = field(default_factory=tuple)
    result: Mapping[str, Any] | None = None


__all__ = [
    "Definition", "Asset", "Element", "Presentation",
    "AuthorPackage", "CompiledPackage", "MatchSnapshot",
    "RuntimeRecord", "PlayerView",
]


def _is_legacy_artifact(version: str) -> bool:
    try:
        major, minor = (int(part) for part in str(version).split(".")[:2])
    except (ValueError, TypeError):
        return True
    return (major, minor) < (0, 2)


def export_compiled(compiled: CompiledPackage) -> dict[str, Any]:
    """按**版本**导出产物：0.2.0 保留真实图，旧版沿既有字段集合。

    内部数据类不等于外部 JSON：旧契约冻结 schema 不接受 `expressions`，
    因此这里显式按版本裁剪，而不是让序列化结果多出字段。
    """
    payload: dict[str, Any] = {
        "schemaVersion": compiled.schemaVersion,
        "semanticVersion": compiled.semanticVersion,
        "packageId": compiled.packageId,
        "authorDigest": compiled.authorDigest,
        "compilerVersion": compiled.compilerVersion,
        "capabilityProfile": dict(compiled.capabilityProfile or {}),
        "definitionIndex": dict(compiled.definitionIndex or {}),
        "methodBindings": list(compiled.methodBindings),
        "flowIndex": dict(compiled.flowIndex or {}),
        "eventIndex": dict(compiled.eventIndex or {}),
        "readPlans": list(compiled.readPlans),
        "budgets": dict(compiled.budgets or {}),
        "sourceMap": dict(compiled.sourceMap or {}),
    }
    # **87 / 0.2.11**：编译后的有效步数上限。0.2.11 的 compiled schema
    # 把它列为 **required**，所以只有这个版本输出它；旧版本的冻结字节不变。
    if compiled.schemaVersion == "0.2.12":
        payload["actionExpansionIndex"] = compiled.actionExpansionIndex
    if compiled.schemaVersion in ("0.2.11", "0.2.12"):
        # **C283 / QA-EC87-BUDGET01**：导出器**不负责修补**预算。
        # 原来这里有一句 `else 1000`，等于在导出阶段又补了一次缺省 ——
        # 那会让"编译根本没产出有效值"的产物**看起来是合法的 1000**。
        # 现在：有效值原样导出；没有有效值就是 `null`（让问题暴露，不被掩盖）。
        limit = compiled.autoChainStepLimit
        payload["autoChainStepLimit"] = (
            int(limit) if isinstance(limit, int) and not isinstance(limit, bool)
            else None)
    if not _is_legacy_artifact(compiled.schemaVersion):
        payload["expressions"] = list(compiled.expressions)
    # **R223**：只有 0.2.5 才带 `cardIndex`（旧产物一个字节都不变）
    # **R275 / C 250**：「**导出缺卡牌索引**」—— 原来只判 `== "0.2.5"`，
    # 于是 **0.2.6 的产物把 `cardIndex` 整个丢了**。0.2.6 继承 0.2.5 的
    # 卡牌承载能力，必须一并导出。
    # **87**：0.2.11 的 compiled schema 同样带 `cardIndex` ——
    # 不纳入就会**静默丢字段**（C 在 0.2.6 上已经报过同一个 bug）。
    if (compiled.schemaVersion in ("0.2.5", "0.2.6", "0.2.9", "0.2.11", "0.2.12")
            and compiled.cardIndex is not None):
        payload["cardIndex"] = {
            "definitions": {
                # **R285 / C 252 工单第 2 条**：「沿既有 0.2.6 schema 和 250 的产物例子
                # 验导出的 high（**包括不出现 `deriveJson`**）」——
                # 产物内部用 `deriveJson`（不可变、可哈希）承载节点图，
                # **导出对外只给 `derive` 对象**，不再露出 `deriveJson`。
                str(def_id): {
                    str(name): {k: v for k, v in dict(decl).items()
                                if k != "deriveJson"}
                    for name, decl in dict(fields).items()}
                for def_id, fields in dict(
                    compiled.cardIndex.get("definitions") or {}).items()
            },
            "instances": {
                str(card_id): {
                    "definitionId": str(one.get("definitionId", "")),
                    "initialValues": dict(one.get("initialValues") or {}),
                }
                for card_id, one in dict(
                    compiled.cardIndex.get("instances") or {}).items()
            },
        }
    # **89 / 0.2.9**：物料实例索引。牌仍在 `cardIndex`，两者并存；
    # 运行端靠它把作者写的稳定地址解析成本局实例。
    if (compiled.schemaVersion in ("0.2.9", "0.2.11", "0.2.12")
            and compiled.materialIndex is not None):
        payload["materialIndex"] = {
            "definitions": {
                str(definition_id): dict(one)
                for definition_id, one in dict(
                    compiled.materialIndex.get("definitions") or {}).items()
            },
            "instances": {
                str(instance_id): str(definition_id)
                for instance_id, definition_id in dict(
                    compiled.materialIndex.get("instances") or {}).items()
            },
        }
    return payload
