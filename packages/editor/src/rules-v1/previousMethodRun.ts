/**
 * EC-NEXT-R144-48 第 1 步：**最近成功配置的方法试玩请求**（纯函数）。
 *
 * 与 47 的条件试玩同源：用**最近一次成功编译的那份作者配置快照**，
 * 造一个可直接交给 `/api/compile` 的**方法提交**请求。
 *
 * 本模块只做三件事：从旧文档里**按精确 id 唯一**取出那一条调用、
 * 核它的流程/事件归属与真实绑定状态、把区域成员整理成 `setup`。
 * 不做 IO、不读页面状态、不猜测。
 *
 * 三条边界（都用拒绝表达）：
 * 1. **调用与事件只从旧文档按精确 id 取**。取不到、或多条同 id，都拒绝；
 *    **不猜 "s1"、不拿当前选中的调用去补**。
 * 2. **归属必须自洽**：调用的 `flowId`、事件的 `flowId` 都要与所选旧流程一致；
 *    事件必须有 `binding.state`，且该状态属于旧流程（**缺绑定不算 `s1`**）。
 *    这些都沿 `index.html::resolveInvocationState` 的既有语义，不另立规则。
 * 3. **只做方法提交这一条路**。旧流程若声明了 `inputRounds`，本片明确拒绝并
 *    **原样保留**其声明数据；请求里**不附** `pc` / `turnValues` / `inputSequence`。
 *
 * 定义是否存在、区域容量、接收者合法性继续由**既有真实编译与初始化**拒绝 ——
 * 本模块不创建缺失对象、不复制容量进请求。
 *
 * 零 import（与 `diagnosticNavigation.ts` / `previousConditionRun.ts` 一致），
 * 浏览器与 Node 两端都能直接装载；`resolvePreviousFlow` 由调用方注入，
 * 避免两个模块互相 import 造成装载顺序耦合。
 */

export interface PreviousCompileRecord {
  revision?: number | null;
  packageId?: string | null;
  digest?: string | null;
  document?: string | null;
}

export interface PreviousMethodSource {
  revision: number | null;
  packageId: string;
  digest: string;
  /** R147：**记录里的原字符串**文档（共享来源直接给出，不重新序列化）。 */
  document: string;
}

export interface PreviousMethodRequest {
  package: unknown;
  flowId: string;
  setup: { regions: Array<{ id: string; ordered: true; members: string[] }> };
  invoke: string[];
  /** 旧事件绑定的真实状态 —— **不是**默认值。 */
  state: string;
}

export interface PreviousMethodError {
  where: string;
  message: string;
}

export type PreviousMethodOutcome =
  | { request: PreviousMethodRequest; source: PreviousMethodSource }
  | { error: PreviousMethodError };

export interface PreviousMethodInput {
  flowId?: unknown;
  invocationId?: unknown;
  regionId?: unknown;
  memberText?: unknown;
}

/**
 * 由调用方注入的**共享来源解析器**（47/335 的 `resolvePreviousSource(record, flowId)`）。
 *
 * 它一次给出：解析后的旧作者包、命中的旧流程、以及四字段只读来源
 * （含**记录原字符串** `source.document`）。builder 复用它，
 * 不再自己 `parseDocument`、也不再自己拼 revision/packageId/digest。
 */
export type SourceResolver = (
  record: PreviousCompileRecord | null | undefined,
  flowId: unknown,
) => {
  document: Record<string, unknown>;
  flow: Record<string, unknown>;
  source: {
    revision: number | null;
    packageId: string;
    digest: string;
    document: string;
  };
} | { error: PreviousMethodError };

