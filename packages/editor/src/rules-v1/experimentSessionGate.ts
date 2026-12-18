/**
 * **实验会话有效性闸门**（R190 拆分）。
 *
 * 会话建立时把「当时跑的是什么」记下来；此后任何一项变了，会话就不再对应当前输入。
 * 本模块把这条判断收成**纯函数**：
 * - 页面用它决定按钮是否禁用、是否先说明原因；
 * - 预览（81）也用它判断"当前调试局还能不能作为来源"。
 *
 * 刻意不读 DOM：调用方把当前值算好传进来。
 */

/** 建立会话时记下的身份。 */
export interface ExperimentSessionIdentity {
  /** 当时的文档原文。 */
  documentText: string;
  /** 当时的应用序号。 */
  editSeq: number;
  /** 当时的执行输入 key（事项 + 初始化 + 两段来源）。 */
  draftKey: string;
  /** 当时的两段来源；旧会话可能没有这个字段。 */
  planSource?: string;
}

/** 当前值（与身份同形）。 */
export interface ExperimentCurrentIdentity {
  documentText: string;
  editSeq: number;
  draftKey: string;
  planSource: string;
}

/**
 * 会话是否仍对应当前输入。
 *
 * 返回 `null` 表示有效；否则是**一句可以直接显示的中文原因**。
 * 顺序刻意固定：先说"没有会话"，再说配置、输入、来源 —— 越靠前越根本。
 */
export function experimentStaleReason(
  session: ExperimentSessionIdentity | null | undefined,
  current: ExperimentCurrentIdentity,
): string | null {
  if (!session) return "尚未建立实验会话";
  if (current.documentText !== session.documentText) {
    return "当前配置已改动，这个实验会话属于之前的配置";
  }
  if (current.editSeq !== session.editSeq) {
    return "当前配置已改动，这个实验会话属于之前的配置";
  }
  if (current.draftKey !== session.draftKey) {
    return "实验输入已改动，请重新建立会话";
  }
  // **模式变了也过期**（来源是会话身份的一部分）
  if (current.planSource !== (session.planSource ?? "experiment")) {
    return "两段来源已切换，请重新建立会话";
  }
  return null;
}

/** 执行输入 key：两段来源 + 事项与初始化。 */
export function experimentDraftKey(
  planSource: string,
  inputs: { entries: unknown; selections: unknown },
  draftKeyOfInputs: (inputs: { entries: unknown; selections: unknown }) => string,
): string {
  return planSource + "|" + draftKeyOfInputs(inputs);
}
