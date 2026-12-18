/**
 * 最小实际页面：条件选择、比较符/阈值编辑、保存重载、诊断定位、运行配置版本。
 *
 * 设计要点：
 * - **零依赖**：原生 DOM + ESM，直接被浏览器加载，不需要打包工具。
 * - **逻辑与 DOM 分离**：`pageState` 里的纯函数可被 Node 直接测试，
 *   真实页面只负责渲染与事件绑定。这样"数据层通过"与"页面通过"能分别取证。
 * - 复用既有 `conditionForm`/`AuthorSession`，不另写一套表单。
 */

import type {
  AuthorPackage,
  Definition,
  ExpressionGraph,
  FlowDefinition,
} from "@cardgame/project-model/rules-v1";
// 只导入 `session.ts`（它只依赖 types.ts）。
// `index.ts` 会再导出 `expression.ts`，后者在**顶层** import 了 `node:fs`——
// 浏览器无法加载那个模块，所以不能走 barrel 导入。
import { AuthorSession } from "../../../project-model/src/rules-v1/session.ts";
// 29-2：字段改名的纯函数——**同一路径**（不走 barrel，避免带入 node:fs）
import {
  removeDeclaredFieldDocument,
  renameDeclaredFieldDocument,
} from "../../../project-model/src/rules-v1/declaredFieldEdit.ts";
import * as projectMetadataForm from "./projectMetadataForm.ts";
import * as presentationForm from "./presentationForm.ts";
import * as materialAppearanceForm from "./materialAppearanceForm.ts";
import * as projectAssets from "./projectAssets.ts";
import {
  editQueryReadDocument,
  type QueryReadEdit,
} from "../../../project-model/src/rules-v1/queryReadEdit.ts";
import { inspectStateRemoval } from "./flowStateDeletion.ts";
import * as definitionForm from "./definitionForm.ts";
import * as flowCreation from "./flowCreation.ts";
import * as queryCreation from "./queryCreation.ts";
import * as flowForm from "./flowForm.ts";
import type { GraphCollection } from "./expressionForm.ts";
import {
  COMPARATOR_CHOICES,
  applyThresholdForm,
  checkForm,
  readThresholdForm,
  validateFormGraph,
  type ThresholdForm,
} from "./conditionForm.ts";
// 直接导入 `flowForm.ts`（不经 barrel）：barrel 会带进 `node:fs`，浏览器加载不了。
import {
  applyFlowForm,
  checkFlowForm,
  readFlowForm,
  type FlowDiagnostic,
} from "./flowForm.ts";
import * as eventSegmentsForm from "./eventSegmentsForm.ts";

/**
 * 浏览器侧使用的工具目录；由页面 `fetch` 后注入。
 *
 * `validateExpressionGraph` 的 `tools` 参数本来就是可注入的，默认值才去读文件。
 * 页面把 JSON 取进来传进去，就能用**同一份产品校验代码**，而不是另写一个浏览器版。
 */
let injectedTools: Record<string, unknown> | null = null;

export function injectToolCatalog(tools: Record<string, unknown>): void {
  injectedTools = tools;
}

export function hasToolCatalog(): boolean {
  return injectedTools !== null;
}

/**
 * 运行端**已接入**的方法 id（来自 `runtime/wiring.py` 的登记表）。
 *
 * 前端不维护第二份清单：列表由服务端 `/api/method-catalog` 转出，这里只保存。
 * 否则 Python 加一个方法、前端忘了同步，作者就会在表单里看到跑不了的选项。
 */
let injectedExecutable: string[] = [];

export function injectExecutableMethods(methods: string[]): void {
  injectedExecutable = [...methods];
}

export function executableMethods(): string[] {
  return [...injectedExecutable];
}

/**
 * 段内产生参数（作者不填）：`{方法 id: [参数名]}`。
 *
 * **不由前端自己写**：这张表在 `python/rules_v1/runtime/wiring.py`，
 * 页面经 `/api/method-catalog` 取。两处各写一份就会漂移——作者会在表单里
 * 被要求填一个运行端不会采信的值（round41 R41-02⑤）。
 */
let injectedSegmentProduced: Record<string, string[]> = {};

export function injectSegmentProduced(mapping: Record<string, string[]>): void {
  injectedSegmentProduced = { ...mapping };
}

export function segmentProduced(): Record<string, string[]> {
  return { ...injectedSegmentProduced };
}

export interface Diagnostics {
  where: string;
  message: string;
}

export interface PageState {
  /** 当前载入的作者包（JSON 文本，便于保存/重载）。 */
  document: string;
  /**
   * 当前**明确选中**的查询 id（03-2）。
   *
   * 这是**作者导航状态**，不写入机器配置；`null` 表示没有可用查询。
   * 图内节点 id 可在不同图重复，因此定位必须 `queryId + nodeId`。
   */
  queryId: string | null;
  /**
   * **PLAN 316 / PATTERN-GRAPH**：`queryId` 指的是哪个集合里的图。
   *
   * 省略（`undefined`）等于 `"queries"` —— 既有构造点与既有调用方行为不变。
   * 选中牌型图时置 `"patterns"`，于是预览/应用/取消/换图都按同一来源取值。
   */
  collection?: GraphCollection;
  /** 当前选中的出口；多出口时必须显式选择。 */
  exitId: string | null;
  /** 表单当前值；未就绪为 null。 */
  form: ThresholdForm | null;
  /** 未选择出口时的说明。 */
  notice: string | null;
  diagnostics: Diagnostics[];
  /**
   * EC-NEXT-37-2：**本工程已应用的图片内容库**（以 packagePath 为键）。
   *
   * 与 `document` 里的 `assets` **声明**配对：声明在 document，字节在这里。
   * `open()` 每次构造**独立**集合，所有 `...state` 的表单动作自动保留它。
   */
  assetContents: projectAssets.ProjectAssetContents;
}

const PACKAGE_ID = "ui-demo";

/** 构造演示用作者包：一条 ge 条件 + 两个出口，用于验证多出口选择。 */
export function demoPackage(): AuthorPackage {
  // 两个出口必须有**严格互斥**条件。
  //
  // 原示例让 e1 与 e2 共用同一个 `cmp`，任何满足条件的输入都会同时点亮两出口，
  // 运行时只能报冲突，示例本身跑不出结果。
  //
  // 只把阈值调成 3/5 **并不互斥**：`pc=5` 时 `5>=3` 与 `5>=5` 同时为真，仍会冲突。
  // 因此 e1 改成 `pc < 5`、e2 仍是 `pc >= 5`——两者对所有整数严格互补。
  // **冲突仍是正确行为**：若作者写错成重叠条件，运行时必须报 paused，不能替它挑一个。
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [
      { id: "low_threshold", kind: "constant", type: { type: "integer" },
        literal: { type: "integer", value: 5 } },
      { id: "high_threshold", kind: "constant", type: { type: "integer" },
        literal: { type: "integer", value: 5 } },
      { id: "counter", kind: "read", type: { type: "integer" },
        readFrom: "game", readField: "pc" },
      { id: "cmp", kind: "tool", type: { type: "bool" }, tool: "lt",
        args: [{ param: "a", from: "counter" }, { param: "b", from: "low_threshold" }] },
      { id: "cmp_high", kind: "tool", type: { type: "bool" }, tool: "ge",
        args: [{ param: "a", from: "counter" }, { param: "b", from: "high_threshold" }] },
    ],
    exits: [
      { id: "e1", flow: "main", state: "s1", condition: "cmp", target: "s2" },
      { id: "e2", flow: "main", state: "s1", condition: "cmp_high", target: "s3" },
    ],
  };
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: PACKAGE_ID,
    revision: 1,
    definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
    flows: [{ id: "main", states: ["s1", "s2", "s3"] }],
    queries: [{ id: "q1", expression: graph }],
  } as unknown as AuthorPackage;
}

/**
 * **方法示例包**（round40 R40-02②）：让默认页面也能走通方法试玩整条链。
 *
 * 原来的 `demoPackage()` 只有条件流的定义/流程/查询——没有区域、没有成员对象、
 * 没有事件、没有调用。作者要在页面上试玩方法，得先手写出这些定义，
 * 而页面**没有加定义的入口**。REVIEW 指出的正是这一点：
 * 「运行 setup 不会补写作者包中的定义」。
 *
 * 这个包刻意小而完整：
 * - `table` 是区域，容量 8，含 `a`/`b`/`c` 三张牌；
 * - `ev1` 绑定在 `s1`，转 `s2`；
 * - `flipB` 用 `Z.FACE` 把 `b` 翻到背面——一个能**看见效果**的调用。
 *
 * 条件查询仍保留（`go` 出口从 `s1` 指向 **`s2`**），所以条件链与试玩链能同时演。
 * 早先这里写「指向 `s1` 的自环出口」，与真实配置不符（DOC-H47-02 订正）。
 */
export function methodDemoPackage(): AuthorPackage {
  const graph: ExpressionGraph = {
    basis: "committed_state",
    nodes: [
      { id: "always", kind: "constant", type: { type: "bool" },
        literal: { type: "bool", value: true } },
    ],
    exits: [
      { id: "go", flow: "main", state: "s1", condition: "always", target: "s2" },
    ],
  };
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: METHOD_DEMO_ID,
    revision: 1,
    definitions: [
      { kind: "real_state", id: "game", fields: ["pc"] },
      // 容量写在定义里：初始化以定义为准，调用方不能放宽
      { kind: "region", id: "table", fields: ["members"],
        body: { capacities: { members: 8 } } },
      { kind: "material", id: "a" },
      { kind: "material", id: "b" },
      { kind: "material", id: "c" },
    ],
    flows: [{ id: "main", states: ["s1", "s2"] }],
    queries: [{ id: "q1", expression: graph }],
    events: [{
      id: "ev1", priority: 1, flowId: "main",
      binding: { state: "s1" },
      control: { transition: "s2" },
    }],
    invocations: [{
      id: "flipB", flowId: "main", eventId: "ev1",
      receiverBinding: { instanceId: "table", kind: "region" },
      methodBinding: { methodId: "Z.FACE" },
      parameters: [{ member: "b" }, { facing: "face_down" }],
    }],
  } as unknown as AuthorPackage;
}

