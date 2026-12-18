/**
 * EC-01 最小判定表达式与正常出口配置（TypeScript 端）。
 *
 * 与 `packages/contracts/schema/rules-v1/0.2.0/expression.schema.json` 和
 * `python/rules_v1/model/expression.py` 对齐。语义依据
 * `新规则书/编辑器能力/01-判定与查询工具.md`、`02-流程编排与执行语义.md`。
 *
 * 本切片只含常量 / 读取 / 工具调用三类节点与正常出口；不设任意脚本或通用递归语言。
 */

import { existsSync, readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

// 复用 types.ts 的既有类型声明，避免双端各造一套
import type { TypedValue, ValueType, ValueTypeDecl } from "./types.ts";

export type ValueTypeName = ValueType;
export type { TypedValue, ValueTypeDecl };

export type ReadBasis = "committed_state" | "locked_input" | "history" | "plan_state";
export type NodeKind = "constant" | "read" | "tool";

export interface SourceLocation {
  document?: string;
  line?: number;
  column?: number;
}

export interface ArgRef {
  param?: string;
  from?: string;
  literal?: TypedValue;
}

export interface ExprNode {
  id: string;
  kind: NodeKind;
  type: ValueTypeDecl;
  tool?: string;
  args?: ArgRef[];
  literal?: TypedValue;
  readFrom?: string;
  readField?: string;
  source?: SourceLocation;
}

export interface FlowExit {
  id: string;
  flow: string;
  state: string;
  condition: string;
  target: string;
  isElse?: boolean;
  source?: SourceLocation;
}

export interface ExpressionGraph {
  basis: ReadBasis;
  nodes: ExprNode[];
  exits?: FlowExit[];
}

export interface ToolMeta {
  params: string[];
  result: ValueTypeName;
  status: "implemented" | "declared";
  doc?: string;
  /** 变长逻辑工具（all/any）：可接多个布尔子条件或单个布尔集合。 */
  variadic?: boolean;
}

/** 缺省工具目录版本：既有行为不变。 */
export const DEFAULT_TOOL_VERSION = "0.2.0";

/**
 * **公开的可用版本名单**（EC-NEXT-07 07-2；R319/QA-PATTERN-CATALOG01 收口）。
 *
 * 它原来是一张**手写名单**（0.2.0…0.2.4）。R317 之后它已不参与版本判断，
 * 但**对外仍然谎报"只支持到 0.2.4"** —— 任何读它的调用方都会得到过期答案。
 *
 * 现在值直接来自 `availableToolCatalogVersions()`：扫正式目录、
 * 只认规范版本号、只留确有 `tool-catalog.json` 的版本。
 * **保留只读数组接口**，调用方写法不变。
 *
 * 声明位置必须在 `CANONICAL_VERSION` / `toolCatalogRoot` /
 * `availableToolCatalogVersions` 之后（`const` 不能前向引用）。
 */



/** **规范版本号**：只认 `x.y.z` 三段数字 —— 不从请求拼任意路径。 */
const CANONICAL_VERSION = /^\d+\.\d+\.\d+$/;

/** 正式工具目录目录（`packages/contracts/schema/rules-v1`）。 */
function toolCatalogRoot(): string {
  const here = dirname(fileURLToPath(import.meta.url));
  return join(here, "..", "..", "..", "..",
              "packages/contracts/schema/rules-v1");
}

/** 某个版本在正式目录里有没有工具目录（用于提示"支持哪些"）。 */
export function availableToolCatalogVersions(): string[] {
  try {
    return readdirSync(toolCatalogRoot(), { withFileTypes: true })
      .filter((one) => one.isDirectory() && CANONICAL_VERSION.test(one.name))
      .filter((one) => existsSync(join(toolCatalogRoot(), one.name,
                                       "tool-catalog.json")))
      .map((one) => one.name)
      .sort((left, right) => left.localeCompare(right, "en", { numeric: true }));
  } catch {
    return [];
  }
}

/**
 * **公开的可用版本名单**：取自 `availableToolCatalogVersions()`。
 *
 * R319/QA-PATTERN-CATALOG01：原来这里是一张手写名单（只到 0.2.4），
 * 对外谎报可用版本。现在与真实目录同一来源，**只读数组接口不变**。
 */
export const SUPPORTED_TOOL_VERSIONS: readonly string[] =
  availableToolCatalogVersions();

/** 供类型位置使用；值域随目录变化，故为 `string`。 */
export type ToolCatalogVersion = string;


/**
 * 按版本给出 `tool-catalog.json` 路径。
 *
 * **R317/QA-PATTERN-CATALOG01**：判据是「规范版本号 + 文件存在」，
 * **不是**"手写名单里有"。未知版本仍**明确抛错**、不静默回退。
 */
function toolCatalogPath(version: string): string {
  if (!CANONICAL_VERSION.test(version)) {
    throw new Error(
      `unsupported tool catalog version: ${version};`
      + ` 期望形如 0.2.5 的规范版本号`);
  }
  const path = join(toolCatalogRoot(), version, "tool-catalog.json");
  if (!existsSync(path)) {
    throw new Error(
      `unsupported tool catalog version: ${version};`
      + ` 该版本没有 tool-catalog.json；可用：`
      + `${availableToolCatalogVersions().join(", ")}`);
  }
  return path;
}

/**
 * 工具目录的唯一来源是契约文件 `tool-catalog.json`。
 *
 * EC-NEXT-07 07-2：可按**包自己的 `schemaVersion`** 取目录；
 * **缺省仍是 0.2.0**，既有调用方行为不变。
 */
export function loadToolCatalog(
  version: string = DEFAULT_TOOL_VERSION,
): Record<string, ToolMeta> {
  const payload = JSON.parse(readFileSync(toolCatalogPath(version), "utf8")) as {
    tools: Record<string, ToolMeta>;
  };
  return payload.tools;
}

const READ_BASES: readonly string[] = ["committed_state", "locked_input", "history", "plan_state"];
const NODE_KINDS: readonly string[] = ["constant", "read", "tool"];
const VALUE_TYPES: readonly string[] = [
  "bool", "integer", "fixed", "text", "enum", "ref", "bounded_set",
];

/** 解析参数的声明类型名：内联取字面量类型，引用取被引用节点的声明。 */
function declaredKind(
  arg: ArgRef,
  graph: ExpressionGraph,
): string | undefined {
  if (arg.literal !== undefined && arg.literal !== null) {
    return arg.literal.type;
  }
  const from = arg.from;
  if (from) {
    const target = (graph.nodes ?? []).find((item) => item.id === from);
    if (target) return target.type.type;
  }
  return undefined;
}

/**
 * 变长逻辑工具的输入检查（与 Python 端一致，R27-01）。
 *
 * 单个 `bool` 是长度为 1 的子条件序列；单个集合必须是**布尔集合**——
 * 声明了 `itemType` 就要核对，内联载荷也要逐项核对。
 * 空集合也保留已声明的元素类型，不能因为没元素就放行。
 */
function checkVariadicInputs(
  node: ExprNode,
  given: ArgRef[],
  graph: ExpressionGraph,
  where: string,
): string[] {
  const problems: string[] = [];
  if (given.length === 1) {
    const arg = given[0] as ArgRef | undefined;
    if (arg === undefined) return problems;
    const kind = declaredKind(arg, graph);
    if (kind !== undefined && kind !== "bool" && kind !== "bounded_set") {
      problems.push(
        `${where}: tool ${node.tool} single input must be a boolean or a collection, got ${kind}`,
      );
    }
    if (kind === "bounded_set") {
      problems.push(...checkBooleanItems(arg, graph, node.tool, where));
    }
    return problems;
  }
  given.forEach((arg, index) => {
    const kind = declaredKind(arg, graph);
    if (kind !== undefined && kind !== "bool") {
      problems.push(
        `${where}: tool ${node.tool} ordered input ${index} must be a boolean sub-condition, got ${kind}`,
      );
    }
  });
  return problems;
}

/** 集合元素必须是布尔：声明 `itemType` 与内联元素都核对。 */
function checkBooleanItems(
  arg: ArgRef,
  graph: ExpressionGraph,
  tool: string | undefined,
  where: string,
): string[] {
  const problems: string[] = [];
  if (arg.from) {
    const target = (graph.nodes ?? []).find((item) => item.id === arg.from);
    const item = target?.type.itemType;
    if (item !== undefined && item !== "bool") {
      problems.push(`${where}: tool ${tool} collection items must be bool, got ${item}`);
    }
  }
  const value = arg.literal?.value;
  if (Array.isArray(value)) {
    value.forEach((entry, index) => {
      if (typeof entry !== "boolean") {
        problems.push(
          `${where}: tool ${tool} collection item ${index} is not a boolean: ${typeof entry}`,
        );
      }
    });
  }
  return problems;
}

/**
 * EC-NEXT-06 06-0：聚合工具的入参检查（**按语义分工具**，与 Python 对齐）。
 *
 * - `count`：**任何合法集合**都能计数（01 §2.4）。`count([true,false,true]) = 3`
 *   是合法行为，**不是**布尔转整数——所以这里只拒绝**确定是标量**的入参。
 * - `min`/`max`：需要**有序整数**载荷，声明 `itemType` 与**实际载荷**都要查；
 *   仅有 `itemType: "integer"` 声明不能放行实际 `[true]`（`bool` 不是整数）。
 *
 * 不按「结果 integer」推导入参 integer，也不改冻结 schema/catalog。
 */
const INTEGER_ELEMENT_TOOLS = new Set(["min", "max"]);
const COUNT_TOOLS = new Set(["count"]);

/** EC-NEXT-07 07-2：数值连续工具（仅 0.2.1 目录声明它）。 */
const NUMERIC_CONSECUTIVE_TOOL = "consecutive_numeric";

/**
 * `consecutive_numeric` 的两端检查（与 Python 对齐）：
 * - `values`：必须是**整数集合**（`bounded_set` + `itemType: "integer"`），
 *   声明与内联/引用载荷都查，`bool` 显式排除；
 * - `step`：必须是**正整数**（字面量或引用常量的实际载荷）；
 *   引用非常量节点时只核声明类型——值要等运行期。
 */
function checkNumericConsecutive(
  graph: ExpressionGraph,
  node: ExprNode,
  where: string,
): string[] {
  const tool = NUMERIC_CONSECUTIVE_TOOL;
  const problems: string[] = [];
  for (const arg of node.args ?? []) {
    const target = arg.from
      ? (graph.nodes ?? []).find((item) => item.id === arg.from)
      : undefined;

    if (arg.param === "values") {
      const declaredKind = target?.type.type;
      const declaredItem = target?.type.itemType;
      if (declaredKind !== undefined && declaredKind !== "bounded_set") {
        problems.push(
          `${where}: tool ${tool} expects a collection, got ${declaredKind}`);
        continue;
      }
      if (declaredItem !== undefined && declaredItem !== "integer") {
        problems.push(
          `${where}: tool ${tool} collection items must be integer, got ${declaredItem}`);
        continue;
      }
      let payload: unknown = arg.literal?.value;
      if (payload === undefined && target?.literal !== undefined) {
        payload = target.literal.value;
      }
      if (Array.isArray(payload)) {
        payload.forEach((entry, index) => {
          if (typeof entry !== "number" || !Number.isInteger(entry)) {
            problems.push(
              `${where}: tool ${tool} collection item ${index} is not an integer:`
              + ` ${entry === null ? "null" : typeof entry}`);
          }
        });
      }
      continue;
    }

    if (arg.param === "step") {
      const declaredKind = target?.type.type;
      if (declaredKind !== undefined && declaredKind !== "integer") {
        problems.push(
          `${where}: tool ${tool} step must be an integer, got ${declaredKind}`);
        continue;
      }
      let payload: unknown = arg.literal?.value;
      if (payload === undefined && target?.literal !== undefined) {
        payload = target.literal.value;
      }
      if (payload !== undefined) {
        if (typeof payload !== "number" || !Number.isInteger(payload)) {
          problems.push(
            `${where}: tool ${tool} step must be an integer, got ${typeof payload}`);
        } else if (payload < 1) {
          problems.push(
            `${where}: tool ${tool} step must be positive, got ${payload}`);
        }
      }
    }
  }
  return problems;
}

function checkAggregateInput(
  graph: ExpressionGraph,
  node: ExprNode,
  where: string,
): string[] {
  const tool = node.tool;
  if (tool === undefined) return [];
  const problems: string[] = [];
  for (const arg of node.args ?? []) {
    const target = arg.from
      ? (graph.nodes ?? []).find((item) => item.id === arg.from)
      : undefined;
    const declaredKind = target?.type.type;
    const declaredItem = target?.type.itemType;

    if (COUNT_TOOLS.has(tool)) {
      // 只拒绝**确定是标量**的已声明类型；集合（任意 itemType）都合法
      if (declaredKind !== undefined && declaredKind !== "bounded_set") {
        problems.push(`${where}: tool ${tool} expects a collection, got ${declaredKind}`);
      }
      const value = arg.literal?.value;
      if (arg.literal !== undefined && !Array.isArray(value)) {
        problems.push(
          `${where}: tool ${tool} expects a collection, got ${typeof value}`);
      }
      continue;
    }

    if (!INTEGER_ELEMENT_TOOLS.has(tool)) continue;

    if (declaredItem !== undefined && declaredItem !== "integer") {
      problems.push(
        `${where}: tool ${tool} collection items must be integer, got ${declaredItem}`);
      continue;
    }
    // **实际载荷**：内联或用引用常量的 literal 都要查
    let payload: unknown = arg.literal?.value;
    if (payload === undefined && target?.literal !== undefined) {
      payload = target.literal.value;
    }
    if (Array.isArray(payload)) {
      payload.forEach((entry, index) => {
        if (typeof entry !== "number" || !Number.isInteger(entry)) {
          problems.push(
            `${where}: tool ${tool} collection item ${index} is not an integer:`
            + ` ${entry === null ? "null" : typeof entry}`);
        }
      });
    }
  }
  return problems;
}

/**
 * 检查一份判定配置，返回诊断（空数组表示通过）。
 *
 * `publish=false` 时草稿可保留缺项（缺来源、缺目标等），但**未知工具**与
 * **类型不符**仍拒绝——它们不是"还没填完"。
 */
export function validateExpressionGraph(
  graph: ExpressionGraph,
  options: { publish?: boolean; tools?: Record<string, ToolMeta> } = {},
): string[] {
  const publish = options.publish ?? true;
  const tools = options.tools ?? loadToolCatalog();
  const problems: string[] = [];

  if (!READ_BASES.includes(graph.basis)) {
    problems.push(`unknown read basis: ${graph.basis}`);
  }

  const seen = new Set<string>();
  for (const node of graph.nodes) {
    const where = `node ${node.id}`;
    if (seen.has(node.id)) problems.push(`duplicate node id: ${node.id}`);
    seen.add(node.id);
    if (!NODE_KINDS.includes(node.kind)) {
      problems.push(`${where}: unknown node kind: ${node.kind}`);
      continue;
    }
    if (!VALUE_TYPES.includes(node.type.type)) {
      problems.push(`${where}: unknown value type: ${node.type.type}`);
    }
    if (node.kind === "tool") {
      const meta = node.tool ? tools[node.tool] : undefined;
      if (!meta) {
        problems.push(`${where}: unknown tool: ${node.tool}`);
      } else {
        if (node.type.type !== meta.result) {
          problems.push(`${where}: tool ${node.tool} returns ${meta.result}, declared ${node.type.type}`);
        }
        problems.push(...checkInlinePayloads(node, where));
        if (meta.variadic) {
          const given = node.args ?? [];
          if (given.length === 0) {
            problems.push(`${where}: tool ${node.tool} needs at least one input`);
          }
          problems.push(...checkVariadicInputs(node, given, graph, where));
        }
        if (publish) {
          // 省略与空 args 都规范为零个参数
          const given = node.args ?? [];
          if (!meta.variadic && given.length !== meta.params.length) {
            problems.push(`${where}: tool ${node.tool} expects ${meta.params.length} args, got ${given.length}`);
          }
          problems.push(...checkArgSources(node, where));
          if (meta.status !== "implemented") {
            problems.push(`${where}: tool ${node.tool} is declared but not wired into the runtime`);
          }
        }
      }
      problems.push(...checkOperands(graph, node, where));
      problems.push(...checkAggregateInput(graph, node, where));
      if (node.tool === NUMERIC_CONSECUTIVE_TOOL) {
        problems.push(...checkNumericConsecutive(graph, node, where));
      }
    } else if (node.kind === "constant") {
      if (!node.literal) {
        if (publish) problems.push(`${where}: constant node needs a literal value`);
      } else if (node.literal.type !== node.type.type) {
        problems.push(`${where}: literal type ${node.literal.type} != declared ${node.type.type}`);
      } else {
        const payloadProblem = literalPayloadProblem(node.literal);
        if (payloadProblem) {
          problems.push(`${where}: ${payloadProblem} (declared ${node.type.type})`);
        } else if (node.type.type === "fixed" && node.literal.scale !== node.type.scale) {
          problems.push(`${where}: literal scale ${node.literal.scale} != declared ${node.type.scale}`);
        }
      }
    } else if (publish) {
      if (!node.readFrom) problems.push(`${where}: read node needs a source object`);
      if (!node.readField) problems.push(`${where}: read node needs a field name`);
    }
  }

  problems.push(...checkEdges(graph));
  problems.push(...checkExits(graph, publish));
  return problems;
}

/** 发布期：每个参数恰有一个来源。 */
function checkArgSources(node: ExprNode, where: string): string[] {
  const problems: string[] = [];
  (node.args ?? []).forEach((arg, index) => {
    // 按**是否提供字段**判断，不能用 `if (arg.from)` 让空串跳过检查
    const hasFrom = "from" in arg;
    const hasLiteral = "literal" in arg;
    if (hasFrom && hasLiteral) {
      problems.push(`${where}: argument ${index} has two sources`);
      return;
    }
    if (!hasFrom && !hasLiteral) {
      problems.push(`${where}: argument ${index} has no source`);
      return;
    }
    if (hasFrom && String(arg.from ?? "").trim() === "") {
      problems.push(`${where}: argument ${index} has an empty reference`);
    }
  });
  return problems;
}

/** 内联字面量的载荷必须符合声明类型（与常量节点同一检查）。 */
function checkInlinePayloads(node: ExprNode, where: string): string[] {
  const problems: string[] = [];
  (node.args ?? []).forEach((arg, index) => {
    if (!arg.literal) return;
    const problem = literalPayloadProblem(arg.literal);
    if (problem) {
      problems.push(`${where}: argument ${index} ${problem} (declared ${arg.literal.type})`);
    }
  });
  return problems;
}

const ORDERED_TOOLS = new Set(["lt", "le", "gt", "ge"]);
const EQUALITY_TOOLS = new Set(["eq", "ne"]);
const ORDERABLE = new Set(["integer", "fixed", "enum"]);

/** 参数的实际类型声明：内联常量取字面量类型，引用取被引用节点声明。 */
/** 参数的实际类型声明（EC-01b）。
 *
 * 内联字面量只携带 type/scale：JSON 往返不保留对象身份，**不能**用 `===`
 * 回查常量节点推断单位或枚举归属。需要单位/枚举次序时作者必须用 `from` 引用
 * 一个声明了这些元数据的节点。
 */
function operandType(graph: ExpressionGraph, arg: ArgRef): ValueTypeDecl | undefined {
  if (arg.literal) {
    const declared: ValueTypeDecl = { type: arg.literal.type };
    if (arg.literal.scale !== undefined) declared.scale = arg.literal.scale;
    return declared;
  }
  if (arg.from) return graph.nodes.find((node) => node.id === arg.from)?.type;
  return undefined;
}

/** 检查载荷是否符合声明类型；0 / false / 空列表都是合法显式值。 */
function literalPayloadProblem(value: TypedValue): string | undefined {
  const kind = value.type;
  const payload = value.value;
  if (kind === "bool") return typeof payload === "boolean" ? undefined : "payload is not a boolean";
  if (kind === "integer" || kind === "fixed") {
    if (typeof payload !== "number" || !Number.isInteger(payload)) {
      return "payload is not an integer";
    }
    if (kind === "fixed" && value.scale === undefined) return "fixed value needs scale";
    return undefined;
  }
  if (kind === "text" || kind === "enum") {
    return typeof payload === "string" ? undefined : "payload is not a string";
  }
  if (kind === "bounded_set") return Array.isArray(payload) ? undefined : "payload is not a list";
  if (kind === "ref") {
    return typeof payload === "object" && payload !== null ? undefined : "payload is not an object reference";
  }
  return `unknown value type: ${kind}`;
}

/** 已知标量比较要求操作数兼容（01 §2.1）。 */
function checkOperands(graph: ExpressionGraph, node: ExprNode, where: string): string[] {
  const tool = node.tool ?? "";
  if (!ORDERED_TOOLS.has(tool) && !EQUALITY_TOOLS.has(tool)) return [];
  const args = node.args ?? [];
  if (args.length !== 2) return [];
  const [left, right] = args;
  if (!left || !right) return [];
  const leftType = operandType(graph, left);
  const rightType = operandType(graph, right);
  if (!leftType || !rightType) return [];
  if (leftType.type !== rightType.type) {
    return [`${where}: ${tool} operands differ in type: ${leftType.type} vs ${rightType.type}`];
  }
  const problems: string[] = [];
  const kind = leftType.type;
  if ((kind === "integer" || kind === "fixed") && leftType.unit !== rightType.unit) {
    problems.push(`${where}: ${tool} numeric operands need the same unit: ${leftType.unit} vs ${rightType.unit}`);
  }
  if (kind === "fixed" && leftType.scale !== rightType.scale) {
    problems.push(`${where}: ${tool} fixed operands need the same scale: ${leftType.scale} vs ${rightType.scale}`);
  }
  // 枚举必须来自**同一**枚举定义：eq/ne 与有序比较共用这条检查
  if (kind === "enum") {
    const leftOrder = leftType.enumValues ?? [];
    const rightOrder = rightType.enumValues ?? [];
    if (leftOrder.length === 0 || rightOrder.length === 0) {
      problems.push(`${where}: ${tool} enum operands need a declared domain`);
    } else if (leftOrder.join("\u0000") !== rightOrder.join("\u0000")) {
      problems.push(`${where}: ${tool} enum operands need the same declared domain`);
    }
  }
  if (ORDERED_TOOLS.has(tool) && !ORDERABLE.has(kind)) {
    problems.push(`${where}: ${tool} needs an ordered operand, got ${kind}`);
  }
  return problems;
}

function checkEdges(graph: ExpressionGraph): string[] {
  const problems: string[] = [];
  const ids = new Set(graph.nodes.map((node) => node.id));
  for (const node of graph.nodes) {
    for (const arg of node.args ?? []) {
      if (arg.from && !ids.has(arg.from)) {
        problems.push(`node ${node.id}: argument from unknown node ${arg.from}`);
      }
    }
  }
  return [...problems, ...checkCycles(graph)];
}

function checkCycles(graph: ExpressionGraph): string[] {
  const state = new Map<string, number>();
  const byId = new Map(graph.nodes.map((node) => [node.id, node]));
  const visit = (id: string): boolean => {
    const mark = state.get(id) ?? 0;
    if (mark === 1) return true;
    if (mark === 2) return false;
    state.set(id, 1);
    for (const arg of byId.get(id)?.args ?? []) {
      if (arg.from && visit(arg.from)) return true;
    }
    state.set(id, 2);
    return false;
  };
  for (const node of graph.nodes) {
    if (visit(node.id)) return [`node ${node.id}: expression graph has a cycle`];
  }
  return [];
}

function checkExits(graph: ExpressionGraph, publish: boolean): string[] {
  const problems: string[] = [];
  const byId = new Map(graph.nodes.map((node) => [node.id, node]));
  for (const exit of graph.exits ?? []) {
    const where = `exit ${exit.id}`;
    const condition = byId.get(exit.condition);
    if (!condition) {
      if (publish) problems.push(`${where}: condition node ${exit.condition} not found`);
      continue;
    }
    // 四值牌型关系不能直接接布尔出口（01 §4）
    if (condition.type.type !== "bool") {
      problems.push(`${where}: exit condition must be bool, got ${condition.type.type}`);
    }
    if (publish && !exit.target) problems.push(`${where}: exit needs a target state`);
    if (publish && (!exit.flow || !exit.state)) {
      problems.push(`${where}: exit needs owning flow and state`);
    }
  }
  return problems;
}

/** 工具目录中被声明但运行端未接入的名字，用于界面如实显示范围。 */
export function declaredOnlyTools(tools: Record<string, ToolMeta> = loadToolCatalog()): string[] {
  return Object.entries(tools)
    .filter(([, meta]) => meta.status !== "implemented")
    .map(([name]) => name);
}
