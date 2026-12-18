/**
 * 方法调用的最小作者表单（round37）。
 *
 * 背景：`MatchRuntime` 已能分派 9 个方法，但**作者没有表单入口**，只能手写 JSON。
 * 这个模块给出可编辑的最小形状，与页面其它表单同一套路：
 * 纯函数读 → 校验 → 回写文档，不碰 DOM。
 *
 * 最小范围（刻意不做通用框架）：
 * - 只编辑 `methodId` / `receiverBinding` / `parameters`；
 * - `methodId` 仅列出**运行端已接入**的方法——列了却跑不了的方法，
 *   编译期也会拒绝（`COMPILE-003`），在这里就让作者选不到；
 * - 参数按方法目录的 `parameters` 声明逐项给出，不做任意 JSON 编辑。
 */

// R177-REFERENCE01：改/删调用前后要核**事件段的已保存引用**（同目录纯模块，无 DOM）
import { listSegmentReferences } from "./eventSegmentsForm.ts";

/** 一个可编辑的调用项。 */
export interface InvocationForm {
  /** 调用在文档里的下标；新建时为 -1。 */
  index: number;
  id: string;
  methodId: string;
  /** 接收者定义 id（正式形状是 `receiverBinding.instanceId`）。 */
  receiverId: string;
  /** 自报的定义类型，必须与方法目录的 `receiverType` 一致。 */
  receiverKind: string;
  /** 已选流程（无事件链接时编译会要求）。 */
  flowId: string;
  eventId: string;
  /** 参数名 → 作者填的原始文本。 */
  parameters: Record<string, string>;
}

/** 方法目录里的一项（只取本模块用到的字段）。 */
export interface CatalogMethod {
  methodId: string;
  receiverType?: string;
  parameters?: Array<{ name: string; type: string }>;
  preconditions?: string[];
}

/**
 * **段内产生**的参数表：`{方法 id: [参数名]}`。
 *
 * 本模块**不自己写这张表**——它属于运行端契约，唯一来源是
 * `python/rules_v1/runtime/wiring.py` 的 `SEGMENT_PRODUCED`，
 * 页面经 `/api/method-catalog` 取到后由 `page.injectSegmentProduced()` 注入。
 *
 * 早先前端和 Python 各写一份，两处一旦不同步，作者就会在表单里被要求填一个
 * 运行端不会采信的值（round41 R41-02⑤ 指出的正是这个）。**不要在这里加硬编码。**
 */
let segmentTable: Readonly<Record<string, readonly string[]>> = {};

/** 注入运行端声明的段内参数表。 */
export function injectSegmentProduced(
  mapping: Readonly<Record<string, readonly string[]>>,
): void {
  segmentTable = { ...mapping };
}

/** 当前生效的段内参数表（供显示与测试）。 */
export function segmentTableSnapshot(): Record<string, readonly string[]> {
  return { ...segmentTable };
}

/**
 * **R275-2**：0.2.9 的 `Invocation.allOf` 对这三个方法把 `parameters` 收紧成
 * **对象**（`"type": "object"`），而旧方法仍是**对象数组**。
 * 原来一律写 `[parameters]`，于是卡牌方法的导出件**重开时被契约拒绝**。
 */
const CARD_OBJECT_METHODS = new Set(["T.CARD_FLIP", "T.FORM", "H.WRITE"]);

/** 该方法的哪些参数由作者提供。 */
export function authorParams(method?: CatalogMethod | null): string[] {
  const declared = (method?.parameters ?? []).map((item) => item.name);
  const produced = new Set(
    method ? segmentTable[method.methodId] ?? [] : []);
  return declared.filter((name) => !produced.has(name));
}

/** 该方法的哪些参数由段内产生（作者不填）。 */
export function segmentParams(method?: CatalogMethod | null): string[] {
  const declared = new Set((method?.parameters ?? []).map((item) => item.name));

  return (method ? segmentTable[method.methodId] ?? [] : [])
    .filter((name) => declared.has(name));
}

