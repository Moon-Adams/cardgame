/**
 * EC-NEXT-20 20-1：**状态改名并同步明确引用**（纯函数）。
 *
 * 语义（round93 执行计划）：
 * - 改**所选 flow 中同一状态名的全部出现位置**；顺序与出现次数保持；
 *   入口若同名也改名而**不换入口位置**；
 * - 不同流程的同名状态**独立**；
 * - 新名 trim 后非空，**不能碰撞本流程其他状态名**；原名允许成功不变；
 * - 状态列表项不是同名 `RealState` 定义，**定义 id / 读取对象 / 旧日志不随本操作改名**。
 *
 * 引用更新范围（与 18 的删除检查、当前 `compile.py` 的消费一致）：
 * 1. 目标 `flow.states`：所有 `=== stateId` 的项替换；
 * 2. `queries`/`patterns` 的 `expression.exits`：仅 `exit.flow === flowId` 时替换匹配的 `state`/`target`；
 * 3. 目标 `flow.inputRounds`：匹配的 `stateId` 替换；
 * 4. `invocations` 中 `flowId === 目标流程` → 经 `eventId` 取 `events`，更新匹配的
 *    `binding.state` / `control.transition`。
 *
 * **共享事件边界**：若要改的同一 event **还被其他 flow 的 invocation 引用**，
 * 单流程改名会影响另一流程 → **拒绝整个改名**并保留文档；
 * 不给另一流程偷偷改状态，也不自动复制事件/调用。普通未涉及状态改名的共享事件无需拒绝。
 */

import type { AuthorPackage } from "@cardgame/project-model/rules-v1";
import { planEventConditionStateRename } from "./eventConditionReferences.ts";

interface LooseRecord {
  [key: string]: unknown;
}

function asArray(value: unknown): LooseRecord[] {
  return Array.isArray(value) ? (value as LooseRecord[]) : [];
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** 与现有补丁同一形状的定位错误。 */
function fail(where: string, message: string): never {
  throw new Error(`${where}: ${message}`);
}

/**
 * 在**候选深拷贝**上完成状态改名；失败抛定位错误（调用方据此保留原文档）。
 *
 * @param document 作者包（不会被就地修改——内部先深拷贝）
 */
/** 取一个纯对象（非对象给 null）；**不复制**，改动会落到原文档副本上。 */
function asPlain(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>) : null;
}

