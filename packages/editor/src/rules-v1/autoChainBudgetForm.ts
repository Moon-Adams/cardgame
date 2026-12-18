/**
 * 87 / 0.2.11 · 作者预算表单 + **显式**升级到 0.2.11。
 *
 * 契约（`reports/codex/workflow/20261130-87-budget-contract/budget.md`）：
 * - 空白 → **删掉**可选键（表示使用编译缺省 1000）；
 * - 合法的正整数字样 → 写为 **JSON 数字**；
 * - 非正整数、无法精确表示的输入 → **字段原因**，返回原文并保留草稿；
 * - **只改预算字段**。
 *
 * **版本铁律**（沿用 `subscriptionVersionAction` 的既有决定）：
 * 「升级必须由用户**显式点击**触发，**不做自动升级**」。
 * 所以「在 0.2.9 上填预算」不会偷偷改版本：要么先点「升级到 0.2.11」，
 * 要么表单明确告诉作者去升级。
 */

/** 承载 `autoChainStepLimit` 的版本。 */
export const AUTO_CHAIN_VERSION = "0.2.11";
/** 编译缺省（作者省略该键时的有效值）。 */
export const AUTO_CHAIN_DEFAULT_LIMIT = 1000;
/** 可以显式升级到 `AUTO_CHAIN_VERSION` 的旧版本。 */
export const AUTO_CHAIN_UPGRADABLE_VERSIONS = [
  "0.2.2", "0.2.3", "0.2.4", "0.2.5", "0.2.6", "0.2.9",
] as const;

export interface AutoChainDiagnostic {
  /** 稳定的机器判据（页面**不靠** message 做判断）。 */
  code: string;
  /** 定位：`autoChainStepLimit` / `schemaVersion`。 */
  path: string;
  message: string;
}

