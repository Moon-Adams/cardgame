/**
 * R196-83：事件发生订阅（`event.trigger`）的**作者局部操作**。
 *
 * 契约（0.2.3 候选，B 已发布）：
 * `trigger = { kind: "region_segment_committed", eventId, segment: "payment" | "result" }`
 * ——三个字段必填、`additionalProperties: false`；**缺 trigger = 未配置**。
 *
 * 三条纪律（沿用既有事件表单的约定）：
 * 1. **只改当前事件的 `trigger`**，不碰别的字段、不做全文替换；
 * 2. **草稿保存 `baseDocument`**：失败时原文与草稿都不变，用户能看清自己在改什么；
 * 3. **引用维护不在这里猜**：删除/改名由既有的事件表单负责，
 *    本模块只提供「谁订阅了我」的**只读**查询给那边用。
 */

/**
 * 能承载 `trigger` 的**单一来源**（PLAN EC-NEXT-R288-TRIGGER 第 1 条）。
 *
 * **原来这里写死 `"0.2.3"` 并做精确相等判断** —— 于是 0.2.6/0.2.9 的工程
 * 配订阅会被**拒绝并要求降到 0.2.3**（QA-EC83-VERSION01）。
 * 现在改由项目模型的 `supportsEventTrigger` 判断；那份声明又来自 B 发布的
 * `event-trigger-versions.json`，与 Python 编译器、服务端读**同一份**。
 *
 * `TRIGGER_SCHEMA_VERSION` 只保留"订阅首次出现的格式版本"这一语义给既有引用，
 * **不再参与能否写入的判断**。
 */
export const TRIGGER_SCHEMA_VERSION = "0.2.3";

/** 能承载**事件段**的版本（`trigger` 只是段的订阅方，段本身 0.2.2 就有）。 */
/** **C279**：与 `SUPPORTED_SEGMENTS_SCHEMA_VERSIONS` 对齐（见同处注释）。 */
export const SEGMENTS_SCHEMA_VERSIONS = [
  "0.2.2", "0.2.3", "0.2.4", "0.2.5", "0.2.6", "0.2.9", "0.2.11"
] as const;

import { supportsEventTrigger, eventTriggerVersionList }
  from "../../../project-model/src/rules-v1/eventTriggerVersions.ts";

/** 契约里唯一允许的 `kind`。 */
export const TRIGGER_KIND = "region_segment_committed" as const;

/** 契约里唯一允许的两个段。 */
export const TRIGGER_SEGMENTS = ["payment", "result"] as const;
export type TriggerSegment = (typeof TRIGGER_SEGMENTS)[number];

export interface TriggerDiagnostic {
  where: string;
  message: string;
}

/** 作者在表单里填的东西（`eventId`/`segment` 空串代表"没选"）。 */
export interface EventTriggerDraft {
  /** **草稿基于哪份文档**：读的时候记下，应用时不符就拒绝。 */
  baseDocument: string;
  eventId: string;
  segment: string;
}

export interface EventTriggerRead {
  ok: boolean;
  /** 当前是否已配置（`trigger` 存在即为已配置）。 */
  configured: boolean;
  kind: string;
  eventId: string;
  segment: string;
  /** 是否有 `trigger` 字段（**未配置**与"配置为空"是两件事）。 */
  present: boolean;
  diagnostics: TriggerDiagnostic[];
}

