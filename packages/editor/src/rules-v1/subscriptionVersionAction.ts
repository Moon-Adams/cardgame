/**
 * R196-83：**显式"启用发生订阅 0.2.3"动作**（纯文档变换）。
 *
 * PLAN 第 2 步原文：
 * > 旧 `segEnable022` 按钮在 0.2.3 上**不降级**：已支持则提示已启用；
 * > 新增显式"启用发生订阅 0.2.3"动作，**仅用户点击后**更新 schema/semanticVersion，
 * > 沿原 document 来源更新与草稿守卫。
 *
 * 两条硬纪律：
 * 1. **只有显式调用才改版本** —— 这个模块没有任何"自动升级"的路径；
 * 2. **永不降级** —— 对已是 0.2.3 的文档调用返回"已启用"且**一个字节都不改**，
 *    绝不把 0.2.3 写回 0.2.2。
 */

/** 能承载发生订阅的版本（与 Python/TS 其它门同一常量）。 */
export const SUBSCRIPTION_SCHEMA_VERSION = "0.2.3";

/** 能承载**事件段**的版本（0.2.2 起；0.2.3、**0.2.4** 也承载）。 */
/** **C279**：与 `SUPPORTED_SEGMENTS_SCHEMA_VERSIONS` 对齐。 */
export const SEGMENT_SCHEMA_VERSIONS = [
  "0.2.2", "0.2.3", "0.2.4", "0.2.5", "0.2.6", "0.2.9", "0.2.11"
] as const;

export type SubscriptionActionStatus =
  /** 旧版本（0.2.0/0.2.1 等）：需要显式升级 */
  | "needs_upgrade"
  /** 已是 0.2.3：已启用，**不需要也不允许再改** */
  | "already_enabled"
  /** **未知/未来/预发布版本**：保原文、**报不支持**，绝不改写、绝不称"已启用" */
  | "unsupported"
  /** 文档不合法（不是 JSON 对象 / 没有版本字段） */
  | "unreadable";

export interface SubscriptionActionRead {
  status: SubscriptionActionStatus;
  /** 文档当前声明的版本（读不到就是空串）。 */
  version: string;
  /** 页面直接显示的一句话。 */
  message: string;
  diagnostics: Array<{ where: string; message: string }>;
}

export interface SubscriptionActionDraft {
  /** 这次结束时要写的版本（页面固定 `0.2.3`，但仍要显式比对草稿基线）。 */
  targetVersion: string;
  /** **草稿基于哪份文档**：不符就拒绝，避免旧草稿覆盖新改动。 */
  baseDocument: string;
  /** 用户的确认动作：这是显式点击，不是自动升级。 */
  explicit: boolean;
}

