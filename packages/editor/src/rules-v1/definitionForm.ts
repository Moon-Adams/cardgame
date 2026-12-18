/**
 * EC-NEXT-09 09-1：卡牌与区域定义的**创建**适配。
 *
 * 最小创建入口：`material`、`region`、`real_state`、`player` 四种 kind。
 * **不**扩成通用对象表单框架；属性类型/默认值、重命名/删除的引用维护后续按需补。
 *
 * 沿既有形状（见 `multiDemo.multiRegionCapacityDemoPackage`）：
 * - `material`：`{ kind: "material", id }`——**不伪造业务属性**；
 * - `region`：`{ kind: "region", id, fields: ["members"],
 *   body: { capacities: { members } } }`。
 *
 * 数量口径沿用既有容量规则：**非负安全整数**。非法输入保持原文档不变；
 * id 冲突**交给 `AuthorSession` 既有检查**拒绝，本模块不新增 ID 规则。
 */
import type { AuthorPackage, Definition } from "@cardgame/project-model/rules-v1";
// **值导入必须直连 `session.ts`**：project-model 总入口会连带 Node 依赖，
// 页面静态模块一旦引入就整段加载失败（QA-EC08-FILE01）。`pageState.ts` 同此边界。
import { AuthorSession } from "../../../project-model/src/rules-v1/session.ts";
// 0.2.9：物料类别与地图地点的合法取值与表单校验共用一处，避免两处各写一份。
import { MATERIAL_KINDS } from "./materialForm.ts";

/**
 * 本片支持的创建目标。
 *
 * `material` 承载「卡牌」这类可摆放成员（规则书：卡牌属物料，`DefinitionKind=material`；
 * `material` 是 `ObjectKind`）。页面文案写「物料（本片用于卡牌摆放）」，
 * **不声称完整卡牌模型**——完整卡牌属性与专属能力是后续作者功能。
 */
export const CREATABLE_KINDS = ["material", "region", "real_state", "player"] as const;
/** 22-2：可以追加声明字段的两类来源（`fields` 是字符串名称数组）。 */
export const FIELD_TARGET_KINDS = ["real_state", "player"] as const;
export type CreatableKind = (typeof CREATABLE_KINDS)[number];

export interface DefinitionDiagnostic {
  where: string;
  message: string;
}

/** 已有定义的可选目标（给页面下拉用，按 kind 过滤）。 */
export interface DefinitionTargets {
  cards: string[];
  regions: Array<{ id: string; capacity: number | null }>;
  /** 已用过的全部 id，用于提前提示冲突（最终仍由 AuthorSession 拒绝）。 */
  usedIds: string[];
}

export type AddDefinitionResult =
  | { definition: Definition; diagnostics: [] }
  | { definition: null; diagnostics: DefinitionDiagnostic[] };

function definitionsOf(document: AuthorPackage): Definition[] {
  const list = (document as { definitions?: unknown }).definitions;
  return Array.isArray(list) ? (list as Definition[]) : [];
}

/** 读该区域声明的成员容量；缺失或非法返回 `null`。 */
export function regionCapacity(definition: Definition): number | null {
  const capacities = (definition.body as { capacities?: unknown } | undefined)
    ?.capacities;
  if (!capacities || typeof capacities !== "object") return null;
  const value = (capacities as { members?: unknown }).members;
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? value
    : null;
}

/**
 * 从当前文档读出可创建/可引用的目标。
 *
 * 只读，不改文档；页面用它渲染已有卡牌与区域及其容量。
 */
export function readDefinitionTargets(document: AuthorPackage): DefinitionTargets {
  const cards: string[] = [];
  const regions: Array<{ id: string; capacity: number | null }> = [];
  const usedIds: string[] = [];
  for (const definition of definitionsOf(document)) {
    const id = String(definition.id ?? "");
    if (!id) continue;
    usedIds.push(id);
    // 22-5 订正：`material` **确实在 DefinitionKind 枚举里**（早前注释写反了）。
    // 这里仍按字符串比较，只是沿用既有读法，不改契约。
    if (definition.kind === "material") cards.push(id);
    if (definition.kind === "region") {
      regions.push({ id, capacity: regionCapacity(definition) });
    }
  }
  return { cards, regions, usedIds };
}

/** 解析作者填写的容量：只接受非负安全整数；空串表示未填。 */
function parseCapacity(raw: string): number | DefinitionDiagnostic {
  const text = String(raw ?? "").trim();
  if (text === "") {
    return { where: "capacity", message: "区域容量不能为空（可以是 0）" };
  }
  // 沿既有 `editRegionMemberCapacity` 的数值口径：trim → Number → 非负安全整数。
  // 不再用"仅数字"正则拒绝 +3 / 3.0 / 1e3 这类等值写法（QA-EC07-01）。
  const value = Number(text);
  if (!Number.isSafeInteger(value) || value < 0) {
    return { where: "capacity",
             message: `容量必须是非负安全整数，收到「${text}」` };
  }
  return value;
}

