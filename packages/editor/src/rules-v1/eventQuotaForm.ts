/**
 * R211 / PLAN 86 第 2 步：**事件限次（`event.quota`）的作者表单模型**。
 *
 * 与 `eventTriggerForm` 同一条纪律：
 * - **纯函数**：吃文档文本、吐新文本或诊断，**不碰 DOM、不碰网络**；
 * - **不猜**：只写作者在表单上真选了的东西，没选就不写；
 * - **省略 = 不限次**（不是 0）—— 所以"清除限次"要**删掉整个字段**，
 *   不能写成 `{"max": 0}`；
 * - **版本门**：`quota` 只在 **0.2.4** 合法；旧版本要**显式升级**，
 *   **旧升级按钮不得降级**。
 */

/** 协议常量是 0.2.4，但**升级动作另有一份**（见 `enableQuotaVersion`）。 */
export const QUOTA_SCHEMA_VERSION = "0.2.4";

/**
 * **显式**把文档升到 `0.2.4`（限次用）。**只改 `schemaVersion` 与 `semanticVersion`**。
 *
 * 为什么不复用 `subscriptionVersionAction.enableSubscriptionVersion`：
 * 那个动作是**写死 0.2.3** 的专用入口（`SUBSCRIPTION_SCHEMA_VERSION`），
 * 传 `targetVersion: "0.2.4"` 会被它拒；改它的常量会动到 B 依赖的既有语义。
 * 所以限次自己有一份，纪律完全相同：
 *
 * - **必须显式**（`explicit === true`），不自动升级；
 * - 草稿必须**基于当前文档**（防旧草稿覆盖新改动）；
 * - **永不降级**：已是 0.2.4 → `already_enabled` 且**一个字节都不改**；
 * - **更高/未知**版本 → `unsupported`，保原文、不假称"能力已启用"。
 */
export function enableQuotaVersion(
  documentText: string,
  options: { explicit?: boolean; baseDocument?: string } = {},
): {
  ok: boolean;
  documentText: string;
  status: "upgraded" | "already_enabled" | "unsupported" | "rejected";
  changed: boolean;
  diagnostics: readonly QuotaDiagnostic[];
} {
  const reject = (
    code: string,
    message: string,
    status: "unsupported" | "rejected" = "rejected",
  ) => ({
    ok: false,
    documentText,
    status,
    changed: false,
    diagnostics: [{ code, path: "schemaVersion", message }] as QuotaDiagnostic[],
  });

  if (options.explicit !== true) {
    return reject("quota_upgrade_not_explicit",
      "升级必须由用户**显式点击**触发，不做自动升级");
  }
  if (options.baseDocument !== undefined
    && options.baseDocument !== documentText) {
    return reject("quota_upgrade_stale_draft",
      "草稿不是基于当前文档；请重新读取后再改（防止旧草稿覆盖新改动）");
  }
  const doc = parseDocument(documentText);
  if (doc === null) return reject("quota_document_invalid", "当前文档不是合法 JSON 对象");
  const version = schemaVersionOf(doc);
  if (version === "") return reject("quota_version_missing", "缺少 schemaVersion");

  if (version === QUOTA_SCHEMA_VERSION) {
    // **已启用**：不改文档（不重复改、更不降级）
    return {
      ok: true,
      documentText,
      status: "already_enabled",
      changed: false,
      diagnostics: [],
    };
  }
  // **只对"已知的旧版本"升级**：
  // ① 先按**已知集合**判 —— `0.1.999` 形状像旧版本，但**没有契约目录**，
  //    不能升（R200 的 VERSION01 判据：从"形状"改成"已知集合"）；
  // ② 再比数字，确保只往**前**升（不降级、不跳到更高版本）。
  if (!(KNOWN_QUOTA_SOURCE_VERSIONS as readonly string[]).includes(version)
    || !isOlderVersion(version, QUOTA_SCHEMA_VERSION)) {
    return reject("quota_version_unsupported",
      `不支持的契约版本 ${version}：这个动作只从**已知的**更旧版本升到 `
      + `${QUOTA_SCHEMA_VERSION}，不会改写`, "unsupported");
  }
  const next: Record<string, unknown> = {
    ...doc,
    schemaVersion: QUOTA_SCHEMA_VERSION,
    semanticVersion: QUOTA_SCHEMA_VERSION,
  };
  return {
    ok: true,
    documentText: JSON.stringify(next, null, 2),
    status: "upgraded",
    changed: true,
    diagnostics: [],
  };
}