/**
 * 输入收集示例包（R62-03）。
 *
 * 给**干净页面**一个可执行、可编译、可试玩的输入示例，作者载入后即可
 * 「改声明 → 应用 → 保存重载 → 编译 → 试玩」：
 * - `p1` / `p2` 两个 `player`，各自一个 `answer` 字段；
 * - 流程 `main`：`s1` → `s2`；
 * - `s1` 上挂一条 `all` 输入声明，参与者为 `p1`、`p2`；
 * - 出口用 `locked_input` 读两人 `answer`，`p1.answer < p2.answer` 才进 `s2`。
 *
 * **示例值 1 / 2 只是试玩演示**，不代表六包里的任何业务数值。
 * 页面把这个 document 同时交给表单、保存、编译与运行——不另造一个「能过」的包。
 */
export function inputDemoPackage(): AuthorPackage {
  const graph: ExpressionGraph = {
    basis: "locked_input",
    nodes: [
      { id: "a", kind: "read", type: { type: "integer" },
        readFrom: "p1", readField: "answer" },
      { id: "b", kind: "read", type: { type: "integer" },
        readFrom: "p2", readField: "answer" },
      { id: "less", kind: "tool", type: { type: "bool" }, tool: "lt",
        args: [{ from: "a", param: "a" }, { from: "b", param: "b" }] },
    ],
    exits: [
      { id: "go", flow: "main", state: "s1", condition: "less", target: "s2" },
    ],
  };
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: INPUT_DEMO_ID,
    revision: 1,
    definitions: [
      { kind: "player", id: "p1", fields: ["answer"] },
      { kind: "player", id: "p2", fields: ["answer"] },
    ],
    flows: [{
      id: "main",
      states: ["s1", "s2"],
      // 声明挂在流程上：`flow.inputRounds[]`，不是作者包顶层字段
      inputRounds: [{
        id: "ask",
        stateId: "s1",
        mode: "all",
        participantRefs: ["p1", "p2"],
        default: null,
      }],
    }],
    queries: [{ id: "q1", expression: graph }],
    events: [],
    invocations: [],
  } as unknown as AuthorPackage;
}

/** 输入示例包的 id：页面据此判断「当前是不是输入示例」。 */
/** 方法示例包的 id：页面据此判断「当前是不是示例」。 */
export const METHOD_DEMO_ID = "demo-method";

export const INPUT_DEMO_ID = "demo-input";

/** 列出文档里的查询 id（按声明顺序）。 */
export function listQueryIds(
  documentText: string,
  // **PLAN 316**：省略仍是普通查询。
  collection: GraphCollection = "queries",
): string[] {
  try {
    const parsed = JSON.parse(documentText) as {
      queries?: Array<{ id?: unknown }>; patterns?: Array<{ id?: unknown }> };
    const source = collection === "patterns" ? parsed.patterns : parsed.queries;
    const entries = Array.isArray(source) ? source : [];
    return entries
      .map((one) => (typeof one?.id === "string" ? one.id : ""))
      .filter((id) => id.length > 0);
  } catch {
    return [];
  }
}

/**
 * 取指定查询的表达式图（03-2）。
 *
 * **必须显式给 `queryId`**：不再默认 `queries[0]`——那样多图包会永远只读第一张，
 * 且「选中 qB 却改到 qA」这类串写无法被发现。未知 id 抛错，由调用方转成诊断。
 */
function graphOf(
  document: AuthorPackage,
  queryId: string | null,
  collection: GraphCollection = "queries",
): ExpressionGraph {
  const bag = document as unknown as {
    queries?: Array<{ id?: string; expression?: ExpressionGraph }>;
    patterns?: Array<{ id?: string; expression?: ExpressionGraph }> };
  const entries = (collection === "patterns" ? bag.patterns : bag.queries) ?? [];
  if (!queryId) {
    // 只为兼容单查询的历史样例：只有恰好一张图时才允许省略
    if (entries.length === 1 && entries[0]?.expression) {
      return entries[0].expression;
    }
    throw new Error("no query selected");
  }
  const hit = entries.find((one) => one?.id === queryId);
  if (!hit || !hit.expression) {
    throw new Error(`query ${queryId} not found`);
  }
  return hit.expression;
}

/** 载入：建立会话并给出初始状态（多出口 → 未选择）。 */
export function open(
  document: AuthorPackage = demoPackage(),
  assetContents: projectAssets.ProjectAssetContents = {},
): PageState {
  const text = JSON.stringify(document, null, 2);
  const parsed = JSON.parse(text) as AuthorPackage;
  // 换包：按新包的**合法选择**初始化（第一张图），与既有单查询样例行为一致
  const queryIds = listQueryIds(text);
  const queryId = queryIds[0] ?? null;
  const exits = queryId ? (graphOf(parsed, queryId).exits ?? []) : [];
  return {
    document: text,
    queryId,
    exitId: exits.length === 1 ? (exits[0]?.id ?? null) : null,
    form: null,
    notice: exits.length > 1 ? "select an exit to edit" : null,
    diagnostics: [],
    // **深拷贝**：每个 PageState 持有独立内容集合，互不串改
    assetContents: cloneContents(assetContents),
  };
}

/** 内容集合的**独立副本**（值是普通对象，浅拆一层足够）。 */
function cloneContents(
  contents: projectAssets.ProjectAssetContents,
): projectAssets.ProjectAssetContents {
  const out: projectAssets.ProjectAssetContents = {};
  for (const [path, file] of Object.entries(contents ?? {})) {
    out[path] = { ...file };
  }
  return out;
}

/**
 * 切换当前查询（03-2）。
 *
 * 未知 id 给诊断并**保持原选择**，不默默落到 q1。
 * 选择本身不进机器配置；仅重置依赖该图的出口/表单。
 */
export function selectQuery(
  state: PageState,
  queryId: string,
  // **PLAN 316**：省略仍是普通查询。
  collection: GraphCollection = "queries",
): PageState {
  const label = collection === "patterns" ? "牌型" : "查询";
  const ids = listQueryIds(state.document, collection);
  if (!ids.includes(queryId)) {
    return {
      ...state,
      diagnostics: [{
        where: "queryId",
        message: `文档里没有${label} ${queryId}（可选：${ids.join("、") || "无"}）`,
      }],
    };
  }
  const document = JSON.parse(state.document) as AuthorPackage;
  const exits = graphOf(document, queryId, collection).exits ?? [];
  return {
    ...state,
    queryId,
    // **PLAN 316**：草稿身份含**集合**与 ID —— 换集合时身份一起换。
    collection,
    // 换图后原出口 id 未必存在：单出口自动选，多出口留给作者
    exitId: exits.length === 1 ? (exits[0]?.id ?? null) : null,
    // 牌型图没有页面出口选择，阈值快捷表单对它无意义 —— 不套用查询那套
    form: collection !== "queries"
      ? null
      : (exits.length === 1
        ? readThresholdForm(graphOf(document, queryId, collection),
                            exits[0]?.id)
        : null),
    notice: exits.length > 1 ? "select an exit to edit" : null,
    diagnostics: [],
  };
}

/** 选择出口后重新读取表单。 */
export function selectExit(state: PageState, exitId: string): PageState {
  const document = JSON.parse(state.document) as AuthorPackage;
  const form = readThresholdForm(graphOf(document, state.queryId), exitId);
  return {
    ...state,
    exitId,
    form,
    notice: form ? null : "this exit has no editable threshold",
    diagnostics: form ? [] : state.diagnostics,
  };
}

/** 编辑阈值/比较符/目标，并回写文档。 */
export function edit(state: PageState, patch: Partial<ThresholdForm>): PageState {
  if (!state.form) {
    return { ...state, notice: "nothing selected to edit" };
  }
  const form = { ...state.form, ...patch };
  const problems = checkForm(form);
  if (problems.length > 0) {
    return { ...state, form, diagnostics: problems };
  }
  const document = JSON.parse(state.document) as AuthorPackage;
  const graph = graphOf(document, state.queryId);
  let edited: ExpressionGraph;
  try {
    edited = applyThresholdForm(graph, form);
  } catch (error) {
    return { ...state, form, diagnostics: [{ where: "form", message: String(error) }] };
  }
  const diagnostics = validateFormGraph(edited).map((item) => ({
    where: item.where, message: item.message,
  }));
  const session = new AuthorSession(document);
  // 03-2：写入**实际选中的**查询 id，不再写死 "q1"
  session.apply({
    type: "setExpression",
    expressionId: state.queryId ?? "q1",
    graph: edited,
  });
  return {
    ...state,
    document: session.exportDocument(),
    form,
    diagnostics,
  };
}

/** 保存重载：把导出的 JSON 再解析回来，验证配置真的被保存。 */
/**
 * EC-NEXT-09 09-2 / R80-3：在**当前工程内**新增一条定义。
 *
 * 与 `reload`/文件导入不同，这是**局部编辑**：
 * - 只替换 `document`，**保留** `queryId`/`exitId`/`form` 等导航状态；
 * - **不**重置其他区域的草稿基准，**不**另建配置副本；
 * - 失败时返回**原 state**（调用方据此保持界面不变）。
 *
 * 只有 `document` 变了；编译/运行结果由调用方按既有 `editSeq`/`runSeq` 失效。
 */
/**
 * EC-NEXT-10 10-1：在**指定流程**末尾追加一个状态。
 *
 * 这是**局部编辑**：只更新目标 flow 的 `states`，保留 `inputRounds`、其他 flow、
 * 定义、查询/事件/调用以及作者导航（`queryId`/`exitId`/`form`）。
 *
 * - 显式 `flowId`：未知流程给 `flowId` 字段诊断，原 state 不变；
 * - 空名给 `state` 字段诊断，原 state 不变；
 * - **重复名称按既有列表语义允许**（列表重复本身不产生运行重入），
 *   不新增 ID 正则或唯一性要求；
 * - 首项（入口）与原顺序保持，只在末尾追加一项。
 *
 * 与 `editFlowStates`（只排序、计数不变）是**两个动作**，互不放宽。
 */
export function appendFlowState(
  state: PageState,
  flowId: string,
  stateText: string,
): { state: PageState; diagnostics: Diagnostics[] } {
  const wanted = String(flowId ?? "").trim();
  if (!wanted) {
    return { state, diagnostics: [
      { where: "flowId", message: "先选择一个流程" },
    ] };
  }

  const name = String(stateText ?? "").trim();
  if (!name) {
    return { state, diagnostics: [
      { where: "state", message: "新状态名不能为空" },
    ] };
  }

  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document", message: `当前工程无法解析：${(error as Error).message}` },
    ] };
  }

  const flows = (document.flows ?? []) as Array<{ id?: string; states?: string[] }>;
  const target = flows.find((one) => String(one.id ?? "") === wanted);
  if (!target) {
    return { state, diagnostics: [
      { where: "flowId",
        message: `当前工程没有流程 ${wanted}（已有：`
          + flows.map((one) => String(one.id ?? "")).join(", ") + "）" },
    ] };
  }

  // 沿既有 flowForm：先读出成表单，再追加
  const form = flowForm.readFlowForm(target as never);
  const next = flowForm.appendState(form, name);
  const states = next.states;
  if (states.length === form.states.length) {
    // appendState 对空值静默返回；这里已提前拦截，兜底再报一次
    return { state, diagnostics: [
      { where: "state", message: "新状态名不能为空" },
    ] };
  }

  try {
    const session = new AuthorSession(document);
    session.apply({
      type: "updateFlow", id: wanted, patch: { states } as never,
    });
    return {
      state: { ...state, document: session.exportDocument() },
      diagnostics: [],
    };
  } catch (error) {
    return { state, diagnostics: [
      { where: "flowId", message: (error as Error).message },
    ] };
  }
}