function readString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function parseDocument(text: unknown): Record<string, unknown> | null {
  if (typeof text !== "string" || text === "") return null;
  try {
    const parsed = JSON.parse(text);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

function entriesOf(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value)
    ? value.filter((one): one is Record<string, unknown> =>
      Boolean(one) && typeof one === "object")
    : [];
}

function flowHasInputRounds(flow: Record<string, unknown>): boolean {
  const rounds = flow.inputRounds;
  return Array.isArray(rounds) && rounds.length > 0;
}

/**
 * 从旧文档里**按精确 id 唯一**取一条调用。0 处或多处都拒绝。
 *
 * 这里刻意不用「第一个同名」或「trim 后相等」——调用 id 是作者身份的一部分。
 */
export function resolvePreviousInvocation(
  invocations: readonly unknown[],
  invocationId: unknown,
): { invocation: Record<string, unknown> } | { error: PreviousMethodError } {
  if (typeof invocationId !== "string" || invocationId === "") {
    return { error: { where: "invocationId", message: "还没有选择方法调用" } };
  }
  const matched = entriesOf(invocations).filter((one) => one.id === invocationId);
  if (matched.length === 0) {
    return {
      error: {
        where: "invocationId",
        message: `这份成功配置里没有调用 "${invocationId}"`,
      },
    };
  }
  if (matched.length > 1) {
    return {
      error: {
        where: "invocationId",
        message: `这份成功配置里有 ${matched.length} 个调用都叫 "${invocationId}"，无法唯一确定`,
      },
    };
  }
  const invocation = matched[0];
  if (!invocation) {
    return { error: { where: "invocationId", message: `无法确定调用 "${invocationId}"` } };
  }
  return { invocation };
}

/**
 * 核调用/事件与旧流程的归属，并取出**真实绑定状态**。
 *
 * 与 `index.html::resolveInvocationState` 同语义（因为这就是页面上那条路径的规则）：
 * 调用存在 → 调用 `flowId`（若有）必须等于旧流程 → 事件必须存在 →
 * 事件 `flowId`（若有）必须等于旧流程 → 事件必须有 `binding.state` →
 * 该状态（若有 states 列表）必须属于旧流程。
 *
 * **缺绑定状态时明确拒绝，不默认 `s1`。**
 */
export function resolvePreviousInvocationState(
  document_: Record<string, unknown>,
  flow: Record<string, unknown>,
  invocationId: string,
): { state: string; invocation: Record<string, unknown>; event: Record<string, unknown> }
  | { error: PreviousMethodError } {
  const found = resolvePreviousInvocation(document_.invocations as unknown[], invocationId);
  if ("error" in found) return { error: found.error };
  const invocation = found.invocation;

  const flowId = readString(flow.id);
  // R146：**原字符串精确匹配**（不 trim）。
  // `" main "` 的调用属于 `" main "`，不属于 `"main"`；反过来也一样。
  const invocationFlow = readString(invocation.flowId);
  if (invocationFlow !== "" && invocationFlow !== flowId) {
    return {
      error: {
        where: "invocationId",
        message: `调用 ${invocationId} 属于流程 ${invocationFlow}，`
          + `与所选流程 ${flowId} 不一致；请选择该流程或换一个匹配的调用`,
      },
    };
  }

  const eventId = readString(invocation.eventId);
  const events = entriesOf(document_.events);
  const eventMatched = events.filter((one) => one.id === eventId);
  if (eventMatched.length === 0) {
    return {
      error: {
        where: "invocationId",
        message: `调用 ${invocationId} 的事件 ${eventId} 不存在`,
      },
    };
  }
  if (eventMatched.length > 1) {
    return {
      error: {
        where: "invocationId",
        message: `这份成功配置里有 ${eventMatched.length} 个事件都叫 "${eventId}"，无法唯一确定`,
      },
    };
  }
  const event = eventMatched[0];
  if (!event) {
    return { error: { where: "invocationId", message: `无法确定事件 "${eventId}"` } };
  }

  // R146：同上，事件归属也按**原字符串**比。
  const eventFlow = readString(event.flowId);
  if (eventFlow !== "" && eventFlow !== flowId) {
    return {
      error: {
        where: "invocationId",
        message: `调用 ${invocationId} 的事件属于流程 ${eventFlow}，`
          + `与所选流程 ${flowId} 不一致`,
      },
    };
  }

  // 真实绑定状态：沿事件的 binding.state；**缺少绑定时明确诊断，默认 s1 不算**
  const binding = event.binding;
  // R146：**绑定状态也不 trim** —— `" s1 "` 与 `"s1"` 是两个不同状态，
  // 归一化会把"事件绑定到 ` s1 `"悄悄改成"绑定到 s1"，实际执行的状态就变了。
  const boundState = binding && typeof binding === "object"
    ? readString((binding as Record<string, unknown>).state)
    : "";
  if (!boundState) {
    return {
      error: {
        where: "invocationId",
        message: `调用 ${invocationId} 的事件没有绑定状态，无法确定提交状态`,
      },
    };
  }
  const states = Array.isArray(flow.states) ? flow.states.map(String) : [];
  if (states.length > 0 && !states.includes(boundState)) {
    return {
      error: {
        where: "invocationId",
        message: `事件绑定状态 ${boundState} 不属于流程 ${flowId}`
          + `（可选：${states.join("、")}）`,
      },
    };
  }
  return { state: boundState, invocation, event };
}

/**
 * 用**最近一次成功编译的配置快照**造一个方法试玩请求。
 *
 * 区域与成员的整理沿 `index.html::playRequest` 的既有做法：
 * 区域 `trim`、成员按逗号拆分后逐项 `trim` 并丢掉空项。
 * **空区域、空成员都具名拒绝**（方法提交没有接收者就跑不了）。
 */
export function buildPreviousMethodRun(
  record: PreviousCompileRecord | null | undefined,
  input: PreviousMethodInput,
  resolveSource: SourceResolver,
): PreviousMethodOutcome {
  // 记录与文档的存在性、以及"流程只能从快照按原 id 取"这些都由共享来源负责
  // —— 这里**不再重复 `parseDocument`**，也不再自己拼来源字段。
  const resolved = resolveSource(record, input.flowId);
  if ("error" in resolved) return { error: resolved.error };
  const parsed = resolved.document;
  const flow = resolved.flow;
  const flowId = typeof flow.id === "string" ? flow.id : "";

  // 本片只做方法提交；旧流程声明输入轮时明确拒绝，**声明数据原样保留**。
  if (flowHasInputRounds(flow)) {
    return {
      error: {
        where: "flowId",
        message: `流程 "${flowId}" 声明了输入轮，本入口只做方法试玩；`
          + "该流程请用当前配置的输入收集试玩",
      },
    };
  }

  const located = resolvePreviousInvocationState(parsed, flow, readString(input.invocationId));
  if ("error" in located) return { error: located.error };

  // 区域/成员：沿 playRequest 既有做法
  const regionId = readString(input.regionId).trim();
  if (regionId === "") {
    return { error: { where: "regionId", message: "提交方法调用需要先填区域 id" } };
  }
  const members = readString(input.memberText)
    .split(",").map((one) => one.trim()).filter(Boolean);
  if (members.length === 0) {
    return {
      error: {
        where: "memberText",
        message: "提交方法调用需要先填成员（逗号分隔）",
      },
    };
  }

  return {
    request: {
      package: parsed,
      flowId,
      setup: { regions: [{ id: regionId, ordered: true, members }] },
      invoke: [readString(located.invocation.id)],
      state: located.state,
    },
    // R147：**四字段直接取自共享来源**（含记录原字符串 `document`），
    // 不再自己拼 revision/packageId/digest。
    source: {
      revision: resolved.source.revision,
      packageId: resolved.source.packageId,
      digest: resolved.source.digest,
      document: resolved.source.document,
    },
  };
}