/** `a` 是否**严格旧于** `b`（只比 `x.y.z` 数字；形状不对一律当"不旧"）。 */
function isOlderVersion(a: string, b: string): boolean {
  const parse = (text: string): number[] | null => {
    const match = /^(\d+)\.(\d+)\.(\d+)$/.exec(text);
    return match === null
      ? null
      : [Number(match[1]), Number(match[2]), Number(match[3])];
  };
  const left = parse(a);
  const right = parse(b);
  if (left === null || right === null) return false;
  for (let index = 0; index < 3; index += 1) {
    const one = left[index] ?? 0;
    const other = right[index] ?? 0;
    if (one !== other) return one < other;
  }
  return false;
}

/** 允许写 `quota` 的版本集合（只此一个）。 */
/**
 * **C279**：可写额度的版本。
 *
 * 这里原来只有 `0.2.4`/`0.2.5`，于是 **0.2.9 的作者工程改额度被拒**
 * （C279 实测：把 2 改成 1，表单拒绝，下载件仍是 2）。
 *
 * 与 Python 编译器 `_QUOTA_VERSIONS` 保持一致 —— 额度语义自 0.2.4 引入，
 * 之后的版本沿用同一条款。**同一个版本门不要再在别处另写一份。**
 */
export const QUOTA_SCHEMA_VERSIONS = [
  "0.2.4", "0.2.5", "0.2.6", "0.2.9", "0.2.11"
] as const;

/**
 * **能升到 0.2.4 的已知旧版本**（镜像 `packages/contracts/schema/rules-v1/` 实有目录）。
 *
 * 与 R200 的 VERSION01 同一条判据：只"是 `x.y.z` 形状"**不够** ——
 * `0.1.999` 也是这个形状，但**没有契约目录**，所以不能当旧版本升上去。
 */
export const KNOWN_QUOTA_SOURCE_VERSIONS = [
  "0.1.0", "0.1.1", "0.1.2", "0.1.3", "0.1.4",
  "0.1.5", "0.1.6", "0.1.7", "0.1.8", "0.1.9",
  "0.2.0", "0.2.1", "0.2.2", "0.2.3", "0.2.11"
] as const;

/** 周期三选一（`roundId` 走单独的对象形状）。 */
export const QUOTA_PERIODS = ["state", "flow", "match"] as const;
export type QuotaPeriod = (typeof QUOTA_PERIODS)[number];

/** 归属三选一（`playerExpr` / `playersExpr` 走对象形状）。 */
export const QUOTA_OWNERS = ["actor", "proposer"] as const;
export type QuotaOwner = (typeof QUOTA_OWNERS)[number];

export interface QuotaDiagnostic {
  /** 稳定的机器判据（页面**不靠** message 做判断）。 */
  code: string;
  /** 定位：`quota` / `quota.max` / `quota.period` / `quota.owner` … */
  path: string;
  message: string;
}

export interface EventQuotaDraft {
  /** 是否**启用限次**：`false` = 清掉整个字段（不限次）。 */
  enabled: boolean;
  /** 必填、非负整数；用字符串承载表单输入，写入前自行校验。 */
  max: string;
  /** `""` = 省略；否则是 `state`/`flow`/`match` 或 `{"roundId": …}` 的 id。 */
  periodKind: string;
  periodRoundId: string;
  /** `""` = 省略（共享）；否则是 `actor`/`proposer`/`playerExpr`/`playersExpr`。 */
  ownerKind: string;
  ownerExpr: string;
}

export interface EventQuotaRead {
  /** 文档里**有没有**这个字段（省略 ≠ 非法）。 */
  present: boolean;
  /** 读出来的内容是否可解释（形状/版本都过）。 */
  ok: boolean;
  draft: EventQuotaDraft;
  /** 文档当前的 schemaVersion。 */
  version: string;
  /** 这个版本**能不能**写 quota。 */
  writable: boolean;
  diagnostics: readonly QuotaDiagnostic[];
}

export interface EventQuotaWriteResult {
  ok: boolean;
  documentText: string;
  diagnostics: readonly QuotaDiagnostic[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseDocument(documentText: string): Record<string, unknown> | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(documentText);
  } catch {
    return null;
  }
  return isRecord(parsed) ? parsed : null;
}

function schemaVersionOf(doc: Record<string, unknown>): string {
  const value = doc.schemaVersion;
  return typeof value === "string" ? value : "";
}