export function createDefinition(
  state: PageState,
  input: { id: string; kind: string; capacity?: string },
): { state: PageState; diagnostics: Diagnostics[] } {
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document", message: `当前工程无法解析：${(error as Error).message}` },
    ] };
  }

  const result = definitionForm.createDefinition(document, input);
  if (result.diagnostics.length > 0) {
    return { state, diagnostics: result.diagnostics };
  }

  let exported: string;
  try {
    const session = new AuthorSession(result.document);
    exported = session.exportDocument();
  } catch (error) {
    return { state, diagnostics: [
      { where: "definition", message: (error as Error).message },
    ] };
  }

  // **只**替换 document；导航（queryId/exitId/form/notice）原样保留
  return {
    state: { ...state, document: exported },
    diagnostics: [],
  };
}

/**
 * EC-NEXT-11 11-3：新建「一条流程 + 绑定它入口的条件图」。
 *
 * 分层复用，不重写规则：
 * - **11-2** `flowCreation.buildFlowWithQuery` 负责构造与输入诊断（trim、明确布尔）；
 * - **11-1** `AuthorSession({"type":"addFlowWithQuery"})` 负责**原子**写入
 *   （重名/空状态/查询冲突都在写入前拒绝，不留半个创建）。
 *
 * **只**替换 `document`；`queryId`/`exitId`/`form` 等导航原样保留。
 * 失败时 `state` 原样返回——作者输入与当前工程都保留。
 */
export function createFlowWithQuery(
  state: PageState,
  input: {
    flowId: string;
    queryId: string;
    entry: string;
    target: string;
    condition: string;
  },
): { state: PageState; diagnostics: Diagnostics[] } {
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document", message: `当前工程无法解析：${(error as Error).message}` },
    ] };
  }

  const built = flowCreation.buildFlowWithQuery(document, input);
  if (built.diagnostics.length > 0 || built.flow === null) {
    return { state, diagnostics: built.diagnostics };
  }

  let exported: string;
  try {
    const session = new AuthorSession(document);
    session.apply({
      type: "addFlowWithQuery",
      flow: built.flow,
      query: built.query,
    } as never);
    exported = session.exportDocument();
  } catch (error) {
    return { state, diagnostics: [
      { where: "flow", message: (error as Error).message },
    ] };
  }

  return {
    state: { ...state, document: exported },
    diagnostics: [],
  };
}

/**
 * EC-NEXT-12 12-3：给**已有状态**配置首个条件图。
 *
 * 分层复用，不重写规则：
 * - **12-2** `queryCreation.buildStateQuery` 负责输入校验、构造与
 *   「该状态已有图」的引导（返回 `existing`，不建竞争图）；
 * - **12-1** `AuthorSession({"type":"addQuery"})` 负责写入（id 冲突在写入前拒绝）。
 *
 * **只**替换 `document`；`queryId`/`exitId`/`form` 等导航原样保留。
 * 失败时 `state` 原样返回——作者输入与当前工程都保留。
 */
export function createStateQuery(
  state: PageState,
  input: {
    queryId: string;
    flowId: string;
    stateId: string;
    target: string;
    condition: string;
    /** **PLAN 319**：图建到哪个集合。缺省 `queries`（既有行为不变）。 */
    collection?: GraphCollection;
  },
): {
  state: PageState;
  diagnostics: Diagnostics[];
  /** 该状态已有的条件图 id（非空时提示作者改为编辑那一张）。 */
  existing: string[];
} {
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, existing: [], diagnostics: [
      { where: "document", message: `当前工程无法解析：${(error as Error).message}` },
    ] };
  }

  const built = queryCreation.buildStateQuery(document, input);
  if (built.query === null) {
    // 已有图时把 existing 一并带回，供页面提示"请编辑该图"
    return { state, existing: built.existing, diagnostics: built.diagnostics };
  }

  // **PLAN 319 第 2 条**：默认仍是 `AuthorSession.addQuery`（既有路径，不换模型）；
  // 显式 `patterns` 时**把构造结果追加到该集合**，其他集合原样保留。
  // PLAN 明确「无需为这个局部写入引入第二份工程模型」，所以这里直接写那一个数组。
  const collection: GraphCollection = input.collection === "patterns"
    ? "patterns" : "queries";

  let exported: string;
  if (collection === "patterns") {
    const bag = document as unknown as { patterns?: unknown };
    const patterns = Array.isArray(bag.patterns) ? [...bag.patterns] : [];
    patterns.push(built.query);
    try {
      exported = JSON.stringify({ ...document, patterns });
    } catch (error) {
      return { state, existing: [], diagnostics: [
        { where: "query", message: (error as Error).message },
      ] };
    }
  } else {
    try {
      const session = new AuthorSession(document);
      session.apply({ type: "addQuery", query: built.query } as never);
      exported = session.exportDocument();
    } catch (error) {
      return { state, existing: [], diagnostics: [
        { where: "query", message: (error as Error).message },
      ] };
    }
  }

  // 成功后才动导航：沿 PLAN 指定的 `selectQuery(newState, id, collection)` 选中新图。
  const withDocument: PageState = { ...state, document: exported };
  const selected = selectQuery(withDocument, String(built.query.id ?? ""), collection);
  if (selected.diagnostics.length > 0) {
    // 选不中也只报给页面，**文档已经写进去了**，不回滚（与既有创建路径一致）。
    return {
      state: { ...withDocument, diagnostics: selected.diagnostics },
      existing: [],
      diagnostics: selected.diagnostics,
    };
  }
  return {
    state: selected,
    existing: [],
    diagnostics: [],
  };
}

/**
 * EC-NEXT-15 15-2：移除一条查询图。
 *
 * - 复用 `AuthorSession` 与既有 try/catch 诊断；
 * - **仅当删除的是当前选中图**时，清 `queryId`/`exitId`/`form`
 *   （以及属于该图的导航），**不自动换到别的图**；
 * - 删除别图时**保留当前导航**；
 * - **失败返回原 state**；只替换 document 与图导航，
 *   **不改流程选择 / setup**。
 */
/**
 * EC-NEXT-16 16-2：给查询图改名。
 *
 * - 复用 `AuthorSession` 与既有错误格式；
 * - 改**当前图**时 `queryId` 切新 id，**保留仍有效 `exitId`/`form`**；
 * - 改**别图**时当前导航保持；
 * - **失败原 state 不变**；不调用 `page.open`；不改流程选择/setup。
 */
/**
 * EC-NEXT-18 18-2：删除流程里**一个未被引用的非入口状态出现位置**。
 *
 * - 解析当前文档 → `inspectStateRemoval` 做引用检查；
 * - 可行则**一次** `updateFlow` 写入新 `states`；
 * - **只更新 `state.document`**（流程/查询身份、setup、其他选择都不动）；
 * - 失败返回**原 state**。
 */
/**
 * EC-NEXT-20 20-2：给所选流程的状态改名。
 *
 * 解析当前文档 → `AuthorSession.apply({type:"renameFlowState"})` → export；
 * **失败返回原 state**；成功**只更新 `document`**——`flowId`/`queryId`/`exitId`
 * 及其他 `PageState` 字段保持。不调用 `page.open`。
 */
/**
 * EC-NEXT-22 22-3：给明确来源追加一个声明字段。
 *
 * 只替换 `document`；`queryId`/`exitId` 及其他 `PageState` 字段保持。
 * **不清表达式/输入轮草稿**、不改导航、不动试玩值。
 */
export function addDefinitionField(
  state: PageState,
  definitionId: string,
  fieldText: string,
): { state: PageState; diagnostics: Diagnostics[] } {
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document", message: `当前工程无法解析：${(error as Error).message}` },
    ] };
  }
  const out = definitionForm.addDeclaredField(document, definitionId, fieldText);
  if (out.diagnostics.length > 0) {
    return { state, diagnostics: out.diagnostics };
  }
  return {
    state: { ...state, document: JSON.stringify(out.document) },
    diagnostics: [],
  };
}

export function renameFlowState(
  state: PageState,
  flowId: string,
  stateId: string,
  newId: string,
): { state: PageState; diagnostics: Diagnostics[] } {
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document", message: `当前工程无法解析：${(error as Error).message}` },
    ] };
  }

  let exported: string;
  try {
    const session = new AuthorSession(document);
    session.apply({
      type: "renameFlowState",
      flowId,
      stateId,
      newId,
    } as never);
    exported = session.exportDocument();
  } catch (error) {
    // 纯函数的定位错误形如 "where: message"
    const raw = (error as Error).message ?? String(error);
    const at = raw.indexOf(": ");
    return { state, diagnostics: [
      at > 0
        ? { where: raw.slice(0, at), message: raw.slice(at + 2) }
        : { where: "stateId", message: raw },
    ] };
  }

  return { state: { ...state, document: exported }, diagnostics: [] };
}

/**
 * EC-NEXT-29 29-2：把某定义的某字段改名，并**同步全部静态引用**（页面适配层）。
 *
 * 失败返回**原 state**（与 `renameFlowState` 同口径，不推进任何状态）；
 * 成功**只替换 document**，保 `flowId`/`queryId`/`exitId`/表单及其他区状态。
 */
export function renameDefinitionField(
  state: PageState,
  definitionId: string,
  field: string,
  newField: string,
): { state: PageState; diagnostics: Diagnostics[] } {
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document", message: `当前工程无法解析：${(error as Error).message}` },
    ] };
  }

  let exported: string;
  try {
    const session = new AuthorSession(document);
    // **一次 apply 得到完整候选**：声明与全部静态引用同步，不经历半改状态
    session.apply({
      type: "renameDefinitionField",
      definitionId,
      field,
      newField,
    } as never);
    exported = session.exportDocument();
  } catch (error) {
    // 纯函数的定位错误形如 "where: message"
    const raw = (error as Error).message ?? String(error);
    const at = raw.indexOf(": ");
    return { state, diagnostics: [
      at > 0
        ? { where: raw.slice(0, at), message: raw.slice(at + 2) }
        : { where: "newField", message: raw },
    ] };
  }

  // 原名输入：内容未变就不替换，避免无意义重建
  if (exported === state.document) {
    return { state, diagnostics: [] };
  }
  // 成功**只换 document**，保 flowId/queryId/exitId 与其他区状态
  return { state: { ...state, document: exported }, diagnostics: [] };
}


