/**
 * EC-NEXT-R148-50 第 1 步：**最近成功配置的只初始化试玩请求**（纯函数）。
 *
 * 用**最近一次成功编译的那份作者配置快照**，造一个只做初始化的 `setupOnly` 请求。
 * 与 48 的方法试玩共用同一份「旧来源」，但语义相反的一半在这里：
 *
 * - **不需要 pc**（当前「只初始化」分支本来就不需要）；
 * - **空成员是合法的** —— `members: []` 要照发，不能因为"没填成员"就拒绝；
 * - **不带 invoke / state / values / turnValues / inputSequence**；
 * - 原定义是否存在、成员类型、区域容量**仍由后端 `apply_setup` 核对** ——
 *   本模块**不创建缺失定义、不复制容量**，也不替后端预判容量够不够。
 *
 * 与 48/49 一样用注入的 `SourceResolver`，不绑模块装载顺序。
 */

import type { PreviousSource } from "./previousConditionRun.ts";

export interface PreviousCompileRecord {
  revision?: number | null;
  packageId?: string | null;
  digest?: string | null;
  document?: string | null;
}

export interface PreviousSetupError {
  where: string;
  message: string;
}

/** 由调用方注入的共享来源解析器（`resolvePreviousSource`）。 */
export type SourceResolver = (
  record: PreviousCompileRecord | null | undefined,
  flowId: unknown,
) => PreviousSource | { error: PreviousSetupError };

export interface PreviousSetupInput {
  flowId?: unknown;
  regionId?: unknown;
  memberText?: unknown;
}

export interface PreviousSetupSource {
  revision: number | null;
  packageId: string;
  digest: string;
  /** 记录里的**原字符串**文档。 */
  document: string;
}

export interface PreviousSetupRequest {
  package: unknown;
  flowId: string;
  setup: {
    regions: { id: string; ordered: true; members: string[] }[];
  };
}

export type PreviousSetupOutcome =
  | { request: PreviousSetupRequest; source: PreviousSetupSource }
  | { error: PreviousSetupError };

function readString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function flowHasInputRounds(flow: Record<string, unknown>): boolean {
  const rounds = flow.inputRounds;
  return Array.isArray(rounds) && rounds.length > 0;
}

/**
 * 用**最近一次成功编译的配置快照**造一个只初始化请求。
 *
 * 成员解析沿 48/既有 playRequest 的做法：按逗号切、逐项 trim、丢空项；
 * **全空就给 `members: []`** —— 那是"这个区域先空着"，合法，不是输入错误。
 */
export function buildPreviousSetupRun(
  record: PreviousCompileRecord | null | undefined,
  input: PreviousSetupInput,
  resolveSource: SourceResolver,
): PreviousSetupOutcome {
  const resolved = resolveSource(record, input.flowId);
  if ("error" in resolved) return { error: resolved.error };

  const flow = resolved.flow;
  const oldFlowId = readString(flow.id);

  // 旧流程声明了输入轮：本片只做初始化，**明确说明旧输入轮模式后续接入**，
  // 不删除声明、也不改模式。
  if (flowHasInputRounds(flow)) {
    return {
      error: {
        where: "flowId",
        message: `流程 "${oldFlowId}" 声明了输入轮，本入口只做初始化；`
          + "旧输入轮模式后续接入",
      },
    };
  }

  // 区域沿既有做法 trim 后非空；**区域必须有名字**才能置放。
  const regionId = readString(input.regionId).trim();
  if (regionId === "") {
    return { error: { where: "regionId", message: "初始化需要先填区域 id" } };
  }

  // 成员：逗号分隔、逐项 trim、**丢空项**；全空则 `members: []`（合法）。
  const members = readString(input.memberText)
    .split(",").map((one) => one.trim()).filter(Boolean);

  return {
    request: {
      package: resolved.document,
      flowId: oldFlowId,
      setup: { regions: [{ id: regionId, ordered: true, members }] },
    },
    source: {
      revision: resolved.source.revision,
      packageId: resolved.source.packageId,
      digest: resolved.source.digest,
      document: resolved.source.document,
    },
  };
}