/** 找到那个事件对象；**必须唯一**（同名不任选）。 */
function uniqueEvent(
  doc: Record<string, unknown>,
  eventId: string,
): { event: Record<string, unknown> | null; diagnostic: QuotaDiagnostic | null } {
  const events = Array.isArray(doc.events) ? doc.events : [];
  const hits = events.filter(
    (one) => isRecord(one) && one.id === eventId,
  ) as Record<string, unknown>[];
  if (hits.length === 0) {
    return {
      event: null,
      diagnostic: {
        code: "quota_event_missing",
        path: "events",
        message: `找不到事件 ${eventId || "（未选）"}`,
      },
    };
  }
  if (hits.length > 1) {
    return {
      event: null,
      diagnostic: {
        code: "quota_event_ambiguous",
        path: "events",
        message: `事件 id ${eventId} 出现 ${hits.length} 次，不能任选一个改限次`,
      },
    };
  }
  // `hits.length === 1` 时 `hits[0]` 一定存在；用 `?? null` 让类型收敛
  return { event: hits[0] ?? null, diagnostic: null };
}

function blankDraft(): EventQuotaDraft {
  return {
    enabled: false,
    max: "",
    periodKind: "",
    periodRoundId: "",
    ownerKind: "",
    ownerExpr: "",
  };
}

/**
 * 读出某个事件的限次配置。
 *
 * **省略是合法的**（= 不限次）：`present=false`、`ok=true`。
 */
export function readEventQuota(
  documentText: string,
  eventId: string,
): EventQuotaRead {
  const doc = parseDocument(documentText);
  const version = doc === null ? "" : schemaVersionOf(doc);
  const writable = (QUOTA_SCHEMA_VERSIONS as readonly string[]).includes(version);
  if (doc === null) {
    return {
      present: false,
      ok: false,
      draft: blankDraft(),
      version,
      writable,
      diagnostics: [{
        code: "quota_document_invalid",
        path: "document",
        message: "文档不是可解析的 JSON 对象",
      }],
    };
  }
  const found = uniqueEvent(doc, eventId);
  if (found.event === null) {
    return {
      present: false,
      ok: false,
      draft: blankDraft(),
      version,
      writable,
      diagnostics: found.diagnostic === null ? [] : [found.diagnostic],
    };
  }
  if (!Object.prototype.hasOwnProperty.call(found.event, "quota")) {
    // **省略 = 不限次**，这是合法状态，不是错误
    return {
      present: false,
      ok: true,
      draft: blankDraft(),
      version,
      writable,
      diagnostics: [],
    };
  }

  const diagnostics: QuotaDiagnostic[] = [];
  if (!writable) {
    diagnostics.push({
      code: "quota_version_unsupported",
      path: "quota",
      message: `旧契约 ${version} 不能承载限次配置（quota），`
        + `请显式升级到 ${QUOTA_SCHEMA_VERSION}`,
    });
  }
  const raw = found.event.quota;
  const draft = blankDraft();
  draft.enabled = true;
  if (!isRecord(raw)) {
    diagnostics.push({
      code: "quota_not_object",
      path: "quota",
      message: "quota 必须是对象；不限次请**省略字段**",
    });
    return { present: true, ok: false, draft, version, writable, diagnostics };
  }
  // --- max ---
  // **R213-QUOTAFORM01**：未知字段要**具名指出**（`additionalProperties:false`），
  // 不然作者写错键名会静默丢掉配置。
  const unknownQuota = Object.keys(raw).filter(
    (key) => key !== "max" && key !== "period" && key !== "owner");
  if (unknownQuota.length > 0) {
    diagnostics.push({
      code: "quota_unknown_field",
      path: "quota",
      message: `quota 含未知字段 ${unknownQuota.join("、")}；只允许 max/period/owner`,
    });
  }
  const maxValue = raw.max;
  if (typeof maxValue === "number" && Number.isInteger(maxValue) && maxValue >= 0) {
    draft.max = String(maxValue);
  } else {
    diagnostics.push({
      code: "quota_max_invalid",
      path: "quota.max",
      message: "quota.max 必须是非负整数",
    });
  }
  // --- period ---
  const period = raw.period;
  if (typeof period === "string") {
    if ((QUOTA_PERIODS as readonly string[]).includes(period)) {
      draft.periodKind = period;
    } else {
      diagnostics.push({
        code: "quota_period_invalid",
        path: "quota.period",
        message: `quota.period 只支持 ${QUOTA_PERIODS.join("/")} 或 roundId`,
      });
    }
  } else if (isRecord(period)) {
    // **R213-QUOTAFORM01**：`period` 对象同样只允许 `roundId`
    const unknownPeriod = Object.keys(period).filter((key) => key !== "roundId");
    if (unknownPeriod.length > 0) {
      diagnostics.push({
        code: "quota_unknown_field",
        path: "quota.period",
        message: `quota.period 含未知字段 ${unknownPeriod.join("、")}；只允许 roundId`,
      });
    }
    const roundId = period.roundId;
    if (typeof roundId === "string" && roundId !== "") {
      draft.periodKind = "roundId";
      draft.periodRoundId = roundId;
    } else {
      diagnostics.push({
        code: "quota_period_invalid",
        path: "quota.period.roundId",
        message: "quota.period.roundId 必须是非空字符串",
      });
    }
  } else if (period !== undefined) {
    diagnostics.push({
      code: "quota_period_invalid",
      path: "quota.period",
      message: "quota.period 必须是字符串或 {roundId}",
    });
  }
  // --- owner ---
  const owner = raw.owner;
  if (typeof owner === "string") {
    if ((QUOTA_OWNERS as readonly string[]).includes(owner)) {
      draft.ownerKind = owner;
    } else {
      diagnostics.push({
        code: "quota_owner_invalid",
        path: "quota.owner",
        message: `quota.owner 只支持 ${QUOTA_OWNERS.join("/")} 或 playerExpr/playersExpr`,
      });
    }
  } else if (isRecord(owner)) {
    const keys = Object.keys(owner);
    if (keys.length === 1 && (keys[0] === "playerExpr" || keys[0] === "playersExpr")) {
      const value = owner[keys[0]];
      if (typeof value === "string" && value !== "") {
        draft.ownerKind = keys[0];
        draft.ownerExpr = value;
      } else {
        diagnostics.push({
          code: "quota_owner_invalid",
          path: `quota.owner.${keys[0]}`,
          message: "表达式 id 必须是非空字符串",
        });
      }
    } else {
      diagnostics.push({
        code: "quota_owner_invalid",
        path: "quota.owner",
        message: "quota.owner 必须**恰好**是 playerExpr 或 playersExpr 之一",
      });
    }
  } else if (owner !== undefined) {
    diagnostics.push({
      code: "quota_owner_invalid",
      path: "quota.owner",
      message: "quota.owner 必须是字符串或对象",
    });
  }
  return {
    present: true,
    ok: diagnostics.length === 0,
    draft,
    version,
    writable,
    diagnostics,
  };
}

