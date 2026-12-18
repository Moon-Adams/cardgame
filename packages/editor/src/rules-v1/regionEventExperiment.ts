/**
 * R173 后置 72 第 3 步：实验草稿与请求构造（**纯逻辑**）。
 *
 * PLAN 72③ 的要求：
 * - 从当前 `document` 的**唯一 `eventId`** 取 `flow`/`source`/`target`；
 * - **方法候选只列同 `event`/`flow` 的支持调用**；
 * - 界面用选择器 + 有序列表给支付/结果**添加、删除、上移/下移**，
 *   **允许同一调用出现两次**，**空段合法**；
 * - **事件事项可添加多条**，顺序明确；
 * - `unknown`/**歧义引用具名拒绝并保原文**，**不选首项、不 `trim` 身份**；
 * - 初始化区域/成员用**同一文档定义**和现有 `setup` 形状，**以列表选择生成**，
 *   不要求作者手写 JSON；
 * - **实验草稿不进入 `document`/导出、不改当前作者 `dirty`**；
 *   导入/新建换包后**清旧选择**，普通 `render` 保持。
 *
 * 这个模块**不碰 DOM、不发请求**：页面只消费这里的结果。
 */

/**
 * 支持的区域方法（与 Python 侧 `SUPPORTED_METHODS` 同集合）。
 *
 * R185-78③：加入 **`Z.ORDER`**（无随机区域重排）。
 * R186-79③：加入 **`Z.EXCHANGE`**（双向区域交换）。
 * R187-80③：加入 **`Z.FLIP_BATCH`**（区域成员批量翻面）——保存段范围变**六方法**。
 * **`eventSegmentsForm` 的保存候选不跟着缩**：它仍按目录接纳全部已支持调用。
 */
/** 卡牌实例方法：接收者必须是 `initialSetup.cards` 的**实例**（R273-2）。 */
export const CARD_METHODS: readonly string[] = [
  "T.CARD_FLIP", "T.FORM", "H.WRITE",
];

export const SUPPORTED_METHODS: readonly string[] = [
  "Z.TRANSFER", "Z.FACE", "Z.ORDER", "Z.EXCHANGE", "Z.FLIP_BATCH", "Z.ADJUST",
  // **R271-3**：卡牌实例方法也必须列出，否则实验区的事件事项里"可添加的调用"
  // 永远是空的（`resolveEventCandidate` 按这份名单过滤），
  // 于是 0.2.9 的翻面/形态事件根本没法在页面上执行。
  // 与 Python 侧已接入的集合保持一致（`T.CARD_FLIP`、`T.FORM`、`H.WRITE`）。
  "T.CARD_FLIP", "T.FORM", "H.WRITE",
];

/** 一段（支付或结果）内的一条调用引用。 */
export interface ExperimentCallRef {
  /** 调用原始 id（**不 trim、不改大小写**）。 */
  invocationId: string;
  methodId: string;
  receiverId: string;
}

/** 一个实验事项（本次调试输入）。 */
export interface ExperimentEntry {
  /** 事件定义 id。 */
  eventId: string;
  payment: ExperimentCallRef[];
  result: ExperimentCallRef[];
}

/** 一个事件在某份文档里的可选项。 */
export interface EventCandidate {
  eventId: string;
  flowId: string;
  sourceState: string;
  targetState: string;
  /** 同 event/flow 且方法受支持的调用。 */
  calls: ExperimentCallRef[];
}

/** 一次解析的结果：要么有候选，要么带**具名**原因。 */
export interface EventCandidateResult {
  ok: boolean;
  candidate?: EventCandidate;
  /** `ok:false` 时的原因（消息给作者看，保留原文）。 */
  error?: string;
}

// ============================================================================
// R203 / PLAN 84 第 3 步：**批次条件响应的真实形状**（声明，不做转换）
//
// 这里只**照实际回包声明**，不造第二套消费者形状。三处必须分开解释（PLAN 明写）：
//
// 1. **外层 `ok` 只表示"这次请求处理完成"** —— 不是"条件都成立"。
// 2. **`batch.ok` 与 `batch.hasErrors` 是两件事**：`batch.ok` 表示批次本身求出来了；
//    `hasErrors` 表示其中有 `error` 项（其余项仍展示，不能整批当可用）。
// 3. **每项 `conditionKind` 各自解释**，`ok` 只对**该项**有意义。
//
// 形状差异也要照实声明、不许猜成同一种：`batch.flowStates` / `batch.flowInstances`
// 是**有序键值对数组**（`[["main","s1"]]`），而**外层** `flowStates` / `flowInstances`
// 是 **map**（`{"main":"s1"}`）。
// ============================================================================

