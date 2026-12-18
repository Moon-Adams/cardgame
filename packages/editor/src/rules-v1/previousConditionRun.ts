/**
 * EC-NEXT-R142-47 第 1 步：**最近一次成功作者配置**的条件试玩请求（纯函数）。
 *
 * 背景：编译失败之后，作者往往还想按**刚才那份已经成功的配置**跑一次条件试玩。
 * 本模块只负责把"那份成功配置的快照 + 一个流程 + 一段 pc 原文"变成
 * 一个**可直接交给 `/api/compile` 的请求**，不做任何 IO、不碰页面状态。
 *
 * 三条边界（都在下面用拒绝表达，不靠调用方自觉）：
 *
 * 1. **流程只能从快照里取**。绝不用"作者当前选中的流程"去补缺 ——
 *    快照里没有的流程就是不存在的，补进去会让人以为在按旧配置试玩。
 * 2. **只在条件试玩这一条路上有效**。快照里的流程若声明了 `inputRounds`，
 *    本片不支持（那是输入轮试玩），明确拒绝并**原样保留**声明数据，
 *    不静默改成条件试玩。
 * 3. **请求里只放快照自己的东西**。不带当前 setup / invoke / 普通字段 / 输入轮，
 *    也不改 `package.revision` 或机器契约。`/api/compile` 收到作者包后真实编译，
 *    所以"重编译再试玩"用的是快照字节，不是历史摘要。
 *
 * 本文件不 import 任何东西（与 `diagnosticNavigation.ts` 一致），
 * 因为它在浏览器与 Node 两端都要能直接装载。
 */

/** 46 的四字段成功记录：本页局部编号、包 id、后端原摘要、提交时的文档字符串。 */
export interface PreviousCompileRecord {
  /** 本页自己的配置编号（**不是** `package.revision`）。 */
  revision?: number | null;
  packageId?: string | null;
  /** 后端那次编译原样返回的摘要。 */
  digest?: string | null;
  /** 提交给 `/api/compile` 的**已应用**文档字符串。 */
  document?: string | null;
}

/** 结果里"这份结果属于哪份配置"的只读来源。 */
export interface PreviousConditionSource {
  revision: number | null;
  packageId: string;
  /** 后端原来的摘要；没有就空串，**不自行推算**。 */
  digest: string;
}

export interface PcValue {
  game: { pc: number };
}

export interface PreviousConditionRequest {
  package: unknown;
  flowId: string;
  /** 单回合：一个值。与多回合互斥。 */
  values?: { game: { pc: number } };
  /** 多回合：逗号分开的每个值一回合。与 `values` 互斥。 */
  turnValues?: PcValue[];
}

export interface PreviousConditionError {
  where: string;
  message: string;
}

export type PcParseOutcome =
  | { numbers: number[] }
  | { error: PreviousConditionError };

export type PreviousConditionOutcome =
  | { request: PreviousConditionRequest; source: PreviousConditionSource }
  | { error: PreviousConditionError };

/** 旧来源包装的结果：解析后的旧作者包 + 命中的流程 + 只读来源四字段。 */
export interface PreviousSource {
  /** **解析后**的旧作者包（可直接作为请求的 package）。 */
  document: Record<string, unknown>;
  flow: Record<string, unknown>;
  source: {
    revision: number | null;
    packageId: string;
    digest: string;
    /** 记录里那份**原字符串**文档，不重新序列化。 */
    document: string;
  };
}

export type PreviousSourceOutcome =
  | PreviousSource
  | { error: PreviousConditionError };

/**
 * 从一次**成功编译记录**解析出旧来源与其中的那条流程。
 *
 * 这是 47/48/49 共用的**薄包装**：把"记录 → 解析文档 → 按精确 id 取流程 → 带出只读来源"
 * 这一串合成一次调用，避免每个入口各写一遍。它**不**做请求构造，也不碰页面状态。
 *
 * 与 `buildPreviousConditionRun` 的区别：后者是**条件试玩专用**（还要解析 pc、决定
 * values / turnValues）；本函数只回答"这份记录的这份流程长什么样"。
 */
export function resolvePreviousSource(
  record: PreviousCompileRecord | null | undefined,
  flowId: unknown,
): PreviousSourceOutcome {
  if (!record || typeof record !== "object") {
    return { error: { where: "record", message: "还没有成功的编译记录" } };
  }
  const parsed = parseDocument(record.document);
  if (parsed === null) {
    return {
      error: {
        where: "record.document",
        message: "这次成功记录里没有可用的作者配置快照",
      },
    };
  }
  const flows = Array.isArray(parsed.flows) ? (parsed.flows as unknown[]) : [];
  const resolved = resolvePreviousFlow(flows, flowId);
  if ("error" in resolved) return { error: resolved.error };

  const revision = typeof record.revision === "number"
      && Number.isInteger(record.revision) ? record.revision : null;
  return {
    document: parsed,
    flow: resolved.flow,
    source: {
      revision,
      packageId: readString(record.packageId),
      digest: readString(record.digest),
      // 记录里那份**原字符串**：不是 `JSON.stringify(parsed)`，
      // 因为重新序列化会改掉缩进/键序，那就不是"来源原字符串"了。
      document: readString(record.document),
    },
  };
}

/**
 * 把 pc 原文解析成整数序列。
 *
 * **与页面既有条件试玩逐字同语义**（这里是把它提出来共用，不是另立规则）：
 * - 逗号分割，逐项 `trim`；
 * - 任一项为空 → `pc[i]: value is blank`；
 * - 任一项非整数 → `pc[i]: "<原文>" is not an integer`；
 * - 结果是空数组 → `pc: at least one value is required`。
 *
 * `0` 是合法值（`Number("0")` 与 `Number.isInteger` 都通过）；
 * `"1,2,3"` 得到三个值，由调用方决定是单回合还是多回合。
 */