export interface EventTriggerWriteResult {
  ok: boolean;
  /** 成功时是新文档；失败时**原样回**传进来的那份。 */
  documentText: string;
  diagnostics: TriggerDiagnostic[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseDocument(documentText: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(documentText);
    return isRecord(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/**
 * 找**唯一**事件；找不到或有重名都给具名错误（不靠 Map 覆盖）。
 */
function uniqueEvent(
  doc: Record<string, unknown>,
  eventId: string,
): { event?: Record<string, unknown>; index?: number; error?: string } {
  const events = Array.isArray(doc.events) ? doc.events : [];
  const hits: number[] = [];
  events.forEach((one, index) => {
    if (!isRecord(one)) return;
    if (one.id === eventId) hits.push(index);
  });
  if (hits.length === 0) return { error: `找不到事件 ${eventId}` };
  if (hits.length > 1) {
    return { error: `事件 ${eventId} 出现了 ${hits.length} 次，重名无法唯一定位` };
  }
  const index = hits[0];
  if (index === undefined) return { error: `找不到事件 ${eventId}` };
  return { event: events[index] as Record<string, unknown>, index };
}

/** 文档声明的版本（读不到就当空串，由调用方判断）。 */
function schemaVersionOf(doc: Record<string, unknown>): string {
  return typeof doc.schemaVersion === "string" ? doc.schemaVersion : "";
}

/**
 * 读当前事件的 `trigger`（**只读**）。
 *
 * `present=false` 表示**未配置**；这与"配置了但值不合法"是两件事，
 * 后者会把 `ok` 置假并给具名诊断。
 */
export function readEventTrigger(
  documentText: string,
  eventId: string,
): EventTriggerRead {
  const empty: EventTriggerRead = {
    ok: false, configured: false, kind: "", eventId: "",
    segment: "", present: false, diagnostics: [],
  };
  const doc = parseDocument(documentText);
  if (doc === null) {
    return { ...empty,
             diagnostics: [{ where: "document", message: "当前文档不是合法 JSON 对象" }] };
  }
  const found = uniqueEvent(doc, eventId);
  if (found.event === undefined || found.index === undefined) {
    return { ...empty, diagnostics: [{ where: "eventId", message: found.error! }] };
  }
  if (!Object.prototype.hasOwnProperty.call(found.event, "trigger")) {
    // **未配置**：这是合法状态，不是错误
    return { ...empty, ok: true, present: false, configured: false };
  }
  const raw = found.event.trigger;
  if (!isRecord(raw)) {
    return { ...empty, present: true,
             diagnostics: [{ where: "trigger",
                             message: "trigger 必须是对象；未配置请省略字段" }] };
  }
  const kind = typeof raw.kind === "string" ? raw.kind : "";
  const sourceId = typeof raw.eventId === "string" ? raw.eventId : "";
  const segment = typeof raw.segment === "string" ? raw.segment : "";
  const diagnostics: TriggerDiagnostic[] = [];
  const unknown = Object.keys(raw).filter(
    (key) => !["kind", "eventId", "segment"].includes(key));
  if (unknown.length > 0) {
    diagnostics.push({ where: "trigger",
                       message: `trigger 含未知字段 ${unknown.join("、")}；`
                         + "只允许 kind/eventId/segment" });
  }
  if (kind !== TRIGGER_KIND) {
    diagnostics.push({ where: "trigger.kind",
                       message: `kind 只支持 "${TRIGGER_KIND}"` });
  }
  if (sourceId === "") {
    diagnostics.push({ where: "trigger.eventId", message: "eventId 不能为空" });
  }
  if (!(TRIGGER_SEGMENTS as readonly string[]).includes(segment)) {
    diagnostics.push({ where: "trigger.segment",
                       message: `segment 只支持 ${TRIGGER_SEGMENTS.join("/")}` });
  }
  return {
    ok: diagnostics.length === 0,
    configured: true,
    present: true,
    kind, eventId: sourceId, segment,
    diagnostics,
  };
}

/** 草稿是否填完整（表单按钮可用性用它，不用它做最终校验）。 */
export function isTriggerDraftComplete(draft: EventTriggerDraft): boolean {
  return draft.eventId !== ""
    && (TRIGGER_SEGMENTS as readonly string[]).includes(draft.segment);
}

/**
 * 应用草稿：**只改当前事件的 `trigger`**。
 *
 * 失败时 `documentText` **原样回**，草稿本身不被修改（调用方拿着的那份还是原样），
 * 于是「失败原文/草稿不变」是结构上成立的，不靠调用方自觉。
 */
export function applyEventTrigger(
  documentText: string,
  eventId: string,
  draft: EventTriggerDraft,
): EventTriggerWriteResult {
  const reject = (where: string, message: string): EventTriggerWriteResult => ({
    ok: false, documentText, diagnostics: [{ where, message }],
  });

  // ① **草稿必须基于当前文档**：不符就拒绝，避免在过期草稿上落盘
  if (draft.baseDocument !== documentText) {
    return reject("draft",
                  "草稿不是基于当前文档；请重新读取后再改（防止旧草稿覆盖新改动）");
  }
  const doc = parseDocument(documentText);
  if (doc === null) return reject("document", "当前文档不是合法 JSON 对象");

  // ② **版本门**：沿共享的能力声明判断（不再"必须恰好 0.2.3"）。
  //
  // 旧版本仍要给**具名诊断 + 原文**（PLAN 第 2 条：「0.2.2 或未知版本写入须给
  // 字段诊断与原文」）；信息是"这个版本不行 + 哪些行"，不再让人降级到 0.2.3。
  const version = schemaVersionOf(doc);
  if (!supportsEventTrigger(version)) {
    return reject("schemaVersion",
                  `旧契约 ${version || "(未声明)"} 不能承载事件发生订阅（trigger）；`
                  + `可承载的版本：${eventTriggerVersionList()}`);
  }

  const found = uniqueEvent(doc, eventId);
  if (found.event === undefined || found.index === undefined) {
    return reject("eventId", found.error!);
  }

  // ③ **草稿自身的形状**
  if (!isTriggerDraftComplete(draft)) {
    return reject("draft",
                  `草稿不完整：需要来源事件与段（${TRIGGER_SEGMENTS.join("/")}）`);
  }
  // ④ **来源事件必须存在**（自订阅允许：来源可以是本事件）
  const events = Array.isArray(doc.events) ? doc.events : [];
  const knownIds = new Set<string>();
  events.forEach((one) => {
    if (isRecord(one) && typeof one.id === "string" && one.id !== "") {
      knownIds.add(one.id);
    }
  });
  if (!knownIds.has(draft.eventId)) {
    return reject("trigger.eventId",
                  `来源事件 ${draft.eventId} 不存在（订阅必须指向本包的事件定义）`);
  }

  // ⑤ **只改这一个字段**：复制数组与该事件，其余原样
  const nextEvents = events.slice();
  const nextEvent: Record<string, unknown> = { ...found.event };
  nextEvent.trigger = {
    kind: TRIGGER_KIND,
    eventId: draft.eventId,
    segment: draft.segment,
  };
  nextEvents[found.index!] = nextEvent;
  const nextDoc: Record<string, unknown> = { ...doc, events: nextEvents };
  return { ok: true, documentText: JSON.stringify(nextDoc, null, 2), diagnostics: [] };
}

/**
 * 清除订阅：**删掉 `trigger` 字段本身**（未配置才是"没有这个字段"）。
 *
 * 不写 `null`、不写空对象 —— 契约里那两个都非法。
 */
export function clearEventTrigger(
  documentText: string,
  eventId: string,
  draft: EventTriggerDraft,
): EventTriggerWriteResult {
  const reject = (where: string, message: string): EventTriggerWriteResult => ({
    ok: false, documentText, diagnostics: [{ where, message }],
  });
  if (draft.baseDocument !== documentText) {
    return reject("draft", "草稿不是基于当前文档；请重新读取后再改");
  }
  const doc = parseDocument(documentText);
  if (doc === null) return reject("document", "当前文档不是合法 JSON 对象");
  const found = uniqueEvent(doc, eventId);
  if (found.event === undefined || found.index === undefined) {
    return reject("eventId", found.error!);
  }
  if (!Object.prototype.hasOwnProperty.call(found.event, "trigger")) {
    // 已经是未配置：**成功且不改文档**（幂等，不报错）
    return { ok: true, documentText, diagnostics: [] };
  }
  const events = Array.isArray(doc.events) ? doc.events : [];
  const nextEvents = events.slice();
  const nextEvent: Record<string, unknown> = { ...found.event };
  delete nextEvent.trigger;
  nextEvents[found.index!] = nextEvent;
  return {
    ok: true,
    documentText: JSON.stringify({ ...doc, events: nextEvents }, null, 2),
    diagnostics: [],
  };
}

export interface TriggerSubscriptionReference {
  /** 订阅方事件 id。 */
  subscriberId: string;
  segment: string;
}

/**
 * **谁订阅了某个事件**（只读）。
 *
 * 删除/改名来源事件时，既有事件表单用它**拒绝并列出订阅方** ——
 * 不在这里自己做删除，避免两处都能改文档。
 */
export function findTriggerSubscribers(
  documentText: string,
  sourceEventId: string,
): TriggerSubscriptionReference[] {
  const doc = parseDocument(documentText);
  if (doc === null) return [];
  const events = Array.isArray(doc.events) ? doc.events : [];
  const out: TriggerSubscriptionReference[] = [];
  events.forEach((one) => {
    if (!isRecord(one)) return;
    const trigger = one.trigger;
    if (!isRecord(trigger)) return;
    if (trigger.eventId !== sourceEventId) return;
    out.push({
      subscriberId: typeof one.id === "string" ? one.id : "",
      segment: typeof trigger.segment === "string" ? trigger.segment : "",
    });
  });
  return out;
}
