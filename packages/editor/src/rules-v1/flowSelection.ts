/**
 * EC-NEXT-04 04-1 · 已有流程定位适配（独立模块，先于页面集成）。
 *
 * 为什么单独文件：QUEUE 04-1 明确「前置 03 未完时**只做这些独立文件/样例，不争用页面**」。
 * 本模块是**只读适配**——不建运行态、不改包、不新增机器字段。
 *
 * 语义边界（QUEUE 04-1 + 规则书编辑器能力 02 §1）：
 * - `targets` 只含**既有**流程 id、显示名与**原 states**；
 *   **不清理** states 里的空项或重复项——那些原始问题继续由 `flowForm`/编译检查处理；
 * - 空 id / 失效 id **明确拒绝**，**不猜 `main`**；
 * - **不新增/删除流程或状态**，不迁移运行中对局。
 */

/** 一个既有流程的可选目标。 */
export interface FlowTarget {
  /** 流程 id（既有，未改写）。 */
  id: string;
  /** 显示名：有 `name` 用 `name`，否则用 id。 */
  label: string;
  /**
   * **原 states，逐字保留**（含空项/重复项）。
   *
   * 本模块**不整理**：空项与重复项的诊断属 `flowForm`/编译检查的职责，
   * 在这里悄悄清理会让作者以为问题消失了。
   */
  states: string[];
}

export interface FlowTargets {
  targets: FlowTarget[];
  /** **真实错误**：文档无法解析等。 */
  diagnostics: Array<{ where: string; message: string }>;
  /** **可用性说明**：文档里没有流程（包本身合法）。 */
  availability?: string;
}

interface RawFlow {
  id?: unknown;
  name?: unknown;
  states?: unknown;
}

function readFlows(documentText: string): {
  flows: RawFlow[]; diagnostics: Array<{ where: string; message: string }>;
} {
  try {
    const parsed = JSON.parse(documentText) as { flows?: unknown };
    const flows = Array.isArray(parsed.flows) ? (parsed.flows as RawFlow[]) : [];
    return { flows, diagnostics: [] };
  } catch {
    return {
      flows: [],
      diagnostics: [{ where: "document", message: "文档不是合法 JSON" }],
    };
  }
}

/** 列出文档里的**既有**流程（按声明顺序）。 */
export function listExistingFlows(documentText: string): FlowTargets {
  const { flows, diagnostics } = readFlows(documentText);
  const targets: FlowTarget[] = [];
  for (const one of flows) {
    const id = typeof one?.id === "string" ? one.id : "";
    if (!id) continue;      // 没有 id 的条目无从定位，跳过；不补造 id
    const states = Array.isArray(one.states)
      ? (one.states as unknown[]).map((s) => String(s ?? ""))
      : [];
    targets.push({
      id,
      label: typeof one.name === "string" && one.name ? one.name : id,
      states,
    });
  }
  // 与 `availability` 互斥：解析失败时文档不可信，不能说「包本身合法」
  const availability = diagnostics.length === 0 && targets.length === 0
    ? "文档里没有流程定义，流程选择不可用（包本身合法，可正常编译/运行）"
    : undefined;
  return { targets, diagnostics, availability };
}

/**
 * 读取**所选流程**的声明。
 *
 * 命中返回 `FlowTarget`；空/失效 id 返回诊断数组——**不猜 `main`**。
 */
export function readSelectedFlow(
  documentText: string,
  flowId: string,
): FlowTarget | Array<{ where: string; message: string }> {
  const { targets, diagnostics } = listExistingFlows(documentText);
  if (diagnostics.length > 0) return diagnostics;
  const wanted = String(flowId ?? "").trim();
  if (!wanted) {
    return [{ where: "flowId", message: "没有选中流程；请先选择一个既有流程" }];
  }
  const hit = targets.find((one) => one.id === wanted);
  if (!hit) {
    const available = targets.map((one) => one.id).join("、") || "无";
    // 明确不退回 main：作者选中的 id 失效时静默改用 main 会改错流程
    return [{
      where: "flowId",
      message: `文档里没有流程 ${wanted}（可选：${available}）`,
    }];
  }
  return hit;
}
