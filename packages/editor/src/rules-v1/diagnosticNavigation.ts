/**
 * EC-NEXT-R139-44/45：诊断来源与运行出口到**作者对象**的纯解析。
 *
 * 设计要点：
 * - **纯读**：只解析已提交/已应用的作者文档文本，不写配置、不执行规则、
 *   不改编译器与机器数据结构。
 * - **不猜**：来源 id 缺失、同一集合重复、跨集合同名都返回不可定位原因；
 *   文档里没有的 id **不落到首项**。
 * - **唯一查询里的出口**：只用现有 id 拼出候选路径，与 `fieldPath`/`nodePath`
 *   做**完整字符串相等**比较；id 里可能含 `.`，所以**不用 `split(".")` 猜拆**。
 *
 * 真实结构（与 `packages/project-model/src/rules-v1/types.ts`、
 * `packages/contracts/schema/rules-v1/0.2.x/expression.schema.json` 及真实夹具一致）：
 * - `queries[]`：`{ id, expression: { basis, nodes[], exits[] } }`；
 * - `exits[]` 每项是 `FlowExit`：`{ id, flow, state, condition, target, isElse?, source? }`；
 * - `flows[]`：`{ id, states[] }`；
 * - `invocations[]`：`{ id, receiverBinding, methodBinding, flowId?, eventId? }`；
 * - `definitions[]`：`{ kind, id, ... }`，其中 `kind === "material"` 才有物料面板；
 * - `patterns[]`、`events[]`：**顶层独立集合**，本片没有专用编辑入口。
 *
 * 编译器实际给出的来源字段（`python/rules_v1/compiler/compile.py`）：
 * `definitionId` 是 query/pattern/invocation/definition/flow 自身的 id；
 * 出口问题的 `fieldPath` 形如 `expression.exit.<出口 id>`，
 * 更细的字段是 `expression.exit.<出口 id>.state|.target`。
 *
 * 查找顺序（按 round139 44 计划：pattern/event 等无专用入口保源信息并提示尚无入口）：
 * 1. 先在 queries/flows/invocations/definitions 之间做**唯一性判定**；
 * 2. 这四类命中 0 个时，才看 patterns/events——它们**不参与**四类的唯一性，
 *    否则一个 pattern 恰好与某查询同名就会把正常定位误判成歧义。
 *
 * 本模块**零依赖**（不 import `node:fs` 或任何包），页面与 Node 测试共用同一份实现。
 */

/** 诊断/运行来源能定位到的作者对象。 */
export interface AuthorTarget {
  /** 目标类别：首片只支持这四种。 */
  kind: "query" | "flow" | "invocation" | "material";
  /** 该对象的 id（原字符串，不做 trim）。 */
  id: string;
  /** kind === "query" 时用于选择查询；退出定位时也用它。 */
  queryId?: string;
  /** 出口定位时的出口 id。 */
  exitId?: string;
  /** 原样保留的来源字段，供页面展示。 */
  fieldPath?: string | null;
  nodePath?: string | null;
}

/** 解析结果：要么能唯一定位，要么给出不可定位的原因。 */
export type ResolveOutcome =
  | { target: AuthorTarget; reason: "" }
  | { target: null; reason: string };

/** 宽松记录：文档是作者包 JSON，字段形状以运行时为准。 */
interface LooseRecord {
  [key: string]: unknown;
}

/** 可定位的四类集合，顺序即文档中的自然顺序。 */
const TARGET_COLLECTIONS = ["queries", "flows", "invocations", "definitions"] as const;

/** R140：**全部六集合**——判唯一性时必须一起数。 */
const ALL_COLLECTIONS = [
  ...TARGET_COLLECTIONS,
  "patterns",
  "events",
] as const;
type TargetCollection = (typeof TARGET_COLLECTIONS)[number];

/**
 * 只作为**存在性证据**的集合：命中即说明对象存在，但本片没有专用编辑入口。
 *
 * 它们**不参与**四类的唯一性判定，因此不会与 query/flow 等互相制造歧义。
 */
const NO_ENTRY_COLLECTIONS = ["patterns", "events"] as const;
type NoEntryCollection = (typeof NO_ENTRY_COLLECTIONS)[number];
type CollectionName = TargetCollection | NoEntryCollection;

