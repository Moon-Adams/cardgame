/**
 * 比点结果的**可见字段**配置与投影（`result-view-binding-v1.json`）。
 *
 * 契约要点（逐条对应实现）：
 * - `authorPath: resultViews[]`，`kind: "compareResult"`，**最多一项**
 *   （`maxMatchingEntries: 1`）；
 * - `sources`: `exit` / `sourceEventId` / `lifecycle` / `score`；
 *   `score` 必须带 `regionId`，且是**已声明的计分区域**；
 * - `visibleTo`: `public` 或**一个已声明的玩家 ID**；
 * - `ordering`: fields 数组顺序；**零是值**（0 分要显示，不是缺省）；
 * - `recordSource`: 上一次提交的 `match-end-binding-v1` 结果 ——
 *   **只从 result 读分数，不读实时余额**。
 *
 * 不发散：只读 `kind=compareResult` 的单项，**其他项原样保留**。
 */

export type ResultViewSource = "exit" | "sourceEventId" | "lifecycle" | "score";

/** 一个可见字段（有序）。 */
export interface ResultViewField {
  source: ResultViewSource;
  /** 只在 `source === "score"` 时有意义。 */
  regionId?: string;
  /** `public` 或一个工程玩家 id。 */
  visibleTo: string;
}

/** 读出来的配置。 */
export interface ResultViewConfig {
  /** 是否已配置（`resultViews` 里有 `kind=compareResult` 的项）。 */
  configured: boolean;
  fields: ResultViewField[];
  /**
   * 工程里有**多于一个** `compareResult`（违反契约 `maxMatchingEntries: 1`）。
   *
   * 这时读出来的是**第一个**，但界面要如实说清"这份工程已经不合契约"，
   * 而不是把它当成正常配置（PLAN：「输入中多个同类视图给出原因」）。
   */
  conflict?: string;
}

/** 应用结果：成功给工程，失败给诊断（带字段位置）。 */
export type ResultViewOutcome =
  | { ok: true; document: unknown }
  | { ok: false; problems: Array<{ fieldPath: string; message: string }> };

const KINDS: ReadonlyArray<string> = ["exit", "sourceEventId", "lifecycle", "score"];
const PUBLIC = "public";

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

/** 工程里声明的玩家 id（`initialSetup.players` 或 `definitions[kind=player]`）。 */
export function declaredPlayerIds(document: unknown): string[] {
  const root = asRecord(document) ?? {};
  const out: string[] = [];
  for (const one of asArray(asRecord(root.initialSetup)?.players)) {
    if (typeof one === "string" && one !== "" && !out.includes(one)) out.push(one);
  }
  for (const def of asArray(root.definitions)) {
    const item = asRecord(def);
    if (!item || String(item.kind ?? "") !== "player") continue;
    const id = String(item.id ?? "");
    if (id !== "" && !out.includes(id)) out.push(id);
  }
  return out;
}

/**
 * 工程里**已声明的计分区域**：`Z.ADJUST` 且参数键是 `score` 的接收区域。
 *
 * 与结算侧（`_score_regions`）同一判据 —— 计分区域不是"余额里有什么"，
 * 而是"作者的结算配置打在谁身上"。
 */
export function declaredScoringRegions(document: unknown): string[] {
  const root = asRecord(document) ?? {};
  const out: string[] = [];
  for (const inv of asArray(root.invocations)) {
    const item = asRecord(inv);
    if (!item) continue;
    const method = asRecord(item.methodBinding);
    if (!method || String(method.methodId ?? "") !== "Z.ADJUST") continue;
    const keys: string[] = [];
    const params = item.parameters;
    if (Array.isArray(params)) {
      for (const entry of params) {
        const one = asRecord(entry);
        if (one && typeof one.key === "string") keys.push(one.key);
      }
    } else {
      const one = asRecord(params);
      if (one && typeof one.key === "string") keys.push(one.key);
    }
    if (!keys.includes("score")) continue;
    const receiver = asRecord(item.receiverBinding);
    const regionId = String(receiver?.instanceId ?? "");
    if (regionId !== "" && !out.includes(regionId)) out.push(regionId);
  }
  return out;
}

/** 数有几个 `kind=compareResult`（契约只允许一个）。 */
function compareResultIndexes(root: Record<string, unknown>): number[] {
  const views = asArray(root.resultViews);
  const out: number[] = [];
  for (let index = 0; index < views.length; index += 1) {
    const one = asRecord(views[index]);
    if (one && String(one.kind ?? "") === "compareResult") out.push(index);
  }
  return out;
}

/** 找到 `kind=compareResult` 那一项的下标；没有回 -1。 */
function compareResultIndex(root: Record<string, unknown>): number {
  const views = asArray(root.resultViews);
  for (let index = 0; index < views.length; index += 1) {
    const one = asRecord(views[index]);
    if (one && String(one.kind ?? "") === "compareResult") return index;
  }
  return -1;
}

