/**
 * EC-NEXT-12 12-2：给**已有状态**配置首个条件图的纯适配。
 *
 * 设计（next12-13-design.md 12-2）：
 * - `findStateQueries(document, flowId, stateId)` → 匹配的查询 id 列表；
 * - `buildStateQuery(document, {queryId, flowId, stateId, target, condition})` →
 *   query 或**定位诊断**；
 * - flow/state/target 都必须**存在且显式选择**；queryId 非空且未占用；
 * - `condition` **复用 `flowCreation` 现有明确 true/false 解析**（不新建验证框架）；
 * - 生成 `basis:"committed_state"`、bool 常量 `allow`、出口 `go(flow,state,target)`；
 * - **若该 flow+state 已有图 → 返回已有 queryId 并提示编辑该图**，
 *   页面**不得悄悄再建另一个竞争图**；**多个既有匹配图必须全部列出，不任选**。
 *
 * **这是新增命令的适用范围**，不改变已保存包或编译器的全局合法性。
 */
import type { AuthorPackage } from "@cardgame/project-model/rules-v1";

import {
  isDiagnostic,
  parseBoolean,
} from "./flowCreation.ts";
import type { FlowQueryDiagnostic } from "./flowCreation.ts";
import type { GraphCollection } from "./expressionForm.ts";

export interface BuildStateQueryInput {
  queryId: string;
  flowId: string;
  stateId: string;
  target: string;
  /** 初始布尔常量值：只接受 `"true"` / `"false"`。 */
  condition: string;
  /**
   * **PLAN 319**：图要建到哪个集合。缺省 `"queries"`（既有行为不变）。
   * 显式 `"patterns"` 时，构造结果追加到 `patterns`，其他集合原样保留。
   */
  collection?: GraphCollection;
}

export interface StateQueryLookup {
  /** 该 flow+state 上已有的匹配查询 id（可为空）。 */
  ids: string[];
  /**
   * **PLAN 319**：每个命中项所在**集合**（与 `ids` 同序）。
   * 新建牌型时要能说清"已有的那张在 `queries` 还是 `patterns`"。
   */
  collections?: Array<GraphCollection>;
  diagnostics: FlowQueryDiagnostic[];
}

export type BuildStateQueryResult =
  | { query: { id: string; expression: Record<string, unknown> };
      diagnostics: [];
      existing: [] }
  | { query: null; diagnostics: FlowQueryDiagnostic[]; existing: string[] };

type FlowLike = { id?: string; states?: string[] };
type QueryLike = { id?: string; expression?: Record<string, unknown> };

function flowsOf(document: AuthorPackage): FlowLike[] {
  return ((document.flows ?? []) as FlowLike[]);
}

function queriesOf(document: AuthorPackage): QueryLike[] {
  return ((document.queries ?? []) as QueryLike[]);
}

/**
 * **PLAN 319**：按集合取图条目（`queries` 或 `patterns`）。
 *
 * 两者形状相同（`{id, expression}`），所以下游逻辑不用分叉 ——
 * 只有"取哪个数组"不同。
 */
function entriesOf(
  document: AuthorPackage,
  collection: GraphCollection = "queries",
): QueryLike[] {
  if (collection !== "patterns") return queriesOf(document);
  const bag = document as unknown as { patterns?: unknown };
  return Array.isArray(bag.patterns) ? (bag.patterns as QueryLike[]) : [];
}

/**
 * 找出**绑定在指定 flow+state 上**的查询。
 *
 * 一条查询算匹配，当且仅当它的 expression 里**至少有一个出口**
 * 的 `flow === flowId` 且 `state === stateId`——这正是
 * `MatchRuntime.config_expression_for(flow, state)` 的适用条件。
 */
export function findStateQueries(
  document: AuthorPackage,
  flowId: string,
  stateId: string,
  // **PLAN 319**：缺省仍只看普通查询（既有调用方行为不变）。
  collection: GraphCollection = "queries",
): StateQueryLookup {
  if (!flowId || !stateId) {
    return { ids: [], diagnostics: [
      { where: "state", message: "需要明确的流程与状态才能查找条件图" },
    ] };
  }
  const ids: string[] = [];
  for (const query of entriesOf(document, collection)) {
    const exits = (query.expression?.exits ?? []) as Array<{
      flow?: string; state?: string;
    }>;
    const matched = exits.some(
      (exit) => String(exit.flow ?? "") === flowId
        && String(exit.state ?? "") === stateId);
    if (matched) ids.push(String(query.id ?? ""));
  }
  return { ids, collections: ids.map(() => collection), diagnostics: [] };
}

/**
 * **PLAN 319**：同一状态在**两个集合**里各有哪些图。
 *
 * 新建牌型时要能说清"这个状态已有的图在哪个集合"，否则作者会为同一状态
 * 建出两张互相竞争的图（一张查询、一张牌型）。
 */
