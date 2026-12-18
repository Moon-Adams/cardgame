/**
 * 45-1：把一次**真实运行结果**变成只读的行列表。
 *
 * 真实数据来自 `/api/compile` 响应的 `payload.run`（`tools/compile_run_driver.py`
 * 的输出，`packages/editor/tests/runBridge.test.ts` 断言的同一份结构）：
 *
 * - `run.path`：按执行顺序的**步骤摘要**数组，每条
 *   `{ kind, exitId, selected, outcomeKind, conflicted, diagnostics }`
 *   （与 `python/rules_v1/runtime/match_runtime.py`、驱动里的 `_step_summary`
 *   同名同义；`selected` 与 `conflicted` 是**数组**）；
 * - `run.turns`：逐回合记录数组，每条
 *   `{ turn, player, before, after, changed, stopReason, exhausted, paused,
 *      instance, revision, conflicted, diagnostics, steps }`；
 *   `turn` 是 **1 基**序号，`steps` 与 `path` 同一套步骤摘要；
 *   单值（非 `turnValues`）运行模式下 `turns` 是**空数组**，步骤只在 `path` 里；
 * - 顶层停止原因的键是 **`stopReason`**（不是 `stoppedReason`）；
 * - 顶层**没有** `playerId`：玩家 id 在**每回合**的 `player` 上；
 * - 顶层另有 `flowId`：驱动本次真实运行的流程 id（本模块按契约取参数
 *   `submittedFlowId`，不从这里取）。
 *
 * 边界：
 * - **只读**：不重放调用、不推进状态、不写回；传入的 `run` 不被修改
 *   （`diagnostics` 只做**浅拷贝**，元素原样引用）；
 * - **没有出口就给 `null`**：不从 `conflicted`、诊断文字或状态名里猜节点；
 * - 输入全部是 `unknown`：缺字段、键名不对、类型不对都不抛异常；
 * - `rows` 的来源：`turns` 非空 → 逐回合展开；否则用非空的 `path` 每条合成一行
 *   （单值模式没有回合编号，`turnIndex` 给 0）。两者都空才给空列表。
 */

/** 运行轨迹里的一行（只读展示与导航用）。 */
export interface RunTraceRow {
  /** 该行所属回合序号（0 基），来自 turns 的数组下标。 */
  turnIndex: number;
  /** 该回合内的步骤序号（0 基）。 */
  stepIndex: number;
  /** 步骤类别原值（例如 "invoke" / "evaluate" 等，按实际数据）。 */
  kind: string;
  /** 该步骤的出口 id 原值；没有就是 null（**不编造**）。 */
  exitId: string | null;
  /** 用于导航的 flow id：**本次真实请求的 flowId**；该步骤没有出口时仍可给出。 */
  flowId: string;
  /** 选择到的目标等原值（按实际数据结构，可能是 null）。 */
  selected: string | null;
  /** 结果类别原值。 */
  outcomeKind: string | null;
  /** 是否冲突。 */
  conflicted: boolean;
  /** 该步骤原本的诊断（原样保留，不改写文案）。 */
  diagnostics: unknown[];
  /** 该行的可读摘要（中文，供列表显示）。 */
  summary: string;
}

/** 整个运行的只读视图。 */
export interface RunTraceView {
  /** 按 path 原顺序的流程 id（原样，不重排）。 */
  path: string[];
  /** 按 turns 原顺序的行。 */
  rows: RunTraceRow[];
  /** 结束/停止原因原值（缺失为 null）。 */
  stoppedReason: string | null;
  /** 玩家 id 原值（缺失为 null）。 */
  playerId: string | null;
}

/** 非数组一律当空数组：`turns` / `steps` / `path` / `diagnostics` 共用。 */
function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

/** 普通对象判定（数组不算对象：步骤/回合必须是记录）。 */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** 字符串原值；非字符串给空串（`kind` 这类非可空字段用）。 */
function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/**
 * 可空原值：非空字符串直接用；数字转成字符串保留原值；其余（含空串）视为缺失。
 *
 * 空串按缺失处理——一个空 id 不是"某个出口"，写成 `null` 比写成 `""` 诚实。
 */
function scalarText(value: unknown): string | null {
  if (typeof value === "string") return value.length > 0 ? value : null;
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return null;
}

/**
 * `selected` 真实是**数组**（例如 `["e1"]`），本字段类型是 `string | null`：
 * **多值用英文逗号连成一条**，这是**展示用连接，原值是数组**（页面只展示、不解析）；
 * 单值原样返回，空数组给 `null`。
 */