/** 草稿是否可写（`enabled=false` 时永远可写 —— 那表示"清除"）。 */
export function isQuotaDraftComplete(draft: EventQuotaDraft): boolean {
  return quotaDraftProblem(draft) === null;
}

/**
 * 草稿的**具体**问题（`null` = 可写）。
 *
 * **R213-QUOTAFORM01**：`isQuotaDraftComplete` 与 `applyEventQuota` **共用**这一份判据 ——
 * 两处各判一半最容易漂移。
 */
export function quotaDraftProblem(draft: EventQuotaDraft): string | null {
  if (!draft.enabled) return null;          // 清除永远可写
  const text = draft.max.trim();
  if (text === "") return "max 必填";
  if (!/^\d+$/.test(text)) return "max 必须是非负整数";
  // **精确保存**：`Number()` 会**静默丢精度**（`9007199254740993` → `…992`）。
  // 转成数字后必须能**原样还原**，否则就是超出了这台编辑器的安全表示能力。
  const value = Number(text);
  if (!Number.isFinite(value)) return "max 超出可表示范围";
  if (!Number.isSafeInteger(value)) return "max 超出安全整数范围（无法精确保存）";
  if (String(value) !== String(BigInt(text))) {
    return "max 超出安全整数范围（无法精确保存）";
  }
  // **R281-1**：`periodKind` / `ownerKind` 必须落在**既有选单的合法值**里。
  // 原来是"只查 roundId 有没有填"，于是 `periodKind: "unknown"` 这种
  // **根本不存在的选项**会被原样写进工程（C281 实测：两个 unknown 都返回 ok）。
  const periodOk = draft.periodKind === ""
    || draft.periodKind === "roundId"
    || (QUOTA_PERIODS as readonly string[]).includes(draft.periodKind);
  if (!periodOk) {
    return `period 只能是 ${QUOTA_PERIODS.join(" / ")} 或轮 id，`
      + `收到 ${JSON.stringify(draft.periodKind)}`;
  }
  const ownerOk = draft.ownerKind === ""
    || (QUOTA_OWNERS as readonly string[]).includes(draft.ownerKind)
    || draft.ownerKind === "playerExpr"
    || draft.ownerKind === "playersExpr";
  if (!ownerOk) {
    return `owner 只能是（共享）/ ${QUOTA_OWNERS.join(" / ")} / `
      + `playerExpr / playersExpr，收到 ${JSON.stringify(draft.ownerKind)}`;
  }
  if (draft.periodKind === "roundId" && draft.periodRoundId.trim() === "") {
    return "轮 id 必填";
  }
  if (
    (draft.ownerKind === "playerExpr" || draft.ownerKind === "playersExpr")
    && draft.ownerExpr.trim() === ""
  ) {
    return "表达式 id 必填";
  }
  return null;
}