export function removeDefinitionField(
  state: PageState,
  definitionId: string,
  field: string,
): { state: PageState; diagnostics: Diagnostics[] } {
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document", message: "当前工程无法解析：" 
        + ((error as Error).message ?? String(error)) },
    ] };
  }

  let exported: string;
  try {
    const session = new AuthorSession(document);
    session.apply({
      type: 'removeDefinitionField',
      definitionId,
      field,
    } as never);
    exported = session.exportDocument();
  } catch (error) {
    // 有引用时纯函数抛 'uses: ...'，原样把位置作为诊断交给界面
    const raw = (error as Error).message ?? String(error);
    const at = raw.indexOf(': ');
    return { state, diagnostics: [
      at > 0
        ? { where: raw.slice(0, at), message: raw.slice(at + 2) }
        : { where: 'definitions', message: raw },
    ] };
  }

  return { state: { ...state, document: exported }, diagnostics: [] };
}


/**
 * EC-NEXT-31 31-2：编辑当前查询的静态读取声明（页面适配层）。
 *
 * 与 29/30 同一模式：`JSON.parse` → `AuthorSession.apply` → `exportDocument`；
 * 失败返回**原 state**，成功**只替换 document**，不 `page.open` 整页重置。
 */
export function editQueryRead(
  state: PageState,
  queryId: string,
  edit: QueryReadEdit,
): { state: PageState; diagnostics: Diagnostics[] } {
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document", message: "当前工程无法解析：" + ((error as Error).message ?? String(error)) },
    ] };
  }

  let exported: string;
  try {
    const session = new AuthorSession(document);
    session.apply({
      type: "editQueryRead",
      queryId,
      edit,
    } as never);
    exported = session.exportDocument();
  } catch (error) {
    const raw = (error as Error).message ?? String(error);
    const at = raw.indexOf(": ");
    return { state, diagnostics: [
      at > 0
        ? { where: raw.slice(0, at), message: raw.slice(at + 2) }
        : { where: "queries", message: raw },
    ] };
  }

  return { state: { ...state, document: exported }, diagnostics: [] };
}


/**
 * EC-NEXT-33 33-2：应用**工程说明**表单（页面适配层）。
 *
 * 与 29/30/31 同一模式：`JSON.parse` → `AuthorSession.apply` → `exportDocument`；
 * 失败返回**原 state**，成功**只替换 document**。
 */
export function applyProjectMetadata(
  state: PageState,
  form: unknown,
): { state: PageState; diagnostics: Diagnostics[] } {
  const parsed = projectMetadataForm.parseProjectMetadataForm(form);
  if (projectMetadataForm.isMetadataDiagnostics(parsed)) {
    const first = parsed[0];
    return { state, diagnostics: [
      { where: first ? first.where : "metadata",
        message: first ? first.message : "工程说明无法解析" },
    ] };
  }

  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document",
        message: "当前工程无法解析：" + ((error as Error).message ?? String(error)) },
    ] };
  }

  let exported: string;
  try {
    const session = new AuthorSession(document);
    session.apply({
      type: "setProjectMetadataFields",
      name: parsed.name,
      description: parsed.description,
      tags: parsed.tags,
    } as never);
    exported = session.exportDocument();
  } catch (error) {
    const raw = (error as Error).message ?? String(error);
    const at = raw.indexOf(": ");
    return { state, diagnostics: [
      at > 0
        ? { where: raw.slice(0, at), message: raw.slice(at + 2) }
        : { where: "metadata", message: raw },
    ] };
  }

  if (exported === state.document) {
    return { state, diagnostics: [] };      // 无变化：不白替换
  }
  return { state: { ...state, document: exported }, diagnostics: [] };
}


/**
 * EC-NEXT-34 34-2：应用**布局**草稿（页面适配层）。
 *
 * 前置（都在本函数内检查，失败**保原 state**）：
 * - 草稿必须基于**当前**文档（`draft.baseDocument === state.document`）；
 * - 草稿**不能有未解决的局部诊断**；
 * - 草稿必须**已经创建布局**。
 *
 * 通过后 `AuthorSession.apply({type:"setPresentation"})` → `exportDocument`；
 * 成功**只替换 document**，其他页面状态不动。
 */
export function applyPresentation(
  state: PageState,
  // R114-2：采用**实际草稿类型**——不把原文没传静默当合法
  draft: presentationForm.PresentationDraft | null,
  // 38-1：图片内容库（页面传 `state.assetContents`；不传则按空库核对）
  assetContents?: projectAssets.ProjectAssetContents,
): { state: PageState; diagnostics: Diagnostics[] } {
  if (!draft) {
    return { state, diagnostics: [
      { where: "presentation", message: "没有可应用的布局草稿" },
    ] };
  }
  if (draft.baseDocument !== state.document) {
    return { state, diagnostics: [
      { where: "presentation",
        message: "布局草稿不是基于当前工程，请重新读取后再编辑" },
    ] };
  }
  if (Array.isArray(draft.diagnostics) && draft.diagnostics.length > 0) {
    const first = draft.diagnostics[0];
    return { state, diagnostics: [
      { where: first ? first.where : "presentation",
        message: first ? first.message : "布局草稿有未解决的错误" },
    ] };
  }
  if (!draft.presentation) {
    return { state, diagnostics: [
      { where: "presentation", message: "还没有创建布局，无法应用" },
    ] };
  }
  // 40-2：**最终验证全部引用**——失效引用必须在这里被拦住，
  // 不能让带坏引用的布局写进 document（原引用保留、给具名诊断，不自动回落）。
  const bindingProblems = presentationForm.validatePresentationBindings(
    draft.presentation, state.document);
  if (bindingProblems.length > 0) {
    const first = bindingProblems[0]!;
    return { state, diagnostics: [
      { where: first.where, message: first.message },
    ] };
  }
  // R114-1：**提交前两道校验**
  // ① 当前原文（含选中元素的样式读入诊断）
  const inputDiagnostics =
    presentationForm.validatePresentationDraftInputs(draft, (() => {
      // R118-3：传**当前已应用 document 的 assets**，让图片原文能核到声明
      try {
        const parsed = JSON.parse(state.document) as Record<string, unknown>;
        return Array.isArray(parsed.assets) ? (parsed.assets as unknown[]) : [];
      } catch { return [] as unknown[]; }
    })());
  // ② **全部元素**的样式（其他未选元素的错误不能让提交绕过）
  const styleDiagnostics =
    presentationForm.validatePresentationStyles(draft.presentation);
  // 38-1：**图片引用**必须指向库内声明、且内容在库里
  const parsedForAssets = (() => {
    try { return JSON.parse(state.document) as Record<string, unknown>; }
    catch { return null; }
  })();
  const imageDiagnostics = presentationForm.validatePresentationImageRefs(
    draft.presentation,
    (parsedForAssets?.assets as unknown[]) ?? [],
    assetContents ?? state.assetContents ?? {},
  );
  const allDiagnostics = [...inputDiagnostics, ...styleDiagnostics, ...imageDiagnostics];
  if (allDiagnostics.length > 0) {
    const firstOne = allDiagnostics[0];
    return { state, diagnostics: [
      { where: firstOne ? firstOne.where : "presentation",
        message: firstOne ? firstOne.message : "布局输入不合法" },
    ] };
  }

  // R111-4：**提交前自己校验候选**——不采信"上传方说没问题"
  const candidateDiagnostics = presentationForm.validatePresentationCandidate(
    draft.presentation);
  if (candidateDiagnostics.length > 0) {
    const firstOne = candidateDiagnostics[0];
    return { state, diagnostics: [
      { where: firstOne ? firstOne.where : "presentation",
        message: firstOne ? firstOne.message : "布局候选不合法" },
    ] };
  }

  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document",
        message: "当前工程无法解析：" + ((error as Error).message ?? String(error)) },
    ] };
  }

  let exported: string;
  try {
    const session = new AuthorSession(document);
    session.apply({
      type: "setPresentation",
      presentation: draft.presentation,
    } as never);
    exported = session.exportDocument();
  } catch (error) {
    const raw = (error as Error).message ?? String(error);
    const at = raw.indexOf(": ");
    return { state, diagnostics: [
      at > 0
        ? { where: raw.slice(0, at), message: raw.slice(at + 2) }
        : { where: "presentation", message: raw },
    ] };
  }

  if (exported === state.document) {
    return { state, diagnostics: [] };         // 无变化：不白替换
  }
  return { state: { ...state, document: exported }, diagnostics: [] };
}


export function removeFlowState(
  state: PageState,
  flowId: string,
  index: number,
): { state: PageState; diagnostics: Diagnostics[] } {
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document", message: `当前工程无法解析：${(error as Error).message}` },
    ] };
  }

  const inspected = inspectStateRemoval(document, flowId, index);
  if (!inspected.states) {
    return { state, diagnostics: inspected.diagnostics as Diagnostics[] };
  }

  let exported: string;
  try {
    const session = new AuthorSession(document);
    session.apply({
      type: "updateFlow",
      id: String(flowId).trim(),
      patch: { states: inspected.states },
    } as never);
    exported = session.exportDocument();
  } catch (error) {
    return { state, diagnostics: [
      { where: "flowId", message: (error as Error).message },
    ] };
  }

  return { state: { ...state, document: exported }, diagnostics: [] };
}

export function renameQuery(
  state: PageState,
  queryId: string,
  newId: string,
): { state: PageState; diagnostics: Diagnostics[] } {
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document", message: `当前工程无法解析：${(error as Error).message}` },
    ] };
  }

  const from = String(queryId ?? "").trim();
  const to = String(newId ?? "").trim();
  if (!from || !to) {
    return { state, diagnostics: [
      { where: "queryId", message: "需要明确的原 id 与新 id" },
    ] };
  }

  let exported: string;
  try {
    const session = new AuthorSession(document);
    session.apply({ type: "renameQuery", queryId: from, newId: to } as never);
    exported = session.exportDocument();
  } catch (error) {
    return { state, diagnostics: [
      { where: "queryId", message: (error as Error).message },
    ] };
  }

  // 改的是当前图 → 导航跟到新 id；exitId/form 仍在同一张图上，保留
  const wasSelected = String(state.queryId ?? "") === from;
  return {
    state: {
      ...state,
      document: exported,
      ...(wasSelected ? { queryId: to } : {}),
    },
    diagnostics: [],
  };
}