/**
 * 可编辑的方法清单：**只列运行端接入的**。
 *
 * 为什么不列全部：目录 14 个 `Z.*`，运行端接了 9 个。列出未接入的会让作者
 * 配出一个"编译期就被拒"的调用；在表单层直接不提供更省事。
 */
export function editableMethods(catalog: CatalogMethod[],
                                executable: Iterable<string>): CatalogMethod[] {
  const allowed = new Set(executable);
  return catalog.filter((item) => allowed.has(item.methodId));
}

function invocationList(document: unknown): Array<Record<string, unknown>> {
  const doc = document as { invocations?: unknown };
  if (!Array.isArray(doc.invocations)) return [];
  return doc.invocations as Array<Record<string, unknown>>;
}

function readParamText(value: unknown): string {
  // 三种情况要分开（round39 R39-02）：
  // - 键不存在 → 空串（未提供）
  // - 值就是 JSON null → 字面量 "null"（明确置空）
  // - 其他 → 文本
  // 把 null 也读成空串会让「已清空」在下次应用时变回「未提供」，
  // 两种语义在往返里被抹平。
  if (value === undefined) return "";
  if (value === null) return "null";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

/** 读出一个调用的表单。 */
export function readInvocationForm(document: unknown, index: number): InvocationForm | null {
  const list = invocationList(document);
  const item = list[index];
  if (!item) return null;
  const binding = (item.receiverBinding ?? {}) as Record<string, unknown>;
  const declared: Record<string, string> = {};
  // **R275-2**：`parameters` 可能是**对象**（0.2.9 卡牌方法）或**对象数组**
  // （旧方法）。对对象直接 `for...of` 迭代到的是**键**，读不出值 ——
  // 必须显式分支，否则对象形式的调用读回为空。
  const rawParameters = item.parameters;
  if (rawParameters !== null && typeof rawParameters === "object"
      && !Array.isArray(rawParameters)) {
    for (const [name, value] of Object.entries(
      rawParameters as Record<string, unknown>)) {
      declared[name] = readParamText(value);
    }
  } else {
    for (const entry of (rawParameters ?? []) as Array<Record<string, unknown>>) {
      if (entry && typeof entry === "object") {
        for (const [name, value] of Object.entries(entry)) {
          declared[name] = readParamText(value);
        }
      }
    }
  }
  return {
    index,
    id: String(item.id ?? ""),
    methodId: String((item.methodBinding as Record<string, unknown>)?.methodId ?? ""),
    receiverId: String(binding.instanceId ?? ""),
    receiverKind: String(binding.kind ?? ""),
    flowId: String(item.flowId ?? ""),
    eventId: String(item.eventId ?? ""),
    parameters: declared,
  };
}

/** 列出文档里所有调用的 index + id（供页面做下拉）。 */
export function listInvocations(document: unknown): Array<{ index: number; id: string }> {
  return invocationList(document).map((item, index) => ({
    index,
    id: String(item.id ?? `(未命名 ${index + 1})`),
  }));
}

/** 表单校验：返回问题列表，空表示可用。 */
export function checkInvocationForm(form: InvocationForm,
                                    method?: CatalogMethod | null): string[] {
  const problems: string[] = [];
  if (!form.id.trim()) problems.push("调用 id 不能为空");
  if (!form.methodId) problems.push("必须选择方法");
  if (!form.receiverId.trim()) problems.push("接收者定义 id 不能为空");
  if (!form.receiverKind.trim()) problems.push("接收者类型不能为空");
  if (method && method.receiverType && form.receiverKind
      && !method.receiverType.split("+").includes(form.receiverKind)) {
    problems.push(`接收者类型 ${form.receiverKind} 与方法的 receiverType=${method.receiverType} 不一致`);
  }
  // 参数：目录声明的每一项都必须填；多填的也报出来，避免"以为生效"
  const declared = authorParams(method);
  const nullable = new Set(
    (method?.parameters ?? [])
      .filter((item) => isNullable(item.type))
      .map((item) => item.name));
  for (const name of declared) {
    if (!String(form.parameters[name] ?? "").trim() && !nullable.has(name)) {
      problems.push(`参数 ${name} 不能为空`);
    }
  }
  // 「多填」要对比**全部声明**，不是作者参数：段内候选（如 permutation）
  // 是合法声明名，只是不该由作者填。
  const allDeclared = (method?.parameters ?? []).map((item) => item.name);
  for (const name of Object.keys(form.parameters)) {
    if (allDeclared.length > 0 && !allDeclared.includes(name)) {
      problems.push(`参数 ${name} 不在方法声明里`);
    }
  }
  // R44-03：**段内参数不接受作者赋值**。
  // 原先「填了就静默丢弃」——作者会以为自己配的值生效了。既然运行端不采信，
  // 就在表单明确拒绝；编译期也做同样的拒绝（COMPILE-002）。
  const produced = new Set(segmentParams(method));
  for (const name of Object.keys(form.parameters)) {
    if (produced.has(name) && String(form.parameters[name] ?? "").trim()) {
      problems.push(
        `参数 ${name} 由执行段产生，不接受作者赋值；请清空该输入`);
    }
  }
  return problems;
}

/** 声明类型是否可空（`locationRef|null` 这类）。 */
export function isNullable(type: string): boolean {
  return type.split("|").some((part) => part.trim() === "null");
}

/** 未提供：调用方应**省略该键**，而不是写 null。 */
export const ABSENT = Symbol("absent");

/**
 * 把文本按声明类型转成 JSON 值；转不了返回 undefined。
 *
 * **「未提供」与「明确置空」必须分开**（round39 R39-02）：
 * - 留空 → `ABSENT`（未提供，键被省略）；
 * - 写 `null` → 真的 JSON `null`（明确置空）。
 *
 * 原实现把两者都变成 `null`，于是作者少填一个字段就等于**主动清空**了它——
 * 缺填被静默升级成一次写操作，这是最不该有的默认行为。
 */
function coerce(text: string, type: string): unknown {
  const trimmed = text.trim();
  if (trimmed === "") {
    return ABSENT;
  }
  // 可空类型的显式置空：只有字面量 `null` 才产出 JSON null。
  if (isNullable(type) && trimmed === "null") {
    return null;
  }
  const base = type.replace(/\|null/g, "").trim();
  if (base.includes("integer")) {
    const value = Number(trimmed);
    return Number.isInteger(value) ? value : undefined;
  }
  if (base.includes("bool")) {
    if (trimmed === "true") return true;
    if (trimmed === "false") return false;
    return undefined;
  }
  if (base.startsWith("bounded_set") || base.startsWith("array")) {
    try {
      const parsed = JSON.parse(trimmed);
      return Array.isArray(parsed) ? parsed : undefined;
    } catch {
      // 允许逗号分隔的简写
      return trimmed.split(",").map((one) => one.trim()).filter(Boolean);
    }
  }
  // 以 { 或 [ 开头就按 JSON 解析，否则当字符串
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    try {
      return JSON.parse(trimmed);
    } catch {
      return undefined;
    }
  }
  return trimmed;
}