/** 把草稿编成 `quota` 值；`enabled=false` 返回 `undefined`（表示**删掉字段**）。 */
export function quotaValueOf(draft: EventQuotaDraft):
  | Record<string, unknown>
  | undefined {
  if (!draft.enabled) return undefined;
  const value: Record<string, unknown> = { max: Number(draft.max.trim()) };
  if (draft.periodKind === "roundId") {
    value.period = { roundId: draft.periodRoundId.trim() };
  } else if (draft.periodKind !== "") {
    value.period = draft.periodKind;
  }
  if (draft.ownerKind === "playerExpr" || draft.ownerKind === "playersExpr") {
    value.owner = { [draft.ownerKind]: draft.ownerExpr.trim() };
  } else if (draft.ownerKind !== "") {
    value.owner = draft.ownerKind;
  }
  return value;
}

/**
 * 写入（或清除）某个事件的限次配置。
 *
 * - **不支持的版本**：拒绝并给**显式升级**诊断，**不改文档**；
 * - `enabled=false`：**删掉整个字段**（= 不限次），不写 `{"max":0}`；
 * - 失败时**返回原文**（页面据此保留作者输入）。
 */
export function applyEventQuota(
  documentText: string,
  eventId: string,
  draft: EventQuotaDraft,
): EventQuotaWriteResult {
  const doc = parseDocument(documentText);
  if (doc === null) {
    return {
      ok: false,
      documentText,
      diagnostics: [{
        code: "quota_document_invalid",
        path: "document",
        message: "文档不是可解析的 JSON 对象",
      }],
    };
  }
  const version = schemaVersionOf(doc);
  if (!(QUOTA_SCHEMA_VERSIONS as readonly string[]).includes(version)) {
    return {
      ok: false,
      documentText,
      diagnostics: [{
        code: "quota_version_unsupported",
        path: "quota",
        message: `旧契约 ${version} 不能承载限次配置（quota），`
          + `请显式升级到 ${QUOTA_SCHEMA_VERSION}`,
      }],
    };
  }
  const found = uniqueEvent(doc, eventId);
  if (found.event === null) {
    return {
      ok: false,
      documentText,
      diagnostics: found.diagnostic === null ? [] : [found.diagnostic],
    };
  }
  // **R213-QUOTAFORM01**：与 `isQuotaDraftComplete` 共用同一份判据，
  // 并把它给出的**具体原因**放进诊断（作者才知道改哪）。
  const draftProblem = quotaDraftProblem(draft);
  if (draftProblem !== null) {
    return {
      ok: false,
      documentText,
      diagnostics: [{
        code: "quota_draft_incomplete",
        path: draftProblem.startsWith("max") ? "quota.max"
          : (draftProblem.startsWith("轮") ? "quota.period.roundId"
            : "quota.owner"),
        message: `限次配置还不能写入：${draftProblem}`,
      }],
    };
  }
  const next = quotaValueOf(draft);
  const events = (Array.isArray(doc.events) ? doc.events : []).map((one) => {
    if (!isRecord(one) || one.id !== eventId) return one;
    const copy: Record<string, unknown> = { ...one };
    if (next === undefined) {
      // **省略 = 不限次**：删掉键，不是写 0
      delete copy.quota;
    } else {
      copy.quota = next;
    }
    return copy;
  });
  const updated = { ...doc, events };
  return {
    ok: true,
    documentText: JSON.stringify(updated, null, 2),
    diagnostics: [],
  };
}
