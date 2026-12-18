/**
 * EC-NEXT-18 18-2：**删除一个未被引用的非入口状态项**（纯模块）。
 *
 * 语义（round92 执行计划）：
 * - 按**明确 flowId + 列表下标**删除**一个出现位置**；
 * - **首项入口本片保留**（要删原入口项，先用已有排序改变入口）；
 * - 不删同名 RealState 定义，**不级联删**出口/输入/事件；
 * - 若**同名状态仍在列表中**，引用仍有效，可直接返回；
 * - 删**最后一个出现位置**前检查实际支持的引用，**列来源并拒绝**，不自动改目标。
 *
 * 引用收集范围（按现有编译器，where 给实际来源）：
 * 1. `queries` 与 `patterns` 各条 `expression.exits` 中，`exit.flow === flowId` 的 `state`/`target`；
 * 2. 所选 flow 的 `inputRounds[].stateId`；
 * 3. `invocations` 中 `flowId === 所选流程` 的条目 → 经 `eventId` 找 `events`：
 *    `event.binding.state` 与 `event.control.transition`。
 *
 * **不**把其他流程的同名状态、任意字符串或对象定义 id 视作引用；
 * 不新增全局引用框架。
 */

import type { AuthorPackage } from "@cardgame/project-model/rules-v1";
import { readFlowForm, removeState } from "./flowForm.ts";

export interface StateRemovalDiagnostic {
  where: string;
  message: string;
}

export interface InspectStateRemovalResult {
  /** 成功时是新的 states 数组；失败为 `null`。 */
  states: string[] | null;
  diagnostics: StateRemovalDiagnostic[];
}

interface LooseRecord {
  [key: string]: unknown;
}

/** 是否是纯对象（排除 null 与数组）。 */
function isPlain(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}


function asArray(value: unknown): LooseRecord[] {
  return Array.isArray(value) ? (value as LooseRecord[]) : [];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/**
 * 检查「删除 `flowId` 的第 `index` 个状态出现位置」是否可行。
 *
 * 可行时返回新的 states（保留顺序与其他出现位置）；不可行时 `states: null` 并给出定位诊断。
 * **不修改入参**。
 */
export function inspectStateRemoval(
  document_: AuthorPackage,
  flowId: string,
  index: number,
): InspectStateRemovalResult {
  const doc = document_ as unknown as LooseRecord;
  const wantedFlow = text(flowId).trim();
  if (!wantedFlow) {
    return {
      states: null,
      diagnostics: [{ where: "flowId", message: "需要明确的流程 id" }],
    };
  }

  const flows = asArray(doc.flows);
  const flow = flows.find((one) => text(one.id) === wantedFlow);
  if (!flow) {
    return {
      states: null,
      diagnostics: [{ where: "flowId", message: `流程不存在：${wantedFlow}` }],
    };
  }

  const form = readFlowForm(flow as never);
  if (!Number.isInteger(index) || index <= 0) {
    return {
      states: null,
      diagnostics: [{
        where: "index",
        message: "入口项（第 0 项）本片不删除；请先用排序改变入口，或选择其他出现位置",
      }],
    };
  }
  if (index >= form.states.length) {
    return {
      states: null,
      diagnostics: [{
        where: "index",
        message: `状态下标越界：${index}（共 ${form.states.length} 项）`,
      }],
    };
  }

  const removed = form.states[index]!;
  const next = removeState(form, index).states;

  // 同名状态仍在列表中 → 引用仍有效，可直接删
  if (next.includes(removed)) {
    return { states: next, diagnostics: [] };
  }

  // 这是**最后一个出现位置**：检查已支持的引用
  const sources: string[] = [];

  // ① queries 与 patterns 的出口 state/target
  for (const collection of ["queries", "patterns"] as const) {
    for (const entry of asArray(doc[collection])) {
      const id = text(entry.id);
      const expression = entry.expression as LooseRecord | undefined;
      for (const exit of asArray(expression?.exits)) {
        if (text(exit.flow) !== wantedFlow) continue;
        if (text(exit.state) === removed) {
          sources.push(`${collection} ${id} 的出口 ${text(exit.id)} 的 state`);
        }
        if (text(exit.target) === removed) {
          sources.push(`${collection} ${id} 的出口 ${text(exit.id)} 的 target`);
        }
      }
    }
  }

  // ② 所选流程的输入轮次
  for (const round of asArray(flow.inputRounds)) {
    if (text(round.stateId) === removed) {
      sources.push(`流程 ${wantedFlow} 的输入轮次 ${text(round.id)} 的 stateId`);
    }
  }

  // ③ 该流程的调用 → 事件的 binding.state / control.transition
  const eventsById = new Map<string, LooseRecord>();
  for (const event of asArray(doc.events)) {
    const id = text(event.id);
    if (id) eventsById.set(id, event);
  }
  // R179-75④：**直接按 `event.flowId` 枚举事件**（覆盖 74 新建的零调用事件）——
  // 原来只经 invocations 反查，零调用事件引用的最后状态被删掉时不会被发现。
  for (const event of asArray(doc.events)) {
    if (!isPlain(event)) continue;
    if (text(event.flowId) !== wantedFlow) continue;
    const eventId = text(event.id);
    if (eventId === "") continue;
    const binding = isPlain(event.binding) ? event.binding : null;
    const control = isPlain(event.control) ? event.control : null;
    const usesSource = binding !== null && text(binding.state) === removed;
    const usesTarget = control !== null && text(control.transition) === removed;
    if (!usesSource && !usesTarget) continue;
    // **已有 condition.graph**：本批**具名拒绝并指向事件**，保图原字节
    if (isPlain(event.condition) && isPlain(event.condition.graph)) {
      return {
        states: null,
        diagnostics: [{
          where: "stateId",
          message: `事件 ${eventId} 带条件图，删除状态 ${removed} 会改变它的解释；`
            + "先在条件里处理该出口再删",
        }],
      };
    }
    sources.push(usesSource
      ? `事件 ${eventId} 的 binding.state`
      : `事件 ${eventId} 的 control.transition`);
  }

  for (const invocation of asArray(doc.invocations)) {
    if (text(invocation.flowId) !== wantedFlow) continue;
    const event = eventsById.get(text(invocation.eventId));
    if (!event) continue;
    const binding = event.binding as LooseRecord | undefined;
    if (text(binding?.state) === removed) {
      sources.push(`调用 ${text(invocation.id)} 绑定事件 ${text(event.id)} 的 binding.state`);
    }
    const control = event.control as LooseRecord | undefined;
    if (text(control?.transition) === removed) {
      sources.push(`调用 ${text(invocation.id)} 绑定事件 ${text(event.id)} 的 control.transition`);
    }
  }

  if (sources.length > 0) {
    return {
      states: null,
      diagnostics: [{
        where: "state",
        message: `状态 ${removed} 仍被引用，不能删除——${sources.join("；")}`,
      }],
    };
  }

  return { states: next, diagnostics: [] };
}
