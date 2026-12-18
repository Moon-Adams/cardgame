/**
 * R175 后置73 第 2 步：事件两段的**纯作者表单**（`EC-NEXT-73`，候选契约 0.2.2）。
 *
 * PLAN 第 2 步：
 * - `readEventSegments(documentText, eventId)` 返回**唯一事件**、两有序 id 列表、
 *   `configured` 与**具名诊断**；
 * - `applyEventSegments(state, eventId, draft) -> {state, diagnostics}`
 *   **只替换唯一 `event.segments` 并深复制**，**错误保原 `state`/草稿**；
 * - **先显式版本升级，不在 `apply` 暗改版本**；
 * - 候选来自**同 `event`/`flow` 的现有调用**，选择器添加/删除/上移/下移、**重复保留**；
 *   **空两段明确可保存**；
 * - `segments` 缺失保持「**未配置**」，**不自动采用 `invocations` 排列**；
 * - 保存引用可覆盖目录中**已支持**调用；当前真实段调试仍只有三方法，
 *   页面明确**可执行范围**，但**不能把完整作者目标限制为三方法**。
 *
 * 这里只做**形状与唯一性**；同 `event`/`flow`、引用存在、能力匹配由**编译器**核（第 3 步）。
 */
import type { PageState } from "./pageState.ts";

/** 目标候选契约版本（保存事件段只在它之下有意义）。 */
export const SEGMENTS_SCHEMA_VERSION = "0.2.2";

/**
 * **R196-83**：能承载事件段的版本集合。
 *
 * 0.2.3 只多出可选 `event.trigger`，**段语义完全不变** —— 所以它也承载事件段。
 * 与 Python 侧 `SUPPORTED_SEGMENTS_SCHEMA_VERSIONS` 保持同一集合。
 *
 * `SEGMENTS_SCHEMA_VERSION` 仍保持 `0.2.2`：它是**既有升级动作的目标版本**，
 * 把单常量改成 0.2.3 会反过来让 0.2.2 的包被拒。
 */
/**
 * **C279**：可写「已保存事件段」的版本。
 *
 * 原来只到 `0.2.5`，于是 **0.2.9 的作者工程不能编辑事件段**。
 * 与 Python `saved_region_event_plan.SUPPORTED_SEGMENTS_SCHEMA_VERSIONS`
 * 保持一致（段形状自 0.2.2 引入，后续版本沿用）。
 */
export const SUPPORTED_SEGMENTS_SCHEMA_VERSIONS = [
  "0.2.2", "0.2.3", "0.2.4", "0.2.5", "0.2.6", "0.2.9", "0.2.11"
] as const;

/** 两段的草稿：**有序、可重复、原字符串**。 */
export interface EventSegmentsDraft {
  paymentInvocationIds: string[];
  resultInvocationIds: string[];
}

/** 一条诊断，指向具体字段。 */
export interface SegmentsDiagnostic {
  where: string;
  message: string;
}