export function parsePcValues(raw: unknown): PcParseOutcome {
  const text = typeof raw === "string" ? raw : "";
  const parts = text.split(",");
  const numbers: number[] = [];
  for (let index = 0; index < parts.length; index += 1) {
    const item = (parts[index] ?? "").trim();
    if (item === "") {
      return { error: { where: `pc[${index}]`, message: "value is blank" } };
    }
    const value = Number(item);
    if (!Number.isInteger(value)) {
      return { error: { where: `pc[${index}]`, message: `"${item}" is not an integer` } };
    }
    numbers.push(value);
  }
  if (numbers.length === 0) {
    return { error: { where: "pc", message: "at least one value is required" } };
  }
  return { numbers };
}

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

/**
 * 在快照的流程列表里按**原 id 严格匹配**找出那一条。
 *
 * **不做任何归一化**：`"main"` 与 `" main "` 是两个不同的流程 id。
 * 上一版在匹配前对两侧都 `trim()`，于是
 * (a) 选中 `" main "` 时请求里发的是 `"main"`（身份被改写），
 * (b) 快照里同时有 `"main"` 与 `" main "` 时，选 `"main"` 会被算成"两个同名"而误拒。
 * 这两件事都让"按那一份旧配置试玩"名不副实，所以这里改成严格相等。
 *
 * 返回该流程对象与它的**原 id**；0 处或多处命中都拒绝（多义时不猜）。
 */
export function resolvePreviousFlow(
  flows: readonly unknown[],
  flowId: unknown,
): { flow: Record<string, unknown>; flowId: string } | { error: PreviousConditionError } {
  if (typeof flowId !== "string" || flowId === "") {
    return { error: { where: "flowId", message: "还没有选择流程" } };
  }
  const entries = flows.filter(
    (one): one is Record<string, unknown> => Boolean(one) && typeof one === "object",
  );
  const matched = entries.filter((one) => one.id === flowId);
  if (matched.length === 0) {
    return {
      error: {
        where: "flowId",
        message: `这份成功配置里没有流程 "${flowId}"`,
      },
    };
  }
  if (matched.length > 1) {
    return {
      error: {
        where: "flowId",
        message: `这份成功配置里有 ${matched.length} 个流程都叫 "${flowId}"，无法唯一确定`,
      },
    };
  }
  const flow = matched[0];
  if (!flow) {
    return { error: { where: "flowId", message: `无法确定流程 "${flowId}"` } };
  }
  // 原 id 原文 —— 不再用 `flowId` 变量的值替换它（两者此处相等，但语义上以快照为准）。
  return { flow, flowId: typeof flow.id === "string" ? flow.id : flowId };
}

function flowHasInputRounds(flow: Record<string, unknown>): boolean {
  const rounds = flow.inputRounds;
  return Array.isArray(rounds) && rounds.length > 0;
}

/**
 * 用**最近一次成功编译的配置快照**造一个条件试玩请求。
 *
 * 拒绝的四种情形都是"宁可说不行，也不要拿别的东西凑"：
 * 没有成功记录 / 记录里没有可解析的文档 / 流程 id 为空或在该快照里不唯一 /
 * 该流程声明了输入轮（本片不支持）。
 */
export function buildPreviousConditionRun(
  record: PreviousCompileRecord | null | undefined,
  flowId: unknown,
  rawPc: unknown,
): PreviousConditionOutcome {
  if (!record || typeof record !== "object") {
    return { error: { where: "record", message: "还没有成功的编译记录" } };
  }
  // R145：改走 `resolvePreviousSource` 薄包装（同一份 parseDocument + resolvePreviousFlow），
  // 这样 47/48/49 三个入口共用一条"记录 → 旧来源"的路径，不各写一遍。
  const resolved = resolvePreviousSource(record, flowId);
  if ("error" in resolved) return { error: resolved.error };
  const parsed = resolved.document;
  const flow = resolved.flow;
  // 请求里发的是**快照里的原 id 原文**，不是调用方传入后再拼出来的值。
  const wanted = typeof flow.id === "string" ? flow.id : "";
  if (flowHasInputRounds(flow)) {
    // 输入轮试玩属于另一条路，本片不做；**声明数据保持原样**，不删不改。
    return {
      error: {
        where: "flowId",
        message: `流程 "${wanted}" 声明了输入轮，本入口只做条件试玩；`
          + "该流程请用当前配置的输入收集试玩",
      },
    };
  }

  const pc = parsePcValues(rawPc);
  if ("error" in pc) return { error: pc.error };

  const numbers = pc.numbers;
  const first = numbers[0];
  if (first === undefined) {
    // `parsePcValues` 已保证非空；这里显式收口，避免非空断言。
    return { error: { where: "pc", message: "at least one value is required" } };
  }
  // 单值走 values、多值走 turnValues —— 与页面既有条件试玩一致。
  const request: PreviousConditionRequest = numbers.length > 1
    ? {
      package: parsed,
      flowId: wanted,
      turnValues: numbers.map((value) => ({ game: { pc: value } })),
    }
    : {
      package: parsed,
      flowId: wanted,
      values: { game: { pc: first } },
    };

  const revision = typeof record.revision === "number"
      && Number.isInteger(record.revision) ? record.revision : null;
  // R143：**来源字段保原样** —— 不 trim。去掉两端空白会让"这份结果属于哪个包"
  // 与原身份不一致（`" old package "` 被显示成 `"old package"`）。
  const packageId = readString(record.packageId);
  return {
    request,
    source: {
      revision,
      packageId,
      digest: readString(record.digest),
    },
  };
}