/**
 * 读已配置的有序字段列表。
 *
 * 只读 `kind=compareResult` 的单项；**其他项不碰**（由 `apply` 原样保留）。
 */
export function readResultView(document: unknown): ResultViewConfig {
  const root = asRecord(document);
  if (!root) return { configured: false, fields: [] };
  const all = compareResultIndexes(root);
  const first = all[0];
  const index = first === undefined ? -1 : first;
  if (index < 0) return { configured: false, fields: [] };
  const conflict = all.length > 1
    ? `工程里有 ${all.length} 个 compareResult（契约只允许 1 个）：`
      + all.map((at) => `resultViews[${at}]`).join("、")
    : undefined;
  const view = asRecord(asArray(root.resultViews)[index]) ?? {};
  const fields: ResultViewField[] = [];
  for (const raw of asArray(view.fields)) {
    const one = asRecord(raw);
    if (!one) continue;
    const source = String(one.source ?? "");
    if (!KINDS.includes(source)) continue;
    const field: ResultViewField = {
      source: source as ResultViewSource,
      visibleTo: String(one.visibleTo ?? PUBLIC),
    };
    if (source === "score") field.regionId = String(one.regionId ?? "");
    fields.push(field);
  }
  return conflict === undefined
    ? { configured: true, fields }
    : { configured: true, fields, conflict };
}

/**
 * 写入有序字段列表。
 *
 * - `fields` 非空 → 写入（新增或替换那一项，**其他 `resultViews` 项原样保留**）；
 * - `fields` 为空 → **移除**配置（恢复原有比点展示，不是"展示零项"）；
 *   要"明确展示零项"请传一个空数组以外的意图 —— 本批按契约：空表 = 移除配置。
 * - 非法来源/失效引用 → 返回带字段位置的诊断，**不改工程**。
 */
export function applyResultView(
  document: unknown,
  fields: ResultViewField[],
): ResultViewOutcome {
  const root = asRecord(document);
  if (!root) {
    return { ok: false, problems: [{ fieldPath: "", message: "工程不是对象" }] };
  }
  const players = declaredPlayerIds(root);
  const regions = declaredScoringRegions(root);
  const problems: Array<{ fieldPath: string; message: string }> = [];

  // **PLAN**：「输入中**多个同类视图**给出原因并保留工程」。
  // 契约 `maxMatchingEntries: 1`；多于一个时**不猜**改哪一个，直接报。
  const duplicates = compareResultIndexes(root);
  if (duplicates.length > 1) {
    for (const at of duplicates.slice(1)) {
      problems.push({
        fieldPath: `resultViews[${at}]`,
        message: `工程里已经有 ${duplicates.length} 个 compareResult`
          + `（契约只允许 1 个）：先删掉多余的，再提交`,
      });
    }
    return { ok: false, problems };
  }

  fields.forEach((field, index) => {
    const where = `resultViews[].fields[${index}]`;
    if (!KINDS.includes(field.source)) {
      problems.push({ fieldPath: `${where}.source`,
        message: `来源 ${field.source} 不在契约允许的 ${KINDS.join("/")} 内` });
      return;
    }
    if (field.source === "score") {
      const regionId = String(field.regionId ?? "");
      if (regionId === "") {
        problems.push({ fieldPath: `${where}.regionId`,
          message: "来源 score 必须指定计分区域" });
      } else if (!regions.includes(regionId)) {
        problems.push({ fieldPath: `${where}.regionId`,
          message: `计分区域 ${regionId} 不在本工程的结算计分区域`
            + `（${regions.length > 0 ? regions.join("、") : "没有"}）内` });
      }
    }
    const visibleTo = String(field.visibleTo ?? "");
    if (visibleTo !== PUBLIC && !players.includes(visibleTo)) {
      problems.push({ fieldPath: `${where}.visibleTo`,
        message: `可见者 ${visibleTo || "（空）"} 既不是 public，`
          + `也不是本工程的玩家（${players.length > 0 ? players.join("、") : "没有"}）` });
    }
  });
  if (problems.length > 0) return { ok: false, problems };

  const next: Record<string, unknown> = { ...root };
  const views = [...asArray(root.resultViews)];
  const index = compareResultIndex(root);
  // **C306 / EMPTY01**：**始终保存一项**，包括 `fields: []`。
  //
  // 「零项配置」是作者的**明确决定**（"我就是不想让人看到任何字段"），
  // 与"没有配置"（还没配、沿用原有比点展示）是两件事。
  // 原来我把空表当成"移除"，于是作者明确选择"零项"时，重开就变回"没配"。
  // 移除请用 `removeResultView`。
  const entry = {
    kind: "compareResult",
    fields: fields.map((one) => (one.source === "score"
      ? { source: one.source, regionId: String(one.regionId ?? ""),
          visibleTo: one.visibleTo }
      : { source: one.source, visibleTo: one.visibleTo })),
  };
  if (index >= 0) views[index] = entry;
  else views.push(entry);
  next.resultViews = views;
  return { ok: true, document: next };
}