export function removeQuery(
  state: PageState,
  queryId: string,
): { state: PageState; diagnostics: Diagnostics[] } {
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch (error) {
    return { state, diagnostics: [
      { where: "document", message: `当前工程无法解析：${(error as Error).message}` },
    ] };
  }

  const target = String(queryId ?? "").trim();
  if (!target) {
    return { state, diagnostics: [
      { where: "queryId", message: "需要明确的查询 id" },
    ] };
  }

  let exported: string;
  try {
    const session = new AuthorSession(document);
    session.apply({ type: "removeQuery", queryId: target } as never);
    exported = session.exportDocument();
  } catch (error) {
    return { state, diagnostics: [
      { where: "queryId", message: (error as Error).message },
    ] };
  }

  // 只清「被删图就是当前选中」时的导航；删别图保留
  const wasSelected = String(state.queryId ?? "") === target;
  return {
    state: {
      ...state,
      document: exported,
      ...(wasSelected
        ? { queryId: null, exitId: null, form: null }
        : {}),
    },
    diagnostics: [],
  };
}

/**
 * R177-DRAFT01：**局部应用**一份事件段，不动其他草稿。
 *
 * 为什么需要它：整包激活（`activateProjectDocument`）会清掉所有区的草稿、
 * 实验输入并异步重载目录 —— 作者只想改一个事件的段，不该因此丢掉别处正在编的东西。
 *
 * 返回新 `state`（失败保原 `state`）；重导方式与 `reload` 一致：
 * 以 `state.document` 为准重建 form、清掉针对旧内容的诊断。
 */
export function applyEventSegmentsAction(
  state: PageState,
  eventId: string,
  draft: { paymentInvocationIds: string[]; resultInvocationIds: string[] },
): { state: PageState; diagnostics: Array<{ where: string; message: string }> } {
  const written = eventSegmentsForm.applyEventSegments(state, eventId, draft);
  if (written.diagnostics.length > 0 || written.state === state) {
    // **失败保原 state**（不半途改一半）
    return { state, diagnostics: written.diagnostics };
  }
  const reparsed = JSON.parse(
    String((written.state as unknown as { document: unknown }).document ?? "{}"));
  // **不依赖"当前有选中查询图"**：事件段与查询图无关。原来直接调 `graphOf`，
  // 在没有 queries 的包上会抛 `no query selected`，把一次合法的段保存弄失败。
  let form = null;
  try {
    if (state.queryId) {
      const graph = graphOf(reparsed, state.queryId);
      form = state.exitId ? readThresholdForm(graph, state.exitId) : null;
    }
  } catch {
    // 查询图不可用就**保留原 form**，不影响段写入
    form = state.form;
  }
  return {
    state: {
      ...written.state,
      form,
      document: JSON.stringify(reparsed, null, 2),
      // 上一次的校验诊断针对旧内容，留下来会挡住新文档的编译/试玩
      diagnostics: [],
      notice: null,
    },
    diagnostics: [],
  };
}

export function reload(state: PageState): PageState {
  const reparsed = JSON.parse(state.document) as AuthorPackage;
  const graph = graphOf(reparsed, state.queryId);
  const form = state.exitId ? readThresholdForm(graph, state.exitId) : null;
  // 重载以 `state.document`（**已应用的作者 JSON**）为准，不读磁盘——
  // 上一次的校验诊断针对的是旧内容，留下来会挡住新文档的编译/试玩
  // （实测「threshold is required」残留在方法示例上，它的出口根本没有阈值）。
  return {
    ...state,
    form,
    document: JSON.stringify(reparsed, null, 2),
    diagnostics: [],
    notice: null,
  };
}

/**
 * EC-NEXT-37-2：**把一张图应用进当前工程**。
 *
 * 调 37-1 的纯合并；成功时**同时**替换 `document` 与 `assetContents`，
 * 失败**保原 state**（不半途改一半）。
 *
 * 图片在明确导入按钮之后**直接成为已应用工程内容**，不另造资产草稿状态机。
 */
export function applyProjectAsset(
  state: PageState,
  prepared: { assetId: string; image: projectAssets.LocalImage },
): { state: PageState; diagnostics: Diagnostics[] } {
  const parsed = JSON.parse(state.document) as AuthorPackage;
  const merged = projectAssets.addProjectAsset(
    parsed, state.assetContents, prepared?.assetId ?? "", prepared?.image);
  if ("diagnostics" in merged) {
    return { state, diagnostics: merged.diagnostics.map((one) => ({
      where: one.where, message: one.message,
    })) };
  }
  const next = reload({
    ...state,
    assetContents: merged.contents,
    document: JSON.stringify(merged.document, null, 2),
  });
  return { state: next, diagnostics: [] };
}

/**
 * EC-NEXT-37-2：**从当前工程移除一张图**。
 *
 * 被 `style.imageAssetId` 引用时**拒绝**并给 elementId 诊断；失败保原 state。
 */
/**
 * EC-NEXT-37：**补齐缺内容的图片**。
 *
 * 成功只替换 `assetContents`（声明与 `document` 不变），失败**保原 state**。
 */
export function fillProjectAsset(
  state: PageState, assetId: string, image: projectAssets.LocalImage,
): { state: PageState; diagnostics: Diagnostics[] } {
  const parsed = JSON.parse(state.document) as AuthorPackage;
  const filled = projectAssets.fillProjectAssetContents(
    parsed, state.assetContents, assetId, image);
  if ("diagnostics" in filled) {
    return { state, diagnostics: filled.diagnostics.map((one) => ({
      where: one.where, message: one.message,
    })) };
  }
  return {
    state: { ...state, assetContents: filled.contents, diagnostics: [] },
    diagnostics: [],
  };
}

export function removeProjectAssetAction(
  state: PageState, assetId: string,
): { state: PageState; diagnostics: Diagnostics[] } {
  const parsed = JSON.parse(state.document) as AuthorPackage;
  const merged = projectAssets.removeProjectAsset(
    parsed, state.assetContents, assetId);
  if ("diagnostics" in merged) {
    return { state, diagnostics: merged.diagnostics.map((one) => ({
      where: one.where, message: one.message,
    })) };
  }
  const next = reload({
    ...state,
    assetContents: merged.contents,
    document: JSON.stringify(merged.document, null, 2),
  });
  return { state: next, diagnostics: [] };
}

/**
 * 当前配置里的阈值（供页面显示与验收断言）。
 *
 * **按当前选中的出口解析**，不按写死的节点 id 找——示例改了节点名之后，
 * 硬编码读 `"threshold"` 会一直返回 null，页面却显示"有效"。
 */
export function currentThreshold(state: PageState): number | null {
  if (!state.form) return null;
  const parsed = JSON.parse(state.document) as AuthorPackage;
  const node = graphOf(parsed, state.queryId).nodes?.find((item) => item.id === state.form?.thresholdNodeId);
  const value = node?.literal?.value;
  return typeof value === "number" ? value : null;
}

export const COMPARATORS = COMPARATOR_CHOICES;


/**
 * 只重排一个**已有**流程的 `states`（R47-02，纯状态适配）。
 *
 * 数据归属：成功只替换 `state.document`，`exitId`/条件 `form`/`diagnostics`
 * 与其他 PageState 字段原样保留；失败**原样返回原 state**。
 * 流程自己的诊断通过返回值单独给出，**不写进条件诊断**，也不代清条件错误。
 *
 * 边界：本片只许**重排**——增删、改名、改出现次数都拒绝。比较用**计数**，
 * 不能退化成 Set，否则重复状态次数被抹掉也看不出来。空项与空列表继续由
 * `checkFlowForm` 报字段诊断，这里不过滤空项、也不把下一项提升为入口。
 *
 * 函数不操作 DOM、网络、文件或运行状态。
 */
export function editFlowOrder(
  state: PageState,
  flowId: string,
  states: readonly string[],
): { state: PageState; diagnostics: FlowDiagnostic[] } {
  // 02a：解析文档
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch {
    return {
      state,
      diagnostics: [{ where: "document", message: "文档不是合法 JSON" }],
    };
  }
  const flows = (document.flows ?? []) as FlowDefinition[];
  const target = flows.find((item) => item?.id === flowId);
  if (!target) {
    return {
      state,
      diagnostics: [{ where: "flowId", message: `没有流程 ${flowId}` }],
    };
  }

  // 02a：用既有表单做检查；existing 排除自己，避免把编辑自身误报重名
  const form = readFlowForm(target);
  form.states = [...states];
  const others = flows
    .map((item) => item?.id)
    .filter((id): id is string => Boolean(id) && id !== flowId);
  const problems = checkFlowForm(form, others);
  if (problems.length > 0) {
    return { state, diagnostics: problems };
  }

  // 02b：只许重排——按**计数**比较元素与出现次数
  const normalized = applyFlowForm(form);
  const before = [...(target.states ?? [])];
  const after = normalized.states;
  const counts = (values: readonly string[]): Map<string, number> => {
    const map = new Map<string, number>();
    for (const value of values) map.set(value, (map.get(value) ?? 0) + 1);
    return map;
  };
  const beforeCounts = counts(before);
  const afterCounts = counts(after);
  if (before.length !== after.length
      || [...beforeCounts].some(
        ([value, times]) => afterCounts.get(value) !== times)
      || [...afterCounts].some(
        ([value, times]) => beforeCounts.get(value) !== times)) {
    return {
      state,
      diagnostics: [{
        where: "states",
        message: "排序只能重排既有状态：不能增删或改名"
          + `（原 ${JSON.stringify(before)} → 新 ${JSON.stringify(after)}）`,
      }],
    };
  }

  // 02c：只提交 `{states}`，保留该流程其他字段与其他各段
  const session = new AuthorSession(document);
  session.apply({ type: "updateFlow", id: flowId, patch: { states: after } });

  // 02d：成功只换 document
  return {
    state: { ...state, document: session.exportDocument() },
    diagnostics: [],
  };
}


