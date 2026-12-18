/**
 * EC-NEXT-R147-49 第 1 步：**最近成功配置的对象字段试玩请求**（纯函数）。
 *
 * 与 47/48 同源：用**最近一次成功编译的那份作者配置快照**，
 * 造一个可直接交给 `/api/compile` 的**对象字段试玩**请求。
 *
 * 本模块只做三件事：从旧来源取旧文档与旧流程、用**既有 collector** 列出该流程可达的字段、
 * 用**既有解析器**把本区原文变成 `values`。不做 IO、不读页面状态、不猜。
 *
 * 四条边界（都用拒绝/空结果表达）：
 * 1. **字段列表只按旧流程可达依赖生成** —— 复用 `integerReadForm.collectReadPlayFields`，
 *    **不扫第二套图**、不读当前 `ordinaryFieldValues`。
 * 2. **合法 `fields` 为空就是"无依赖"**（返回 `values: {}`），不报错。
 * 3. **请求只含 `{package: 旧document, flowId, values}`** —— 不补 `game.pc`、
 *    不附带初始化/调用/输入序列。
 * 4. 旧流程若声明**非空** `inputRounds`，本片**明确提示旧输入模式未接**并拒绝
 *    （声明数据原样保留）；空数组照常放行。
 *
 * 共享来源（四字段）由调用方注入 `SourceResolver`，与 48 保持同一形态，
 * 避免两个模块互相 import 造成装载顺序耦合。
 */

import * as integerReadForm from "./integerReadForm.ts";

import type { PreviousSource } from "./previousConditionRun.ts";

export interface PreviousCompileRecord {
  revision?: number | null;
  packageId?: string | null;
  digest?: string | null;
  document?: string | null;
}

export interface PreviousFieldError {
  where: string;
  message: string;
}

/** 由调用方注入的共享来源解析器（`resolvePreviousSource`）。 */
export type SourceResolver = (
  record: PreviousCompileRecord | null | undefined,
  flowId: unknown,
) => PreviousSource | { error: PreviousFieldError };

export type FieldValue = number | boolean | string | number[] | boolean[] | string[];
export type FieldValues = Record<string, Record<string, FieldValue>>;

export interface PreviousFieldSource {
  revision: number | null;
  packageId: string;
  digest: string;
  /** 记录里的**原字符串**文档。 */
  document: string;
}

export interface PreviousFieldRequest {
  package: unknown;
  flowId: string;
  values: FieldValues;
}

export type PreviousFieldListOutcome =
  | { fields: integerReadForm.ReadPlayField[]; source: PreviousFieldSource }
  | { error: PreviousFieldError };

export type PreviousFieldRunOutcome =
  | { request: PreviousFieldRequest; source: PreviousFieldSource }
  | { error: PreviousFieldError };

function readString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function flowHasInputRounds(flow: Record<string, unknown>): boolean {
  const rounds = flow.inputRounds;
  return Array.isArray(rounds) && rounds.length > 0;
}

function sourceOf(resolved: PreviousSource): PreviousFieldSource {
  return {
    revision: resolved.source.revision,
    packageId: resolved.source.packageId,
    digest: resolved.source.digest,
    document: resolved.source.document,
  };
}

/**
 * 列出**旧流程**上这条普通字段路径实际需要的读取字段。
 *
 * 合法但没有依赖时返回 `fields: []`（那是"这份配置不需要字段输入"，不是错误）。
 * collector 自己给出的诊断**带 where 与原因**，原样转出。
 */
export function listPreviousFieldInputs(
  record: PreviousCompileRecord | null | undefined,
  flowId: unknown,
  resolveSource: SourceResolver,
): PreviousFieldListOutcome {
  const resolved = resolveSource(record, flowId);
  if ("error" in resolved) return { error: resolved.error };

  const flow = resolved.flow;
  const oldFlowId = readString(flow.id);
  if (flowHasInputRounds(flow)) {
    return {
      error: {
        where: "flowId",
        message: `流程 "${oldFlowId}" 声明了输入轮，本入口只做对象字段试玩；`
          + "旧输入轮模式尚未接入",
      },
    };
  }

  let collected: { fields: integerReadForm.ReadPlayField[];
    diagnostics: integerReadForm.PlayFieldDiagnostic[] };
  try {
    collected = integerReadForm.collectReadPlayFields(
      resolved.document as never, oldFlowId);
  } catch (error) {
    return {
      error: {
        where: "document",
        message: "无法从这份旧配置收集字段：" + String(
          (error as Error)?.message ?? error),
      },
    };
  }
  const first = collected.diagnostics[0];
  if (first) {
    return { error: { where: first.where, message: first.message } };
  }
  return { fields: collected.fields, source: sourceOf(resolved) };
}

/**
 * 用**最近一次成功编译的配置快照**造一个对象字段试玩请求。
 *
 * `rawMap` 的键是 `integerReadForm.fieldKey(objectId, field)`（与页面既有字段行一致）；
 * `providedTextKeys` 只对 `text` 字段有意义（勾选才提供）。
 * 解析全部沿**既有** `parseReadPlayValues`：整数空白=未提供、`0` 保留、
 * bool 沿未提供/false/true、text 空串与未提供分开、集合用 JSON 原文。
 */
export function buildPreviousFieldRun(
  record: PreviousCompileRecord | null | undefined,
  flowId: unknown,
  rawMap: Record<string, string> | null | undefined,
  providedTextKeys: ReadonlySet<string> | null | undefined,
  resolveSource: SourceResolver,
): PreviousFieldRunOutcome {
  const listed = listPreviousFieldInputs(record, flowId, resolveSource);
  if ("error" in listed) return { error: listed.error };

  const resolved = resolveSource(record, flowId);
  if ("error" in resolved) return { error: resolved.error };
  const oldFlowId = readString(resolved.flow.id);

  let parsed: { values: FieldValues;
    diagnostics: integerReadForm.PlayFieldDiagnostic[] };
  try {
    parsed = integerReadForm.parseReadPlayValues(
      listed.fields,
      rawMap ?? {},
      providedTextKeys ?? new Set<string>(),
    );
  } catch (error) {
    return {
      error: {
        where: "values",
        message: "无法解析字段原文：" + String(
          (error as Error)?.message ?? error),
      },
    };
  }
  const first = parsed.diagnostics[0];
  if (first) {
    return { error: { where: first.where, message: first.message } };
  }
  return {
    request: {
      package: resolved.document,
      flowId: oldFlowId,
      values: parsed.values,
    },
    source: listed.source,
  };
}