/**
 * 把表单写回文档，返回**新的文档对象**（不改入参）。
 *
 * `index` 为 -1 表示新增（追加到末尾）。
 */
/** 表单里的流程身份（空串 = 不声明）。 */
function flowId0(form: InvocationForm): string {
  return typeof form.flowId === "string" ? form.flowId.trim() : "";
}

/** 表单里的事件身份（空串 = 不声明）。 */
function eventId0(form: InvocationForm): string {
  return typeof form.eventId === "string" ? form.eventId.trim() : "";
}

/**
 * R177-REFERENCE01：一条调用若被**已保存的事件段**引用，改动身份或删除它会留悬空引用。
 *
 * 只挡**会让引用失配**的改动（改 id / 改 flowId / 改 eventId / 删除）；
 * **同身份的参数修改不在其中**；**不改写已有两段的顺序与重复**。
 */
function segmentReferenceBlockers(
  document: unknown,
  original: { id: string; flowId: string; eventId: string } | null,
  next: { id: string; flowId: string; eventId: string } | null,
): string[] {
  if (original === null || original.id === "") return [];
  let references: Array<{ eventId: string; segment: string; index: number }> = [];
  try {
    references = listSegmentReferences(JSON.stringify(document), original.id);
  } catch {
    return [];
  }
  if (references.length === 0) return [];
  const where = references
    .map((one) => `${one.eventId}/${one.segment}[${one.index}]`)
    .join(", ");
  if (next === null) {
    return [`调用 ${original.id} 被事件的已保存段引用（${where}），`
      + "先调整事件段再删除"];
  }
  const blocks: string[] = [];
  if (next.id !== original.id) {
    blocks.push(`调用 ${original.id} 被事件的已保存段引用（${where}），`
      + "改 id 会让这些引用悬空，先调整事件段");
  }
  if (next.flowId !== original.flowId || next.eventId !== original.eventId) {
    blocks.push(`调用 ${original.id} 被事件的已保存段引用（${where}），`
      + "改流程或事件会让引用跨归属，先调整事件段");
  }
  return blocks;
}

