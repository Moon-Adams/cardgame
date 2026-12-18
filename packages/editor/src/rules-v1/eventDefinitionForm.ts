/**
 * R176 后置74 第 1、2 步：事件定义的**纯作者表单**。
 *
 * PLAN 74①：
 * - `readEventDefinition(document, eventId)` → **唯一事件**与具名诊断；
 * - `createEventDefinitionDocument(document, draft)` /
 *   `updateEventDefinitionDocument(document, eventId, draft)` → **新 document**；
 * - `draft` 明确 `id`、`flowId`、`sourceState`、`targetState`、`priority`；
 * - **新 id trim 非空、全事件唯一**；**编辑现有 id 只读**（本批不偷偷改名）；
 * - flow 唯一，**两个状态都在该 flow.states 内**；
 * - `priority` **必须显式有限数值**，**`0` 合法**，`bool`/空字符串/`NaN` 拒绝；
 * - 错误**原 document 不变**且原文保留；
 * - 创建**仅追加一个 event**；**不创建流程/状态/调用**，**不推断首流程**；
 * - **0.2.2 显式新建 `segments` 两空数组**（表示已配置空段）；
 *   旧包先走 73 的显式升级动作。
 *
 * PLAN 74②：
 * - `update` 以原 `event`/`binding`/`control` **局部合并**，
 *   **未知扩展、`segments`、`condition` 完整保持**；
 * - 只改 `priority` 或**同 flow 的末尾目标**无需重写调用；
 * - 改 `flow`/`source` 时若**已有绑定调用** → **具名拒绝并指向受影响调用**；
 * - 已有 `condition.graph` 若会因 flow/source/target 改变而失配 → **拒绝并说明**；
 * - **本批不新增事件删除/改名按钮**。
 */

import { findTriggerSubscribers } from "./eventTriggerForm.ts";
import { SUPPORTED_SEGMENTS_SCHEMA_VERSIONS } from "./eventSegmentsForm.ts";

/** 目标候选契约版本（新建事件要显式写空的 segments）。 */
export const EVENTS_SCHEMA_VERSION = "0.2.2";

/**
 * 新建事件时**该写两空 segments** 的版本。
 *
 * 事件段由 0.2.2 引入，0.2.3（trigger）、0.2.4（quota）、0.2.5 及之后**继承**，
 * 所以这份清单与「保存事件段」的清单是**同一条规则**，直接复用，
 * 不再各写一份（原来这里只写 0.2.2/0.2.3，导致 0.2.4/0.2.5 新建的事件
 * 不带 `segments`，作者无法在其上配置支付/结果）。
 */
export const EVENTS_SEGMENT_VERSIONS: readonly string[] =
  SUPPORTED_SEGMENTS_SCHEMA_VERSIONS;
/** 作者填的一份事件草稿。 */
export interface EventDefinitionDraft {
  /** 事件 id（`create` 时要校验；`update` 时只读）。 */
  id: string;
  /** 所属流程 id。 */
  flowId: string;
  /** 源状态（`binding.state`）。 */
  sourceState: string;
  /** 末尾跳转目标（`control.transition`）。 */
  targetState: string;
  /** 优先级：**显式有限数值**，`0` 合法。 */
  priority: number;
}

/** 一条诊断，指向具体字段。 */
export interface EventDiagnostic {
  where: string;
  message: string;
}

/** 读取结果。 */
export interface EventDefinitionRead {
  ok: boolean;
  /** 找到的那个事件（`ok` 为真时一定存在）。 */
  event: Record<string, unknown> | null;
  draft: EventDefinitionDraft | null;
  /** 文档里可选的流程与它们的状态（供选择器）。 */
  flows: Array<{ flowId: string; states: string[] }>;
  diagnostics: EventDiagnostic[];
}