function readSelected(value: unknown): string | null {
  const single = scalarText(value);
  if (single !== null) return single;
  const ids: string[] = [];
  for (const item of asArray(value)) {
    const one = scalarText(item);
    if (one !== null) ids.push(one);
  }
  if (ids.length === 0) return null;
  return ids.join(",");
}

/**
 * `conflicted` 真实是**多个同时成立的出口 id**。
 *
 * `conflicted` 布尔位取"数组非空"，出口 id 只用于摘要展示——
 * **不**拿第一个 id 冒充 `exitId`（同一状态多个出口成立时并不存在"那个"出口）。
 */
function readConflict(value: unknown): { conflicted: boolean; ids: string[] } {
  if (Array.isArray(value)) {
    const ids: string[] = [];
    for (const item of value) {
      const one = scalarText(item);
      if (one !== null) ids.push(one);
    }
    return { conflicted: value.length > 0, ids };
  }
  if (typeof value === "boolean") return { conflicted: value, ids: [] };
  return { conflicted: false, ids: [] };
}

/** 诊断原样保留：数组浅拷贝，元素引用不改（也不改文案）。 */
function readDiagnostics(value: unknown): unknown[] {
  return Array.isArray(value) ? [...value] : [];
}

/**
 * 一行摘要。**只放真实值**：`kind` / `exitId` / `outcomeKind` / `selected` /
 * 冲突出口名 / 诊断条数；不写"成功""失败"这类替换原有语义的措辞。
 *
 * 位置数字按 1 基写给人看（`turnIndex` / `stepIndex` 两个字段仍是 0 基原值）。
 */
function buildSummary(input: {
  turnIndex: number;
  stepIndex: number;
  kind: string;
  exitId: string | null;
  selected: string | null;
  outcomeKind: string | null;
  conflicted: boolean;
  conflictIds: string[];
  diagnosticCount: number;
}): string {
  const parts = [
    `kind=${input.kind === "" ? "无" : input.kind}`,
    `exitId=${input.exitId ?? "无"}`,
    `outcomeKind=${input.outcomeKind ?? "无"}`,
  ];
  if (input.selected !== null) parts.push(`selected=${input.selected}`);
  let line = `回合 ${input.turnIndex + 1} 第 ${input.stepIndex + 1} 步：`
    + parts.join("，");
  if (input.conflicted) {
    line += input.conflictIds.length > 0
      ? `，冲突出口=${input.conflictIds.join("、")}`
      : "，存在冲突";
  }
  if (input.diagnosticCount > 0) line += `，诊断 ${input.diagnosticCount} 条`;
  return line;
}

/** 一个步骤摘要 → 一行。非对象步骤由调用方跳过（这里只处理已确认的对象）。 */
function buildRow(
  step: Record<string, unknown>,
  turnIndex: number,
  stepIndex: number,
  flowId: string,
): RunTraceRow {
  const kind = text(step.kind);
  const exitId = scalarText(step.exitId);
  const selected = readSelected(step.selected);
  const outcomeKind = scalarText(step.outcomeKind);
  const conflict = readConflict(step.conflicted);
  const diagnostics = readDiagnostics(step.diagnostics);
  return {
    turnIndex,
    stepIndex,
    kind,
    exitId,
    flowId,
    selected,
    outcomeKind,
    conflicted: conflict.conflicted,
    diagnostics,
    summary: buildSummary({
      turnIndex,
      stepIndex,
      kind,
      exitId,
      selected,
      outcomeKind,
      conflicted: conflict.conflicted,
      conflictIds: conflict.ids,
      diagnosticCount: diagnostics.length,
    }),
  };
}

/**
 * `path`：**原顺序、原条数**地给出流程 id。
 *
 * 条目本身是字符串时原样保留；是对象时用它的 `flowId`（若有），
 * 否则用本次真实请求的 `flowId`——这些步骤确实都在该流程里执行，不是猜出来的。
 */
function readPath(rawPath: unknown[], flowId: string): string[] {
  const path: string[] = [];
  for (let index = 0; index < rawPath.length; index += 1) {
    const entry = rawPath[index];
    if (typeof entry === "string") {
      path.push(entry);
      continue;
    }
    if (isRecord(entry)) {
      const own = scalarText(entry.flowId);
      if (own !== null) {
        path.push(own);
        continue;
      }
    }
    path.push(flowId);
  }
  return path;
}