/**
 * 只改**已有区域定义**的 `body.capacities.members`（R49-02，纯状态适配）。
 *
 * 数据归属：成功只替换 `state.document`，条件 `form`/`diagnostics`/`exitId`
 * 与其他 PageState 字段原样保留；失败**原样返回原 state**。
 * 本字段诊断与其他表单诊断分开，不写进条件诊断。
 *
 * 边界（本入口的限制，**不写进通用 session 或运行端**）：
 * - 只编辑**已存在**的 region 定义上**已存在**的 members 容量；
 *   缺字段不自动补，缺省/非法值也不改写成 0 或「不限」。
 * - 空串拒绝；0 必须保留；负数、小数、非数字、超出 JS 安全整数范围一律拒绝，
 *   **不截断、不四舍五入**——显示值与保存值必须一致。
 *
 * 函数不操作 DOM、网络、文件或运行状态。
 */
export function editRegionMemberCapacity(
  state: PageState,
  definitionId: string,
  text: string,
): { state: PageState; diagnostics: Array<{ where: string; message: string }> } {
  // 02a：解析文档
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch {
    return {
      state,
      diagnostics: [{ where: "document", message: "文档不是合法 JSON" }],
    };
  }

  // 02a：定位已有 region 定义
  const definitions = (document.definitions ?? []) as Definition[];
  const target = definitions.find((one) => one?.id === definitionId);
  if (!target) {
    return {
      state,
      diagnostics: [{ where: "definitionId", message: `没有定义 ${definitionId}` }],
    };
  }
  if (target.kind !== "region") {
    return {
      state,
      diagnostics: [{
        where: "definitionId",
        message: `定义 ${definitionId} 不是 region（kind=${target.kind}）`,
      }],
    };
  }

  // 02a：该字段必须已存在且原值合法——不补默认、不修非法值
  const body = (target.body ?? {}) as Record<string, unknown>;
  const capacities = (body.capacities ?? {}) as Record<string, unknown>;
  const original = capacities.members;
  if (!Number.isSafeInteger(original) || (original as number) < 0) {
    return {
      state,
      diagnostics: [{
        where: "body.capacities.members",
        message: `定义 ${definitionId} 没有合法的 members 容量，本入口不自动补`,
      }],
    };
  }

  // 02b：输入解析——只接受非负安全整数
  const trimmed = text.trim();
  if (!trimmed) {
    return {
      state,
      diagnostics: [{ where: "members", message: "members 容量不能为空" }],
    };
  }
  // R49-02b 的契约只有三步：去空白 → Number → 非负安全整数。
  // **不要求原始拼写逐字保留**（QA-EC07-01 的返修点）：
  // `03`/`+3`/`3.0` 都是数值等价的 3，`1e3` 是 1000，都应接受并保存成规范数字。
  // 之前我额外加了「字符串往返相等」分支，把等价写法误拒——那是多出来的限制，已删。
  // 页面显示由「读取实际保存的 JSON」保证，不靠限制输入字形。
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed) || !Number.isSafeInteger(parsed) || parsed < 0) {
    return {
      state,
      diagnostics: [{
        where: "members",
        message: `members 容量必须是非负整数：${trimmed}`,
      }],
    };
  }

  // 02c：只覆盖 members，保留 body 其他属性与其他容量键
  const nextBody = {
    ...body,
    capacities: { ...capacities, members: parsed },
  };
  const session = new AuthorSession(document);
  session.apply({
    type: "updateDefinition",
    id: definitionId,
    patch: { body: nextBody },
  });

  // 02d：成功只换 document
  return { state: { ...state, document: session.exportDocument() }, diagnostics: [] };
}


/**
 * EC-NEXT-39-3：**应用物料牌面配置**。
 *
 * - 定义必须**唯一存在且 `kind === "material"`**；
 * - 成功以 `{...oldBody, appearance: candidate}` 经 `AuthorSession.updateDefinition` 写回——
 *   **先保留旧 body，再替换这一个成员**（`updateDefinition` 只浅合并 Definition）；
 * - **保 `assetContents`、其他定义、`fields`、流程与查询等**；
 * - 失败**返回原 state** 与定位诊断（不落半成品）。
 * - **不以旧草稿整份覆盖当前 document**：候选只来自 `buildMaterialAppearance`。
 */
export function applyMaterialAppearance(
  state: PageState, definitionId: string,
  draft: materialAppearanceForm.MaterialAppearanceDraft,
): { state: PageState; diagnostics: Diagnostics[] } {
  const id = String(definitionId ?? "").trim();
  if (id === "") {
    return { state, diagnostics: [{ where: "definitionId", message: "请先选择一个物料定义" }] };
  }
  if (draft.definitionId !== id) {
    return {
      state,
      diagnostics: [{
        where: "definitionId",
        message: `草稿属于定义 ${draft.definitionId || "（空）"}，与要应用的定义 ${id} 不一致`,
      }],
    };
  }

  let parsed: Record<string, unknown> | null = null;
  try { parsed = JSON.parse(state.document) as Record<string, unknown>; }
  catch { parsed = null; }
  if (!parsed) {
    return { state, diagnostics: [{ where: "document", message: "当前工程无法解析" }] };
  }

  // APPEARANCE03：**正式 definitions 是数组，同 id 必须恰好 1 个**。
  // 原来用 first-match，而 session.updateDefinition 会改**所有同 id 项**——
  // 于是"应用第一个草稿"会把两个同 id 定义都改成第一个 body。
  const definitions = parsed.definitions;
  if (Array.isArray(definitions)) {
    const sameId = definitions.filter(
      (one) => one && typeof one === "object" && !Array.isArray(one)
        && String((one as Record<string, unknown>).id ?? "") === id);
    if (sameId.length === 0) {
      return { state, diagnostics: [{ where: `definitions[${id}]`,
        message: `找不到定义：${id}` }] };
    }
    if (sameId.length > 1) {
      return { state, diagnostics: [{ where: `definitions[${id}].id`,
        message: `定义 id 重复 ${sameId.length} 处，无法确定要改哪一个；请先修正为唯一 id` }] };
    }
  }
  let definition: Record<string, unknown> | null = null;
  if (definitions && typeof definitions === "object" && !Array.isArray(definitions)) {
    const bag = definitions as Record<string, unknown>;
    const direct = bag[id];
    if (direct && typeof direct === "object" && !Array.isArray(direct)) {
      definition = direct as Record<string, unknown>;
    } else {
      for (const value of Object.values(bag)) {
        if (value && typeof value === "object" && !Array.isArray(value)
            && String((value as Record<string, unknown>).id ?? "") === id) {
          definition = value as Record<string, unknown>;
          break;
        }
      }
    }
  } else if (Array.isArray(definitions)) {
    for (const value of definitions) {
      if (value && typeof value === "object" && !Array.isArray(value)
          && String((value as Record<string, unknown>).id ?? "") === id) {
        definition = value as Record<string, unknown>;
        break;
      }
    }
  }

  if (!definition) {
    return {
      state,
      diagnostics: [{ where: `definitions[${id}]`, message: `找不到定义：${id}` }],
    };
  }
  if (String(definition.kind ?? "") !== "material") {
    return {
      state,
      diagnostics: [{
        where: `definitions[${id}].kind`,
        message: `只有物料定义能配置牌面，当前 kind=${String(definition.kind ?? "") || "（空）"}`,
      }],
    };
  }

  // R122-1.2：**先走统一校验入口**（与 readiness、build 同一个函数）
  const assetsForCheck = (() => {
    const value = (parsed as Record<string, unknown>).assets;
    return Array.isArray(value) ? (value as unknown[]) : [];
  })();
  const built = materialAppearanceForm.buildMaterialAppearance(draft, assetsForCheck);
  if ("diagnostics" in built) {
    return {
      state,
      diagnostics: built.diagnostics.map((one) => ({ where: one.where, message: one.message })),
    };
  }
  // R122-2.4：`candidate === null` 表示**无操作**（缺省且未编辑）——保原 state
  if (built.candidate === null) {
    return { state, diagnostics: [] };
  }

  // **先保留旧 body，再替换 appearance 这一个成员**
  const oldBody = (definition.body && typeof definition.body === "object"
    && !Array.isArray(definition.body))
    ? (definition.body as Record<string, unknown>) : {};
  const nextBody = { ...oldBody, appearance: built.candidate };

  const session = new AuthorSession(parsed as unknown as AuthorPackage);
  session.apply({
    type: "updateDefinition",
    id,
    patch: { body: nextBody },
  });
  const nextDocument = session.exportDocument();

  // R127：**应用后**校验布局引用仍能解析。
  //
  // 为什么必须在**这里**拦：`removeMaterialForm`/`removeMaterialFace` 只在**草稿层**拒绝
  // 删被引用的目标（39 删除接口），而**结构重建**直接把 `forms` 清空、根本不经过它们——
  // 若不在此处校验，应用后布局元素的 `binding.appearance` 会**静默指向不存在的目标**。
  // R129：**只校验本定义影响的引用**。
  //
  // 原来把**整份 presentation** 交给校验，于是"另一物料有坏引用"会挡住"本物料合法改字"——
  // 那是过宽误挡：作者改 matA 却被 matB 的历史错误拦下，连修都修不了。
  // 现在从**应用后的文档**里筛出 `binding.appearance.definitionRef.id` 精确等于本 id 的元素，
  // 其余 presentation 成员照旧保留（只有 elements 被筛），仍用**同一个**校验器。
  // 显示条件与物料牌面编辑无关，校验副本里去掉它以免引入同一类过宽误挡；
  // 实际 document 里的显示条件不动。
  const brokenRefs = presentationForm.validatePresentationReferences(
    (() => {
      try {
        const parsedNext = JSON.parse(nextDocument) as Record<string, unknown>;
        const presentation = parsedNext?.presentation;
        if (!presentation || typeof presentation !== "object"
            || Array.isArray(presentation)) {
          return undefined;
        }
        const holder = presentation as Record<string, unknown>;
        const affected = (Array.isArray(holder.elements) ? holder.elements : [])
          .filter((raw) => {
            if (!raw || typeof raw !== "object" || Array.isArray(raw)) return false;
            const binding = (raw as Record<string, unknown>).binding;
            if (!binding || typeof binding !== "object" || Array.isArray(binding)) {
              return false;
            }
            const appearance = (binding as Record<string, unknown>).appearance;
            if (!appearance || typeof appearance !== "object"
                || Array.isArray(appearance)) return false;
            const ref = (appearance as Record<string, unknown>).definitionRef;
            if (!ref || typeof ref !== "object" || Array.isArray(ref)) return false;
            return (ref as Record<string, unknown>).id === id;
          });
        // 只校**引用**（`validatePresentationReferences`），所以校验副本无需再去
        // `actorVisibility`——那条判断已收进函数拆分本身。
        return { ...holder, elements: affected };
      } catch { return undefined; }
    })(),
    nextDocument,
  );
  if (brokenRefs.length > 0) {
    const first = brokenRefs[0]!;
    return { state, diagnostics: [{
      where: first.where,
      message: `应用后会破坏布局的牌面引用：${first.message}`
        + "（请先在布局里解除这些引用，或保留被引用的形态/牌面）",
    }] };
  }

  // 成功只换 document
  return { state: { ...state, document: nextDocument }, diagnostics: [] };
}