/** 是否是纯对象（排除 null 与数组）。 */
function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function renameFlowStateDocument(
  document: AuthorPackage,
  flowId: string,
  stateId: string,
  newId: string,
): AuthorPackage {
  const doc = JSON.parse(JSON.stringify(document)) as LooseRecord;

  const wantedFlow = text(flowId).trim();
  if (!wantedFlow) fail("flowId", "需要明确的流程 id");
  const oldName = text(stateId);
  if (!oldName) fail("stateId", "需要明确的状态名");
  const nextName = text(newId).trim();
  if (!nextName) fail("newId", "新状态名不能为空");

  const flows = asArray(doc.flows);
  const flow = flows.find((one) => text(one.id) === wantedFlow);
  if (!flow) fail("flowId", `流程不存在：${wantedFlow}`);

  const states = asArray(flow.states).map(text);
  if (!states.includes(oldName)) {
    fail("stateId", `流程 ${wantedFlow} 里没有状态 ${oldName}`);
  }
  if (nextName !== oldName && states.includes(nextName)) {
    fail("newId", `流程 ${wantedFlow} 里已有状态 ${nextName}`);
  }
  if (nextName === oldName) {
    // 原名：成功且内容不变
    return doc as unknown as AuthorPackage;
  }

  // ==========================================================================
  // **第一阶段：只收集受影响事件，不改任何引用。**
  //
  // R180-STATE01：原来"直接枚举"接在旧扫描**之前**并已经改了 binding/control，
  // 后置的共享检查再用 `=== oldName` 就再也匹配不到 —— **共享保护静默失效**；
  // 而且 rename 完全没检查 `condition.graph`。
  // 现在两条路径**合并成同一个工作集**，校验全部通过后才动文档。
  // ==========================================================================
  const events = asArray(doc.events);
  const eventsById = new Map<string, LooseRecord>();
  for (const event of events) {
    const id = text(event.id);
    if (id) eventsById.set(id, event);
  }

  /** 受影响事件：id → 事件（按身份去重，保首次出现顺序）。 */
  const affected = new Map<string, LooseRecord>();

  const noteAffected = (event: LooseRecord): void => {
    const id = text(event.id);
    if (id === "") return;
    if (affected.has(id)) return;
    const binding = asPlain(event.binding);
    const control = asPlain(event.control);
    const hitsBinding = binding !== null && text(binding.state) === oldName;
    const hitsControl = control !== null && text(control.transition) === oldName;
    if (!hitsBinding && !hitsControl) return;
    affected.set(id, event);
  };

  // 路径 A：**直接按 `event.flowId` 枚举**（覆盖零调用事件）
  for (const event of events) {
    if (text(event.flowId) !== wantedFlow) continue;
    noteAffected(event);
  }
  // 路径 B：**旧路径**（没有显式 flow 的受支持调用仍按 invocation.flowId 归属）
  for (const invocation of asArray(doc.invocations)) {
    if (text(invocation.flowId) !== wantedFlow) continue;
    const event = eventsById.get(text(invocation.eventId));
    if (event) noteAffected(event);
  }

  // ==========================================================================
  // **第二阶段：在统一工作集上校验，任一项不过就整次取消（文档未被触碰）。**
  // ==========================================================================
  /** 已算好的条件图计划：eventId → 新图（只在 `changed` 时收录）。 */
  const conditionPlans = new Map<string, unknown>();

  for (const [eventId, event] of affected) {
    // ---- 条件图：**先收全成功计划**（R184-77②）----
    // 原来"有图就拒"是 75 的安全默认；76 之后条件成了内联快照，
    // 改名若不同步它，快照就会与 event.binding/control 脱节。
    // 现在交给纯 helper 精确维护；**任何事件计划失败 → 整次改名取消**。
    const plan = planEventConditionStateRename(event, wantedFlow, oldName, nextName);
    if (!plan.ok) {
      const first = plan.diagnostics[0];
      fail("eventId",
        `事件 ${eventId} 的条件图无法随改名维护：`
        + `${first?.where ?? "condition"}：${first?.message ?? "未知原因"}`
        + "（整次改名取消，文档与其他引用都未变）");
    }
    if (plan.changed) conditionPlans.set(eventId, plan.graph);
  }

  for (const [eventId] of affected) {
    // ---- 共享事件：同一事件还被**其他流程**的调用引用 → 原子拒绝 ----
    const others = asArray(doc.invocations)
      .filter((one) => text(one.eventId) === eventId
        && text(one.flowId) !== wantedFlow
        && text(one.flowId) !== "")
      .map((one) => `${text(one.id)}（流程 ${text(one.flowId)}）`);
    if (others.length > 0) {
      fail("eventId",
        `事件 ${eventId} 还被其他流程的调用使用：${others.join("、")}`
        + "——单流程改名会影响它们，故整次改名取消");
    }
  }

  // ==========================================================================
  // **第三阶段：校验全过，才在副本里改写。**
  // ==========================================================================

  // ---- ① 目标 flow.states：全部出现位置替换（顺序/数量保持）----
  flow.states = asArray(flow.states)
    .map((one) => (text(one) === oldName ? nextName : one));

  // ---- ② queries / patterns 的 exits（仅 flow 匹配时）----
  for (const collection of ["queries", "patterns"] as const) {
    for (const entry of asArray(doc[collection])) {
      const expression = entry.expression as LooseRecord | undefined;
      if (!expression) continue;
      for (const exit of asArray(expression.exits)) {
        if (text(exit.flow) !== wantedFlow) continue;
        if (text(exit.state) === oldName) exit.state = nextName;
        if (text(exit.target) === oldName) exit.target = nextName;
      }
    }
  }

  // ---- ③ 目标 flow.inputRounds ----
  for (const round of asArray(flow.inputRounds)) {
    if (text(round.stateId) === oldName) round.stateId = nextName;
  }

  // ---- ④ 每个受影响事件**只处理一次**（集合已去重）----
  for (const event of affected.values()) {
    const binding = asPlain(event.binding);
    const control = asPlain(event.control);
    if (binding !== null && text(binding.state) === oldName) {
      binding.state = nextName;
    }
    if (control !== null && text(control.transition) === oldName) {
      control.transition = nextName;
    }
  }

  // ---- ⑤ 条件图快照：**与 binding/control 同一次提交**----
  for (const [eventId, graph] of conditionPlans) {
    const event = affected.get(eventId);
    if (!event) continue;
    const condition = asPlain(event.condition);
    if (condition === null) continue;
    // 直接换成 helper 给的副本（节点/扩展/其他字段都已在其中）
    condition.graph = graph;
  }

  return doc as unknown as AuthorPackage;
}
