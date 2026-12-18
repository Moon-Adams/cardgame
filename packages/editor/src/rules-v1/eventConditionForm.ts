/**
 * 事件条件（后置76）：把一条查询的**普通布尔出口**复制成事件的**内联快照**。
 *
 * 设计要点：
 * - **内联快照**：复制完成后源 query 再改，**不会**偷偷改变事件 —— 要更新得重新复制；
 * - **只替换 `event.condition.graph`**，不改变 `binding`/`control`，也不改源 query；
 * - `is_else` 出口**不能单独复制**（它依赖同图里其他出口），这里具名拒绝；
 * - 本片表单只支持 `basis = "committed_state"`；导入的其他合法 basis 或复杂图
 *   **保留原样**，预览侧明确"未支持"，**不自动降级、不删图**。
 */
import type { FormDiagnostic } from "./conditionForm.ts";
import type { GraphCollection } from "./expressionForm.ts";

/** 一条事件条件的读取结果（`document` 与 `eventDefinitionForm` 一致）。 */
export interface EventConditionRead {
  ok: boolean;
  /** 条件是否已配置（`condition.graph` 存在且是对象）。 */
  configured: boolean;
  /** 事件 id。 */
  eventId: string;
  /** 事件声明的流程。 */
  flowId: string;
  /** 源状态。 */
  sourceState: string;
  /** 末尾目标。 */
  targetState: string;
  /** `condition.graph` 的**深拷贝**（未配置为 null）。 */
  graph: Record<string, unknown> | null;
  /** `condition` 上除 `graph` 外的其他元数据（**只读展示**）。 */
  extraConditionKeys: string[];
  /** 条件的 `basis`（未声明为空串）。 */
  basis: string;
  diagnostics: FormDiagnostic[];
}