/** 顶层停止原因：先看记录本身，再回落到**最后一个回合**的原值。 */
function readStoppedReason(
  run: Record<string, unknown> | null,
  turns: unknown[],
): string | null {
  if (run !== null) {
    const direct = scalarText(run.stoppedReason) ?? scalarText(run.stopReason);
    if (direct !== null) return direct;
  }
  for (let index = turns.length - 1; index >= 0; index -= 1) {
    const turn = turns[index];
    if (isRecord(turn)) {
      const one = scalarText(turn.stopReason);
      if (one !== null) return one;
    }
  }
  return null;
}

/** 玩家 id：顶层没有该键，回落到**第一个回合**的行动者 `player`。 */
function readPlayerId(
  run: Record<string, unknown> | null,
  turns: unknown[],
): string | null {
  if (run !== null) {
    const direct = scalarText(run.playerId) ?? scalarText(run.player);
    if (direct !== null) return direct;
  }
  for (const turn of turns) {
    if (!isRecord(turn)) continue;
    const one = scalarText(turn.player) ?? scalarText(turn.playerId);
    if (one !== null) return one;
  }
  return null;
}

/** 空视图（每次新建，不共享可变对象）。 */
function emptyView(): RunTraceView {
  return { path: [], rows: [], stoppedReason: null, playerId: null };
}

/** 回合记录 → 行：`turnIndex` 用真实下标，`stepIndex` 用该回合 `steps` 的下标。 */
function rowsFromTurns(turns: unknown[], flowId: string): RunTraceRow[] {
  const rows: RunTraceRow[] = [];
  for (let turnIndex = 0; turnIndex < turns.length; turnIndex += 1) {
    const turn = turns[turnIndex];
    // 回合不是对象：该回合没有步骤可读（下标照旧，不重排）。
    if (!isRecord(turn)) continue;
    const steps = asArray(turn.steps);
    for (let stepIndex = 0; stepIndex < steps.length; stepIndex += 1) {
      const step = steps[stepIndex];
      // 步骤不是对象：跳过，但 `stepIndex` 仍是它在数组里的真实下标。
      if (!isRecord(step)) continue;
      rows.push(buildRow(step, turnIndex, stepIndex, flowId));
    }
  }
  return rows;
}

/**
 * 单值模式下 `run.turns` 是空数组，步骤只落在 `run.path`（真实驱动如此）。
 * 这时按 `path` **每条合成一行**：单值运行没有回合编号，`turnIndex` 统一给 0
 * （唯一的一次批次），`stepIndex` 用 `path` 的原下标。顺序与条数不重排。
 */
function rowsFromPath(rawPath: unknown[], flowId: string): RunTraceRow[] {
  const rows: RunTraceRow[] = [];
  for (let stepIndex = 0; stepIndex < rawPath.length; stepIndex += 1) {
    const step = rawPath[stepIndex];
    if (!isRecord(step)) continue;
    rows.push(buildRow(step, 0, stepIndex, flowId));
  }
  return rows;
}

/**
 * 行来源：`turns` 非空 → 逐回合展开；否则（空/不是数组）用非空的 `path` 合成。
 *
 * 两者都空就是"本次没有步骤"，给 `[]`。**`view.path` 不因此改变**（仍原顺序原条数）。
 */
function buildRows(
  turns: unknown[],
  rawPath: unknown[],
  flowId: string,
): RunTraceRow[] {
  if (turns.length > 0) return rowsFromTurns(turns, flowId);
  if (rawPath.length > 0) return rowsFromPath(rawPath, flowId);
  return [];
}

function build(run: unknown, submittedFlowId: unknown): RunTraceView {
  // flowId 只认参数原值：非字符串或空串给 ""（不拿别的字段顶替）。
  const flowId = text(submittedFlowId);
  const record = isRecord(run) ? run : null;

  const rawPath = record === null ? [] : asArray(record.path);
  const path = readPath(rawPath, flowId);

  const turns = record === null ? [] : asArray(record.turns);

  return {
    path,
    rows: buildRows(turns, rawPath, flowId),
    stoppedReason: readStoppedReason(record, turns),
    playerId: readPlayerId(record, turns),
  };
}

/** 45-1：把一次真实运行结果变成只读的行列表。 */
export function buildRunTraceRows(
  run: unknown,
  submittedFlowId: unknown,
): RunTraceView {
  try {
    return build(run, submittedFlowId);
  } catch {
    // 连属性读取都抛的输入（恶意 getter 等）：给空视图，**不把异常带给页面**。
    return emptyView();
  }
}