/**
 * **明确移除**这份配置（恢复原有比点展示）。
 *
 * 与 `applyResultView(document, [])` 的区别：
 * - `applyResultView(doc, [])` → **保存零项配置**（作者明确"不展示任何字段"）；
 * - `removeResultView(doc)`    → **删掉配置项**（回到"还没配"）。
 *
 * 其他 `kind` 的 `resultViews` 项**原样保留**。
 */
export function removeResultView(document: unknown): ResultViewOutcome {
  const root = asRecord(document);
  if (!root) {
    return { ok: false, problems: [{ fieldPath: "", message: "工程不是对象" }] };
  }
  const views = [...asArray(root.resultViews)];
  const indexes = compareResultIndexes(root);
  // **C307 / DUP01**：有**多项**时不能只删第一个就报成功 ——
  // C 原话：「点击移除却报告成功并把两项改成一项。」
  // 那既不合契约（只允许一项），又让作者以为"移干净了"。
  if (indexes.length > 1) {
    return {
      ok: false,
      problems: indexes.slice(1).map((at) => ({
        fieldPath: `resultViews[${at}]`,
        message: `工程里有 ${indexes.length} 个 compareResult`
          + `（契约只允许 1 个）：先手工删掉多余的，再移除`,
      })),
    };
  }
  const first = indexes[0];
  const index = first === undefined ? -1 : first;
  const next: Record<string, unknown> = { ...root };
  if (index >= 0) views.splice(index, 1);
  if (views.length > 0) next.resultViews = views;
  else delete next.resultViews;
  return { ok: true, document: next };
}

/** 视角：公开、具名玩家、作者（作者预览能看全部并能追溯来源）。 */
export type ResultViewer =
  | { kind: "public" }
  | { kind: "player"; playerId: string }
  | { kind: "author" };

/** 投影结果：有序的字段与值。 */
export interface ProjectedResultView {
  /** `waiting` 表示**尚无已提交记录**（还没结算），不是"零分"。 */
  state: "ready" | "waiting";
  rows: Array<{ label: string; value: string | number; fieldPath: string }>;
}

function labelOf(field: ResultViewField, authorSeesSource: boolean): string {
  if (field.source === "exit") return "出口";
  if (field.source === "lifecycle") return "终局状态";
  if (field.source === "sourceEventId") return "来源事件";
  const region = String(field.regionId ?? "");
  return authorSeesSource ? `${region} 分数（来源 ${region}）` : `${region} 分数`;
}

/**
 * 把已提交的 `result` 按字段与视角投影出来。
 *
 * 关键分寸：
 * - **只从 `result` 读**（分数取 `result.scores[regionId]`），**不读实时余额**；
 * - **零值保留**（0 是值，不是缺省）；
 * - **尚无记录** → `waiting`，不是"0 分"；
 * - 公开项每个人的视角都能看；玩家专属项只加给**该玩家**和**作者**；
 * - 作者能追溯 `sourceEventId`。
 */
export function projectResultView(
  fields: ResultViewField[],
  result: Record<string, unknown> | null | undefined,
  viewer: ResultViewer,
): ProjectedResultView {
  if (!result || typeof result !== "object") {
    return { state: "waiting", rows: [] };
  }
  const scores = asRecord(result.scores) ?? {};
  const isAuthor = viewer.kind === "author";
  const rows: ProjectedResultView["rows"] = [];
  fields.forEach((field, index) => {
    const visibleTo = String(field.visibleTo ?? PUBLIC);
    const allowed = visibleTo === PUBLIC
      || isAuthor
      || (viewer.kind === "player" && viewer.playerId === visibleTo);
    if (!allowed) return;
    let value: string | number = "";
    if (field.source === "exit") value = String(result.exit ?? "");
    else if (field.source === "lifecycle") value = String(result.lifecycle ?? "");
    else if (field.source === "sourceEventId") value = String(result.sourceEventId ?? "");
    else {
      const regionId = String(field.regionId ?? "");
      // **零值保留**：`scores` 里没有这个键才当作未提供（给 0 并保留行）
      const raw = scores[regionId];
      value = typeof raw === "number" ? raw : Number(raw ?? 0);
    }
    rows.push({
      label: labelOf(field, isAuthor),
      value,
      fieldPath: `resultViews[].fields[${index}]`,
    });
  });
  // **304 / 契约 `visibleTo`**：「author preview sees all configured rows
  // **and sourceEventId**」——
  // 作者**额外**看到来源事件，即使没配那一行。
  // 执行单也写：「作者可看两分和 settle-win」。
  if (isAuthor && !fields.some((field) => field.source === "sourceEventId")) {
    // 配置里没有来源事件那一行 → 作者仍然要看得到（契约与执行单都要）
    rows.push({
      label: "来源事件（作者可见）",
      value: String(result.sourceEventId ?? ""),
      fieldPath: "resultViews[]（作者视角自动附加）",
    });
  }
  return { state: "ready", rows };
}