/** 读取结果：要么有草稿，要么带具名诊断。 */
export interface EventSegmentsRead {
  ok: boolean;
  /** `segments` 是否**已配置**（缺失 = 未配置）。 */
  configured: boolean;
  draft: EventSegmentsDraft;
  eventId: string;
  flowId: string;
  /** 同 `event`/`flow` 的现有调用（供选择器列候选）。 */
  candidates: Array<{ invocationId: string; methodId: string; receiverId: string }>;
  diagnostics: SegmentsDiagnostic[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function parseDocument(documentText: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(documentText);
    return isRecord(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

/** 文档里唯一事件；多于一个/找不到都返回具名诊断。 */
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

/**
 * 读一个事件的两段。
 *
 * **`segments` 缺失 = 未配置** —— 不拿 `invocations` 的排列去猜。
 */
export function readEventSegments(
  documentText: string,
  eventId: string,
): EventSegmentsRead {
  const empty: EventSegmentsRead = {
    ok: false, configured: false,
    draft: { paymentInvocationIds: [], resultInvocationIds: [] },
    eventId, flowId: "", candidates: [], diagnostics: [],
  };
  const doc = parseDocument(documentText);
  if (doc === null) {
    return { ...empty, diagnostics: [{ where: "document", message: "当前文档不是合法 JSON 对象" }] };
  }
  const found = uniqueEvent(doc, eventId);
  if (found.event === undefined) {
    return { ...empty, diagnostics: [{ where: "eventId", message: found.error! }] };
  }
  const event = found.event;
  const flowId = typeof event.flowId === "string" ? event.flowId : "";
  if (flowId === "") {
    return { ...empty, diagnostics: [{ where: "flowId", message: `事件「${eventId}」没有声明 flowId` }] };
  }

  // 候选：**同 event/flow** 的现有调用（不按方法过滤 —— 完整作者目标不限三方法）
  const candidates: EventSegmentsRead["candidates"] = [];
  for (const invocation of asArray(doc.invocations).filter(isRecord)) {
    if (invocation.eventId !== eventId || invocation.flowId !== flowId) continue;
    const id = typeof invocation.id === "string" ? invocation.id : "";
    if (id === "") continue;
    const method = isRecord(invocation.methodBinding) ? invocation.methodBinding : {};
    const receiver = isRecord(invocation.receiverBinding) ? invocation.receiverBinding : {};
    candidates.push({
      invocationId: id,
      methodId: typeof method.methodId === "string" ? method.methodId : "",
      receiverId: typeof receiver.instanceId === "string" ? receiver.instanceId : "",
    });
  }

  if (!("segments" in event)) {
    // **未配置**：草稿是两张空表，不是"猜出来的排列"
    return {
      ok: true, configured: false,
      draft: { paymentInvocationIds: [], resultInvocationIds: [] },
      eventId, flowId, candidates, diagnostics: [],
    };
  }
  const segments = event.segments;
  if (!isRecord(segments)) {
    return {
      ok: false, configured: false,
      draft: { paymentInvocationIds: [], resultInvocationIds: [] },
      eventId, flowId, candidates,
      diagnostics: [{ where: "segments",
        message: `事件「${eventId}」的 segments 不是对象（显式 null/false 非法）` }],
    };
  }
  const read = (key: "paymentInvocationIds" | "resultInvocationIds"):
    { ids?: string[]; error?: string } => {
    const raw = segments[key];
    if (!Array.isArray(raw)) {
      return { error: `segments.${key} 必须是字符串数组` };
    }
    const ids: string[] = [];
    for (const one of raw) {
      if (typeof one !== "string" || one === "") {
        return { error: `segments.${key} 里有非字符串或空字符串元素` };
      }
      ids.push(one);          // **原字符串、保序、保重复**
    }
    return { ids };
  };
  const payment = read("paymentInvocationIds");
  const result = read("resultInvocationIds");
  const diagnostics: SegmentsDiagnostic[] = [];
  if (payment.error) diagnostics.push({ where: "segments.paymentInvocationIds", message: payment.error });
  if (result.error) diagnostics.push({ where: "segments.resultInvocationIds", message: result.error });
  if (diagnostics.length > 0) {
    return { ok: false, configured: true, draft: { paymentInvocationIds: [], resultInvocationIds: [] },
             eventId, flowId, candidates, diagnostics };
  }
  return {
    ok: true, configured: true,
    draft: { paymentInvocationIds: payment.ids!, resultInvocationIds: result.ids! },
    eventId, flowId, candidates, diagnostics: [],
  };
}

/** `applyEventSegments` 的返回：成功给新 `state`，失败**原样回**。 */
export interface ApplySegmentsResult {
  state: PageState;
  diagnostics: SegmentsDiagnostic[];
}

/** 文档是否是目标候选版本。 */
export function supportsSavedSegments(documentText: string): boolean {
  const doc = parseDocument(documentText);
  if (doc === null) return false;
  return (SUPPORTED_SEGMENTS_SCHEMA_VERSIONS as readonly unknown[])
    .includes(doc.schemaVersion);
}

/**
 * 把草稿写进**唯一**事件的 `segments`。
 *
 * - **只替换 `event.segments`**，其他字段（含未知扩展）原样保留；
 * - **深复制**：新 `document` 与草稿互不共享可变对象；
 * - **错误保原 `state`**（返回的 `state` 就是传入的那个）；
 * - **不在这里改版本** —— 版本升级是页面上的显式动作。
 */
export function applyEventSegments(
  state: PageState,
  eventId: string,
  draft: EventSegmentsDraft,
): ApplySegmentsResult {
  const documentText = String(
    (state as unknown as { document?: unknown }).document ?? "");
  const doc = parseDocument(documentText);
  if (doc === null) {
    return { state, diagnostics: [{ where: "document", message: "当前文档不是合法 JSON 对象" }] };
  }
  if (!(SUPPORTED_SEGMENTS_SCHEMA_VERSIONS as readonly unknown[])
      .includes(doc.schemaVersion)) {
    return {
      state,
      diagnostics: [{
        where: "schemaVersion",
        message: `保存事件段需要先显式升级到 ${SEGMENTS_SCHEMA_VERSION}；`
          + `当前是 ${String(doc.schemaVersion ?? "（缺失）")}`,
      }],
    };
  }
  const found = uniqueEvent(doc, eventId);
  if (found.event === undefined) {
    return { state, diagnostics: [{ where: "eventId", message: found.error! }] };
  }

  // 形状先在草稿上核清楚，**任何问题都不落地**
  const validate = (ids: unknown, label: string): SegmentsDiagnostic[] => {
    if (!Array.isArray(ids)) {
      return [{ where: `segments.${label}`, message: `${label} 必须是字符串数组` }];
    }
    const problems: SegmentsDiagnostic[] = [];
    ids.forEach((one, index) => {
      if (typeof one !== "string" || one === "") {
        problems.push({ where: `segments.${label}[${index}]`,
                        message: "必须是非空字符串" });
      }
    });
    return problems;
  };
  const problems = [
    ...validate(draft?.paymentInvocationIds, "paymentInvocationIds"),
    ...validate(draft?.resultInvocationIds, "resultInvocationIds"),
  ];
  if (problems.length > 0) return { state, diagnostics: problems };

  // 深复制整份文档，再只替换那一个事件的 segments
  const next = JSON.parse(JSON.stringify(doc)) as Record<string, unknown>;
  const events = asArray(next.events).filter(isRecord);
  const target = events.find((event) => event.id === eventId)!;
  target.segments = {
    paymentInvocationIds: [...draft.paymentInvocationIds],
    resultInvocationIds: [...draft.resultInvocationIds],
  };
  const wide = state as unknown as Record<string, unknown>;
  return {
    state: {
      ...wide,
      document: JSON.stringify(next, null, 2),
    } as unknown as PageState,
    diagnostics: [],
  };
}

/** 有序列表四操作（**允许重复**，与实验区同一套语义）。 */
export function addSegmentCall(ids: string[], invocationId: string): string[] {
  return [...ids, invocationId];
}

export function removeSegmentCall(ids: string[], index: number): string[] {
  return ids.filter((_, position) => position !== index);
}

export function moveSegmentCallUp(ids: string[], index: number): string[] {
  if (index <= 0 || index >= ids.length) return [...ids];
  const next = [...ids];
  const upper = next[index - 1]!;
  const lower = next[index]!;
  next[index - 1] = lower;
  next[index] = upper;
  return next;
}

export function moveSegmentCallDown(ids: string[], index: number): string[] {
  if (index < 0 || index >= ids.length - 1) return [...ids];
  const next = [...ids];
  const upper = next[index]!;
  const lower = next[index + 1]!;
  next[index] = lower;
  next[index + 1] = upper;
  return next;
}

/**
 * 一条调用被哪些事件的已保存段引用。
 *
 * PLAN 第 3 步要求页面在删除/改 id 前能说清会悬空哪些引用；
 * 这是**本片共用**的小查询，不新建全局引用框架。
 */
export function listSegmentReferences(
  documentText: string,
  invocationId: string,
): Array<{ eventId: string; segment: "payment" | "result"; index: number }> {
  const doc = parseDocument(documentText);
  if (doc === null) return [];
  const out: Array<{ eventId: string; segment: "payment" | "result"; index: number }> = [];
  for (const event of asArray(doc.events).filter(isRecord)) {
    const eventId = typeof event.id === "string" ? event.id : "";
    if (eventId === "" || !isRecord(event.segments)) continue;
    for (const [key, segment] of [
      ["paymentInvocationIds", "payment"],
      ["resultInvocationIds", "result"],
    ] as const) {
      const ids = event.segments[key];
      if (!Array.isArray(ids)) continue;
      ids.forEach((one, index) => {
        if (one === invocationId) out.push({ eventId, segment, index });
      });
    }
  }
  return out;
}