export interface SubscriptionActionResult {
  ok: boolean;
  documentText: string;
  status: SubscriptionActionStatus;
  changed: boolean;
  diagnostics: Array<{ where: string; message: string }>;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseDocument(documentText: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(documentText);
    return isRecord(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function versionOf(doc: Record<string, unknown>): string {
  return typeof doc.schemaVersion === "string" ? doc.schemaVersion : "";
}

/**
 * 读现在该做什么（**只读，不改文档**）。
 */
export function readSubscriptionAction(documentText: string): SubscriptionActionRead {
  const empty: SubscriptionActionRead = {
    status: "unreadable", version: "", message: "", diagnostics: [],
  };
  const doc = parseDocument(documentText);
  if (doc === null) {
    return { ...empty,
             message: "当前文档不是合法 JSON 对象，无法判断版本",
             diagnostics: [{ where: "document",
                             message: "当前文档不是合法 JSON 对象" }] };
  }
  const version = versionOf(doc);
  if (version === "") {
    return { ...empty,
             status: "unreadable",
             message: "文档没有声明 schemaVersion",
             diagnostics: [{ where: "schemaVersion",
                             message: "缺少 schemaVersion" }] };
  }
  if (version === SUBSCRIPTION_SCHEMA_VERSION) {
    return {
      status: "already_enabled",
      version,
      message: `已启用发生订阅（${SUBSCRIPTION_SCHEMA_VERSION}），无需再升级`,
      diagnostics: [],
    };
  }
  // **VERSION01**：**未知**（形状对但不在已知集合，如 `0.1.999`）、
  // **更高**（`0.2.4`）、**预发布**（`0.2.3-rc1`）、**未来大版本**（`9.0.0`）
  // 一律**报不支持**：保原文不动、**不改写**、**不假称"能力已启用"**。
  // 走到这里时 version 已确定不是 `0.2.3`（上面那条分支已返回）。
  if (!isKnownSchemaVersion(version)) {
    return {
      status: "unsupported",
      version,
      message: `不支持的契约版本 ${version}：这个动作只认 ${SUBSCRIPTION_SCHEMA_VERSION}，`
        + "不会改写、也不假定发生订阅在该版本上可用",
      diagnostics: [{ where: "schemaVersion",
                      message: `不支持的契约版本 ${version}` }],
    };
  }
  // **R213-QUOTAFORM01**：**比本动作的目标版本更新**（如 0.2.4）→
  // 这个包**已经**能承载订阅，旧按钮应报"已启用"、**一个字节都不改**。
  //
  // 这与"未知版本"是两件事：`0.2.4` 在 `KNOWN_SCHEMA_VERSIONS` 里，
  // 而 `0.1.999` 不在 —— 后者仍必须报不支持（不能凭形状放行，R200 的判据）。
  const target = SUBSCRIPTION_SCHEMA_VERSION;
  if (compareVersions(version, target) > 0) {
    return {
      status: "already_enabled",
      version,
      message: `当前契约 ${version} 已高于 ${target}，`
        + "发生订阅已可用；这个按钮不会改写任何字节",
      diagnostics: [],
    };
  }
  return {
    status: "needs_upgrade",
    version,
    message: `显式启用后会从 ${version} 升级到 ${SUBSCRIPTION_SCHEMA_VERSION}`
      + "（只改 schemaVersion 与 semanticVersion）",
    diagnostics: [],
  };
}

/** 比较两个 `x.y.z` 版本；形状不对时按**相等**处理（交由已知集合判定）。 */
function compareVersions(a: string, b: string): number {
  const parse = (text: string): number[] | null => {
    const match = /^(\d+)\.(\d+)\.(\d+)$/.exec(text);
    return match === null
      ? null
      : [Number(match[1]), Number(match[2]), Number(match[3])];
  };
  const left = parse(a);
  const right = parse(b);
  if (left === null || right === null) return 0;
  for (let index = 0; index < 3; index += 1) {
    const one = left[index] ?? 0;
    const other = right[index] ?? 0;
    if (one !== other) return one < other ? -1 : 1;
  }
  return 0;
}

/**
 * **已知**的契约版本（镜像 `packages/contracts/schema/rules-v1/` 实有目录）。
 *
 * R200（VERSION01 补齐）：只"是 `x.y.z` 形状"**不够** —— `0.1.999` 也是这个形状，
 * 但**没有任何契约目录**，所以必须报不支持。判据从"形状"改成"**已知集合**"。
 */
export const KNOWN_SCHEMA_VERSIONS = [
  "0.1.0", "0.1.1", "0.1.2", "0.1.3", "0.1.4",
  "0.1.5", "0.1.6", "0.1.7", "0.1.8", "0.1.9",
  "0.2.0", "0.2.1", "0.2.2", "0.2.3",
  // **R213-QUOTAFORM01**：0.2.4 是**已发布**的候选契约（B 发布，frozen=false），
  // 不再算"未知版本"。它比本动作的目标 0.2.3 **更新** ——
  // 于是"点旧按钮"应该报**已支持/已启用**，而不是"不支持"。
  "0.2.4",
  // **R231**：0.2.5 也是**已发布**的候选契约（B 发布，frozen=false），且它**承载
  // `event.segments`**（B 明确把这个已发布候选契约接入段消费者）。
  // 漏了它，`isKnownSchemaVersion("0.2.5")` 就是 false ——
  // 于是**带订阅的 0.2.5 文件被当作"未知版本"误拒**（C 231 报的这条）。
  "0.2.5", "0.2.11"
] as const;

/** 是否是**已知**版本（形状对但不在集合里 → 未知，报不支持）。 */
export function isKnownSchemaVersion(version: string): boolean {
  return (KNOWN_SCHEMA_VERSIONS as readonly string[]).includes(version);
}

/**
 * **显式**启用发生订阅：只改 `schemaVersion` 与 `semanticVersion`。
 *
 * 拒绝的三种情况：
 * - 草稿不是基于当前文档；
 * - 不是**显式**动作（`explicit !== true`）；
 * - 当前版本已经 >= 目标版本（**不降级、也不重复改**）。
 */
export function enableSubscriptionVersion(
  documentText: string,
  draft: SubscriptionActionDraft,
): SubscriptionActionResult {
  const reject = (where: string, message: string,
                  status: SubscriptionActionStatus = "unreadable"
                  ): SubscriptionActionResult => ({
    ok: false, documentText, status, changed: false,
    diagnostics: [{ where, message }],
  });

  if (draft.explicit !== true) {
    return reject("action",
                  "升级必须由用户**显式点击**触发，不做自动升级");
  }
  if (draft.baseDocument !== documentText) {
    return reject("draft",
                  "草稿不是基于当前文档；请重新读取后再改（防止旧草稿覆盖新改动）");
  }
  const doc = parseDocument(documentText);
  if (doc === null) return reject("document", "当前文档不是合法 JSON 对象");

  const version = versionOf(doc);
  if (version === "") {
    return reject("schemaVersion", "缺少 schemaVersion");
  }
  const read = readSubscriptionAction(documentText);
  // **VERSION01**：未知/未来/预发布版本 → 保原文、报不支持，**不改写**
  if (read.status === "unsupported") {
    return {
      ok: false, documentText, status: "unsupported", changed: false,
      diagnostics: read.diagnostics.length > 0
        ? read.diagnostics
        : [{ where: "schemaVersion", message: `不支持的契约版本 ${version}` }],
    };
  }
  // **已启用**：成功但**不改文档**（不降级、不重复改）
  if (read.status === "already_enabled") {
    return { ok: true, documentText, status: "already_enabled", changed: false,
             diagnostics: [] };
  }
  if (draft.targetVersion !== SUBSCRIPTION_SCHEMA_VERSION) {
    return reject("targetVersion",
                  `这个动作只升级到 ${SUBSCRIPTION_SCHEMA_VERSION}，`
                  + `收到 ${draft.targetVersion}`);
  }

  // **只改这两个字段**：其余一个字节都不动
  const next: Record<string, unknown> = {
    ...doc,
    schemaVersion: SUBSCRIPTION_SCHEMA_VERSION,
    semanticVersion: SUBSCRIPTION_SCHEMA_VERSION,
  };
  return {
    ok: true,
    documentText: JSON.stringify(next, null, 2),
    status: "needs_upgrade",
    changed: true,
    diagnostics: [],
  };
}