/**
 * 输入收集声明的表单形状（页面 → `flow.inputRounds` 的中间表示）。
 *
 * 与 `InputRoundDeclaration` 的区别：表单里参与者是一段**原始文本**（便于局部草稿），
 * 提交时才按逗号切分成数组。这样用户打了一半「p1, p2,」不会立刻报错。
 */
/**
 * 组合表达式草稿的应用（EC-NEXT-01 N02）。
 *
 * **唯一应用配置是 `state.document`**：本函数成功时**只替换 `document`**，
 * 条件表单 `form`/诊断/`exitId` 与其他 PageState 字段按原有归属处理。
 *
 * 三条约束（PLAN N02）：
 * 1. **只改选定查询**：未知 `queryId` 返回诊断，**不默认创建、不落到 q1 或别的查询**。
 * 2. **不覆盖未应用的旧阈值编辑**：同一查询的旧阈值草稿与本草稿会写同一图，
 *    若 `state.form` 有未应用编辑则拒绝并提示先应用或放弃（反向由页面提示）。
 * 3. **SP 不可用不等于禁用运行**：应用后从新图重读所选出口的阈值快捷表单；
 *    组合出口不支持旧快捷时置 `form = null` 并给 `notice`，编译/运行仍可用。
 *
 * 调用方（N03）必须在 `validateOnServer` 通过之后才调用本函数；
 * Python 编译仍是最终检查。
 *
 * 函数不改 DOM、不发网络；`graph` 按值深拷贝写入，避免草稿与文档共享引用。
 */
export function applyExpressionDraft(
  state: PageState,
  queryId: string,
  graph: ExpressionGraph,
  // **PLAN 316 第 1 条 / PATTERN-GRAPH**：`collection` 取 `queries` 或 `patterns`，
  // 定位**显式集合**与图 ID。省略仍是普通查询。
  collection: GraphCollection = "queries",
): { state: PageState; diagnostics: InputRoundDiagnostic[] } {
  const problems: InputRoundDiagnostic[] = [];
  const label = collection === "patterns" ? "牌型" : "查询";
  const target = queryId.trim();
  if (!target) {
    problems.push({ where: "queryId",
                    message: `必须显式指定要应用的${label} id` });
    return { state, diagnostics: problems };
  }

  let parsed: AuthorPackage;
  try {
    parsed = JSON.parse(state.document) as AuthorPackage;
  } catch {
    problems.push({ where: "document", message: "文档不是合法 JSON" });
    return { state, diagnostics: problems };
  }

  const bag = parsed as unknown as {
    queries?: unknown; patterns?: unknown };
  const source = collection === "patterns" ? bag.patterns : bag.queries;
  const queries = Array.isArray(source) ? source : [];
  const index = queries.findIndex(
    (item) => typeof item === "object" && item !== null
      && (item as { id?: unknown }).id === target,
  );
  if (index < 0) {
    // 不默认创建，也不落到别的图
    problems.push({ where: "queryId", message: `未找到${label} ${target}` });
    return { state, diagnostics: problems };
  }

  // **不做「未应用阈值编辑」的拦截**：那需要页面的 `conditionDirty`，
  // 而本函数只拿到 `(state, queryId, graph)`，`state.form` 有值也不等于有改动
  // （刚 `selectExit` 就会填一份干净的 form）。该提示属 N03 页面职责。
  // 这里只保证：成功时**只替换选定查询的表达式**，其余字段原样。

  const nextGraph = JSON.parse(JSON.stringify(graph)) as ExpressionGraph;
  const nextQueries = queries.map((item, i) =>
    (i === index ? { ...(item as object), expression: nextGraph } : item));
  // **只写回选定的那个集合**，另一个集合原样保留。
  const nextDocument = JSON.stringify(
    collection === "patterns"
      ? { ...parsed, patterns: nextQueries }
      : { ...parsed, queries: nextQueries });

  // 应用后重读所选出口的阈值快捷表单；组合出口不支持旧快捷时置 null 并说明，
  // 但**不因此禁用编译/运行**。
  let nextForm = state.form;
  let nextNotice = state.notice;
  // **牌型图没有页面出口选择** —— 阈值快捷表单那套只对普通查询执行，
  // 否则会把"查询的界面行为"套到牌型上（`state.exitId` 对它没有意义）。
  if (collection === "queries" && state.exitId !== null) {
    // 从**新图**重读旧阈值快捷表单；组合出口读不出时置 null 并说明，
    // **不因此禁用编译/运行**。
    const reread = readThresholdForm(nextGraph, state.exitId);
    if (reread === null) {
      nextForm = null;
      nextNotice = "当前出口由组合条件驱动，旧的阈值快捷表单不可用；编译与试玩仍可使用。";
    } else {
      nextForm = reread;
      nextNotice = null;
    }
  }

  return {
    state: {
      ...state,
      document: nextDocument,
      collection,
      form: nextForm,
      notice: nextNotice,
      diagnostics: state.diagnostics,
    },
    diagnostics: [],
  };
}


export interface InputRoundForm {
  id: string;
  stateId: string;
  /** 参与者原始文本，逗号/空白分隔；`applyInputRound` 负责切分。 */
  participants: string;
  /** 是否在收齐时锁定；本片恒为 true（`mode` 只有 `all`）。 */
  mode?: "all";
  /**
   * **89**：选牌配置（可选）。留空 = 这一轮不是选牌轮，保持既有行为。
   *
   * 形状按 B 的 `input-round-card-choice-v1`：
   * `{inputField, regionByPlayer: {玩家: 区域}}`。
   */
  /**
   * **三态**（PLAN / QA-EC88-ROUND01）：
   * - **省略** → 沿用当前声明里已有的（普通编辑）；
   * - **对象** → 用这个新值更新；
   * - **`null`** → **明确删除**（作者主动关掉取牌区）。
   */
  cardChoice?: {
    inputField: string;
    regionByPlayer: Record<string, string>;
  } | null;
}

/** 输入区自己的诊断，不写进条件诊断。 */
export interface InputRoundDiagnostic {
  where: string;
  message: string;
}

const INPUT_ROUND_MODE = "all" as const;

function parseParticipants(raw: string): string[] {
  return raw
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
}

/**
 * 读某流程某条输入声明（S5a 纯函数）。
 *
 * **只读**：不改 state、不建 session。找不到文档/流程/声明时返回 `null`，
 * 由调用方决定怎么提示——不在这里编造空表单。
 */
export function readInputRound(
  document: string,
  flowId: string,
  id: string,
): InputRoundForm | null {
  let parsed: AuthorPackage;
  try {
    parsed = JSON.parse(document) as AuthorPackage;
  } catch {
    return null;
  }
  const flow = (parsed.flows ?? []).find((item) => item?.id === flowId);
  if (!flow) return null;
  const rounds = (flow as { inputRounds?: unknown }).inputRounds;
  if (!Array.isArray(rounds)) return null;
  const target = rounds.find(
    (item): item is Record<string, unknown> =>
      typeof item === "object" && item !== null && (item as { id?: unknown }).id === id,
  );
  if (!target) return null;
  const refs = target.participantRefs;
  // **89**：把已配好的 `cardChoice` 一起读出来（表单要回填）。
  // 形状不合法时**不猜**：原样给回，由作者在界面上看到并改。
  const rawChoice = target.cardChoice;
  let cardChoice: { inputField: string; regionByPlayer: Record<string, string> }
    | undefined;
  if (rawChoice !== null && typeof rawChoice === "object"
      && !Array.isArray(rawChoice)) {
    const block = rawChoice as {
      inputField?: unknown; regionByPlayer?: unknown;
    };
    const byPlayer: Record<string, string> = {};
    if (block.regionByPlayer !== null && typeof block.regionByPlayer === "object"
        && !Array.isArray(block.regionByPlayer)) {
      for (const [player, region] of Object.entries(
        block.regionByPlayer as Record<string, unknown>)) {
        byPlayer[String(player)] = String(region ?? "");
      }
    }
    cardChoice = {
      inputField: String(block.inputField ?? ""),
      regionByPlayer: byPlayer,
    };
  }
  return {
    id: String(target.id ?? ""),
    stateId: String(target.stateId ?? ""),
    participants: Array.isArray(refs) ? refs.map(String).join(", ") : "",
    mode: INPUT_ROUND_MODE,
    // 三态的落点（C296）：**只有对象才带这个键**。
    // `null` 不能写成 `cardChoice: null` —— 那是"值为 null 的键"，与"缺省"
    // 不等价，下载重开能看出差别。`setInputRound` 是整轮替换，所以
    // "不带这个键"本身就是删除，落盘即字段缺省。
    ...(cardChoice !== undefined && cardChoice !== null
      ? { cardChoice } : {}),
  };
}

/**
 * 应用一条输入声明（S5a 纯函数）。
 *
 * 数据归属：成功**只替换** `state.document`；条件 `form`/`diagnostics`/`exitId`
 * 与其他 PageState 字段原样保留；失败**原样返回原 state**（草稿由调用方留在本区）。
 *
 * 会话契约：`session.apply` 仍返回 AuthorPackage 或抛 Error——这里捕获它转成诊断，
 * 不让异常冒到页面。
 *
 * 业务引用校验（参与者是不是已定义 player、stateId 是否在 states 里）**沿 Python**：
 * 页面只做形状与必填，不复制规则判定。
 *
 * 函数不操作 DOM、网络、文件或运行状态。
 */
