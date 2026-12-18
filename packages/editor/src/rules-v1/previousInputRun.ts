/**
 * EC-NEXT-R149-51 第 1 步：**最近成功配置的输入轮试玩**（纯函数）。
 *
 * 对应**当前简单入口的所选流程首条输入声明**：记录里其余声明原样保留，后续轮选择与
 * 完整调试继续另排。旧输入来自**同一份快照**的参与者及其各自已声明字段 ——
 * **不从当前包补玩家、字段或 `answer`**。
 *
 * 三条边界：
 * 1. **不跨流程找可用声明** —— 只看精确旧 flow 的**首条** `inputRounds`；
 *    无声明 / 状态不属于旧流程 / 参与者定义无法唯一定位 → 明确 error。
 * 2. **零字段参与者列诊断、不造 `answer`**，其他参与者仍可输入。
 * 3. **零提交显式 `inputSequence: []`** —— 那是「等待」，不退回条件/方法，
 *    也不带 `values`/`setup`/`invoke`。
 *
 * 值解析沿现有入口：`raw.trim()` → 空白省略 → `Number` 有限则数值、否则文本；
 * **`0` 保留**；本片**不解析新 JSON/布尔类型**。
 */

import type { PreviousSource } from "./previousConditionRun.ts";

export interface PreviousCompileRecord {
  revision?: number | null;
  packageId?: string | null;
  digest?: string | null;
  document?: string | null;
}

export interface PreviousInputError {
  where: string;
  message: string;
}

/** 由调用方注入的共享来源解析器（`resolvePreviousSource`）。 */
export type SourceResolver = (
  record: PreviousCompileRecord | null | undefined,
  flowId: unknown,
) => PreviousSource | { error: PreviousInputError };

export interface PreviousInputParticipant {
  player: string;
  fields: string[];
}

export interface PreviousInputDeclaration {
  flowId: string;
  stateId: string;
  roundId: string;
  participants: PreviousInputParticipant[];
}

export interface PreviousInputSource {
  revision: number | null;
  packageId: string;
  digest: string;
  /** 记录里的**原字符串**文档。 */
  document: string;
}

export interface PreviousInputStep {
  flowId: string;
  stateId: string;
  op: "submit";
  player: string;
  payload: Record<string, number | string>;
}

export interface PreviousInputRequest {
  package: unknown;
  flowId: string;
  inputSequence: PreviousInputStep[];
}

export type PreviousInputDeclarationOutcome =
  | { declaration: PreviousInputDeclaration; source: PreviousInputSource }
  | { error: PreviousInputError };

export type PreviousInputRunOutcome =
  | { request: PreviousInputRequest; source: PreviousInputSource }
  | { error: PreviousInputError };

function readString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

/**
 * 本模块 rawMap 的键：`JSON.stringify` 身份元组。
 *
 * 用 JSON 而不是拼分隔符 —— 玩家名/字段名里出现分隔符也不会歧义
 * （与 `integerReadForm.fieldKey` 同一考虑）。
 */
export function previousInputKey(
  declaration: PreviousInputDeclaration | null | undefined,
  player: unknown,
  field: unknown,
): string {
  return JSON.stringify([
    readString(declaration?.flowId),
    readString(declaration?.stateId),
    readString(player),
    readString(field),
  ]);
}

/**
 * 从**精确旧流程**的首条输入声明解析出参与者及其字段。
 *
 * 参与者定义按**原字符串精确匹配**；同一 id 出现多次（无法唯一定位）明确拒绝 ——
 * 不挑第一个，那会把输入记到错误的定义上。
 */