/**
 * 出口自身的字段名（`FlowExit` 的真实字段），**显式白名单**。
 *
 * 编译器确实会把出口的细字段拼在出口路径后面（`expression.exit.go.state`、
 * `expression.exit.go.target`，见 `python/rules_v1/compiler/compile.py` 的 `_diag`），
 * 而 `state`/`target` 之外目前不产出后缀。这里只接受 FlowExit 自身、且本片
 * 认为有意义的字段名，并把任意其他后缀（例如 `expression.exit.go.whatever`）
 * 一律当作匹配不到——**不是任意后缀都算出口**。
 */
const EXIT_FIELDS: readonly string[] = ["state", "target", "condition", "isElse"];

function asRecord(value: unknown): LooseRecord | null {
  if (typeof value !== "object" || value === null) return null;
  if (Array.isArray(value)) return null;
  return value as LooseRecord;
}

/** 数组里的对象项；非数组或非对象项直接忽略（文档可能残缺）。 */
function asItems(value: unknown): LooseRecord[] {
  if (!Array.isArray(value)) return [];
  const items: LooseRecord[] = [];
  for (const item of value) {
    const one = asRecord(item);
    if (one !== null) items.push(one);
  }
  return items;
}

/** 来源里原样保留的路径文本；非字符串（含 `undefined`）归一为 `null`。 */
function pathOf(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

type ParsedDocument =
  | { document: LooseRecord }
  | { problem: string };

/**
 * 读文档：接受 JSON 文本，也接受已经解析好的对象（不重复解析）。
 *
 * 失败只给中文原因，**不抛异常**。
 */
function parseDocument(documentText: unknown): ParsedDocument {
  let value: unknown = documentText;
  if (typeof documentText === "string") {
    try {
      value = JSON.parse(documentText) as unknown;
    } catch {
      return { problem: "文档不是合法 JSON，读不到作者配置" };
    }
  }
  const document = asRecord(value);
  if (document === null) {
    return { problem: "文档内容不是对象，读不到作者配置" };
  }
  return { document };
}

/** 一条查询的出口列表（真实位置是 `queries[].expression.exits`）。 */
function exitsOf(query: LooseRecord): LooseRecord[] {
  return asItems(asRecord(query.expression)?.exits);
}

interface Hit<C extends string> {
  collection: C;
  entry: LooseRecord;
}

/** 在给定集合里**跨集合精确**收集同 id 命中（原字符串，不 trim）。 */
function collectHits<C extends CollectionName>(
  document: LooseRecord,
  wanted: string,
  collections: readonly C[],
): Array<Hit<C>> {
  const hits: Array<Hit<C>> = [];
  for (const collection of collections) {
    for (const entry of asItems(document[collection])) {
      if (typeof entry.id === "string" && entry.id === wanted) {
        hits.push({ collection, entry });
      }
    }
  }
  return hits;
}

/** 保留来源字段的括号说明；没有来源字段时为空串。 */
function keptSource(fieldPath: string | null, nodePath: string | null): string {
  if (fieldPath === null && nodePath === null) return "";
  return `（来源 fieldPath=${fieldPath ?? "null"}，nodePath=${nodePath ?? "null"}）`;
}

/** 歧义原因里的命中分布：按集合计数，同集合重复也看得清（如 queries 2 处）。 */
function describeHits(hits: Array<Hit<CollectionName>>): string {
  const counts = new Map<string, number>();
  for (const hit of hits) {
    counts.set(hit.collection, (counts.get(hit.collection) ?? 0) + 1);
  }
  return [...counts]
    .map(([collection, count]) => `${collection} ${count} 处`)
    .join("、");
}

/** 由真实 id 拼出的候选出口路径（完整字符串比较用）。 */
function exitPaths(queryId: string, exitId: string): string[] {
  return [
    // 编译器实际给出的形式
    `expression.exit.${exitId}`,
    `expression.exits.${exitId}`,
    // 带查询身份的常见定位写法（id 含点时仍然逐字比较）
    `queries.${queryId}.expression.exits.${exitId}`,
    `queries[${queryId}].expression.exits[${exitId}]`,
    `queries[${queryId}].expression.exits.${exitId}`,
  ];
}

/**
 * 在唯一命中的查询里，按完整路径找到恰好一个出口 id。
 *
 * 同一个路径命中多个出口（例如既像 `go` 的字段路径、又像出口 `go.state`）
 * 时视为不唯一，返回空数组——**不任选一个**。
 */
function matchExitId(
  query: LooseRecord,
  queryId: string,
  path: string,
): string[] {
  // R140 SOURCE01：**按实际条目计数，不能去重**。
  // 原来用 `Set` 收集 id，于是**两条同 id 的出口**会被合成一条，被当成"唯一出口"；
  // 而同一个 id 出现两次本身就说明"定位不到唯一那一条"，必须拒绝。
  const found: string[] = [];
  for (const exit of exitsOf(query)) {
    if (typeof exit.id !== "string" || exit.id === "") continue;
    const exitId = exit.id;
    for (const candidate of exitPaths(queryId, exitId)) {
      if (path === candidate) {
        found.push(exitId);
        break;
      }
      const prefix = `${candidate}.`;
      if (!path.startsWith(prefix)) continue;
      if (EXIT_FIELDS.includes(path.slice(prefix.length))) {
        found.push(exitId);
        break;
      }
    }
  }
  return found;
}

/**
 * 44-2：按编译诊断的 `source` 解析作者目标。
 *
 * - `source` 缺失/不是对象/没有 `definitionId` → 不可定位（不跳首项）；
 * - `definitionId` 原样（不 trim）先在 queries/flows/invocations/definitions
 *   之间跨集合精确查找并做唯一性判定；
 * - 这四类命中 0 个时，才看 patterns/events：命中恰好一个 → 不可定位，
 *   原因说明该种类尚无专用编辑入口并保留来源字段；命中多个 → 按歧义拒绝。
 *   patterns/events **不参与**四类唯一性，不会与它们互相制造歧义；
 * - `definitions[]` 里非 `material` 的种类（region/player/event/pattern 等）
 *   本片没有专用入口 → 不可定位，并在原因里保留来源信息；
 * - 唯一命中且是 query 时，用 `fieldPath`/`nodePath` 与真实 id 拼出的出口路径
 *   做完整字符串比较，唯一时补 `exitId`，否则不补。
 */
export function resolveDiagnosticTarget(
  documentText: unknown,
  source: unknown,
): ResolveOutcome {
  const parsed = parseDocument(documentText);
  if ("problem" in parsed) return { target: null, reason: parsed.problem };

  const sourceRecord = asRecord(source);
  if (sourceRecord === null) {
    return { target: null, reason: "诊断没有来源信息" };
  }
  const rawId = sourceRecord.definitionId;
  if (typeof rawId !== "string" || rawId === "") {
    return { target: null, reason: "诊断没有来源信息" };
  }
  const wanted = rawId;
  const fieldPath = pathOf(sourceRecord.fieldPath);
  const nodePath = pathOf(sourceRecord.nodePath);

  // R140 SOURCE01：**先计全部六集合**，再按**总命中数**判唯一。
  //
  // 原来的写法是先查四类可编辑集合、**0 命中才**看 patterns/events——
  // 于是「query q1 与 pattern q1 同名」时直接命中 query 并给了导航，
  // 而真实错误其实来自 pattern。`SourceRef` 没有集合命名空间，
  // 跨集合同名时**只能拒绝猜测**，不能挑一个"看起来能编"的。
  const allHits = collectHits(parsed.document, wanted, ALL_COLLECTIONS);
  if (allHits.length === 0) {
    return {
      target: null,
      reason: `找不到 id 为 ${wanted} 的对象，无法定位该诊断来源`,
    };
  }
  if (allHits.length > 1) {
    return {
      target: null,
      reason: `id ${wanted} 命中 ${allHits.length} 处（${describeHits(allHits)}），无法唯一解释该诊断来源`,
    };
  }

  const hit = allHits[0]!;
  if ((NO_ENTRY_COLLECTIONS as readonly string[]).includes(hit.collection)) {
    // 唯一命中但落在没有专用入口的集合里：保留来源、说明没有入口
    const what = hit.collection === "patterns" ? "pattern" : "event";
    return {
      target: null,
      reason: `${what} ${wanted} 本页尚无专用编辑入口${keptSource(fieldPath, nodePath)}`,
    };
  }
  let target: AuthorTarget;
  if (hit.collection === "queries") {
    target = { kind: "query", id: wanted, queryId: wanted, fieldPath, nodePath };
  } else if (hit.collection === "flows") {
    target = { kind: "flow", id: wanted, fieldPath, nodePath };
  } else if (hit.collection === "invocations") {
    target = { kind: "invocation", id: wanted, fieldPath, nodePath };
  } else {
    const definitionKind = typeof hit.entry.kind === "string" ? hit.entry.kind : "";
    if (definitionKind !== "material") {
      const what = definitionKind === ""
        ? "缺少 kind"
        : `种类是 ${definitionKind}`;
      return {
        target: null,
        reason: `定义 ${wanted} ${what}，本页尚无专用编辑入口${keptSource(fieldPath, nodePath)}`,
      };
    }
    target = { kind: "material", id: wanted, fieldPath, nodePath };
  }

  if (target.kind === "query") {
    // R140 SOURCE01：**按实际条目计数**（不去重）。
    // 同一个 id 出现两次说明定位不到唯一那一条，必须不补 `exitId`。
    const matched: string[] = [];
    for (const path of [fieldPath, nodePath]) {
      if (path === null) continue;
      for (const exitId of matchExitId(hit.entry, wanted, path)) {
        matched.push(exitId);
      }
    }
    // 只有**恰好一条实际出口**时才补 exitId；0 条或多条都不编造
    if (matched.length === 1) {
      target = { ...target, exitId: matched[0]! };
    }
  }

  return { target, reason: "" };
}

/**
 * 45-2：按真实请求的 `flowId` + 出口 id 解析作者目标。
 *
 * 只查 `queries[].expression.exits` 中 **flow 与 id 都精确相符**的一处：
 * - 0 处 → 不可定位；多处 → 同名歧义不可定位；
 * - 恰好一处 → `{ kind: "query", id: queryId, queryId, exitId }`；
 * - 空值不猜出口，也不从诊断文字反推。
 */
export function resolveRunExitTarget(
  documentText: unknown,
  flowId: unknown,
  exitId: unknown,
): ResolveOutcome {
  const parsed = parseDocument(documentText);
  if ("problem" in parsed) return { target: null, reason: parsed.problem };

  const wantedFlow = typeof flowId === "string" ? flowId : "";
  const wantedExit = typeof exitId === "string" ? exitId : "";
  if (wantedFlow === "" || wantedExit === "") {
    return {
      target: null,
      reason: "运行信息里的流程或出口为空，无法定位作者配置",
    };
  }

  const queryIds: string[] = [];
  let missingQueryId = false;
  for (const query of asItems(parsed.document.queries)) {
    const queryId = typeof query.id === "string" ? query.id : "";
    for (const exit of exitsOf(query)) {
      if (typeof exit.flow !== "string" || exit.flow !== wantedFlow) continue;
      if (typeof exit.id !== "string" || exit.id !== wantedExit) continue;
      if (queryId === "") {
        missingQueryId = true;
        continue;
      }
      queryIds.push(queryId);
    }
  }

  if (missingQueryId) {
    return {
      target: null,
      reason: `出口 ${wantedFlow} / ${wantedExit} 所在的查询缺少 id，无法定位`,
    };
  }
  if (queryIds.length === 0) {
    return {
      target: null,
      reason: `运行出口 ${wantedFlow} / ${wantedExit} 在作者配置里没有对应的查询出口`,
    };
  }
  if (queryIds.length > 1) {
    return {
      target: null,
      reason: `运行出口 ${wantedFlow} / ${wantedExit} 命中 ${queryIds.length} 处（查询 ${queryIds.join("、")}），同名歧义无法唯一定位`,
    };
  }

  const queryId = queryIds[0]!;
  // R140 SOURCE01：**拥有者 query 的身份也必须唯一**。
  // 上面只数了"命中几处出口"，但如果两条查询**共用同一个 id**、而只有其中一条有该出口，
  // `queryIds` 长度是 1，看上去"唯一"——可导航到 `q1` 时页面只能挑第一条，那就是猜。
  const owners = asItems(parsed.document.queries).filter(
    (query) => typeof query.id === "string" && query.id === queryId);
  if (owners.length !== 1) {
    return {
      target: null,
      reason: `运行出口 ${wantedFlow} / ${wantedExit} 的拥有者查询 ${queryId} 在配置里有 `
        + `${owners.length} 处，查询身份不唯一，无法定位`,
    };
  }
  return {
    target: { kind: "query", id: queryId, queryId, exitId: wantedExit },
    reason: "",
  };
}
