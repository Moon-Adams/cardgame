/**
 * EC-05 最小条件／流程表单（编辑器侧）。
 *
 * 只做 PLAN EC-05 要求的「清晰表单」：工具选择、来源、比较符、阈值、出口目标，
 * 不造画布编辑框架。表单产出**补丁**，由 `AuthorSession` 应用；
 * 校验复用 `validateExpressionGraph`，诊断定位到节点。
 *
 * 关键要求（PLAN EC-05）：作者改阈值 3→2、保存重载、编译并启动新试玩，
 * 行为必须随配置改变——因此这里产出的是**配置**而不是任何硬编码判定。
 */

// 类型从 barrel 导入是安全的：`import type` 在转译时整句删除，不会把
// `expression.ts` 的 `node:fs` 依赖带进浏览器。只有**值**导入必须避开 barrel。
import type {
  ExprNode,
  ExpressionGraph,
  FlowExit,
  ValueTypeDecl,
} from "@cardgame/project-model/rules-v1";

/**
 * 校验与工具目录由宿主注入。
 *
 * 为什么不直接 import：`expression.ts` 在**顶层**读了 `node:fs`，
 * 浏览器加载不了那个模块。真实前端会把 JSON 打进包里，
 * 这里改成注入，让同一份校验代码既能跑 Node 测试、也能在页面里用。
 */
export interface FormDeps {
  loadToolCatalog: () => Record<string, { status?: string }>;
  validateExpressionGraph: (graph: ExpressionGraph,
                            options?: { publish?: boolean; tools?: never }) => string[];
}

let deps: FormDeps | null = null;

/** 注入校验依赖（Node 测试与浏览器页面各自注入自己的版本）。 */
export function injectFormDeps(next: FormDeps): void {
  deps = next;
}

function requireDeps(): FormDeps {
  if (deps === null) {
    throw new Error(
      "form dependencies are not injected; call injectFormDeps before using the form");
  }
  return deps;
}

export interface ThresholdForm {
  /** 阈值常量节点 id。 */
  thresholdNodeId: string;
  /** **比较节点** id——必须显式绑定，不能按 kind=tool 猜（R27-03a）。 */
  compareNodeId: string;
  /** 所选出口 id——读取沿它的 condition 定位比较节点（R27-03b）。 */
  exitId: string;
  /** 比较工具语义标识（lt/le/gt/ge/eq/ne）。 */
  tool: string;
  /** 阈值。 */
  value: number;
  /** 出口目标实状态。 */
  target: string;
}

export interface FormDiagnostic {
  where: string;
  message: string;
}

const COMPARATORS = ["lt", "le", "gt", "ge", "eq", "ne"] as const;

export const COMPARATOR_CHOICES: readonly string[] = COMPARATORS;

/** 从一份判定图读出当前表单值（作者打开表单时看到的）。 */
export function readThresholdForm(
  graph: ExpressionGraph,
  exitId?: string,
): ThresholdForm | null {
  // 沿所选出口的 `condition` 找到**真正的**比较节点；不按 kind=tool 取第一个，
  // 否则图里另有一个 lt 时会读错节点（R27-03b）。
  const exits = graph.exits ?? [];
  // 多出口必须由调用方**明确选择**（R27-03 / R28-01）：
  // 只有恰好一个出口时才允许省略 exitId，否则返回 null 表示"未选择"。
  if (exits.length > 1 && !exitId) return null;
  const exit = exitId
    ? exits.find((item) => item.id === exitId)
    : exits[0];
  if (!exit) return null;
  const nodes = graph.nodes ?? [];
  const compare = nodes.find((node) => node.id === exit.condition);
  if (!compare || compare.kind !== "tool") return null;
  const referenced = thresholdOperand(compare, nodes);
  if (!referenced) return null;
  const literal = referenced.literal;
  if (!literal || typeof literal.value !== "number") return null;
  return {
    thresholdNodeId: referenced.id,
    compareNodeId: compare.id,
    exitId: exit.id,
    tool: compare.tool ?? "ge",
    value: literal.value,
    target: exit.target ?? "",
  };
}

/**
 * 比较节点的**实际阈值操作数**：从其 `args` 里解析 `from` 指向的常量节点。
 * 按参数声明顺序取第一个常量引用（比较工具的 a/b 两侧都可能引用常量）。
 */
/** 阈值模板使用的具名参数：比较的右操作数。 */
const THRESHOLD_PARAM = "b";