export function findStateQueriesAcrossCollections(
  document: AuthorPackage,
  flowId: string,
  stateId: string,
): StateQueryLookup {
  const queries = findStateQueries(document, flowId, stateId, "queries");
  if (queries.diagnostics.length > 0) return queries;
  const patterns = findStateQueries(document, flowId, stateId, "patterns");
  if (patterns.diagnostics.length > 0) return patterns;
  return {
    ids: [...queries.ids, ...patterns.ids],
    collections: [...(queries.collections ?? []), ...(patterns.collections ?? [])],
    diagnostics: [],
  };
}

/** 沿既有 trim/非空口径（与 flowCreation 一致，不加新正则）。 */
function requireText(raw: unknown, field: string):
FlowQueryDiagnostic | string {
  const text = String(raw ?? "").trim();
  if (!text) return { where: field, message: `${field} 不能为空` };
  return text;
}

/**
 * 构造「该状态的首个条件图」。
 *
 * 若该 flow+state **已有图**，返回 `existing` 列表与提示，**不构造竞争图**。
 */
export function buildStateQuery(
  document: AuthorPackage,
  input: BuildStateQueryInput,
): BuildStateQueryResult {
  const diagnostics: FlowQueryDiagnostic[] = [];

  const queryId = requireText(input.queryId, "queryId");
  if (isDiagnostic(queryId)) diagnostics.push(queryId);
  const flowId = requireText(input.flowId, "flowId");
  if (isDiagnostic(flowId)) diagnostics.push(flowId);
  const stateId = requireText(input.stateId, "stateId");
  if (isDiagnostic(stateId)) diagnostics.push(stateId);
  const target = requireText(input.target, "target");
  if (isDiagnostic(target)) diagnostics.push(target);
  const condition = parseBoolean(input.condition);
  if (isDiagnostic(condition)) diagnostics.push(condition);

  if (diagnostics.length > 0) {
    return { query: null, diagnostics, existing: [] };
  }
  const qid = queryId as string;
  const fid = flowId as string;
  const sid = stateId as string;
  const tgt = target as string;

  // 流程必须存在
  const flow = flowsOf(document).find((one) => String(one.id ?? "") === fid);
  if (!flow) {
    return { query: null, existing: [], diagnostics: [
      { where: "flowId", message: `流程不存在：${fid}` },
    ] };
  }
  const states = (flow.states ?? []).map((one) => String(one));
  // 状态必须是**已存在**的状态（不新增状态）
  if (!states.includes(sid)) {
    return { query: null, existing: [], diagnostics: [
      { where: "stateId", message: `流程 ${fid} 没有状态 ${sid}` },
    ] };
  }
  if (!states.includes(tgt)) {
    return { query: null, existing: [], diagnostics: [
      { where: "target", message: `流程 ${fid} 没有目标状态 ${tgt}` },
    ] };
  }

  // **PLAN 319**：图的 id 未占用 —— 按**目标集合**判，名词也跟着集合走。
  const collection: GraphCollection = input.collection === "patterns"
    ? "patterns" : "queries";
  const label = collection === "patterns" ? "牌型" : "查询";
  if (entriesOf(document, collection).some((one) => String(one.id ?? "") === qid)) {
    return { query: null, existing: [], diagnostics: [
      { where: "queryId", message: `${label} id 已存在：${qid}` },
    ] };
  }
  // 另一个集合里有没有同名 —— 不算冲突（两个集合各自命名空间），
  // 但要在下面"已有图"的提示里和它区分开。

  // 该状态是否已有图 —— **不悄悄建竞争图**。
  //
  // **PLAN 319**：跨**两个集合**查，并**指明所在集合** ——
  // 否则作者会在同一状态上建出"一张查询 + 一张牌型"两张互相竞争的图，
  // 而页面只显示当前集合里的那张。
  const lookup = findStateQueriesAcrossCollections(document, fid, sid);
  if (lookup.ids.length > 0) {
    const collections = lookup.collections ?? [];
    const listed = lookup.ids
      .map((id, index) => {
        const where = collections[index] === "patterns" ? "牌型" : "查询";
        return `${id}（${where}）`;
      })
      .join("、");
    return {
      query: null,
      existing: lookup.ids,
      diagnostics: [{
        where: "stateId",
        message: `状态 ${fid}/${sid} 已有条件图（${listed}）——`
          + "请改为编辑该图，不要为同一状态再建竞争图",
      }],
    };
  }

  const expression = {
    basis: "committed_state",
    nodes: [
      { id: "allow", kind: "constant", type: { type: "bool" },
        literal: { type: "bool", value: condition as boolean } },
    ],
    exits: [{
      id: "go",
      flow: fid,
      state: sid,
      condition: "allow",
      target: tgt,
    }],
  };

  return {
    query: { id: qid, expression },
    diagnostics: [],
    existing: [],
  };
}
