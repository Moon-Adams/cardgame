/**
 * EC-NEXT-11 11-2：新建「一条流程 + 绑定它入口的条件图」的**纯适配**。
 *
 * 设计（QUEUE 11-2）：
 * - `buildFlowWithQuery(document, input)` 返回 flow/query 或**定位诊断**；
 * - 输入：明确的 `flowId`/`queryId`/`entry`/`target`/`condition`；
 * - 字符串沿**已有 `flowForm` 的 trim/非空规则**，**不加新 ID 正则**；
 * - 布尔值按**明确 `true`/`false`** 解析，**不用 `Boolean("false")`**、**不补默认真**；
 * - 生成 `states = [entry, target]`、`basis = committed_state`、一条 bool 常量 `allow`
 *   和出口 `go`（flow 用新 id、`state` 用入口、`target` 用目标）；节点 id 只需图内唯一；
 * - 两状态相同时**沿既有循环语义处理**，不通过列表重复制造隐式重入；
 * - **本片不向已有 flow/state 追加第二个图**，不引入多图优先级规则。
 *
 * 本模块只**构造**，写入由 11-1 的 `addFlowWithQuery` 完成（原子）。
 */
import type { AuthorPackage, FlowDefinition } from "@cardgame/project-model/rules-v1";

export interface FlowQueryDiagnostic {
  where: string;
  message: string;
}

export interface BuildFlowWithQueryInput {
  flowId: string;
  queryId: string;
  /** 入口状态名（`states[0]`）。 */
  entry: string;
  /** 条件为 true 时前往的目标状态。 */
  target: string;
  /** 初始布尔常量值：只接受 `"true"` / `"false"`。 */
  condition: string;
}

export type BuildFlowWithQueryResult =
  | {
      flow: FlowDefinition;
      query: { id: string; expression: Record<string, unknown> };
      diagnostics: [];
    }
  | { flow: null; query: null; diagnostics: FlowQueryDiagnostic[] };

/** 沿既有 flowForm 口径：trim 后非空；**不新增正则或唯一性要求**。 */
function requireText(raw: unknown, field: string): string | FlowQueryDiagnostic {
  const text = String(raw ?? "").trim();
  if (!text) return { where: field, message: `${field} 不能为空` };
  return text;
}

/**
 * 布尔输入按**明确字面量**解析：只接受 `"true"`/`"false"`（大小写不敏感、已 trim）。
 * 不用 `Boolean("false")`（那是 true），也**不补默认真**——非 `true` 也不是 `false` 就报错。
 */
/** 12-2：导出复用——`queryCreation` 与本模块用**同一套**明确 true/false 解析。 */
export function parseBoolean(raw: unknown): boolean | FlowQueryDiagnostic {
  const text = String(raw ?? "").trim().toLowerCase();
  if (text === "true") return true;
  if (text === "false") return false;
  return { where: "condition", message: `condition 只接受 true 或 false，收到「${text}」` };
}

export function isDiagnostic(value: unknown): value is FlowQueryDiagnostic {
  return typeof value === "object" && value !== null && "where" in (value as object);
}

/**
 * 构造一条新流程与绑定它入口的条件图。
 *
 * 只构造、不写文档；调用方（11-3）用 `addFlowWithQuery` 一次性写入。
 */
export function buildFlowWithQuery(
  document: AuthorPackage,
  input: BuildFlowWithQueryInput,
): BuildFlowWithQueryResult {
  const diagnostics: FlowQueryDiagnostic[] = [];

  const flowId = requireText(input.flowId, "flowId");
  if (isDiagnostic(flowId)) diagnostics.push(flowId);
  const queryId = requireText(input.queryId, "queryId");
  if (isDiagnostic(queryId)) diagnostics.push(queryId);
  const entry = requireText(input.entry, "entry");
  if (isDiagnostic(entry)) diagnostics.push(entry);
  const target = requireText(input.target, "target");
  if (isDiagnostic(target)) diagnostics.push(target);
  const condition = parseBoolean(input.condition);
  if (isDiagnostic(condition)) diagnostics.push(condition);

  if (diagnostics.length > 0) {
    return { flow: null, query: null, diagnostics };
  }

  // 已有 id 的冲突在写入层（11-1）判定；这里只做提前提示，不改规则
  const existingFlows = ((document.flows ?? []) as Array<{ id?: string }>)
    .map((one) => String(one.id ?? ""));
  if (existingFlows.includes(flowId as string)) {
    return { flow: null, query: null, diagnostics: [
      { where: "flowId", message: `流程 id 已存在：${flowId}` },
    ] };
  }
  const existingQueries = ((document.queries ?? []) as Array<{ id?: string }>)
    .map((one) => String(one.id ?? ""));
  if (existingQueries.includes(queryId as string)) {
    return { flow: null, query: null, diagnostics: [
      { where: "queryId", message: `查询 id 已存在：${queryId}` },
    ] };
  }

  const flow = {
    id: flowId as string,
    // 入口为 states 首项（规则书 02 §1）
    states: [entry as string, target as string],
  } as unknown as FlowDefinition;

  const expression = {
    basis: "committed_state",
    nodes: [
      { id: "allow", kind: "constant", type: { type: "bool" },
        literal: { type: "bool", value: condition as boolean } },
    ],
    exits: [{
      id: "go",
      flow: flowId as string,
      // 跳转来自**显式出口**：state 是入口，target 是目标
      state: entry as string,
      condition: "allow",
      target: target as string,
    }],
  };

  return {
    flow,
    query: { id: queryId as string, expression },
    diagnostics: [],
  };
}