/** 校验 id：非空、无空白；**不新增 ID 规则**（唯一性交给 AuthorSession）。 */
function parseId(raw: string, field: string): string | DefinitionDiagnostic {
  const text = String(raw ?? "").trim();
  if (text === "") return { where: field, message: "id 不能为空" };
  if (/\s/.test(text)) return { where: field, message: `id 不能含空白：「${text}」` };
  return text;
}

/**
 * 从表单输入构造一条待添加的定义。
 *
 * 只**构造**，不写文档——写入由 `AuthorSession.apply({type:"addDefinition"})` 完成，
 * 这样 id 冲突等检查沿用既有实现，不在此重复。
 */
/**
 * 43-1：**定义改名的纯封装**。
 *
 * 只把"作者输入 → 会话动作"这一步包起来，**不复制任何引用维护逻辑**——
 * `binding.appearance.definitionRef.id`、`invocations`、`initialSetup` 的原子改写
 * 全部由既有 `renameDefinition` 分支完成（40-4 已验通过）。
 *
 * 本函数只做三件事：
 * 1. 校验**新 id 的写法**（复用 `parseId`，与创建同一套规则）；
 * 2. 校验**目标存在**与**新旧相同**（相同视为无需改名，`changed: false`，不是错误）；
 * 3. 调会话动作并把结果**导出成新文档**；失败**返回原文档**且诊断具名。
 *
 * **不改任何冻结契约**；`AuthorSession` 的既有拒绝（例如 id 冲突）原样透出。
 */
export interface RenameDefinitionResult {
  /** 改名后的文档；失败时是**传入的原文档**。 */
  document: AuthorPackage;
  /** 是否真的改了（新旧相同或失败时为 `false`）。 */
  changed: boolean;
  diagnostics: DefinitionDiagnostic[];
}

export function renameDefinitionFromForm(
  document: AuthorPackage,
  input: { fromId: string; toId: string },
): RenameDefinitionResult {
  const unchanged = (diagnostics: DefinitionDiagnostic[]): RenameDefinitionResult => ({
    document, changed: false, diagnostics,
  });
  // R134：**旧身份按原字符串精确匹配，不许 trim**。
  // 原来 `trim()` 会把传进来的 `" matA "` 变成 `"matA"`——等于把**不存在的身份**
  // 悄悄换成了另一个对象，改名就作用到了作者没指定的定义上。
  const fromId = String(input?.fromId ?? "");
  // 新标识才是"作者输入"，它可以被规范化（交给 parseId）
  const toId = String(input?.toId ?? "").trim();
  if (fromId === "") {
    return unchanged([{ where: "fromId", message: "要改名的定义不能为空" }]);
  }
  // **精确收集旧 id，并要求恰好一个**——必须放在 same-id 无操作判断**之前**。
  // 原来用 `find` 只检查"存在性"，随后 session 的 `map` 会把**所有**同 id 定义都改掉；
  // 而"改哪一条"本该是唯一的，重复时必须拒绝。
  const sameId = definitionsOf(document).filter((d) => String(d.id ?? "") === fromId);
  if (sameId.length === 0) {
    return unchanged([{ where: "fromId",
      message: `文档里没有定义 ${fromId}，无法改名（新建请用创建入口）` }]);
  }
  if (sameId.length > 1) {
    return unchanged([{ where: "fromId",
      message: `定义 id 重复 ${sameId.length} 处，无法确定改哪一个：${fromId}（请先修掉重复）` }]);
  }
  // 新旧相同：**不是错误**，只是没有改动。保留原文让作者知道输入生效了。
  if (toId === fromId) {
    return { document, changed: false, diagnostics: [] };
  }
  const idOrDiagnostic = parseId(toId, "toId");
  if (typeof idOrDiagnostic !== "string") {
    return unchanged([idOrDiagnostic]);
  }
  // 提前给出冲突提示（最终仍由 `AuthorSession` 拒绝，不在此改规则）
  const clash = definitionsOf(document).find((d) => String(d.id ?? "") === idOrDiagnostic);
  if (clash) {
    return unchanged([{ where: "toId",
      message: `已存在同 id 的定义（kind=${clash.kind}）：${idOrDiagnostic}` }]);
  }

  try {
    const session = new AuthorSession(document);
    session.apply({ type: "renameDefinition", id: fromId, newId: idOrDiagnostic });
    // `exportDocument()` 给的是 JSON 文本（会话对外形状），解析回对象再返回
    const next = JSON.parse(String(session.exportDocument())) as AuthorPackage;
    return { document: next, changed: true, diagnostics: [] };
  } catch (error) {
    // 会话层的拒绝（当前只有 id 冲突这一类）**原样透出**，不吞成通用文案
    return unchanged([{ where: "toId",
      message: `改名被会话拒绝：${(error as Error).message}` }]);
  }
}