export function resolvePreviousInputDeclaration(
  record: PreviousCompileRecord | null | undefined,
  flowId: unknown,
  resolveSource: SourceResolver,
): PreviousInputDeclarationOutcome {
  const resolved = resolveSource(record, flowId);
  if ("error" in resolved) return { error: resolved.error };

  const flow = resolved.flow;
  const oldFlowId = readString(flow.id);
  const rounds = asArray(flow.inputRounds);
  const first = rounds[0];
  if (!first || typeof first !== "object") {
    return {
      error: {
        where: "flowId",
        message: `流程 "${oldFlowId}" 没有输入轮声明，本入口只做输入轮试玩`,
      },
    };
  }
  const round = first as Record<string, unknown>;
  const stateId = readString(round.stateId);
  const states = asArray(flow.states).map((one) => readString(one));
  if (stateId === "") {
    return {
      error: { where: "stateId", message: "这条输入声明没有 stateId" },
    };
  }
  // R151 PREVIOUS04：**无条件**要求声明状态属于旧流程。
  // 原来写的是 `states.length > 0 && ...`，于是 `states` 空/缺时整条检查被跳过，
  // 把"没有声明任何状态"的流程当成可以接输入 —— 与真实编译结论不一致。
  // 空列表 ⇒ 必然不包含 ⇒ 必然拒绝，这才是"状态属于旧流程"的字面含义。
  if (!states.includes(stateId)) {
    return {
      error: {
        where: "stateId",
        message: states.length === 0
          ? `旧流程 "${oldFlowId}" 没有声明任何状态，输入声明的状态 "${stateId}" 无从归属`
          : `输入声明的状态 "${stateId}" 不属于旧流程 "${oldFlowId}"`,
      },
    };
  }

  const refs = asArray(round.participantRefs).map((one) => readString(one));
  if (refs.length === 0) {
    return {
      error: { where: "participantRefs", message: "这条输入声明没有参与者" },
    };
  }

  const definitions = asArray(resolved.document.definitions);
  const participants: PreviousInputParticipant[] = [];
  for (const player of refs) {
    const matched = definitions.filter((one) => one && typeof one === "object"
      && readString((one as Record<string, unknown>).id) === player);
    if (matched.length === 0) {
      return {
        error: {
          where: "participantRefs",
          message: `旧快照里没有参与者定义 "${player}"`,
        },
      };
    }
    if (matched.length > 1) {
      return {
        error: {
          where: "participantRefs",
          message: `参与者定义 "${player}" 在旧快照里出现 ${matched.length} 次，无法唯一定位`,
        },
      };
    }
    const definition = matched[0] as Record<string, unknown>;
    const fields = asArray(definition.fields)
      .map((one) => readString(one))
      .filter((one) => one !== "");
    // 零字段**不造 answer**：列出空数组，由调用方给具名诊断。
    participants.push({ player, fields });
  }

  return {
    declaration: {
      flowId: oldFlowId,
      stateId,
      roundId: readString(round.id),
      participants,
    },
    source: {
      revision: resolved.source.revision,
      packageId: resolved.source.packageId,
      digest: resolved.source.digest,
      document: resolved.source.document,
    },
  };
}

/** 参与者第一条字段（沿用当前入口「初始选第一项」的做法）。 */
export function firstFieldOf(participant: PreviousInputParticipant): string {
  return participant.fields[0] ?? "";
}

/**
 * 按**旧声明**造输入轮请求。
 *
 * - 单字段参与者自动取那一个；多字段按 `fieldChoice`（`player -> field`）；
 *   **显式给了但不在该参与者的字段里 → 定位拒绝**（不悄悄换一个）。
 * - 零字段参与者跳过（调用方已在界面给诊断），**不编造字段**。
 * - 按声明参与者顺序；`raw.trim()` 空白 = 未提交（跳过）。
 * - 零提交 → `inputSequence: []`（等待），**不是**退回别的模式。
 */
export function buildPreviousInputRun(
  record: PreviousCompileRecord | null | undefined,
  flowId: unknown,
  rawMap: Record<string, string> | null | undefined,
  fieldChoice: ReadonlyMap<string, string> | Record<string, string> | null | undefined,
  resolveSource: SourceResolver,
): PreviousInputRunOutcome {
  const listed = resolvePreviousInputDeclaration(record, flowId, resolveSource);
  if ("error" in listed) return { error: listed.error };
  const declaration = listed.declaration;
  // 请求里的 `package` 是**旧文档本身**，所以再取一次共享来源
  // （与 49 `buildPreviousFieldRun` 同一写法；声明结果里只有声明与四字段来源）。
  const resolved = resolveSource(record, flowId);
  if ("error" in resolved) return { error: resolved.error };
  const map = rawMap ?? {};

  const choose = (player: string): string => {
    let picked = "";
    if (fieldChoice instanceof Map) picked = String(fieldChoice.get(player) ?? "");
    else if (fieldChoice && typeof fieldChoice === "object") {
      picked = String((fieldChoice as Record<string, string>)[player] ?? "");
    }
    return picked;
  };

  const steps: PreviousInputStep[] = [];
  for (const participant of declaration.participants) {
    let field = "";
    if (participant.fields.length === 0) continue;      // 零字段：不造 answer
    if (participant.fields.length === 1) {
      const picked = choose(participant.player);
      if (picked !== "" && picked !== participant.fields[0]) {
        return {
          error: {
            where: "fieldChoice",
            message: `参与者 "${participant.player}" 只有一个字段 "${participant.fields[0]}"，`
              + `选择 "${picked}" 无效`,
          },
        };
      }
      field = participant.fields[0] ?? "";
    } else {
      const picked = choose(participant.player);
      field = picked === "" ? (participant.fields[0] ?? "") : picked;
      if (!participant.fields.includes(field)) {
        return {
          error: {
            where: "fieldChoice",
            message: `参与者 "${participant.player}" 没有字段 "${field}"（可选：`
              + `${participant.fields.join("、")}）`,
          },
        };
      }
    }

    if (field === "") continue;                         // 零字段已跳过；这里只是收窄
    const raw = map[previousInputKey(declaration, participant.player, field)];
    const text = typeof raw === "string" ? raw.trim() : "";
    if (text === "") continue;                          // 空文本 = 未提交
    const numeric = Number(text);
    const value = Number.isFinite(numeric) ? numeric : text;
    steps.push({
      flowId: declaration.flowId,
      stateId: declaration.stateId,
      op: "submit",
      player: participant.player,
      payload: { [field]: value },
    });
  }

  return {
    request: {
      package: resolved.document,
      flowId: declaration.flowId,
      inputSequence: steps,
    },
    source: listed.source,
  };
}
