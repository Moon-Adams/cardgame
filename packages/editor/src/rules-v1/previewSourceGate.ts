/**
 * **预览来源闸门**（R190 拆分；R191 按 QA-EC81-PREVIEW01 补全身份字段）。
 *
 * 两次预览（76 的测试值、81 的局内）都要回答同一个问题：
 * 「这条回包还能不能算当前结果？」本模块把这套判断收成**纯函数**，
 * 让两个面板共用一份判据，避免出现「一处判了、一处没判」。
 *
 * 刻意**不**做 DOM 读取：调用方把当前值算好传进来，这样可以直接单测。
 *
 * R191 的教训：**"内存里已过期"不等于"界面已过期"**，所以本模块只负责
 * "这份来源还能不能算当前"；让界面跟着变是页面侧调用点的责任。
 */

/** 一条预览结果的来源快照（字段全是可比较的原语）。 */
export interface PreviewSourceSnapshot {
  /** 文档原文。 */
  document: string;
  /** 草稿编辑序号（每次编辑递增）。 */
  editSeq: number;
  /** **已应用**序号（每次真正应用递增；与草稿编辑分开）。 */
  documentApplySeq?: number;
  /** 事件 id。 */
  eventId: string;
  /** 76：测试值规范化的 JSON 串。 */
  values?: string;
  /** 方法目录 epoch（换目录/换包时变）。 */
  catalogEpoch?: number;
  /** 81：会话身份。 */
  sessionId?: string;
  /** 81：对局身份（**重开会变**）。 */
  matchId?: string;
  /** 81：作者摘要（**换包会变**）。 */
  authorDigest?: string;
  /** 81：两段来源（experiment / author）。 */
  planSource?: string;
  /** 81：实验请求序号。 */
  requestSeq?: number;
  /** 81：**那次运行**提交下来的 revision。 */
  revision?: number | null;
}

/** 判断用的**当前值**（形状与快照一致，缺的字段不比较）。 */
export type PreviewSourceCurrent = Partial<PreviewSourceSnapshot>;

/** 单字段比较器：只有**双方都给了**才比较（`undefined` 表示"这次不看它"）。 */
function differs(
  key: keyof PreviewSourceSnapshot,
  source: PreviewSourceSnapshot,
  current: PreviewSourceCurrent,
): boolean {
  const want = source[key];
  const got = current[key];
  if (want === undefined || got === undefined) return false;
  return want !== got;
}

/**
 * 来源是否仍然成立。
 *
 * 返回 `null` 表示有效；否则返回**具名原因列表**（中文，可直接显示）。
 * 76 与 81 传不同的 `current` 子集即可 —— 判据本身只有一份。
 */
export function previewSourceStaleReasons(
  source: PreviewSourceSnapshot | null | undefined,
  current: PreviewSourceCurrent,
): string[] {
  if (!source) return ["来源未记录"];
  const reasons: string[] = [];
  if (differs("document", source, current)) reasons.push("文档已变");
  if (differs("documentApplySeq", source, current)) reasons.push("已重新应用过");
  if (differs("editSeq", source, current)) reasons.push("已有别的应用");
  if (differs("eventId", source, current)) reasons.push("事件已变");
  if (differs("values", source, current)) reasons.push("测试值已改");
  if (differs("catalogEpoch", source, current)) reasons.push("方法目录已换");
  if (differs("sessionId", source, current)) reasons.push("会话已换");
  if (differs("matchId", source, current)) reasons.push("对局已重开");
  if (differs("authorDigest", source, current)) reasons.push("作者包已换");
  if (differs("planSource", source, current)) reasons.push("两段来源已切换");
  if (differs("requestSeq", source, current)) reasons.push("已发过新的运行命令");
  if (differs("revision", source, current)) reasons.push("对局已推进到别的版本");
  return reasons;
}

/** 便捷判断：来源是否仍然成立。 */
export function previewSourceMatches(
  source: PreviewSourceSnapshot | null | undefined,
  current: PreviewSourceCurrent,
): boolean {
  return previewSourceStaleReasons(source, current).length === 0;
}

/**
 * R191：**局内预览的必需身份字段**。
 *
 * PLAN 191 第 1 条：「81 必要字段缺失**具名不发布**，**不以 `undefined` 跳过必需身份**」。
 * 所以这里给一份显式清单 —— 少一个就不许当作"当前结果"。
 */
export const SESSION_PREVIEW_REQUIRED_FIELDS = [
  "sessionId",
  "matchId",
  "authorDigest",
  "revision",
] as const;

export type SessionPreviewRequiredField =
  typeof SESSION_PREVIEW_REQUIRED_FIELDS[number];

/**
 * 检查局内预览的来源快照是否**字段齐全**。
 *
 * 返回缺失字段名数组（空 = 齐全）。
 * `revision` 要允许 `0`，所以用 `=== undefined/null` 判，不能用真值判。
 */
export function missingSessionPreviewFields(
  source: PreviewSourceSnapshot | null | undefined,
): SessionPreviewRequiredField[] {
  if (!source) return [...SESSION_PREVIEW_REQUIRED_FIELDS];
  const missing: SessionPreviewRequiredField[] = [];
  for (const key of SESSION_PREVIEW_REQUIRED_FIELDS) {
    const value = source[key];
    if (value === undefined || value === null || value === "") {
      missing.push(key);
    }
  }
  return missing;
}