export function applyInputRound(
  state: PageState,
  flowId: string,
  form: InputRoundForm,
): { state: PageState; diagnostics: InputRoundDiagnostic[] } {
  // ① 形状与必填：页面这一层能判的都判，判不了的交 Python
  const id = form.id.trim();
  const stateId = form.stateId.trim();
  const refs = parseParticipants(form.participants);
  const problems: InputRoundDiagnostic[] = [];
  if (!id) problems.push({ where: "id", message: "声明 id 不能为空" });
  if (!stateId) problems.push({ where: "stateId", message: "必须选择状态" });
  if (refs.length === 0) {
    problems.push({ where: "participants", message: "参与者不能为空" });
  }
  const duplicated = refs.filter(
    (value, index) => refs.indexOf(value) !== index);
  if (duplicated.length > 0) {
    problems.push({
      where: "participants",
      message: `参与者重复：${[...new Set(duplicated)].join(", ")}`,
    });
  }
  if (problems.length > 0) return { state, diagnostics: problems };

  // ② 解析文档（解析失败也不改 state）
  let document: AuthorPackage;
  try {
    document = JSON.parse(state.document) as AuthorPackage;
  } catch {
    return {
      state,
      diagnostics: [{ where: "document", message: "文档不是合法 JSON" }],
    };
  }
  const flows = (document.flows ?? []) as FlowDefinition[];
  if (!flows.some((item) => item?.id === flowId)) {
    return {
      state,
      diagnostics: [{ where: "flowId", message: `没有流程 ${flowId}` }],
    };
  }

  // ②b **选牌配置**（89）：给了就要形状对，且映射键**恰等**参与者。
  //
  // 三条都要判，因为它们是"作者能看错的"：
  // - 字段名空 → 写了也读不到；
  // - 映射键多一个少一个 → 有人选不了牌，或有人拿到别人的区；
  // - 区域指向不存在的定义 → 那是笔误，不是"以后再加"。
  // **三态**：`undefined` = 省略（保留）、`null` = 明确删除、对象 = 更新。
  //
  // **先**单独处理 `null`：在读取 `inputField` 之前，否则 `null.inputField`
  // 会抛 TypeError（C294 报的那条）。
  let cardChoice: { inputField: string; regionByPlayer: Record<string, string> }
    | null | undefined;
  if (form.cardChoice === null) {
    cardChoice = null;                      // 明确删除，不再读它的字段
  } else if (form.cardChoice !== undefined) {
    const field = String(form.cardChoice.inputField ?? "").trim();
    if (field === "") {
      problems.push({ where: "cardChoice.inputField",
                      message: "选牌要指定输入字段（通常是 cardId）" });
    }
    const byPlayer: Record<string, string> = {};
    for (const player of refs) {
      const region = String(
        (form.cardChoice.regionByPlayer ?? {})[player] ?? "").trim();
      if (region === "") {
        problems.push({ where: `cardChoice.${player}`,
                        message: `参与者 ${player} 还没有选取牌区` });
        continue;
      }
      if (!document.definitions?.some(
        (one) => one?.kind === "region" && one?.id === region)) {
        problems.push({ where: `cardChoice.${player}`,
                        message: `没有区域 ${region}（参与者 ${player}）` });
        continue;
      }
      byPlayer[player] = region;
    }
    const extra = Object.keys(form.cardChoice.regionByPlayer ?? {})
      .filter((one) => !refs.includes(one));
    if (extra.length > 0) {
      problems.push({
        where: "cardChoice",
        message: `映射里有多余的参与者：${extra.join(", ")}`
          + `（本轮参与者只有 ${refs.join(", ")}）`,
      });
    }
    if (problems.length === 0) {
      cardChoice = { inputField: field, regionByPlayer: byPlayer };
    }
    if (problems.length > 0) return { state, diagnostics: problems };
  }

  // ②c **QA-EC88-ROUND01**：表单**没给** `cardChoice` 时，沿用同 id 那一轮**已有**的。
  //
  // `setInputRound` 是**整轮替换**：不带上已有的配置就等于把它删掉，
  // 而作者只是改了个参与者 —— 文档静默变化、没有任何诊断。
  // 只想改 id/stateId/participants 的普通用法必须**保住**取牌区。
  if (cardChoice === undefined) {
    const sameRound = ((document.flows ?? []) as FlowDefinition[])
      .filter((one) => one?.id === flowId)
      .flatMap((one) => (one as unknown as {
        inputRounds?: Array<Record<string, unknown>>;
      }).inputRounds ?? [])
      .find((one) => String(one?.id ?? "") === id);
    const existing = sameRound?.cardChoice;
    // **沿用不等于照抄**：保留的映射键要按**新的** `participantRefs` 核一遍。
    // 否则"改了参与者"会留下**多余玩家**的键（C294 报的第三条）——
    // 那种文档能存下来，但运行期会给多余玩家找牌。
    if (existing !== undefined && existing !== null
        && typeof existing === "object" && !Array.isArray(existing)) {
      const kept = existing as {
        inputField?: unknown; regionByPlayer?: unknown;
      };
      const keptField = String(kept.inputField ?? "");
      const keptByPlayer = (kept.regionByPlayer !== null
        && typeof kept.regionByPlayer === "object"
        && !Array.isArray(kept.regionByPlayer))
        ? kept.regionByPlayer as Record<string, unknown> : {};
      const survivors: Record<string, string> = {};
      for (const player of refs) {
        if (Object.prototype.hasOwnProperty.call(keptByPlayer, player)) {
          survivors[player] = String(keptByPlayer[player] ?? "");
        }
      }
      const dropped = Object.keys(keptByPlayer).filter(
        (one) => !refs.includes(one));
      const missing = refs.filter(
        (one) => !Object.prototype.hasOwnProperty.call(keptByPlayer, one));
      if (dropped.length > 0 || missing.length > 0) {
        // 参与者变了、映射跟不上：**明确报诊断**，不悄悄改文档。
        return {
          state,
          diagnostics: [{
            where: "cardChoice",
            message: "参与者改了，但已存的取牌区映射对不上："
              + (dropped.length > 0 ? `多出 ${dropped.join("、")}；` : "")
              + (missing.length > 0 ? `缺少 ${missing.join("、")}；` : "")
              + "请重新给每位参与者选取牌区，或明确关闭取牌区。",
          }],
        };
      }
      cardChoice = { inputField: keptField, regionByPlayer: survivors };
    }
  }

  // ③ 交给 session：未知流程会抛错，这里转成诊断而不是让异常冒出去
  const declaration = {
    id,
    stateId,
    mode: INPUT_ROUND_MODE,
    participantRefs: refs,
    // **C296**：只有**对象**才带这个键。
    //
    // `null` 不能写成 `cardChoice: null` —— 那是"值为 null 的键"，与"字段缺省"
    // 不等价，下载重开后能逐字段看出差别。`setInputRound` 是按 id **整轮替换**，
    // 所以"不带这个键"本身就是删除，落盘即缺省。
    ...(cardChoice !== undefined && cardChoice !== null
      ? { cardChoice } : {}),
  };
  let exported: string;
  try {
    const session = new AuthorSession(document);
    session.apply({ type: "setInputRound", flowId, declaration });
    exported = session.exportDocument();
  } catch (error) {
    return {
      state,
      diagnostics: [{
        where: "flowId",
        message: error instanceof Error ? error.message : String(error),
      }],
    };
  }

  // ④ 成功只换 document
  return { state: { ...state, document: exported }, diagnostics: [] };
}

/**
 * 43-1：物料定义改名的**薄封装**（页面层入口）。
 *
 * 只做"作者输入 → 会话 patch"这一步；**引用维护完全由既有
 * `session.ts` 的 `renameDefinition` patch 完成**（40-4 已验通过），
 * 这里**不重写、也不复制**那套改写逻辑。注意它是**会话 patch 类型**，
 * 不是 `AuthorSession` 上的某个方法。
 *
 * 与 `definitionForm.renameDefinitionFromForm` 的分工：
 * 那个是纯文档级工具（自己校验、自己导出）；这个接**页面状态**——
 * 成功时**只替换 `document`**，`assetContents`、`queryId`、`exitId`、`form` 等其他
 * `PageState` 字段**原样保留**；失败**返回原 state**。
 */
export function renameMaterialDefinition(
  state: PageState,
  definitionId: string,
  newId: string,
): { state: PageState; diagnostics: Diagnostics[] } {
  // R134：**旧身份按原字符串精确匹配，不许 trim**（同 definitionForm 的修正）
  const fromId = String(definitionId ?? "");
  if (fromId === "") {
    return { state, diagnostics: [{ where: "definitionId", message: "要改名的定义不能为空" }] };
  }
  let parsed: Record<string, unknown>;
  try {
    parsed = JSON.parse(String(state.document ?? "")) as Record<string, unknown>;
  } catch (error) {
    return { state, diagnostics: [{ where: "document",
      message: `当前文档不是合法 JSON：${(error as Error).message}` }] };
  }
  const defs = Array.isArray(parsed.definitions) ? parsed.definitions : [];
  const hits = defs.filter((raw) => {
    const one = (raw && typeof raw === "object" && !Array.isArray(raw))
      ? raw as Record<string, unknown> : {};
    return String(one.id ?? "") === fromId;
  });
  if (hits.length === 0) {
    return { state, diagnostics: [{ where: "definitionId",
      message: `文档里没有定义 ${fromId}，无法改名（新建请用创建入口）` }] };
  }
  if (hits.length > 1) {
    return { state, diagnostics: [{ where: "definitionId",
      message: `定义 id 重复 ${hits.length} 处，无法确定改哪一个：${fromId}` }] };
  }
  const kind = String((hits[0] as Record<string, unknown>).kind ?? "");
  if (kind !== "material") {
    return { state, diagnostics: [{ where: "definitionId",
      message: `本入口只改物料定义，${fromId} 的 kind 是 ${kind || "（空）"}` }] };
  }

  const trimmedNew = String(newId ?? "").trim();
  // **同 id → 返回原 state**（无操作，不是错误）
  if (trimmedNew === fromId) return { state, diagnostics: [] };

  // **复用创建入口的标识与冲突检查**（不新增正则、不改导入值）
  const checked = definitionForm.addDefinitionFromForm(
    parsed as unknown as AuthorPackage,
    { id: trimmedNew, kind: "material" },
  );
  if (checked.diagnostics.length > 0 || !checked.definition) {
    // 创建入口的诊断**原样透出**（它已经覆盖了"空 id/写法非法/同 id 冲突"）
    return { state, diagnostics: checked.diagnostics.map((one) => ({
      where: one.where === "id" ? "newId" : one.where, message: one.message })) };
  }
  const validatedId = String(
    (checked.definition as unknown as Record<string, unknown>).id ?? "");

  try {
    const session = new AuthorSession(parsed as unknown as AuthorPackage);
    session.apply({ type: "renameDefinition", id: fromId, newId: validatedId });
    // **只替换 document**，其他 PageState 字段（含 assetContents）原样保留
    return {
      state: { ...state, document: String(session.exportDocument()) },
      diagnostics: [],
    };
  } catch (error) {
    // **捕获错误返原 state 和定位**
    return { state, diagnostics: [{ where: "newId",
      message: `改名被会话拒绝：${(error as Error).message}` }] };
  }
}
