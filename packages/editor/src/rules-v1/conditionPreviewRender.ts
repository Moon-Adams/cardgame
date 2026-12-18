/**
 * 条件预览的**纯渲染层**（R190 拆分）。
 *
 * 这里只做「把一次回包变成人读的几行文字」，**不碰 DOM、不读全局状态**：
 * - 76 的**测试值预览**用 {@link testValuePreviewLines}；
 * - 81 的**局内预览**用 {@link sessionPreviewLines}。
 *
 * 两套结果**必须分开显示**（PLAN 81④），所以两个函数都刻意不共享"结果槽"概念，
 * 只共享 {@link PREVIEW_KIND_LABELS} 这一份措辞表 —— 免得两处说法不一致。
 */

/** 六种 `outcome.kind` 的中文说法（**唯一来源**）。 */
export const PREVIEW_KIND_LABELS: Readonly<Record<string, string>> = {
  candidate: "有出口成立（候选）",
  hold: "没有出口成立（保持）",
  conflict: "多个出口同时成立（冲突）",
  error: "求值出错",
  not_configured: "这个事件还没配条件",
  unsupported: "本预览暂不支持这种基准",
};

/** 76 的措辞更贴近"测试值"语境（与 81 的"局内"区分）。 */
const TEST_VALUE_KIND_LABELS: Readonly<Record<string, string>> = {
  candidate: "条件成立（该出口会成立）",
  hold: "条件不成立（没有出口成立）",
  conflict: "冲突（多个出口同时成立）",
  error: "求值失败（缺值或取值不对）",
  not_configured: "这个事件还没有条件",
  unsupported: "本预览未支持这种条件基准",
};

/** 取措辞；未知 kind 明确写出来，不猜。 */
export function previewKindLabel(kind: string): string {
  const found: string | undefined = PREVIEW_KIND_LABELS[kind];
  return found ?? `未识别结果（${kind}）`;
}

export function testValueKindLabel(kind: string): string {
  const found: string | undefined = TEST_VALUE_KIND_LABELS[kind];
  return found ?? `未识别结果（${kind}）`;
}

/** 76：一条测试值预览的**单行**结论文本。 */
export function testValuePreviewLines(outcome: {
  kind?: string;
  exitId?: string;
  target?: string;
  diagnostics?: string[];
}): string[] {
  const kind = String(outcome.kind ?? "");
  const parts = [`预览结果：${testValueKindLabel(kind)}`];
  if (outcome.exitId) parts.push(`出口 ${outcome.exitId}`);
  if (outcome.target) parts.push(`目标 ${outcome.target}`);
  const diagnostics = outcome.diagnostics ?? [];
  if (diagnostics.length > 0) parts.push(`诊断：${diagnostics.join("；")}`);
  parts.push("（只是预览：没有建对局、没有提交、没有产生任何运行事实）");
  return [parts.join(" · ")];
}

/** 81 的局内预览回包（只取这里用到的字段）。 */
export interface SessionPreviewReply {
  ok?: boolean;
  eventId?: string;
  revision?: number | null;
  flowStates?: Record<string, string>;
  source?: string;
  outcome?: {
    kind?: string;
    exitId?: string;
    target?: string;
    reason?: string;
    diagnostics?: string[];
    conflicted?: string[];
  };
}

export interface SessionPreviewOptions {
  /** 来源是否仍然成立（false 时照样显示，但标成历史参考）。 */
  stillMatches: boolean;
  /** 兜底事件 id（回包里没有时用）。 */
  fallbackEventId?: string;
}

/**
 * 81：一条**局内预览**的多行文本。
 *
 * 首行固定是只读声明，末行固定是"真值不等于执行资格" ——
 * 这两句是 PLAN 81④ 明文要求的，放在纯层保证**任何渲染路径都带**。
 */
export function sessionPreviewLines(
  reply: SessionPreviewReply,
  options: SessionPreviewOptions,
): string[] {
  const lines: string[] = [];
  lines.push("只读条件预览；未产生资格或执行。");
  if (!options.stillMatches) {
    lines.push("（这条预览已过期：来源或会话变了，下面的值只作历史参考。）");
  }
  const revision = reply.revision;
  lines.push(`来源：当前调试局的已提交状态（revision ${revision ?? "?"}）`);
  const flows = reply.flowStates ?? {};
  const names = Object.keys(flows);
  lines.push(
    "流程：" + (names.length === 0
      ? "（无）"
      : names.map((one) => `${one}=${flows[one]}`).join(" · ")),
  );
  lines.push(`事件：${reply.eventId ?? options.fallbackEventId ?? ""}`);
  const outcome = reply.outcome ?? {};
  const kind = String(outcome.kind ?? "error");
  lines.push("结果：" + previewKindLabel(kind));
  if (outcome.exitId) {
    lines.push(`出口：${outcome.exitId} → ${outcome.target || "（无目标）"}`);
  }
  if (outcome.reason) lines.push("说明：" + outcome.reason);
  for (const one of outcome.diagnostics ?? []) lines.push("诊断：" + one);
  for (const one of outcome.conflicted ?? []) lines.push("冲突出口：" + one);
  lines.push("（这是条件真值，不等于当前就有执行资格。）");
  return lines;
}

/** 76：结果过期时的**具名**说明（哪些来源变了）。 */
export function stalePreviewNote(reasons: readonly string[]): string {
  return `（这条结果已过期：${reasons.join("、")}） 请重新点「预览条件」。`;
}