export function addDefinitionFromForm(
  document: AuthorPackage,
  input: {
    id: string;
    kind: string;
    capacity?: string;
    /** 0.2.9：非卡物料的类别（`map`/`pawn`/…）。留空则只建空的 material 定义。 */
    materialKind?: string;
    /** 0.2.9：地图可用地点（仅 `materialKind === "map"` 有意义）。 */
    locations?: readonly string[];
  },
): AddDefinitionResult {
  const kindText = String(input.kind ?? "").trim();
  if (!(CREATABLE_KINDS as readonly string[]).includes(kindText)) {
    return { definition: null, diagnostics: [
      { where: "kind", message:
        `本片只支持创建 ${CREATABLE_KINDS.join(" / ")}，收到「${kindText}」` },
    ] };
  }

  const idOrDiagnostic = parseId(input.id, "id");
  if (typeof idOrDiagnostic !== "string") {
    return { definition: null, diagnostics: [idOrDiagnostic] };
  }
  const id = idOrDiagnostic;

  // 提前给出冲突提示（最终仍由 AuthorSession 拒绝，不在此改规则）
  const existing = definitionsOf(document).find((d) => String(d.id ?? "") === id);
  if (existing) {
    return { definition: null, diagnostics: [
      { where: "id", message: `已存在同 id 的定义（kind=${existing.kind}）：${id}` },
    ] };
  }

  if (kindText === "material") {
    // 「卡牌」在本片用**物料定义**承载（DefinitionKind=material；card 是 ObjectKind）。
    // 0.2.9 起可同时声明物料的**类别**与地图地点；不写则为空 material 定义。
    const kindBody = String(input.materialKind ?? "").trim();
    if (kindBody === "") {
      return { definition: { kind: "material", id } as Definition, diagnostics: [] };
    }
    if (!(MATERIAL_KINDS as readonly string[]).includes(kindBody)) {
      return { definition: null, diagnostics: [
        { where: "materialKind", message:
          `物料类别只支持 ${MATERIAL_KINDS.join(" / ")}，收到「${kindBody}」` },
      ] };
    }
    const body: Record<string, unknown> = { materialKind: kindBody };
    if (kindBody === "map") {
      const locations = (input.locations ?? []).map((one) => one.trim());
      if (locations.length === 0) {
        return { definition: null, diagnostics: [
          { where: "locations", message: "地图定义必须至少声明一个地点 id" },
        ] };
      }
      if (locations.some((one) => one === "")) {
        return { definition: null, diagnostics: [
          { where: "locations", message: "地点 id 必须是非空字符串" },
        ] };
      }
      if (new Set(locations).size !== locations.length) {
        return { definition: null, diagnostics: [
          { where: "locations", message: "地点 id 必须唯一" },
        ] };
      }
      body.map = { locations };
    }
    return {
      definition: { kind: "material", id, body } as unknown as Definition,
      diagnostics: [],
    };
  }

  // 22-1：**状态数据定义**与**玩家定义**——只声明身份与空的字段列表。
  // 它们是作者声明，**不自动创建对局实例、输入轮、参与者名单或流程状态**；
  // 字段目前只是字符串名称，integer 类型由读取节点自己声明。
  if (kindText === "real_state" || kindText === "player") {
    return {
      definition: { kind: kindText, id, fields: [] } as unknown as Definition,
      diagnostics: [],
    };
  }

  // region：容量必填，非负安全整数（**只有 region 消费 capacity**）
  const capacity = parseCapacity(input.capacity ?? "");
  if (typeof capacity !== "number") {
    return { definition: null, diagnostics: [capacity] };
  }
  return {
    definition: {
      kind: "region",
      id,
      fields: ["members"],
      body: { capacities: { members: capacity } },
    } as unknown as Definition,
    diagnostics: [],
  };
}

/** 22-2：可追加声明字段的来源（只列 real_state / player）。 */
export interface FieldTarget {
  id: string;
  kind: string;
  fields: string[];
}

/**
 * 22-2：列出**可以声明字段**的来源。
 *
 * 只读当前文档，**不复制第二份文档**；只列 `real_state` 与 `player`。
 */