export function applyInvocationForm(document: unknown,
                                    form: InvocationForm,
                                    method?: CatalogMethod | null): unknown {
  const problems = checkInvocationForm(form, method);
  if (problems.length > 0) {
    throw new Error(problems.join("; "));
  }
  // 只写作者提供的参数：段内产生的（如 SHUFFLE 的 permutation）
  // 由执行段从随机源生成，写进来会被运行端明确拒绝。
  const produced = new Set(segmentParams(method));
  const declared = (method?.parameters ?? [])
    .filter((item) => !produced.has(item.name));
  const parameters: Record<string, unknown> = {};
  for (const item of declared) {
    const text = String(form.parameters[item.name] ?? "");
    const value = coerce(text, item.type);
    if (value === undefined) {
      throw new Error(`参数 ${item.name} 的值不符合 ${item.type}`);
    }
    // 未提供的键**不写**：写 null 会把「没填」变成一次清空操作。
    if (value === ABSENT) continue;
    parameters[item.name] = value;
  }

  // **R177-REFERENCE01：改身份前先看事件段引用**
  const existingList = invocationList(document);
  const originalForRefs = (form.index >= 0 && form.index < existingList.length)
    ? (existingList[form.index] as Record<string, unknown>)
    : null;
  const blockers = segmentReferenceBlockers(
    document,
    originalForRefs === null ? null : {
      id: String(originalForRefs.id ?? ""),
      flowId: String(originalForRefs.flowId ?? ""),
      eventId: String(originalForRefs.eventId ?? ""),
    },
    { id: form.id.trim(), flowId: flowId0(form), eventId: eventId0(form) });
  if (blockers.length > 0) {
    throw new Error(blockers.join("; "));
  }

  const built: Record<string, unknown> = {
    id: form.id.trim(),
    receiverBinding: {
      instanceId: form.receiverId.trim(),
      kind: form.receiverKind.trim(),
    },
    methodBinding: { methodId: form.methodId },
    // **R275-2**：卡牌方法写**对象**（契约 allOf 要求），其余沿用**对象数组**。
    parameters: CARD_OBJECT_METHODS.has(form.methodId)
      ? parameters
      : [parameters],
  };
  if (form.flowId.trim()) built.flowId = form.flowId.trim();
  if (form.eventId.trim()) built.eventId = form.eventId.trim();

  const doc = document as Record<string, unknown>;
  const list = [...invocationList(document)];
  if (form.index >= 0 && form.index < list.length) {
    list[form.index] = built;
  } else {
    list.push(built);
  }
  return { ...doc, invocations: list };
}

/** 删除一个调用。 */
export function removeInvocation(document: unknown, index: number): unknown {
  const doc = document as Record<string, unknown>;
  const list = [...invocationList(document)];
  if (index < 0 || index >= list.length) return document;
  // **R177-REFERENCE01：删之前先看事件段引用**（原子拒绝，不改 document）
  const target = list[index] as Record<string, unknown>;
  const blockers = segmentReferenceBlockers(
    doc,
    { id: String(target.id ?? ""),
      flowId: String(target.flowId ?? ""),
      eventId: String(target.eventId ?? "") },
    null);
  if (blockers.length > 0) {
    throw new Error(blockers.join("; "));
  }
  list.splice(index, 1);
  return { ...doc, invocations: list };
}