export interface AutoChainWriteResult {
  ok: boolean;
  /** 失败时**原样返回**原文。 */
  documentText: string;
  diagnostics: readonly AutoChainDiagnostic[];
  /** 这次是不是**改了**文档（页面据此决定要不要落地）。 */
  changed?: boolean;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseDocument(text: string): Record<string, unknown> | null {
  try {
    const parsed = JSON.parse(text);
    return isRecord(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function schemaVersionOf(document: Record<string, unknown>): string {
  const value = document.schemaVersion;
  return typeof value === "string" ? value : "";
}

function fieldProblem(code: string, message: string,
                      path = "autoChainStepLimit"): AutoChainDiagnostic {
  return { code, path, message };
}

/**
 * **显式**把文档升级到 0.2.11（作者点了「升级到 0.2.11」才调用）。
 *
 * 与 `enableSubscriptionVersion` 同一条铁律与同一形状：
 * - 必须 `explicit === true`（不做自动升级）；
 * - `baseDocument` 必须是当前文档（防旧草稿覆盖新改动）；
 * - 已在该版本 → `changed: false`，成功但不动文档；
 * - 未知/未来版本 → 拒绝、**不改写**；
 * - **只改 `schemaVersion` 与 `semanticVersion`**，其余一字节不动。
 */
export function upgradeToAutoChainVersion(
  documentText: string,
  options: { explicit?: boolean; baseDocument?: string } = {},
): AutoChainWriteResult {
  const refuse = (code: string, message: string): AutoChainWriteResult => ({
    ok: false, documentText, changed: false,
    diagnostics: [fieldProblem(code, message, "schemaVersion")],
  });

  if (options.explicit !== true) {
    return refuse("auto_chain_upgrade_not_explicit",
                  "升级必须由用户**显式点击**触发，不做自动升级");
  }
  if (options.baseDocument !== undefined
      && options.baseDocument !== documentText) {
    return refuse("auto_chain_upgrade_stale_draft",
                  "草稿不是基于当前文档；请重新读取后再改（防止旧草稿覆盖新改动）");
  }
  const document = parseDocument(documentText);
  if (document === null) {
    return refuse("auto_chain_document_invalid", "文档不是可解析的 JSON 对象");
  }
  const version = schemaVersionOf(document);
  if (version === "") {
    return refuse("auto_chain_version_missing", "缺少 schemaVersion");
  }
  if (version === AUTO_CHAIN_VERSION) {
    // 已经在了：成功但**不改文档**（不重复改、不降级）
    return { ok: true, documentText, changed: false, diagnostics: [] };
  }
  if (!(AUTO_CHAIN_UPGRADABLE_VERSIONS as readonly string[]).includes(version)) {
    return refuse("auto_chain_version_unsupported",
                  `不支持的契约版本 ${version}（只支持从 `
                  + `${AUTO_CHAIN_UPGRADABLE_VERSIONS.join(" / ")} 升级）`);
  }
  // **只改这两个字段**
  const next: Record<string, unknown> = {
    ...document,
    schemaVersion: AUTO_CHAIN_VERSION,
    semanticVersion: AUTO_CHAIN_VERSION,
  };
  return {
    ok: true,
    documentText: JSON.stringify(next, null, 2),
    changed: true,
    diagnostics: [],
  };
}

/** 这个版本能不能写预算。 */
export function autoChainVersionSupported(version: unknown): boolean {
  return String(version ?? "") === AUTO_CHAIN_VERSION;
}

/**
 * 把控件文本写进 `documentText`。
 *
 * `rawText` 是控件里的原文：`""`（只含空白也算）表示**删除**这个键。
 * 文档版本不支持该字段时**拒绝并指明升级动作**（不自动升级）。
 */
export function applyAutoChainStepLimit(
  documentText: string,
  rawText: string,
): AutoChainWriteResult {
  const refuse = (diagnostics: readonly AutoChainDiagnostic[]) => ({
    ok: false, documentText, changed: false, diagnostics,
  });

  const document = parseDocument(documentText);
  if (document === null) {
    return refuse([fieldProblem(
      "auto_chain_document_invalid", "文档不是可解析的 JSON 对象")]);
  }
  const version = schemaVersionOf(document);
  // **C286 / QA-EC87-AUTHOR01**：可升级的旧版本（0.2.2…0.2.9）上填**合法值**
  // 时，在**副本**里**一次**把格式与预算都更新，**只提交一次** ——
  // 不再要求作者先单独点升级（那是多一步、而且他刚填的值会丢）。
  // 注意：**空白仍然是"删键"**，旧版本上空白不改格式（没有要写的值）。
  const upgradeable = (AUTO_CHAIN_UPGRADABLE_VERSIONS as readonly string[])
    .includes(version);
  const willUpgrade = upgradeable;
  if (!autoChainVersionSupported(version) && !upgradeable) {
    return refuse([fieldProblem(
      "auto_chain_version_unsupported",
      `旧契约 ${version || "（未声明）"} 不能承载自动步数`
      + `（autoChainStepLimit）`)]);
  }

  const text = String(rawText ?? "").trim();
  const next: Record<string, unknown> = { ...document };

  // **空白 → 删除可选键**（不是写 0、也不是写缺省值）
  if (text === "") {
    if (willUpgrade) {
      // 旧版本上"清空"没有东西可写 → **成功且不改文档**（也不改格式）
      return { ok: true, documentText, changed: false, diagnostics: [] };
    }
    const had = "autoChainStepLimit" in next;
    delete next.autoChainStepLimit;
    return {
      ok: true,
      documentText: had ? JSON.stringify(next) : documentText,
      changed: had,
      diagnostics: [],
    };
  }

  if (!/^\d+$/.test(text)) {
    return refuse([fieldProblem(
      "auto_chain_not_integer",
      `自动步数必须是正整数（至少 1），收到 ${JSON.stringify(text)}`)]);
  }
  const value = Number(text);
  if (!Number.isFinite(value)) {
    return refuse([fieldProblem(
      "auto_chain_out_of_range", "自动步数超出可表示范围")]);
  }
  // **精确性**：`Number()` 会静默丢精度（`9007199254740993` → `…992`）。
  if (!Number.isSafeInteger(value)
      || String(value) !== String(BigInt(text))) {
    return refuse([fieldProblem(
      "auto_chain_unsafe_integer",
      "自动步数超出安全整数范围（无法精确保存）")]);
  }
  if (value < 1) {
    return refuse([fieldProblem(
      "auto_chain_not_positive",
      `自动步数必须是正整数（至少 1），收到 ${value}`)]);
  }

  next.autoChainStepLimit = value;
  if (willUpgrade) {
    // 一次把**格式**也更新掉，只提交一次。
    // **`semanticVersion` 保持原值**（C286 明确要求：它和 schemaVersion 独立）。
    next.schemaVersion = AUTO_CHAIN_VERSION;
  }
  return { ok: true, documentText: JSON.stringify(next), changed: true,
           diagnostics: [] };
}

/** 从文档里读回控件应显示的文本（缺键 → `""`）。 */
export function autoChainStepLimitText(documentText: string): string {
  const document = parseDocument(documentText);
  if (document === null) return "";
  const value = document.autoChainStepLimit;
  if (typeof value === "number" && Number.isSafeInteger(value)) {
    return String(value);
  }
  if (typeof value === "string") return value;   // 非法值也照原样显示给作者
  return "";
}