export function listFieldDefinitionTargets(document: AuthorPackage): FieldTarget[] {
  const out: FieldTarget[] = [];
  for (const definition of definitionsOf(document)) {
    const id = String(definition.id ?? "");
    const kind = String(definition.kind ?? "");
    if (!id) continue;
    if (!(FIELD_TARGET_KINDS as readonly string[]).includes(kind)) continue;
    const raw = (definition as { fields?: unknown }).fields;
    const fields = Array.isArray(raw)
      ? raw.filter((one): one is string => typeof one === "string")
      : [];
    out.push({ id, kind, fields });
  }
  return out;
}

/**
 * 22-2：给**明确来源**追加一个声明字段。
 *
 * - 来源按已存身份精确查找，必须存在且属于 `real_state`/`player`；
 * - 字段名 trim 后非空；**与已有字符串字段重复则拒绝**；
 * - `fields` 未声明按空数组追加；**已有数组原样保留其所有条目**，仅追加新字符串；
 * - 已有 `fields` 不是数组 → 定位错误，**保持文档**（不覆盖）；
 * - 不做字段改名/删除/类型推断，也不新增字段字符正则。
 */
export function addDeclaredField(
  document: AuthorPackage,
  definitionId: string,
  fieldText: string,
): { document: AuthorPackage; diagnostics: DefinitionDiagnostic[] } {
  // R97-2：`definitionId` 是**已存身份**，原样查找——trim 会让
  // 「选 " counter " 却改了 "counter"」，并提示成功。
  // 新字段名 `fieldText` 才是作者新输入，仍按其自身口径规范化。
  const wanted = String(definitionId ?? "");
  if (wanted === "") {
    return { document, diagnostics: [
      { where: "definitionId", message: "需要明确的目标定义" },
    ] };
  }
  const name = String(fieldText ?? "").trim();
  if (!name) {
    return { document, diagnostics: [
      { where: "field", message: "字段名不能为空" },
    ] };
  }

  // **必须先检查目标存在**：AuthorSession.updateDefinition 对不存在的 id
  // 会"无改动返回"，直接走 patch 会假成功。
  const target = definitionsOf(document).find(
    (one) => String(one.id ?? "") === wanted);
  if (!target) {
    return { document, diagnostics: [
      { where: "definitionId", message: `没有这个定义：${wanted}` },
    ] };
  }
  const kind = String(target.kind ?? "");
  if (!(FIELD_TARGET_KINDS as readonly string[]).includes(kind)) {
    return { document, diagnostics: [
      { where: "definitionId",
        message: `只有 ${FIELD_TARGET_KINDS.join(" / ")} 能声明字段；${wanted} 是 ${kind}` },
    ] };
  }

  const raw = (target as { fields?: unknown }).fields;
  if (raw !== undefined && !Array.isArray(raw)) {
    return { document, diagnostics: [
      { where: "fields", message: `${wanted} 的 fields 不是数组，未做改动` },
    ] };
  }
  // R97-1：**原数组本身**才是写入来源。早前把 `raw.filter(字符串)` 的
  // **显示/查重投影**直接拿去 patch，会把 schema 允许的非字符串条目（如扩展项）
  // 静默丢掉——那是数据丢失，不是"规范化"。
  const current: unknown[] = Array.isArray(raw) ? raw : [];
  // 查重只看字符串条目（非字符串项不参与比较，也不被解释）
  const already = current.some((one) => typeof one === "string" && one === name);
  if (already) {
    return { document, diagnostics: [
      { where: "field", message: `${wanted} 已声明字段 ${name}` },
    ] };
  }

  try {
    const session = new AuthorSession(document);
    // 只补 fields；kind/id/body 及其余字段由 patch 的 Partial 语义保留。
    // **原条目全部保留**，新名追加在末尾。
    session.apply({ type: "updateDefinition", id: wanted,
                    patch: { fields: [...current, name] } });
    return {
      document: JSON.parse(session.exportDocument()) as AuthorPackage,
      diagnostics: [],
    };
  } catch (error) {
    return { document, diagnostics: [
      { where: "definitionId", message: (error as Error).message ?? String(error) },
    ] };
  }
}

/**
 * 把一条新定义加到文档上，**保留查询、流程、事件及其他字段**。
 *
 * 走 `AuthorSession.apply`（既有 patch 与 id 检查），不整包换成样例。
 */
export function createDefinition(
  document: AuthorPackage,
  input: { id: string; kind: string; capacity?: string },
): { document: AuthorPackage; diagnostics: DefinitionDiagnostic[] } {
  const built = addDefinitionFromForm(document, input);
  if (!built.definition) {
    return { document, diagnostics: built.diagnostics };
  }
  try {
    const session = new AuthorSession(document);
    session.apply({ type: "addDefinition", definition: built.definition });
    return {
      document: JSON.parse(session.exportDocument()) as AuthorPackage,
      diagnostics: [],
    };
  } catch (error) {
    return { document, diagnostics: [
      { where: "definition", message: (error as Error).message },
    ] };
  }
}
