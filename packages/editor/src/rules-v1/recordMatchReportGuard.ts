/**
 * R196-83：**匹配报告的时效守卫**。
 *
 * PLAN 第 4 步原文：
 * > 单步/重开/换包/切来源/关闭后旧报告过期，迟到回包拒旧。
 *
 * 页面会有"查看匹配"按钮，而请求是异步的 —— 响应回来时，用户可能已经
 * 单步、重开、换包、切来源或关闭了会话。**旧响应不能覆盖新状态**。
 *
 * 这个模块只做一件事：给每次请求发一张**归属票**（session + match + revision +
 * 换包代次 + 来源代次），响应回来时用同一张票比对当前票。**不猜、不修**。
 */

/** 一次匹配报告的归属坐标。 */
export interface MatchReportToken {
  sessionId: string;
  matchId: string;
  /** 该会话当时的运行版本。单步会推进它。 */
  revision: number;
  /** 换包代次：每次成功导入新包 +1。 */
  packageEpoch: number;
  /** 来源代次：实验/作者来源切换 +1。 */
  sourceEpoch: number;
  /** 会话是否已关闭。 */
  closed: boolean;
}

export type StaleReason =
  | "session_changed"
  | "match_changed"
  | "revision_advanced"
  | "package_changed"
  | "source_changed"
  | "session_closed"
  | "not_stale";

export interface StaleVerdict {
  /** `true` 表示**这份响应已经过期**，页面不该用它覆盖当前展示。 */
  stale: boolean;
  reason: StaleReason;
  /** 人话说明（页面直接显示）。 */
  message: string;
}

function verdict(stale: boolean, reason: StaleReason, message: string): StaleVerdict {
  return { stale, reason, message };
}

/**
 * 判断一份响应是否过期。
 *
 * **顺序有意义**：先看身份（会话/局/包/来源），再看"同一会话内的推进"（revision），
 * 最后看关闭。这样给出的原因才是**最贴切的那一条**。
 */
export function checkMatchReportStale(
  issued: MatchReportToken,
  current: MatchReportToken,
): StaleVerdict {
  if (issued.sessionId !== current.sessionId) {
    return verdict(true, "session_changed", "这份匹配结果属于另一个调试会话");
  }
  if (issued.matchId !== current.matchId) {
    return verdict(true, "match_changed", "这份匹配结果属于另一局（已重开）");
  }
  if (issued.packageEpoch !== current.packageEpoch) {
    return verdict(true, "package_changed", "这份匹配结果来自之前的规则包");
  }
  if (issued.sourceEpoch !== current.sourceEpoch) {
    return verdict(true, "source_changed", "这份匹配结果来自之前的取值来源");
  }
  if (current.closed) {
    return verdict(true, "session_closed", "该会话已关闭，这份匹配结果不再适用");
  }
  if (issued.revision !== current.revision) {
    return verdict(true, "revision_advanced",
                   `这份匹配结果对应 revision ${issued.revision}，`
                   + `当前已是 ${current.revision}（中间单步过）`);
  }
  return verdict(false, "not_stale", "");
}

/**
 * 迟到回包的**完整受理判定**：先看是否过期，再看请求号是否仍是"最新一次"。
 *
 * `latestRequestId` 是页面自己维护的"最后一次点击"的请求号 ——
 * 连点两次时，**先发的那次即使没过期也要丢**，否则会被旧结果覆盖。
 */
export interface LateReplyDecision {
  accept: boolean;
  /** `accept=false` 时的具名原因。 */
  reason: StaleReason | "superseded";
  message: string;
}

export function shouldAcceptMatchReport(
  requestId: string,
  latestRequestId: string,
  issued: MatchReportToken,
  current: MatchReportToken,
): LateReplyDecision {
  const staleVerdict = checkMatchReportStale(issued, current);
  if (staleVerdict.stale) {
    return { accept: false, reason: staleVerdict.reason,
             message: staleVerdict.message };
  }
  if (requestId !== latestRequestId) {
    return {
      accept: false,
      reason: "superseded",
      message: `请求 ${requestId} 已被更新的请求 ${latestRequestId} 取代`,
    };
  }
  return { accept: true, reason: "not_stale", message: "" };
}