/** 每项条件结论。`candidate` **只表示该检查点上条件成立，不表示获选**。 */
export type ConditionBatchKind =
  | "candidate"        // 条件成立（**不是**获选）
  | "hold"             // 条件不成立（未满足的终态）
  | "conflict"         // 多个出口同时成立 → 冲突（见 `conflicted`）
  | "error"            // 求值出错（见 `diagnostics`）
  | "not_configured"   // 该事件没配条件（**不推断恒真**）
  | "unsupported"
  // 未走到求值的匹配原因（83 的判定，原样保留）
  | "delivery_closed"
  | "not_matched"
  | "missing"
  | string;

/** 批次里的一条「记录 × 事件」。 */
export interface ConditionBatchItem {
  recordId: string;
  eventId: string;
  /** **原送达实例**（关闭项也是原身份，不是当前新实例）。 */
  targetInstance: string;
  segment: string;
  /** 是否**真的调用了求值器**。`false` 时 `conditionKind` 是匹配原因。 */
  evaluated: boolean;
  conditionKind: ConditionBatchKind;
  /** **只对这一项**有意义；`error`/`hold`/`conflict` 等都是 `false`。 */
  ok: boolean;
  reason: string;
  exitId: string;
  target: string;
  /** **字符串列表**（真实求值器就是这么返回的，不是对象列表）。 */
  diagnostics: readonly string[];
  /** 冲突出口 id 列表（如 `["yes","also"]`）；非冲突时为空。 */
  conflicted: readonly string[];
}

/** `batch` 这一层。 */
export interface ConditionBatchBody {
  ok: boolean;
  sessionId: string;
  matchId: string;
  authorDigest: string;
  revision: number;
  /** **有序键值对**（不是 map）。 */
  flowStates: ReadonlyArray<readonly [string, string]>;
  /** **有序键值对**（不是 map）。 */
  flowInstances: ReadonlyArray<readonly [string, string]>;
  recordCount: number;
  /** 任一 `error` 项即为 `true` —— 后续消费者必须显式判断。 */
  hasErrors: boolean;
  items: readonly ConditionBatchItem[];
  diagnostics: ReadonlyArray<{ code?: string; where?: string; message?: string }>;
}

/** `previewConditionBatch` 的**完整回包**。 */
export interface ConditionBatchResponse {
  protocolVersion?: string;
  /** **只表示请求处理完成**，不表示条件成立。 */
  ok: boolean;
  stage?: string;
  sessionId?: string;
  matchId?: string;
  authorDigest?: string;
  revision?: number;
  /** 外层是 **map**（与 `batch.flowStates` 的键值对数组不同）。 */
  flowStates?: Record<string, string>;
  /** 外层是 **map**。 */
  flowInstances?: Record<string, string>;
  recordCount?: number;
  source?: string;
  batch?: ConditionBatchBody;
  hasErrors?: boolean;
  diagnostics?: ReadonlyArray<{ code?: string; where?: string; message?: string }>;
  /** `ok:false` 时的具名拒绝。 */
  error?: { stage?: string; message?: string } | string;
}

/**
 * 判定：这份回包能不能当作"当前局的批次结果"来展示。
 *
 * **不把外层 `ok` 当条件结论**；`ok:false` 一律视为没有结果。
 */
export function conditionBatchUsable(
  reply: ConditionBatchResponse | null,
): boolean {
  if (reply === null || typeof reply !== "object") return false;
  if (reply.ok !== true) return false;
  const batch = reply.batch;
  if (!batch || typeof batch !== "object") return false;
  return batch.ok === true;
}

/**
 * 把每一项翻译成**给人看的一句**（机器判据仍是 `conditionKind`）。
 *
 * 页面可以用它，但**不要用这句话做机器判断**（PLAN：自然语言提示不能当机器判据）。
 */