/** 复制/清除的结果：成功给新文档，失败**原样回**。 */
export interface EventConditionWrite {
  ok: boolean;
  document: string;
  diagnostics: FormDiagnostic[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function parseDocument(documentText: string): Record<string, unknown> | null {
  try {
    const parsed = JSON.parse(documentText);
    return isRecord(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/** 唯一事件（空/缺失/重名都给具名原因，**不靠 Map 覆盖**）。 */
function uniqueEvent(
  doc: Record<string, unknown>,
  eventId: string,
): { event?: Record<string, unknown>; error?: string } {
  if (eventId === "") return { error: "需要选择事件" };
  const matches = asArray(doc.events).filter(isRecord)
    .filter((one) => one.id === eventId);
  if (matches.length === 0) return { error: `当前文档里没有事件「${eventId}」` };
  if (matches.length > 1) {
    return { error: `事件「${eventId}」在文档里出现 ${matches.length} 次，无法确定用哪一个` };
  }
  return { event: matches[0]! };
}

/** **PLAN 320**：集合的中文名词（诊断与提示都用它，不再写死「查询」）。 */
function collectionLabel(collection: GraphCollection = "queries"): string {
  return collection === "patterns" ? "牌型" : "查询";
}

/**
 * **PLAN 320**：按集合取图条目。
 *
 * `queries` 与 `patterns` 形状相同（`{id, expression}`），只有"取哪个数组"不同。
 * **只在调用方显式指定的集合里找** —— 同名 id 在两个集合里是两张不同的图，
 * 跨集合回退会把"牌型的出口"当成"查询的出口"复制进事件条件。
 */
function collectionEntries(
  doc: Record<string, unknown>,
  collection: GraphCollection = "queries",
): Record<string, unknown>[] {
  const bag = collection === "patterns" ? doc.patterns : doc.queries;
  return asArray(bag).filter(isRecord);
}

/** 唯一查询（或牌型）。 */
function uniqueQuery(
  doc: Record<string, unknown>,
  queryId: string,
  collection: GraphCollection = "queries",
): { query?: Record<string, unknown>; error?: string } {
  const label = collectionLabel(collection);
  if (queryId === "") return { error: `需要选择${label}` };
  const matches = collectionEntries(doc, collection)
    .filter((one) => one.id === queryId);
  if (matches.length === 0) return { error: `当前文档里没有${label}「${queryId}」` };
  if (matches.length > 1) {
    return { error: `${label}「${queryId}」在文档里出现 ${matches.length} 次，无法确定用哪一个` };
  }
  return { query: matches[0]! };
}

/** 表达式根节点（`query.expression`）。 */
function expressionOf(query: Record<string, unknown>): Record<string, unknown> | null {
  return isRecord(query.expression) ? query.expression : null;
}

/**
 * **纯读取**：给出一条事件当前的保存条件。
 *
 * 只读，不修文档；`graph` 是**深拷贝**，调用方改了也不影响原数据。
 */
export function readEventCondition(
  documentText: string,
  eventId: string,
): EventConditionRead {
  const empty: EventConditionRead = {
    ok: false, configured: false, eventId, flowId: "", sourceState: "",
    targetState: "", graph: null, extraConditionKeys: [], basis: "", diagnostics: [],
  };
  const doc = parseDocument(documentText);
  if (doc === null) {
    return { ...empty,
             diagnostics: [{ where: "document", message: "当前文档不是合法 JSON 对象" }] };
  }
  const found = uniqueEvent(doc, eventId);
  if (found.event === undefined) {
    return { ...empty, diagnostics: [{ where: "eventId", message: found.error! }] };
  }
  const event = found.event;
  const binding = isRecord(event.binding) ? event.binding : {};
  const control = isRecord(event.control) ? event.control : {};
  const condition = isRecord(event.condition) ? event.condition : null;
  const graph = condition !== null && isRecord(condition.graph)
    ? (JSON.parse(JSON.stringify(condition.graph)) as Record<string, unknown>)
    : null;
  const extra = condition === null
    ? []
    : Object.keys(condition).filter((key) => key !== "graph").sort();
  return {
    ok: true,
    configured: graph !== null,
    eventId,
    flowId: text(event.flowId),
    sourceState: text(binding.state),
    targetState: text(control.transition),
    graph,
    extraConditionKeys: extra,
    basis: graph === null ? "" : text(graph.basis),
    diagnostics: [],
  };
}

/** 一个可复制的出口。 */
export interface CopyableExit {
  id: string;
  /** **`isElse` 是存储字段**（契约里没有 `kind`）。 */
  isElse: boolean;
  /** 条件节点 id（仅用于展示/定位）。 */
  condition: string;
  flow: string;
  state: string;
  target: string;
}

/**
 * 列出某条查询（或牌型）的出口（供页面选择；`is_else` 也列出但标记不可单独复制）。
 *
 * **PLAN 320**：`collection` 显式指定在哪个集合里找；缺省仍是普通查询。
 */
export function listCopyableExits(
  documentText: string,
  queryId: string,
  collection: GraphCollection = "queries",
): { ok: boolean; exits: CopyableExit[]; diagnostics: FormDiagnostic[] } {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return { ok: false, exits: [],
             diagnostics: [{ where: "document", message: "当前文档不是合法 JSON 对象" }] };
  }
  const found = uniqueQuery(doc, queryId, collection);
  if (found.query === undefined) {
    return { ok: false, exits: [],
             diagnostics: [{ where: "queryId", message: found.error! }] };
  }
  const expression = expressionOf(found.query);
  if (expression === null) {
    return { ok: false, exits: [],
             diagnostics: [{ where: "expression",
               message: `${collectionLabel(collection)}「${queryId}」没有表达式，无法复制出口` }] };
  }
  const exits = asArray(expression.exits).filter(isRecord).map((exit) => ({
    id: text(exit.id),
    isElse: exit.isElse === true,
    condition: text(exit.condition),
    flow: text(exit.flow),
    state: text(exit.state),
    target: text(exit.target),
  }));
  return { ok: true, exits, diagnostics: [] };
}

/**
 * **复制**：把 `queryId` 的 `exitId` 出口所在整份图复制成事件的 `condition.graph`。
 *
 * **PLAN 320**：`collection` 指定源图所在集合（`queries` / `patterns`），缺省仍是
 * 普通查询 —— 牌型的出口也能作为事件条件，但**只在指定集合里找**，不跨集合回退。
 *
 * - 事件的 `flowId`/`binding.state`/`control.transition` 必须与该出口的
 *   `flow`/`state`/`target` **完全一致**（否则条件对不上事件，具名拒绝）；
 * - 出口必须是**普通出口**（`is_else` 不可单独复制）；
 * - 图的根必须是 `bool`，`basis` 必须缺省或为 `committed_state`；
 * - **只保留所选出口**（其余出口不复制 —— 事件条件只判一个出口）；
 * - **复制独立数据**（深拷贝），之后改源 query 不影响事件。
 */
export function applyEventConditionFromQuery(
  documentText: string,
  eventId: string,
  queryId: string,
  exitId: string,
  collection: GraphCollection = "queries",
): EventConditionWrite {
  const fail = (where: string, message: string): EventConditionWrite => ({
    ok: false, document: documentText, diagnostics: [{ where, message }],
  });
  const label = collectionLabel(collection);
  const doc = parseDocument(documentText);
  if (doc === null) return fail("document", "当前文档不是合法 JSON 对象");

  const foundEvent = uniqueEvent(doc, eventId);
  if (foundEvent.event === undefined) return fail("eventId", foundEvent.error!);
  const event = foundEvent.event;

  const foundQuery = uniqueQuery(doc, queryId, collection);
  if (foundQuery.query === undefined) return fail("queryId", foundQuery.error!);
  const query = foundQuery.query;

  const expression = expressionOf(query);
  if (expression === null) {
    return fail("expression", `${label}「${queryId}」没有表达式，无法复制出口`);
  }

  const exitMatches = asArray(expression.exits).filter(isRecord)
    .filter((one) => one.id === exitId);
  if (exitId === "") return fail("exitId", "需要选择出口");
  if (exitMatches.length === 0) {
    return fail("exitId", `${label}「${queryId}」没有出口「${exitId}」`);
  }
  if (exitMatches.length > 1) {
    return fail("exitId",
      `出口「${exitId}」在${label}「${queryId}」里出现 ${exitMatches.length} 次，无法确定用哪一个`);
  }
  const exit = exitMatches[0]!;

  // **else 出口不能单独复制**：它的语义依赖同图里其他出口
  if (exit.isElse === true) {
    return fail("exitId",
      `出口「${exitId}」是 else 出口，它的判断依赖同一张图里的其他出口；`
      + "事件条件只复制单个出口，请选一个普通出口");
  }

  // ---- **条件节点必须真实存在且是 bool**（PLAN 第 1 步）----
  //
  // 真实模型：`ExpressionGraph = {basis, nodes, exits?}`，**没有根 kind/id**；
  // 出口的 `condition` 是一个**节点 id**。所以这里要精确解析到节点，
  // 不能拿"出口 kind"或自造的 compare 节点来顶替。
  const conditionId = text(exit.condition);
  if (conditionId === "") {
    return fail("exitId",
      `出口「${exitId}」没有 condition 节点 id，无法复制`);
  }
  const nodeMatches = asArray(expression.nodes).filter(isRecord)
    .filter((one) => one.id === conditionId);
  if (nodeMatches.length === 0) {
    return fail("exitId",
      `出口「${exitId}」的 condition 节点「${conditionId}」在图的 nodes 里不存在`);
  }
  if (nodeMatches.length > 1) {
    return fail("exitId",
      `出口「${exitId}」的 condition 节点「${conditionId}」在 nodes 里出现 `
      + `${nodeMatches.length} 次，无法确定用哪一个`);
  }
  const conditionNode = nodeMatches[0]!;
  const declaredType = isRecord(conditionNode.type)
    ? text((conditionNode.type as Record<string, unknown>).type) : "";
  if (declaredType !== "bool") {
    return fail("exitId",
      `出口「${exitId}」的 condition 节点「${conditionId}」类型是`
      + `「${declaredType || "未声明"}」，事件条件只接受布尔节点`);
  }

  // **"根是 bool"不用单独判**：存储形状里**没有根节点**（只有 basis/nodes/exits），
  // 出口的 `condition` 必须指向 bool 类型节点 —— 编译器侧 `validate` 已在管这件事。
  // 这里不发明字段、不重复判（R181 实测：曾误要求 `expression.kind`，导致合法图被拒）。
  // **basis 只支持 committed_state**（未声明视为支持）
  const basis = text(expression.basis);
  if (basis !== "" && basis !== "committed_state") {
    return fail("expression",
      `${label}「${queryId}」的条件基准是「${basis}」，本片只支持 committed_state`);
  }

  // **出口的 flow/state/target 必须与事件完全一致**
  const binding = isRecord(event.binding) ? event.binding : {};
  const control = isRecord(event.control) ? event.control : {};
  const eventFlow = text(event.flowId);
  const eventSource = text(binding.state);
  const eventTarget = text(control.transition);
  const mismatches: string[] = [];
  if (text(exit.flow) !== eventFlow) {
    mismatches.push(`流程（出口 ${text(exit.flow) || "空"} / 事件 ${eventFlow || "空"}）`);
  }
  if (text(exit.state) !== eventSource) {
    mismatches.push(`源状态（出口 ${text(exit.state) || "空"} / 事件 ${eventSource || "空"}）`);
  }
  if (text(exit.target) !== eventTarget) {
    mismatches.push(`目标（出口 ${text(exit.target) || "空"} / 事件 ${eventTarget || "空"}）`);
  }
  if (mismatches.length > 0) {
    return fail("exitId",
      `出口「${exitId}」与事件「${eventId}」对不上：${mismatches.join("、")}。`
      + "条件必须描述这个事件自己的流程/源状态/目标");
  }

  // **复制独立数据**：深拷贝整份图，只保留所选出口
  const graph = JSON.parse(JSON.stringify(expression)) as Record<string, unknown>;
  graph.exits = [JSON.parse(JSON.stringify(exit))];
  // 事件条件固定以 committed_state 为基准（源查询未声明时显式写上）
  if (basis === "") graph.basis = "committed_state";

  const next = JSON.parse(JSON.stringify(doc)) as Record<string, unknown>;
  const targetEvent = asArray(next.events).filter(isRecord)
    .find((one) => one.id === eventId)!;
  // **只替换 graph**，condition 的其他元数据保留
  const condition = isRecord(targetEvent.condition)
    ? (targetEvent.condition as Record<string, unknown>)
    : {};
  condition.graph = graph;
  targetEvent.condition = condition;
  return { ok: true, document: JSON.stringify(next, null, 2), diagnostics: [] };
}

/**
 * **显式清除**事件的 `condition.graph`。
 *
 * **保留 `condition` 上的其他元数据**；没有图时视为无变化（成功且文本不变）。
 */
export function clearEventCondition(
  documentText: string,
  eventId: string,
): EventConditionWrite {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return { ok: false, document: documentText,
             diagnostics: [{ where: "document", message: "当前文档不是合法 JSON 对象" }] };
  }
  const found = uniqueEvent(doc, eventId);
  if (found.event === undefined) {
    return { ok: false, document: documentText,
             diagnostics: [{ where: "eventId", message: found.error! }] };
  }
  const next = JSON.parse(JSON.stringify(doc)) as Record<string, unknown>;
  const event = asArray(next.events).filter(isRecord)
    .find((one) => one.id === eventId)!;
  const condition = isRecord(event.condition)
    ? (event.condition as Record<string, unknown>)
    : null;
  if (condition === null || !("graph" in condition)) {
    // **没有图 = 无变化**
    return { ok: true, document: documentText, diagnostics: [] };
  }
  delete condition.graph;
  // **条件上其他元数据保留**；空了就整个去掉，保持文档干净
  if (Object.keys(condition).length === 0) {
    delete event.condition;
  } else {
    event.condition = condition;
  }
  return { ok: true, document: JSON.stringify(next, null, 2), diagnostics: [] };
}