function thresholdOperand(
  compare: ExprNode,
  nodes: readonly ExprNode[],
): ExprNode | undefined {
  // **按具名参数解析**，不是按数组顺序取第一个常量（R29-01a）。
  // 图的语义由参数名决定；只交换 args 数组顺序不应改变表单绑定。
  const args = compare.args ?? [];
  const named = args.find((arg) => arg.param === THRESHOLD_PARAM);
  if (!named || !named.from) return undefined;
  const target = nodes.find((node) => node.id === named.from);
  if (!target || target.kind !== "constant") return undefined;
  return target;
}

/** 表单值 → 判定图（**只改配置**，不改运行代码）。 */
export function applyThresholdForm(
  graph: ExpressionGraph,
  form: ThresholdForm,
): ExpressionGraph {
  const nodes = graph.nodes ?? [];
  const exits = graph.exits ?? [];

  // 写前核对引用：目标节点／出口必须真实存在，否则拒绝而不是"看起来成功"（R27-03c）。
  const compare = nodes.find((node) => node.id === form.compareNodeId);
  if (!compare || compare.kind !== "tool") {
    throw new Error(`compare node ${form.compareNodeId} not found`);
  }
  const threshold = nodes.find((node) => node.id === form.thresholdNodeId);
  if (!threshold || threshold.kind !== "constant") {
    throw new Error(`threshold node ${form.thresholdNodeId} not found`);
  }
  const exit = exits.find((item) => item.id === form.exitId);
  if (!exit) {
    throw new Error(`exit ${form.exitId} not found`);
  }
  if (exit.condition !== form.compareNodeId) {
    throw new Error(
      `exit ${form.exitId} is not conditioned on ${form.compareNodeId}`,
    );
  }
  // 补齐最后一层关联（R28-01）：阈值节点必须是**该比较节点的实际参数引用**。
  // 缺这一层时，表单带着另一条条件的 other_threshold 也能通过，
  // 结果改掉别的规则、选中阈值却不变。
  const operand = thresholdOperand(compare, nodes);
  if (!operand) {
    throw new Error(`compare node ${form.compareNodeId} has no threshold operand`);
  }
  if (operand.id !== form.thresholdNodeId) {
    throw new Error(
      `threshold ${form.thresholdNodeId} is not referenced by ${form.compareNodeId}`,
    );
  }

  // **只改选中目标**，其它节点（含另一个比较工具）原样保留（R27-03a）。
  const next = nodes.map((node) => {
    if (node.id === form.thresholdNodeId) {
      const type: ValueTypeDecl = node.type;
      return { ...node, literal: { type: type.type, value: form.value } } as ExprNode;
    }
    if (node.id === form.compareNodeId) {
      return { ...node, tool: form.tool } as ExprNode;
    }
    return node;
  });
  const nextExits = exits.map((item) =>
    item.id === form.exitId ? ({ ...item, target: form.target } as FlowExit) : item,
  );
  return { ...graph, nodes: next, exits: nextExits };
}

/** 表单可选项：只列出**已接入**的比较工具，避免作者选中不可发布的能力。 */
export function availableComparators(): string[] {
  const catalog = requireDeps().loadToolCatalog();
  return COMPARATORS.filter((name) => catalog[name]?.status === "implemented");
}

/**
 * 校验表单产出：返回**可定位**的诊断，供界面就地显示。
 * 发布前必须为空；空数组表示可以编译并试玩。
 */
export function validateFormGraph(graph: ExpressionGraph): FormDiagnostic[] {
  return requireDeps().validateExpressionGraph(graph).map((message) => {
    const matched = /^(node|exit)\s+([^:]+)/.exec(message);
    return { where: matched?.[2] ?? "", message };
  });
}

/** 保存前的最小检查：缺目标、阈值非整数都要当场提示。 */
export function checkForm(form: ThresholdForm): FormDiagnostic[] {
  const problems: FormDiagnostic[] = [];
  if (!Number.isInteger(form.value)) {
    problems.push({ where: form.thresholdNodeId, message: "threshold must be an integer" });
  }
  if (!form.target.trim()) {
    problems.push({ where: "exit", message: "exit needs a target state" });
  }
  if (!availableComparators().includes(form.tool)) {
    problems.push({ where: "cmp", message: `comparator ${form.tool} is not available` });
  }
  return problems;
}