/** 写入结果：成功给新 document，失败**原样回**。 */
export interface EventWriteResult {
  ok: boolean;
  document: string;
  diagnostics: EventDiagnostic[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

/**
 * **唯一事件**：找不到/多于一个都给具名原因（**不靠 Map 覆盖**）。
 *
 * 与 `readEventDefinition` 用的是同一段逻辑，供 75 的检查/改名/删除复用。
 */
function uniqueEvent(
  doc: Record<string, unknown>,
  eventId: string,
): { event?: Record<string, unknown>; error?: string } {
  const events = asArray(doc.events).filter(isRecord);
  if (events.length === 0) return { error: "当前文档里还没有事件" };
  // **按原字符串精确匹配**，不 trim
  const matches = events.filter((event) => event.id === eventId);
  if (matches.length === 0) {
    return { error: `当前文档里没有事件「${eventId}」` };
  }
  if (matches.length > 1) {
    return { error: `事件「${eventId}」在文档里出现 ${matches.length} 次，无法确定用哪一个` };
  }
  return { event: matches[0]! };
}

function parseDocument(documentText: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(documentText);
    return isRecord(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/** 文档里的流程与状态（**按声明顺序**，不推断首项）。 */
export function listFlows(
  documentText: string,
): Array<{ flowId: string; states: string[] }> {
  const doc = parseDocument(documentText);
  if (doc === null) return [];
  const out: Array<{ flowId: string; states: string[] }> = [];
  for (const flow of asArray(doc.flows).filter(isRecord)) {
    const flowId = typeof flow.id === "string" ? flow.id : "";
    if (flowId === "") continue;
    out.push({
      flowId,
      states: asArray(flow.states).map((state) => String(state)),
    });
  }
  return out;
}

/** 文档里定义的所有事件 id（**按作者数组顺序**）。 */
export function listEventIds(documentText: string): string[] {
  const doc = parseDocument(documentText);
  if (doc === null) return [];
  return asArray(doc.events)
    .filter(isRecord)
    .map((event) => (typeof event.id === "string" ? event.id : ""))
    .filter((id) => id !== "");
}

/** 读一个事件。**不做 trim 匹配**（身份就是原字符串）。 */
export function readEventDefinition(
  documentText: string,
  eventId: string,
): EventDefinitionRead {
  const flows = listFlows(documentText);
  const empty: EventDefinitionRead = {
    ok: false, event: null, draft: null, flows, diagnostics: [],
  };
  const doc = parseDocument(documentText);
  if (doc === null) {
    return { ...empty, diagnostics: [{ where: "document", message: "当前文档不是合法 JSON 对象" }] };
  }
  const events = asArray(doc.events).filter(isRecord);
  // **按原字符串精确匹配**，不 trim
  const matches = events.filter((event) => event.id === eventId);
  if (matches.length === 0) {
    return { ...empty, diagnostics: [{ where: "eventId", message: `当前文档里没有事件「${eventId}」` }] };
  }
  if (matches.length > 1) {
    return { ...empty, diagnostics: [{ where: "eventId",
      message: `事件「${eventId}」在文档里出现 ${matches.length} 次，无法确定用哪一个` }] };
  }
  const event = matches[0]!;
  const flowId = typeof event.flowId === "string" ? event.flowId : "";
  const binding = isRecord(event.binding) ? event.binding : {};
  const control = isRecord(event.control) ? event.control : {};
  const sourceState = typeof binding.state === "string" ? binding.state : "";
  const targetState = typeof control.transition === "string" ? control.transition : "";
  const rawPriority = event.priority;
  let priority: number | null = null;
  if (typeof rawPriority === "number" && Number.isFinite(rawPriority)) {
    priority = rawPriority;
  }
  const diagnostics: EventDiagnostic[] = [];
  if (flowId === "") diagnostics.push({ where: "flowId", message: `事件「${eventId}」没有声明 flowId` });
  if (sourceState === "") diagnostics.push({ where: "binding.state", message: `事件「${eventId}」没有声明源状态` });
  if (targetState === "") diagnostics.push({ where: "control.transition", message: `事件「${eventId}」没有声明末尾目标` });
  if (priority === null) diagnostics.push({ where: "priority", message: `事件「${eventId}」没有有限数值优先级` });
  return {
    ok: diagnostics.length === 0,
    event,
    draft: { id: eventId, flowId, sourceState, targetState,
             priority: priority ?? Number.NaN },
    flows,
    diagnostics,
  };
}

/** 校验一份草稿；返回问题列表（空 = 合格）。 */
export function checkEventDraft(
  documentText: string,
  draft: EventDefinitionDraft,
  options: { mode: "create" | "update"; eventId?: string } = { mode: "create" },
): EventDiagnostic[] {
  const problems: EventDiagnostic[] = [];
  const doc = parseDocument(documentText);
  if (doc === null) {
    return [{ where: "document", message: "当前文档不是合法 JSON 对象" }];
  }
  const flows = listFlows(documentText);

  // **id**：create 时 trim 非空且全事件唯一；update 时只读
  if (options.mode === "create") {
    const rawId = typeof draft?.id === "string" ? draft.id : "";
    const trimmed = rawId.trim();
    if (trimmed === "") {
      problems.push({ where: "id", message: "事件 id 不能为空" });
    } else if (rawId !== trimmed) {
      // **trim 之后才能用**：前后空格不算身份的一部分
      problems.push({ where: "id",
        message: `事件 id 前后不能有空白（现在是「${rawId}」）` });
    } else if (listEventIds(documentText).includes(rawId)) {
      problems.push({ where: "id", message: `事件 id「${rawId}」已经存在，不能重复` });
    }
  } else {
    const wanted = options.eventId ?? "";
    if (typeof draft?.id === "string" && draft.id !== wanted) {
      // **编辑现有 id 只读**：本批不偷偷改名
      problems.push({ where: "id",
        message: "本批不支持修改事件 id（编辑时 id 只读）" });
    }
  }

  // **flow 必须唯一存在**：按**精确匹配数量**核，不是"取第一个同名的"
  const flowId = typeof draft?.flowId === "string" ? draft.flowId : "";
  const flowMatches = flows.filter((one) => one.flowId === flowId);
  const flow = flowMatches.length === 1 ? flowMatches[0]! : null;
  if (flowId === "") {
    problems.push({ where: "flowId", message: "必须选择所属流程" });
  } else if (flowMatches.length === 0) {
    problems.push({ where: "flowId", message: `流程「${flowId}」在文档里不存在` });
  } else if (flowMatches.length > 1) {
    // **同名流程不是权威**：多义就具名拒绝，不挑第一个
    problems.push({ where: "flowId",
      message: `流程「${flowId}」在文档里出现 ${flowMatches.length} 次，无法确定用哪一个` });
  } else if (flow !== null) {
    // **两个状态都要在那个 flow 的 states 内**
    for (const [label, value] of [
      ["binding.state", draft.sourceState],
      ["control.transition", draft.targetState],
    ] as const) {
      if (typeof value !== "string" || value === "") {
        problems.push({ where: label, message: "状态不能为空" });
      } else if (!flow.states.includes(value)) {
        problems.push({ where: label,
          message: `状态「${value}」不在流程「${flowId}」的状态里` });
      }
    }
  }

  // **priority 必须显式有限数值；0 合法；bool/空字符串/NaN 拒绝**
  const raw: unknown = draft?.priority;
  if (typeof raw === "boolean" || typeof raw === "string" || raw === null || raw === undefined) {
    problems.push({ where: "priority",
      message: "优先级必须是显式数值（布尔/文本/空值都不行）" });
  } else if (typeof raw !== "number") {
    problems.push({ where: "priority", message: "优先级必须是数值" });
  } else if (!Number.isFinite(raw)) {
    problems.push({ where: "priority", message: "优先级必须是有限数值（不能是 NaN/Infinity）" });
  }
  return problems;
}

/** 新建一个事件（**只追加一个 `event`**，不创建流程/状态/调用）。 */
export function createEventDefinitionDocument(
  documentText: string,
  draft: EventDefinitionDraft,
): EventWriteResult {
  const problems = checkEventDraft(documentText, draft, { mode: "create" });
  if (problems.length > 0) {
    return { ok: false, document: documentText, diagnostics: problems };
  }
  const doc = parseDocument(documentText)!;
  const next = JSON.parse(JSON.stringify(doc)) as Record<string, unknown>;
  const events = Array.isArray(next.events) ? next.events : [];
  const event: Record<string, unknown> = {
    id: draft.id,
    priority: draft.priority,
    flowId: draft.flowId,
    binding: { state: draft.sourceState },
    control: { transition: draft.targetState },
  };
  // **0.2.2 起显式新建 segments 两空数组**（= 已配置空段，不是"未配置"）
  // R196-83：0.2.3 同样承载事件段，两个版本都要写，不能只认 0.2.2。
  if (EVENTS_SEGMENT_VERSIONS.includes(String(next.schemaVersion))) {
    event.segments = { paymentInvocationIds: [], resultInvocationIds: [] };
  }
  next.events = [...asArray(events), event];
  return { ok: true, document: JSON.stringify(next, null, 2), diagnostics: [] };
}

/** 更新一个事件（**局部合并**，保留未知扩展与 `segments`/`condition`）。 */
export function updateEventDefinitionDocument(
  documentText: string,
  eventId: string,
  draft: EventDefinitionDraft,
): EventWriteResult {
  const read = readEventDefinition(documentText, eventId);
  if (read.event === null) {
    return { ok: false, document: documentText, diagnostics: read.diagnostics };
  }
  const problems = checkEventDraft(documentText, draft,
    { mode: "update", eventId });
  if (problems.length > 0) {
    return { ok: false, document: documentText, diagnostics: problems };
  }

  const original = read.event;
  const originalFlow = typeof original.flowId === "string" ? original.flowId : "";
  const originalBinding = isRecord(original.binding) ? original.binding : {};
  const originalSource = typeof originalBinding.state === "string" ? originalBinding.state : "";

  const flowChanged = draft.flowId !== originalFlow;
  const sourceChanged = draft.sourceState !== originalSource;
  // **R178-CONDITION01：target 变化也要进保护** —— 原来漏了这一个
  const originalControl = isRecord(original.control) ? original.control : {};
  const originalTarget = typeof originalControl.transition === "string"
    ? originalControl.transition : "";
  const targetChanged = draft.targetState !== originalTarget;

  // **条件图一致性：只要 flow/source/target 任一变化就核**
  // （不能只放在 flow/source 分支里 —— 同 flow 改 target 一样会让出口失配）
  if (flowChanged || sourceChanged || targetChanged) {
    const condition = original.condition;
    // **没有 graph 的 condition 扩展元数据保持**，不误判为图
    if (isRecord(condition) && isRecord(condition.graph)) {
      const graph = condition.graph;
      const exits = Array.isArray(graph.exits) ? graph.exits : null;
      if (exits === null) {
        // **未知图结构**：无法可靠维护 → 只对受影响操作具名拒绝并保原数据
        return {
          ok: false, document: documentText,
          diagnostics: [{
            where: "condition.graph",
            message: `事件「${eventId}」有条件图但结构无法识别；`
              + "改流程/源状态/末尾目标前请先处理条件",
          }],
        };
      }
      const problems: EventDiagnostic[] = [];
      exits.forEach((exit, index) => {
        if (!isRecord(exit)) return;
        const exitFlow = typeof exit.flow === "string" ? exit.flow : "";
        const exitState = typeof exit.state === "string" ? exit.state : "";
        const exitTarget = typeof exit.target === "string" ? exit.target : "";
        if (flowChanged && exitFlow === originalFlow && exitFlow !== "") {
          problems.push({
            where: `condition.graph.exits[${index}].flow`,
            message: `条件出口 #${index} 绑定在原流程「${originalFlow}」上，`
              + "改流程会失配；先处理条件再改",
          });
        }
        if (sourceChanged && exitState === originalSource && exitState !== "") {
          problems.push({
            where: `condition.graph.exits[${index}].state`,
            message: `条件出口 #${index} 绑定在原源状态「${originalSource}」上，`
              + "改源状态会失配；先处理条件再改",
          });
        }
        // **同 flow 改 target：出口若指向原目标就要拒绝**
        if (targetChanged && exitTarget === originalTarget && exitTarget !== "") {
          problems.push({
            where: `condition.graph.exits[${index}].target`,
            message: `条件出口 #${index} 的目标是「${originalTarget}」，`
              + "改末尾目标会失配；先处理条件再改",
          });
        }
      });
      if (problems.length > 0) {
        return { ok: false, document: documentText, diagnostics: problems };
      }
    }
  }

  if (flowChanged || sourceChanged) {
    // **改 flow/source 时若已有绑定调用 → 具名拒绝并指向受影响调用**
    const bound: string[] = [];
    for (const invocation of asArray(parseDocument(documentText)!.invocations).filter(isRecord)) {
      if (invocation.eventId === eventId) {
        const id = typeof invocation.id === "string" ? invocation.id : "";
        if (id !== "") bound.push(id);
      }
    }
    if (bound.length > 0) {
      return {
        ok: false,
        document: documentText,
        diagnostics: [{
          where: flowChanged ? "flowId" : "binding.state",
          message: `事件「${eventId}」已绑定调用 ${bound.join(", ")}；`
            + "改流程或源状态会把这些调用留在旧归属，先调整它们再改",
        }],
      };
    }
    // 条件图的失配已由上面的 CONDITION01 精确核处理；
    // 这里不再按"有没有 condition"粗粒度一刀切。
  }

  const doc = parseDocument(documentText)!;
  const next = JSON.parse(JSON.stringify(doc)) as Record<string, unknown>;
  const target = asArray(next.events).filter(isRecord)
    .find((event) => event.id === eventId)!;
  // **局部合并**：只动被支持编辑的字段
  target.flowId = draft.flowId;
  target.priority = draft.priority;
  target.binding = { ...(isRecord(target.binding) ? target.binding : {}),
                     state: draft.sourceState };
  target.control = { ...(isRecord(target.control) ? target.control : {}),
                     transition: draft.targetState };
  // 未知扩展、segments、condition **原样保留**
  return { ok: true, document: JSON.stringify(next, null, 2), diagnostics: [] };
}


// ============ R179-75：事件引用检查 / 显式改名 / 显式删除 ============
//
// **已支持的正式引用字段**（本模块唯一承认的事件外部引用）：
//   - `invocations[].eventId`  —— 调用归属哪个事件（精确字符串匹配）
//
// **不是事件引用**（不要当引用重写）：
//   - `event.segments.paymentInvocationIds` / `resultInvocationIds`
//     —— 它们引用**调用 id**，事件改名不影响它们；
//   - `condition.graph` 与其他未知扩展 —— **保持原字节**，
//     不做递归同名字符串替换。

/** 一条事件的调用引用。 */
export interface EventInvocationReference {
  /** 调用 id（可能为空：坏数据也要能报出来）。 */
  id: string;
  /** 调用在 `invocations` 里的下标。 */
  index: number;
  /** 调用声明的 flowId。 */
  flowId: string;
}

/** `inspectEventReferences` 的结果——**只读，无隐藏修复**。 */
export interface EventReferenceReport {
  ok: boolean;
  eventId: string;
  /** 事件的 flowId（找到唯一事件时给）。 */
  flowId: string;
  /** 精确匹配 `eventId` 的调用。 */
  invocations: EventInvocationReference[];
  diagnostics: EventDiagnostic[];
}

/**
 * R179-75①：**纯引用检查**。
 *
 * 输出唯一事件与 `invocations` 中**精确 `eventId` 匹配**的 `{id,index,flowId}`。
 * **空/缺失/重复事件拒绝**（不靠 Map 覆盖）；
 * 与 74 共用同一 JSON 读取与诊断结构。
 */
export function inspectEventReferences(
  documentText: string,
  eventId: string,
): EventReferenceReport {
  const empty: EventReferenceReport = {
    ok: false, eventId, flowId: "", invocations: [], diagnostics: [],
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
  const flowId = typeof found.event.flowId === "string" ? found.event.flowId : "";
  const references: EventInvocationReference[] = [];
  asArray(doc.invocations).forEach((invocation, index) => {
    if (!isRecord(invocation)) return;
    // **精确字符串匹配**：不 trim、不做大小写折叠
    if (invocation.eventId !== eventId) return;
    references.push({
      id: typeof invocation.id === "string" ? invocation.id : "",
      index,
      flowId: typeof invocation.flowId === "string" ? invocation.flowId : "",
    });
  });
  return { ok: true, eventId, flowId, invocations: references, diagnostics: [] };
}

/** 改名 / 删除的返回：成功给新文本，失败**原样回**。 */
export interface EventTextResult {
  ok: boolean;
  documentText: string;
  diagnostics: EventDiagnostic[];
}

/**
 * R179-75②：**显式改名**。
 *
 * - `oldId` 必须**唯一存在**；`newId` **trim 非空且无冲突**；
 * - **`newId === oldId` 视为无变化**（成功且文本不变）；
 * - 成功时在**一个副本**里改事件 `id` 及**所有匹配 `invocations[].eventId`**；
 * - **保**其他字段、调用 id、`segments` 两数组**顺序与重复**、`condition` 及扩展；
 * - 错误返回**原文本**。
 */
export function renameEventDefinitionDocument(
  documentText: string,
  oldId: string,
  newId: string,
): EventTextResult {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return { ok: false, documentText,
             diagnostics: [{ where: "document", message: "当前文档不是合法 JSON 对象" }] };
  }
  const found = uniqueEvent(doc, oldId);
  if (found.event === undefined) {
    return { ok: false, documentText,
             diagnostics: [{ where: "eventId", message: found.error! }] };
  }
  const rawNew = typeof newId === "string" ? newId : "";
  const trimmed = rawNew.trim();
  if (trimmed === "") {
    return { ok: false, documentText,
             diagnostics: [{ where: "id", message: "新事件 id 不能为空" }] };
  }
  if (rawNew !== trimmed) {
    return { ok: false, documentText,
             diagnostics: [{ where: "id",
               message: `新事件 id 前后不能有空白（现在是「${rawNew}」）` }] };
  }
  if (trimmed === oldId) {
    // **自己同名 = 无变化**
    return { ok: true, documentText, diagnostics: [] };
  }
  const clash = asArray(doc.events).filter(isRecord)
    .filter((event) => event.id === trimmed);
  if (clash.length > 0) {
    return { ok: false, documentText,
             diagnostics: [{ where: "id",
               message: `事件 id「${trimmed}」已经存在，不能改名冲突` }] };
  }

  // **一个副本**里改：事件 id + 所有匹配调用的 eventId + **订阅方的 trigger.eventId**
  const next = JSON.parse(JSON.stringify(doc)) as Record<string, unknown>;
  const targetEvent = asArray(next.events).filter(isRecord)
    .find((event) => event.id === oldId)!;
  targetEvent.id = trimmed;
  for (const invocation of asArray(next.invocations).filter(isRecord)) {
    if (invocation.eventId === oldId) invocation.eventId = trimmed;
  }
  // **R196-83**：改名要**顺着真实引用**改订阅，不做全文替换。
  // 只动 `trigger.eventId === oldId` 的那些事件，其余一个字节都不碰。
  for (const event of asArray(next.events).filter(isRecord)) {
    const trigger = event.trigger;
    if (!isRecord(trigger)) continue;
    if (trigger.eventId === oldId) trigger.eventId = trimmed;
  }
  return { ok: true, documentText: JSON.stringify(next, null, 2), diagnostics: [] };
}

/**
 * R179-75③：**显式删除**。
 *
 * - **精确删除唯一下标**；
 * - **仅当无 `invocation` 引用**，否则**具名拒绝并列调用**；
 * - 删除会同时删掉该事件自己的 `segments`/`condition`；
 * - **其他事件与 `invocations` 不变**；**不级联删除调用**。
 */
export function removeEventDefinitionDocument(
  documentText: string,
  eventId: string,
): EventTextResult {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return { ok: false, documentText,
             diagnostics: [{ where: "document", message: "当前文档不是合法 JSON 对象" }] };
  }
  const found = uniqueEvent(doc, eventId);
  if (found.event === undefined) {
    return { ok: false, documentText,
             diagnostics: [{ where: "eventId", message: found.error! }] };
  }
  const references = inspectEventReferences(documentText, eventId);
  if (references.invocations.length > 0) {
    const listed = references.invocations
      .map((one) => (one.id === "" ? `#${one.index}` : one.id))
      .join(", ");
    return { ok: false, documentText,
             diagnostics: [{ where: "invocations",
               message: `事件「${eventId}」仍被调用 ${listed} 引用：`
                 + "先在事件段里清掉它、再删除这些调用，才能删事件" }] };
  }
  // **R196-83**：被 `event.trigger` 订阅的来源事件也不能删 —— 否则订阅悬空。
  // 列出**订阅方与段**，让作者能顺着去清；**不级联改别人的 trigger**。
  const subscribers = findTriggerSubscribers(documentText, eventId);
  if (subscribers.length > 0) {
    const listed = subscribers
      .map((one) => `${one.subscriberId || "(无 id)"}(${one.segment})`)
      .join(", ");
    return { ok: false, documentText,
             diagnostics: [{ where: "trigger",
               message: `事件「${eventId}」仍被 ${listed} 的发生订阅引用：`
                 + "先在那些事件里清除订阅，才能删这个来源事件" }] };
  }

  const next = JSON.parse(JSON.stringify(doc)) as Record<string, unknown>;
  const events = asArray(next.events);
  const index = events.findIndex((event) => isRecord(event) && event.id === eventId);
  next.events = events.filter((_, position) => position !== index);
  return { ok: true, documentText: JSON.stringify(next, null, 2), diagnostics: [] };
}