export function conditionBatchKindLabel(one: ConditionBatchItem): string {  const kind = String(one.conditionKind ?? "");
  if (one.evaluated === false) {
    switch (kind) {
      case "delivery_closed": return "已关闭";
      case "not_matched": return "不接收";
      case "unsupported": return "不支持";
      case "missing": return "缺记录";
      default: return kind || "未评估";
    }
  }
  switch (kind) {
    case "candidate": return "条件成立";
    case "hold": return "保持";
    case "conflict": return "冲突";
    case "error": return "错误";
    case "not_configured": return "未配置条件";
    case "unsupported": return "不支持";
    default: return kind || "未知";
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

/**
 * 从**当前文档**解析出**唯一**事件的可选项。
 *
 * - 文档里没有事件 → `no events in the current document`；
 * - 事件多于一个 → **歧义**，具名拒绝（`PLAN 72③` 明确"不选首项"）；
 * - 事件的 `flow` 找不到对应 `flowIndex` 或缺 `control.transition` → 具名拒绝。
 */
export function resolveEventCandidate(
  documentText: string,
  eventId: string,
): EventCandidateResult {
  let parsed: unknown;
  try {
    parsed = JSON.parse(documentText);
  } catch (error) {
    return { ok: false, error: `当前文档不是合法 JSON：${String(error)}` };
  }
  if (!isRecord(parsed)) {
    return { ok: false, error: "当前文档不是对象" };
  }
  const events = asArray(parsed.events).filter(isRecord);
  if (events.length === 0) {
    return { ok: false, error: "当前文档里还没有事件" };
  }
  // **按原字符串精确匹配**，不 trim、不做大小写折叠
  const matches = events.filter((event) => event.id === eventId);
  if (matches.length === 0) {
    const known = events.map((event) => String(event.id)).join(", ");
    return { ok: false, error: `当前文档里没有事件「${eventId}」（现有：${known}）` };
  }
  if (matches.length > 1) {
    // **歧义引用具名拒绝** —— 不挑第一个
    return { ok: false, error: `事件「${eventId}」在文档里出现 ${matches.length} 次，无法确定用哪一个` };
  }
  const event = matches[0]!;
  const flowId = typeof event.flowId === "string" ? event.flowId : "";
  if (flowId === "") {
    return { ok: false, error: `事件「${eventId}」没有声明 flowId` };
  }
  const binding = isRecord(event.binding) ? event.binding : {};
  const sourceState = typeof binding.state === "string" ? binding.state : "";
  if (sourceState === "") {
    return { ok: false, error: `事件「${eventId}」没有声明源状态（binding.state）` };
  }
  const control = isRecord(event.control) ? event.control : {};
  const targetState = typeof control.transition === "string" ? control.transition : "";
  if (targetState === "") {
    return {
      ok: false,
      error: `事件「${eventId}」没有末尾跳转（control.transition）；当前只支持已有跳转`,
    };
  }
  const flows = asArray(parsed.flows).filter(isRecord);
  const flow = flows.find((item) => item.id === flowId);
  if (!flow) {
    return { ok: false, error: `事件「${eventId}」的流程「${flowId}」在文档里不存在` };
  }
  const states = asArray(flow.states).map((state) => String(state));
  for (const [label, value] of [["源", sourceState], ["目标", targetState]] as const) {
    if (!states.includes(value)) {
      return {
        ok: false,
        error: `事件「${eventId}」的${label}状态「${value}」不在流程「${flowId}」的状态里`,
      };
    }
  }

  // **方法候选只列同 event/flow 且方法受支持**的调用
  const invocations = asArray(parsed.invocations).filter(isRecord);
  // **R273-2**：配对要用到的三张表
  const initialSetup = isRecord(parsed.initialSetup) ? parsed.initialSetup : {};
  const cardInstanceIds = new Set(
    asArray(initialSetup.cards)
      .filter(isRecord)
      .map((item) => (typeof item.id === "string" ? item.id : ""))
      .filter((id) => id !== ""));
  const regionIds = new Set(
    asArray(parsed.definitions)
      .filter(isRecord)
      .filter((item) => item.kind === "region")
      .map((item) => (typeof item.id === "string" ? item.id : ""))
      .filter((id) => id !== ""));
  const calls: ExperimentCallRef[] = [];
  for (const invocation of invocations) {
    if (invocation.eventId !== eventId) continue;
    if (invocation.flowId !== flowId) continue;
    const method = isRecord(invocation.methodBinding) ? invocation.methodBinding : {};
    const methodId = typeof method.methodId === "string" ? method.methodId : "";
    if (!SUPPORTED_METHODS.includes(methodId)) continue;
    const receiver = isRecord(invocation.receiverBinding) ? invocation.receiverBinding : {};
    const receiverId = typeof receiver.instanceId === "string" ? receiver.instanceId : "";
    const id = typeof invocation.id === "string" ? invocation.id : "";
    if (id === "" || receiverId === "") continue;
    // **R273-2**：按**方法 + 实例表**配对，不能只看 kind。
    //
    // - 卡牌方法（`T.CARD_FLIP`/`T.FORM`/`H.WRITE`）：接收者必须是
    //   `initialSetup.cards` 里的**实例 id**（`left`）；模板 id（`playingCard`）
    //   要排除 —— 它不是实例，运行期会得到 "card playingCard is not declared"。
    // - 区域方法：接收者必须是工程里的**区域**，沿用既有绑定。
    if (CARD_METHODS.includes(methodId)) {
      if (!cardInstanceIds.has(receiverId)) continue;
      const kindOk = receiver.kind === undefined
        || receiver.kind === "material" || receiver.kind === "card";
      if (!kindOk) continue;
    } else {
      if (receiver.kind !== "region") continue;
      if (!regionIds.has(receiverId)) continue;
    }
    calls.push({ invocationId: id, methodId, receiverId });
  }
  return {
    ok: true,
    candidate: { eventId, flowId, sourceState, targetState, calls },
  };
}

/** 文档里定义的所有事件 id（供选择器列出）。 */
export function listEventIds(documentText: string): string[] {
  try {
    const parsed = JSON.parse(documentText);
    if (!isRecord(parsed)) return [];
    return asArray(parsed.events)
      .filter(isRecord)
      .map((event) => (typeof event.id === "string" ? event.id : ""))
      .filter((id) => id !== "");
  } catch {
    return [];
  }
}

/** 文档里定义为 region 的对象 id（供初始化列表选择）。 */
export function listRegionIds(documentText: string): string[] {
  try {
    const parsed = JSON.parse(documentText);
    if (!isRecord(parsed)) return [];
    return asArray(parsed.definitions)
      .filter(isRecord)
      .filter((item) => item.kind === "region")
      .map((item) => (typeof item.id === "string" ? item.id : ""))
      .filter((id) => id !== "");
  } catch {
    return [];
  }
}

/** 文档里定义为非区域的对象 id（供成员列表选择）。 */
export function listMemberIds(documentText: string): string[] {
  try {
    const parsed = JSON.parse(documentText);
    if (!isRecord(parsed)) return [];
    // **R273-1/2**：成员列表**保持定义级**（实验的既有区域/成员用法不变）。
    // 摆放不再靠这个选择器 —— 作者把 `initialSetup.placements` 写进工程，
    // `initialize_match` 直接读整份工程。上一轮我把实例 id 追加进来，
    // 那是回归，已回退。
    return asArray(parsed.definitions)
      .filter(isRecord)
      .filter((item) => item.kind !== "region")
      .map((item) => (typeof item.id === "string" ? item.id : ""))
      .filter((id) => id !== "");
  } catch {
    return [];
  }
}

/** 新的空事项（默认用给定事件，两段都空 —— **空段合法**）。 */
export function emptyEntry(eventId: string): ExperimentEntry {
  return { eventId, payment: [], result: [] };
}

/**
 * 有序列表的四种编辑。
 *
 * 与普通去重列表的区别：**允许同一调用出现两次**（PLAN 72③ 明确），
 * 所以这里**不做去重**，只做位置操作。
 */
export function addCall(
  segment: ExperimentCallRef[],
  call: ExperimentCallRef,
): ExperimentCallRef[] {
  return [...segment, call];
}

export function removeCall(
  segment: ExperimentCallRef[],
  index: number,
): ExperimentCallRef[] {
  return segment.filter((_, position) => position !== index);
}

export function moveCallUp(
  segment: ExperimentCallRef[],
  index: number,
): ExperimentCallRef[] {
  if (index <= 0 || index >= segment.length) return [...segment];
  const next = [...segment];
  const upper = next[index - 1]!;
  const lower = next[index]!;
  next[index - 1] = lower;
  next[index] = upper;
  return next;
}

export function moveCallDown(
  segment: ExperimentCallRef[],
  index: number,
): ExperimentCallRef[] {
  if (index < 0 || index >= segment.length - 1) return [...segment];
  const next = [...segment];
  const upper = next[index]!;
  const lower = next[index + 1]!;
  next[index] = lower;
  next[index + 1] = upper;
  return next;
}

/**
 * 由草稿构造 `open` 的 `setup`（现有形状，**以列表选择生成**）。
 *
 * 形状跟 `compile_run_driver.apply_setup` 一致：
 * `{regions: [{id, members: [...]}]}`。
 */
export function buildSetup(
  selections: Array<{ regionId: string; memberIds: string[] }>,
): { regions: Array<{ id: string; members: string[] }> } {
  return {
    regions: selections
      .filter((item) => item.regionId !== "")
      .map((item) => ({ id: item.regionId, members: [...item.memberIds] })),
  };
}

/** 一次 `open` 的请求体（工具协议 v1）。 */
export interface OpenRequest {
  package: unknown;
  setup: { regions: Array<{ id: string; members: string[] }> };
  entries: Array<{
    eventId: string;
    paymentInvocationIds: string[];
    resultInvocationIds: string[];
  }>;
  breakpoints: string[];
}

/** 构造 `open` 请求；**草稿不进 `document`**，这里只读它。 */
export function buildOpenRequest(options: {
  packagePayload: unknown;
  selections: Array<{ regionId: string; memberIds: string[] }>;
  entries: ExperimentEntry[];
  breakpoints: string[];
}): OpenRequest {
  return {
    package: options.packagePayload,
    setup: buildSetup(options.selections),
    entries: options.entries.map((entry) => ({
      eventId: entry.eventId,
      paymentInvocationIds: entry.payment.map((call) => call.invocationId),
      resultInvocationIds: entry.result.map((call) => call.invocationId),
    })),
    breakpoints: [...options.breakpoints],
  };
}

/**
 * **执行输入**的稳定 key —— 只描述"跑什么"，**不含断点**。
 *
 * R175-BREAKPOINT01：断点是**同会话调试控制**，不是执行输入。
 * 把它算进来会导致"点了应用断点 → key 变了 → 会话被判过期 → 请求根本不发"。
 * 所以断点有独立的"已应用值"，由页面在成功后更新基线。
 */
export function draftKey(options: {
  entries: ExperimentEntry[];
  selections: Array<{ regionId: string; memberIds: string[] }>;
  breakpoints?: string[];
}): string {
  return JSON.stringify({
    entries: options.entries.map((entry) => ({
      eventId: entry.eventId,
      payment: entry.payment.map((call) => call.invocationId),
      result: entry.result.map((call) => call.invocationId),
    })),
    setup: buildSetup(options.selections),
  });
}


/**
 * 把作者在断点控件里**勾选的事件 id** 变成断点列表。
 *
 * R175-BREAKPOINT01：用**当前事件 id 多选**，**保精确身份**（含空格/逗号）；
 * **显式空选表示清除**（返回 `[]`，不是"没提供"）。
 *
 * 不接受自由文本分隔：那样 `a, b` 到底是两个还是一个会变成猜测。
 */
export function breakpointsFromSelection(selectedIds: string[]): string[] {
  // **不去重、不 trim**：id 的精确身份就是它的身份
  return selectedIds.filter((id) => typeof id === "string" && id !== "");
}

/**
 * 一次变化的**只读详情**：真实 before/after，明确区分"不存在"与"空值"。
 *
 * 只搬运 `compareRegionSnapshots` 已经算出的值，**不重算内核、不造变化**。
 */
export interface ChangeDetail {
  group: "regions" | "placements";
  key: string;
  beforePresent: boolean;
  afterPresent: boolean;
  /** `null` 表示**这个快照里没有这一项**（不是"值为空"）。 */
  before: unknown;
  after: unknown;
}

/** 把一次对照结果转成逐条详情（供页面按钮/折叠 JSON 使用）。 */
export function changeDetails(comparison: {
  available?: boolean;
  entries?: Array<{
    group?: string;
    key?: string;
    beforePresent?: boolean;
    afterPresent?: boolean;
    before?: unknown;
    after?: unknown;
  }>;
}): ChangeDetail[] {
  const entries = Array.isArray(comparison.entries) ? comparison.entries : [];
  const out: ChangeDetail[] = [];
  for (const entry of entries) {
    const group = entry.group === "placements" ? "placements" : "regions";
    out.push({
      group,
      key: String(entry.key ?? ""),
      beforePresent: entry.beforePresent === true,
      afterPresent: entry.afterPresent === true,
      before: entry.beforePresent === true ? (entry.before ?? null) : null,
      after: entry.afterPresent === true ? (entry.after ?? null) : null,
    });
  }
  return out;
}

// ============================================================================
// R206 / PLAN 85 第 3 步：**检查点冻结响应的真实形状**（声明，不做转换）
//
// 三处必须分开解释（与 84 同一条纪律）：
// 1. **外层 `ok` 只表示"这次请求处理完成"** —— 不是"资格都成立"；
// 2. `status` 是 `frozen` / `no_new_matches` / `rejected`，**不是**布尔；
// 3. 每条 entry 的 `status`（`candidate`/`hold`/`delivery_closed`）与
//    候选的 `condition.conditionKind` 各自解释。
//
// `candidate` **只表示"等待裁决"** —— 85 不占额度、不抽签、不入队。
// `Key` 用**对象**（不让 LLM 解析拼接 ID）。
// ============================================================================

/** 一条检查点登记的 `MatchKey`（对象，不是拼接字符串）。 */
export interface CheckpointKey {
  recordId: string;
  eventId: string;
  targetInstance: string;
}

/** 一条候选的条件摘要（84 原项的一部分）。 */
export interface CheckpointCandidateCondition {
  conditionKind: string;
  ok: boolean;
  reason: string;
  exitId: string;
  target: string;
  /** **字符串**诊断（与 84 一致，不是对象）。 */
  diagnostics: readonly string[];
  /** 冲突出口 id 列表。 */
  conflicted: readonly string[];
}

/** 一个冻结候选。**只到"等待裁决"**，没有 selected/granted。 */
export interface CheckpointCandidate {
  candidateId: string;
  key: CheckpointKey;
  order: number;
  flowId: string;
  sourceState: string;
  targetState: string;
  sourceInstance: string;
  /** 作者数值，可能是小数（如 `2.5`）。 */
  priority: number;
  depends: readonly string[];
  exits: readonly string[];
  paymentInvocationIds: readonly string[];
  resultInvocationIds: readonly string[];
  condition: CheckpointCandidateCondition;
}

/** 检查点里的一条登记（含未满足/关闭终态）。 */
export interface CheckpointEntry {
  key: CheckpointKey;
  /** `candidate`（等待裁决）/ `hold`（未满足终态）/ `delivery_closed`（关闭终态）。 */
  status: string;
  order: number;
  candidateId: string;
  conditionKind: string;
  reason: string;
  diagnostics: readonly string[];
  conflicted: readonly string[];
}

/** 冻结出来的检查点本体。 */
export interface RegionCheckpointView {
  protocolVersion: string;
  checkpointId: string;
  seq: number;
  sessionId: string;
  matchId: string;
  authorDigest: string;
  /** 捕获时的 revision —— 页面据此判断是否"历史检查点"。 */
  revision: number;
  flowStates: Record<string, string>;
  flowInstances: Record<string, string>;
  recordOrder: readonly string[];
  entries: readonly CheckpointEntry[];
  candidates: readonly CheckpointCandidate[];
}

/** `freezeRegionCheckpoint` / `viewRegionCheckpoint` 的**完整回包**。 */
export interface RegionCheckpointResponse {
  protocolVersion?: string;
  /** **只表示请求处理完成**，不表示资格成立。 */
  ok: boolean;
  stage?: string;
  /** `frozen` / `no_new_matches` / `rejected`。 */
  status?: string;
  sessionId?: string;
  /**
   * **R208-SOURCE01**：两个成功分支（`frozen` 与 `no_new_matches`）都带
   * `matchId`/`authorDigest`，页面才能直接比较来源；`no_new_matches` 时也**不是**空的。
   */
  matchId?: string;
  authorDigest?: string;
  /** 这次冻结分配的序号（`no_new_matches` 时为**当前** seq，不推进）。 */
  seq?: number;
  /** `no_new_matches` 时为 `null`。 */
  checkpoint?: RegionCheckpointView | null;
  revision?: number;
  flowStates?: Record<string, string>;
  flowInstances?: Record<string, string>;
  /** 只有 view 列表返回。 */
  checkpoints?: ReadonlyArray<{
    checkpointId: string;
    seq: number;
    revision: number;
    candidateCount: number;
    entryCount: number;
  }>;
  diagnostics?: ReadonlyArray<{ code?: string; path?: string; message?: string }>;
  /** `ok:false` 时的具名拒绝（`error.stage` 就是拒绝码）。 */
  error?: { stage?: string; message?: string } | string;
}

/** 这份回包能不能当作"已冻结的检查点"来展示。 */
// ---- 86 裁决（R278-4）--------------------------------------------------

/** 裁决请求：只带信封字段，额度/冻结值/随机源全由会话决定。 */
export interface RegionArbitrationRequest {
  operation: "arbitrateRegionCheckpoint";
  sessionId: string;
  commandId: string;
  args: { checkpointId: string };
}

/**
 * 构造一次裁决请求。
 *
 * **`commandId` 由调用方给**：同一动作的重试要复用同一个 id，
 * 会话据此返回**原回执**（不重复入队、不重复扣额）。
 */
export function buildArbitrateRequest(
  sessionId: string,
  commandId: string,
  checkpointId: string,
): RegionArbitrationRequest {
  return {
    operation: "arbitrateRegionCheckpoint",
    sessionId,
    commandId,
    args: { checkpointId },
  };
}

/** 一个候选的裁决结果（会话响应的 `arbitration.items[]`）。 */
export interface ArbitrationItemView {
  candidateId?: string;
  status?: string;
  reason?: string;
  quotaKey?: unknown;
  quotaMax?: number | null;
  quotaUsedBefore?: number;
  quotaUsedAfter?: number;
  drew?: boolean;
  drawRank?: number | null;
}

/** 给作者看的一句（机器判据仍是 `status`）。 */
export function arbitrationItemLabel(item: ArbitrationItemView): string {
  const status = String(item.status ?? "");
  if (status === "picked") return "获选";
  if (status === "over_quota") {
    const used = item.quotaUsedBefore ?? 0;
    const max = item.quotaMax ?? 0;
    return `超额（已用 ${used}/${max}）`;
  }
  if (status === "outranked") return "未中签";
  if (status === "rejected") {
    const reason = String(item.reason ?? "").trim();
    return reason === "" ? "被拒" : `被拒：${reason}`;
  }
  return status || "未知";
}

/** 落选原因：`picked` 没有原因，其余取 `reason` 或按状态给一句。 */
export function arbitrationItemReason(item: ArbitrationItemView): string {
  if (String(item.status ?? "") === "picked") return "";
  const reason = String(item.reason ?? "").trim();
  if (reason !== "") return reason;
  return arbitrationItemLabel(item);
}

/** 本次裁决是否**真的入了队**（`queued` 非空）。 */
export function arbitrationQueued(reply: any): string[] {
  const queued = reply?.queued;
  return Array.isArray(queued) ? queued.map((one: unknown) => String(one)) : [];
}

/**
 * 端口状态与 pending 是否**一致**。
 *
 * C277/C278 都点到过：`pending` 有事项时状态不能报 `completed`。
 * 页面据此标红，而不是自己改内核状态。
 */
export function queueStateConsistent(queue: any): boolean {
  if (queue === null || typeof queue !== "object") return true;
  const pending = Array.isArray(queue.pending) ? queue.pending.length : 0;
  const status = String(queue.status ?? "");
  if (pending > 0 && (status === "completed" || status === "done")) return false;
  return true;
}

/** 裁决回执的一句话摘要（页面提示用）。 */
export function arbitrationSummary(reply: any): string {
  if (reply === null || typeof reply !== "object") return "";
  if (reply.ok !== true) {
    const message = String(reply?.error?.message ?? "").trim();
    const stage = String(reply?.error?.stage ?? "").trim();
    if (message !== "") return stage === "" ? message : `${stage}：${message}`;
    return "裁决被拒";
  }
  if (reply.replayed === true) return "这个冻结点已经裁决过，沿用原结果";
  const queued = arbitrationQueued(reply);
  const consumed = Array.isArray(reply.consumed) ? reply.consumed.length : 0;
  if (queued.length === 0) {
    return consumed === 0 ? "没有候选获选" : "没有新增事项";
  }
  return `入队 ${queued.length} 项${consumed > 0 ? "，扣额 1" : ""}`;
}


export function checkpointFrozen(
  reply: RegionCheckpointResponse | null,
): boolean {
  if (reply === null || typeof reply !== "object") return false;
  if (reply.ok !== true) return false;
  if (reply.status !== "frozen") return false;
  return reply.checkpoint != null && typeof reply.checkpoint === "object";
}

/** 这条登记是否**还在等待裁决**（不是获选）。 */
export function entryAwaitingDecision(entry: CheckpointEntry): boolean {
  return entry.status === "candidate";
}

/**
 * 这条检查点相对当前 revision 是不是**历史检查点**。
 *
 * 只是"这一刻"的资格冻结；后续状态变化**不改写**它，页面要明确标成历史。
 */
export function checkpointIsHistorical(
  view: RegionCheckpointView,
  currentRevision: number,
): boolean {
  return typeof currentRevision === "number"
    && Number.isInteger(currentRevision)
    && view.revision !== currentRevision;
}

/** 给作者看的一句（机器判据仍是 `status`/`conditionKind`）。 */
export function checkpointEntryLabel(entry: CheckpointEntry): string {
  const status = String(entry.status ?? "");
  if (status === "candidate") return "等待裁决";
  if (status === "hold") return "未满足";
  if (status === "delivery_closed") return "已关闭";
  return status || "未知";
}

/**
 * 87 / 0.2.11 · 自动链调度的前端请求与视图辅助。
 *
 * 契约：前端**不提交**额度、候选、随机状态或执行位置（PLAN v2 第 3 条）。
 * 写命令只带信封字段（`sessionId` + `commandId`），读只带 `sessionId`。
 */

/** 三个写操作。 */
export const SCHEDULE_WRITE_OPERATIONS = [
  "advanceRegionSchedule",
  "runRegionSchedule",
  "resumeRegionSchedule",
] as const;

export type ScheduleWriteOperation = (typeof SCHEDULE_WRITE_OPERATIONS)[number];

/** 调度请求：写带 `commandId`，读不带。 */
export interface RegionScheduleRequest {
  operation: ScheduleWriteOperation | "viewRegionSchedule";
  sessionId: string;
  commandId?: string;
}

/**
 * 构造一次调度请求。
 *
 * - **写**（advance/run/resume）**必须**有非空 `commandId` —— 同一动作的重试
 *   要复用同一个 id，会话据此回原回执（不重复推进、不重复扣额）；
 * - **读**（view）**不带** `commandId`。
 *
 * 参数不合法时抛错（这是**调用方的编程错误**，不是作者输入错误）。
 */
export function buildScheduleRequest(
  operation: ScheduleWriteOperation | "viewRegionSchedule",
  sessionId: string,
  commandId?: string,
): RegionScheduleRequest {
  if (typeof sessionId !== "string" || sessionId === "") {
    throw new Error("调度请求缺少 sessionId");
  }
  if (operation === "viewRegionSchedule") {
    return { operation, sessionId };
  }
  if (!(SCHEDULE_WRITE_OPERATIONS as readonly string[]).includes(operation)) {
    throw new Error(`不是调度写操作：${String(operation)}`);
  }
  if (typeof commandId !== "string" || commandId === "") {
    throw new Error(`调度写操作 ${operation} 需要非空 commandId`);
  }
  return { operation, sessionId, commandId };
}

/** 会话回包里的调度视图（字段与 PLAN 第 3 条一致）。 */
export interface ScheduleView {
  chainId?: string;
  segmentSeq?: number;
  attempted?: number;
  limit?: number;
  phase?: string;
  stopReason?: string | null;
  nextPosition?: { kind?: string; id?: string } | null;
}

/** 从回包里取调度视图；没有就返回 `null`（旧回包/失败回包）。 */
export function scheduleViewOf(reply: unknown): ScheduleView | null {
  if (reply === null || typeof reply !== "object") return null;
  const schedule = (reply as { schedule?: unknown }).schedule;
  if (schedule === null || typeof schedule !== "object") return null;
  return schedule as ScheduleView;
}

/** 阶段的中文说明（机器判据仍是 `phase`）。 */
export function schedulePhaseLabel(phase: unknown): string {
  const text = String(phase ?? "");
  if (text === "ready") return "可以推进";
  if (text === "budget_pause") return "到步数上限";
  if (text === "breakpoint") return "停在断点";
  if (text === "quiescent") return "没有待处理事项";
  if (text === "error") return "出错";
  return text === "" ? "未开始" : text;
}

/** 下一位置的一句话（作者看得懂"接下来发生什么"）。 */
export function scheduleNextLabel(
  position: { kind?: string; id?: string } | null | undefined,
): string {
  if (position === null || position === undefined) return "没有下一事项";
  const kind = String(position.kind ?? "");
  const id = String(position.id ?? "");
  if (kind === "execute") return `执行事项 ${id}`;
  if (kind === "arbitrate") return `裁决冻结点 ${id}`;
  if (kind === "freeze") return `冻结记录 ${id}`;
  return id === "" ? kind : `${kind} ${id}`;
}

/** 一句摘要：链号 · 段 · 已用/上限 · 阶段（可选停止原因与下一位置）。 */
export function scheduleSummary(view: ScheduleView | null): string {
  if (view === null) return "（还没有调度状态）";
  const parts = [
    `链 ${String(view.chainId ?? "")}`,
    `第 ${String(view.segmentSeq ?? 1)} 段`,
    `已用 ${String(view.attempted ?? 0)}/${String(view.limit ?? 0)}`,
    schedulePhaseLabel(view.phase),
  ];
  if (view.stopReason) parts.push(`原因 ${String(view.stopReason)}`);
  if (view.nextPosition) {
    parts.push(`下一：${scheduleNextLabel(view.nextPosition)}`);
  }
  return parts.join(" · ");
}

/** 这个阶段能不能点「继续」（预算暂停或断点暂停后都需要显式继续）。 */
export function scheduleCanResume(view: ScheduleView | null): boolean {
  if (view === null) return false;
  return view.phase === "budget_pause" || view.phase === "breakpoint";
}

/** 这个阶段能不能继续推进（静止与出错都不行）。 */
export function scheduleCanAdvance(view: ScheduleView | null): boolean {
  if (view === null) return false;
  return view.phase === "ready"
    || view.phase === "budget_pause"
    || view.phase === "breakpoint";
}
