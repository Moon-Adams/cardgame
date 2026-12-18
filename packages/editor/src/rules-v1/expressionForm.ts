/**
 * EC-NEXT-01 N01 · 可编辑表达式草稿与局部操作（编辑器侧）。
 *
 * 只做 PLAN 要求的「小型节点列表/表单」：作者用控件在当前查询上
 * 创建有类型常量、比较/逻辑工具节点，选节点引用、调整逻辑输入顺序、
 * 把结果接到**已有出口**。**不做拖拽画布，也不做通用语言框架。**
 *
 * 三条硬约定（PLAN 写明）：
 * 1. **唯一应用配置是 `PageState.document`**；本模块产出的 `ExpressionDraft`
 *    是**未应用草稿**，不持有运行态、不持有玩家提交值、不能成为第二份运行配置。
 * 2. **只改用户选中的节点**；未知/未支持结构、`basis`、其他查询/定义/调用/流程/
 *    输入声明**原样保留**。不新增查询、流程状态或出口。
 *
 * **EC-NEXT-13 13-1 起补充：**本模块新增 `addExit` 草稿动作——在**同一判定图内**追加一条
 * 出口分支。它**不新增查询、不新增状态**，也不改写已有出口；新增出口先是草稿，仍走
 * `applyExpressionDraft` 与 `AuthorSession.setExpression` 应用。上面「不新增出口」是 01—12 的
 * 历史范围，保留原样。
 * 3. **类型与图有效性不在这里判定**——复用服务端 `validateExpressionGraph`
 *    与 Python 编译。本模块只做 UI 需要的形状/身份反馈（如「该节点还被谁引用」）。
 */

// `import type` 在转译时整句删除，不会把 `expression.ts` 的 `node:fs` 带进浏览器。
import type {
  ArgRef,
  ExprNode,
  ExpressionGraph,
  FlowExit,
  TypedValue,
  ValueTypeDecl,
} from "@cardgame/project-model/rules-v1";

/** 表单诊断（与 `conditionForm.FormDiagnostic` 同形，便于页面统一呈现）。 */
export interface DraftDiagnostic {
  where: string;
  message: string;
}

/**
 * 本片允许创建/编辑的常量类型。
 *
 * EC-NEXT-25 25-1 加 `text`：**原样保存**（空串与首尾空白都合法），
 * 不把其他类型强转成文本。bool / 安全整数口径保持。
 */
export type EditableConstantType = "bool" | "integer" | "text";

/**
 * R157-54①：**本入口支持编辑的读取依据**判断（唯一判定）。
 *
 * 机器 enum 里还有 `history` / `plan_state` —— 本片**只编辑这两个**已核的值，
 * 其他值**原样展示**、不自动改成默认值。所有"依据是否可编辑"的地方
 * （`buildRead` 的创建检查、`setReadSource` 的依据检查、页面按钮启用判定）
 * 都调这一个函数，避免多处各写一份而漏掉新依据。
 */
export type EditableReadBasis = "committed_state" | "locked_input";

export function isEditableReadBasis(value: unknown): value is EditableReadBasis {
  return value === "committed_state" || value === "locked_input";
}

/**
 * EC-NEXT-26 26-1：**本入口支持改源的读取类型**判断。
 *
 * 这是"类型是否可编辑"的**唯一判定**——`setReadSource` 用它校验，
 * 页面用它控制 `#exprSetReadSource` 的可用性，避免两处各写一份而漏掉新类型
 * （QA-EC08-READ08/READ02 就是页面守卫漏了 bool/text）。
 *
 * 只回答"这个类型声明受不受支持"；节点是否存在、是否 read、依据是否
 * `committed_state` 仍由各自位置判断，**不在这里放宽**。
 */
/**
 * 集合读取**允许的元素类型**（页面与本文件共用的唯一清单）。
 *
 * PLAN-EC81-REF01（B 派发）：成员引用要用 `{type:"bounded_set", itemType:"ref"}`。
 * 机器类型 `ref` 早已在 `value.schema.json` 里独立存在，
 * **本次只是把作者入口接到它，不发布新 schema**。
 */
export const READ_ITEM_TYPES: readonly string[] =
  ["integer", "bool", "text", "ref"] as const;

export function isEditableReadType(decl: unknown): boolean {
  if (!decl || typeof decl !== "object") return false;
  const type = String((decl as { type?: unknown }).type ?? "");
  if (type === "integer" || type === "bool" || type === "text") return true;
  if (type === "bounded_set") {
    // 27-1 / 28-2 / EC81-REF01：整数、布尔、文本、**引用**集合都受支持
    const itemType = String((decl as { itemType?: unknown }).itemType ?? "");
    return READ_ITEM_TYPES.includes(itemType);
  }
  return false;
}

/** 未应用草稿：图 + 定位 + 基准文档标识。 */
export interface ExpressionDraft {
  /** 被编辑的查询 id——**必须显式**，不按「第一个查询」猜。 */
  queryId: string;
  /** 草稿图（深拷贝自当前 document 的该查询）。 */
  graph: ExpressionGraph;
  /** 生成草稿时的 document 文本标识，用于发现「文档已变、草稿过期」。 */
  baseDocument: string;
}

/** 草稿编辑动作（判别联合，全部为局部操作）。 */
/**
 * **89**：读取来源的**两种合法形状**。
 *
 * - `string`：对象/实例 id（旧义，全部既有路径不变）；
 * - `{selectedCardOf, inputField}`：读「某玩家在输入轮里选的牌」的某字段
 *   （只在 `graph.basis = "locked_input"` 下允许，见绑定文档第 1 条）。
 *
 * 公开命令（`addRead` / `addIntegerRead` / `setReadSource`）都用这一个类型 ——
 * 页面传对象时**类型层就通过**，不需要 `as any`。
 */
export type ReadSource =
  | string
  | { selectedCardOf: string; inputField: string };

export type DraftEdit =
  | { kind: "addConstant"; nodeId: string; valueType: EditableConstantType;
      value: boolean | number }
  /** R72-01③：显式**空布尔集合**常量（`bounded_set` + `itemType:"bool"` + `value:[]`）。 */
  | { kind: "addEmptyBooleanSet"; nodeId: string }
  /**
   * EC-NEXT-05 05-1：显式**整数集合**常量。
   *
   * `type={type:"bounded_set",itemType:"integer"}`、
   * `literal={type:"bounded_set",value:[...]}`；**保留顺序与重复项**。
   */
  | { kind: "addIntegerCollection"; nodeId: string; values: number[] }
  /** 改写已有整数集合常量的值（不动其他字段）。 */
  | { kind: "setIntegerCollectionValue"; nodeId: string; values: number[] }
  /**
   * 28-2：**文本集合常量**。与 `addIntegerCollection` 同一局部模式，
   * 元素必须是原生字符串（不做 `String()` 强转）。
   */
  | { kind: "addTextCollection"; nodeId: string; values: string[] }
  | { kind: "setTextCollectionValues"; nodeId: string; values: string[] }
  /**
   * 32-1：**布尔集合常量**。与文本集合同一局部模式；
   * 元素必须是原生布尔（0/1 与字符串都不接受）。
   */
  | { kind: "addBooleanCollection"; nodeId: string; values: boolean[] }
  | { kind: "setBooleanCollectionValues"; nodeId: string; values: boolean[] }
  /**
   * EC-NEXT-06 06-1：整数聚合节点（`count`/`min`/`max`），**输出 integer**。
   *
   * `tool` 只接受目录里 `implemented` 且 `result=integer` 的三个；
   * 节点 `type` 由本动作**自己**写成 `integer`，调用方**不能传 resultType 绕过类型**。
   */
  | { kind: "addIntegerAggregate"; nodeId: string; tool: string; args: ArgRef[] }
  | { kind: "addTool"; nodeId: string; tool: string;
      args: ArgRef[] }
  | { kind: "setConstantValue"; nodeId: string; value: boolean | number }
  | { kind: "setToolArgs"; nodeId: string; args: ArgRef[] }
  | { kind: "moveArg"; nodeId: string; from: number; to: number }
  | { kind: "setExit"; exitId: string; condition?: string; target?: string }
  /**
   * EC-NEXT-13 13-1：**同一判定图内新增一条出口分支**。
   *
   * 只向深拷贝的 `graph.exits` 追加；`condition` 必须是**本图已有的 bool 节点**。
   * 新增出口先是**草稿**，仍走 `applyExpressionDraft` → `AuthorSession.setExpression`
   * 应用，不新增 session 事务框架。
   */
  | { kind: "addExit"; exit: FlowExit }
  /**
   * EC-NEXT-14 14-1：**从同一判定图移除一条出口**。
   *
   * 只从 `graph.exits` 移除指定项；**保留节点、其他出口与未知扩展字段**。
   * **允许删掉最后一条**——空出口是合法作者配置（运行时停留，不自动结束）。
   * 不自动删条件节点、不改名、不补默认出口。
   */
  | { kind: "removeExit"; exitId: string }
  /**
   * EC-NEXT-19 19-1：**给本图的一个判定节点改名**。
   *
   * 同步三处：目标 `node.id`、本图 `node.args[].from`、本图 `exit.condition`。
   * **不**改查询/流程/出口 id、`readFrom`/`readField`、字面量或其他图的同名节点。
   */
  | { kind: "renameNode"; nodeId: string; newId: string }
  /**
   * EC-NEXT-21 21-2：**新建一个 `committed_state` 整数读取节点**。
   *
   * 来源与字段必须明确非空；依据须是 `isEditableReadBasis` 认的两值（`committed_state` / `locked_input`）。
   * 定义/字段是否合法仍由编译器判定——本动作不伪造声明、不放宽校验。
   */
  | { kind: "addIntegerRead"; nodeId: string; readFrom: ReadSource; readField: string }
  /**
   * EC-NEXT-23 23-1：**改变已有整数读取节点的来源**（保留节点身份与全部连接）。
   *
   * 只改 `readFrom`/`readField`；节点 id、`type`、`args`、出口引用与图元数据原样。
   * 已存来源按**原存储值**处理，**不 trim**。
   */
  | { kind: "setReadSource"; nodeId: string; readFrom: ReadSource; readField: string }
  /**
   * R157-54①：**改本判定图的读取依据**。
   *
   * 这**不是单节点属性** —— 它影响本图**全部**读取节点，所以控件文案要说明这一点。
   * 只复制 `graph.basis`，其它字段（nodes/exits/扩展字段）原样保留。
   */
  | { kind: "setBasis"; basis: EditableReadBasis }
  /**
   * EC-NEXT-24 24-1：**新建读取节点**，类型显式给定（`integer` 或 `bool`）。
   *
   * 只增加 `bool` 这一**既有契约类型**；不推断字段类型、不改现有节点类型。
   */
  | {
      kind: "addRead";
      nodeId: string;
      readFrom: ReadSource;
      readField: string;
      valueType: "integer" | "bool" | "text";
    }
  | {
      kind: "addRead";
      nodeId: string;
      readFrom: ReadSource;
      readField: string;
      /**
       * 26-2：**整数集合**读取。`itemType` 显式给出并由本动作校验；
       * 落到机器契约是 `{type:"bounded_set", itemType:"integer"}`。
       */
      valueType: "bounded_set";
      /**
       * 集合元素类型。`ref` 是**成员引用**（PLAN-EC81-REF01），
       * 落到机器契约是 `{type:"bounded_set", itemType:"ref"}`。
       */
      itemType: "integer" | "bool" | "text" | "ref";
    }
  | { kind: "removeNode"; nodeId: string };

/** 页面下拉用的工具清单（**只列目录里 implemented 的**）。 */
export const COMPARISON_TOOLS: readonly string[] =
  ["eq", "ne", "lt", "le", "gt", "ge"] as const;

/**
 * EC-NEXT-05 05-2：**有限集合判定组**（目录里 implemented 的三个）。
 *
 * 参数名**取自正式 catalog**，不是自己编的：
 * - `contains(value, allowed)`
 * - `all_equal(values)` / `all_distinct(values)`
 *
 * 它们的操作数是**整数集合常量**（`bounded_set(itemType:"integer")`），
 * 与比较工具的 `a`/`b` 完全不同——**不得复用 a/b 假名字**。
 */
export const COLLECTION_TOOLS: readonly string[] =
  ["contains", "all_equal", "all_distinct", "consecutive_numeric"] as const;

/**
 * EC-NEXT-06 06-1：**整数聚合组**（`count`/`min`/`max`）。
 *
 * 三者都是目录里 `implemented` 且 `result=integer`——
 * 结果接既有 bool 比较（`eq`/`ge`/`le`…）后再接出口。
 *
 * `sum`/`if`/`present` 在目录里仍是 `declared`，**本片不开放**。
 */
export const INTEGER_AGGREGATE_TOOLS: readonly string[] =
  ["count", "min", "max"] as const;

/** 整数聚合的**正式参数名**（均取自 catalog 的 `values`）。 */
export const INTEGER_AGGREGATE_PARAMS: Readonly<Record<string, readonly string[]>> = {
  count: ["values"],
  min: ["values"],
  max: ["values"],
};

/** 判断一个工具是否属于整数聚合组。 */
export function isIntegerAggregateTool(tool: string): boolean {
  return INTEGER_AGGREGATE_TOOLS.includes(tool);
}

/** 集合工具的**正式参数名**（顺序即页面行顺序）。 */
export const COLLECTION_TOOL_PARAMS: Readonly<Record<string, readonly string[]>> = {
  contains: ["value", "allowed"],
  all_equal: ["values"],
  all_distinct: ["values"],
  /**
   * EC-NEXT-07 07-4 / R84-2：**数值连续**的正式参数名。
   *
   * 与 `consecutive`（序位）不同，本工具只有两个参数：整数集合 `values` 与正整数 `step`。
   * 参数初始**无来源**——作者自己连到已有的整数集合常量与 step 常量；
   * 页面**不默认捏造 step**，也不复用比较工具的 `a`/`b` 假名。
   *
   * 是否出现在菜单由当前目录决定（`availableTools` 过滤 `status==="implemented"`）：
   * 0.2.0 目录没有该工具，所以切回旧包时菜单里**不会**出现它。
   */
  consecutive_numeric: ["values", "step"],
};

/** 判断一个工具是否属于有限集合判定组。 */
export function isCollectionTool(tool: string): boolean {
  return COLLECTION_TOOLS.includes(tool);
}
export const LOGIC_TOOLS: readonly string[] = ["all", "any", "not"] as const;

/** 目录形状：只用到 status（是否可执行）。 */
export interface CatalogLike {
  [tool: string]: { status?: string } | undefined;
}

/** 只保留目录里 `implemented` 的工具；缺项或非 implemented 一律不列。 */
export function availableTools(catalog: CatalogLike, names: readonly string[]): string[] {
  return names.filter((name) => catalog[name]?.status === "implemented");
}

/** 某工具是否变长（all/any 按声明顺序接多个布尔子条件）。 */
function isVariadic(tool: string): boolean {
  return tool === "all" || tool === "any";
}

/** 深拷贝一份图，避免草稿与 `state.document` 共享可变引用。 */
function cloneGraph(graph: ExpressionGraph): ExpressionGraph {
  return JSON.parse(JSON.stringify(graph)) as ExpressionGraph;
}

/** 在本图内生成唯一节点 id：`n1`、`n2`…… */
function nextNodeId(graph: ExpressionGraph): string {
  const used = new Set((graph.nodes ?? []).map((node) => node.id));
  let index = 1;
  while (used.has(`n${index}`)) index += 1;
  return `n${index}`;
}

/**
 * 读某查询的图作为草稿（N01 第一半）。
 *
 * **只读**：不改 state、不建 session。找不到文档/查询时返回诊断而不是编造空图。
 */
/** 可编辑的图集合：普通查询，或**牌型字典**。 */
export type GraphCollection = "queries" | "patterns";

/** 集合的中文名 —— 诊断里用，别让作者看到错的名词。 */
const COLLECTION_LABEL: Record<GraphCollection, string> = {
  queries: "查询",
  patterns: "牌型",
};

export function readExpressionDraft(
  documentText: string,
  queryId: string,
  // **PLAN 316 第 1 条 / PATTERN-GRAPH**：`collection` 取 `queries` 或 `patterns`。
  // 省略时仍是普通查询 —— 既有调用方（页面图入口）行为不变。
  collection: GraphCollection = "queries",
): ExpressionDraft | DraftDiagnostic[] {
  let parsed: { queries?: unknown; patterns?: unknown };
  try {
    parsed = JSON.parse(documentText) as { queries?: unknown; patterns?: unknown };
  } catch {
    return [{ where: "document", message: "文档不是合法 JSON" }];
  }
  if (!queryId) {
    return [{ where: "queryId",
              message: `必须显式指定要编辑的${COLLECTION_LABEL[collection]} id` }];
  }
  const label = COLLECTION_LABEL[collection];
  const source = collection === "patterns" ? parsed.patterns : parsed.queries;
  const entries = Array.isArray(source) ? source : [];
  const target = entries.find(
    (item): item is { id?: unknown; expression?: ExpressionGraph } =>
      typeof item === "object" && item !== null
      && (item as { id?: unknown }).id === queryId,
  );
  if (!target) {
    // 不默认落到 q1 或别的图上（PLAN N02：失效定位失败，不默认创建）
    return [{ where: "queryId", message: `未找到${label} ${queryId}` }];
  }
  const graph = target.expression;
  if (!graph || !Array.isArray(graph.nodes)) {
    return [{ where: "expression",
              message: `${label} ${queryId} 没有可编辑的表达式图` }];
  }
  return { queryId, graph: cloneGraph(graph), baseDocument: documentText };
}

/** 某个节点 id 被哪些节点/出口引用（删前检查用）。 */
export function referencesTo(
  graph: ExpressionGraph, nodeId: string,
): { nodes: string[]; exits: string[] } {
  const nodes: string[] = [];
  for (const node of graph.nodes ?? []) {
    for (const arg of node.args ?? []) {
      if (arg.from === nodeId) {
        nodes.push(node.id);
        break;
      }
    }
  }
  const exits: string[] = [];
  for (const exit of graph.exits ?? []) {
    if (exit.condition === nodeId) exits.push(exit.id);
  }
  return { nodes, exits };
}

/**
 * 应用一个局部编辑到草稿（N01 第二半）。
 *
 * 失败时**返回原草稿**（不丢用户输入），只附诊断。
 * 禁止静默删边：删除仍被引用的节点返回来源诊断，草稿保留。
 */
export function editExpressionDraft(
  draft: ExpressionDraft,
  edit: DraftEdit,
): { draft: ExpressionDraft; diagnostics: DraftDiagnostic[] } {
  const graph = cloneGraph(draft.graph);
  const nodes = graph.nodes ?? [];
  const problems: DraftDiagnostic[] = [];
  const fail = (): { draft: ExpressionDraft; diagnostics: DraftDiagnostic[] } =>
    ({ draft, diagnostics: problems });

  const findNode = (id: string): ExprNode | undefined =>
    nodes.find((node) => node.id === id);

  /**
   * 24-1：读节点创建的**共用实现**（`addRead` 与 `addIntegerRead` 都走这里）。
   *
   * 只有 `valueType` 不同；校验（nodeId 非空唯一、来源与字段非空、依据走
 * `isEditableReadBasis`）
   * 完全一致——不为两种类型各写一套。
   */
  /**
   * **89**：把编辑里的 `readFrom` 规范化成两种合法形状之一。
   *
   * - 字符串（旧义，定义/实例 id）；
   * - `{selectedCardOf, inputField}`（选牌来源，只在 `locked_input` 下允许）。
   *
   * 其它任何形状（含被 `String()` 误转的 `"[object Object]"`）都当**非法**返回
   * `null`，由调用方给具名诊断 —— 不猜、不静默降级。
   */
  function normalizeReadFrom(
    raw: unknown, basis: string,
  ): string | { selectedCardOf: string; inputField: string } | null {
    if (typeof raw === "string") {
      // `"[object Object]"` 是"有人把对象 String() 了"的痕迹，必须挡掉
      if (raw === "" || raw === "[object Object]") return null;
      return raw;
    }
    if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
      return null;
    }
    const player = (raw as { selectedCardOf?: unknown }).selectedCardOf;
    const field = (raw as { inputField?: unknown }).inputField;
    if (typeof player !== "string" || player === "") return null;
    if (typeof field !== "string" || field === "") return null;
    // 绑定文档第 1 条：**只有 locked_input** 才允许选牌来源
    if (basis !== "locked_input") return null;
    return { selectedCardOf: player, inputField: field };
  }

  function isObjectReadFrom(value: unknown): boolean {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function buildRead(
    spec: { nodeId?: unknown; readFrom?: unknown; readField?: unknown },
    decl: { type: string; itemType?: string },
  ) {
    const nodeId = String(spec.nodeId ?? "").trim();
    if (!nodeId) {
      problems.push({ where: "nodeId", message: "需要明确的节点 id" });
      return fail();
    }
    // R96-2：**已有来源身份必须原样保存**——trim 会让引用与定义原值不匹配
    //
    // **89**：来源可以是**字符串**（旧义）或**选牌对象**。`String()` 作用在对象上
    // 会得到 `"[object Object]"`，所以先取 basis、再走共用规范化。
    const basis = String((draft.graph as { basis?: unknown }).basis ?? "");
    const readFrom = normalizeReadFrom(spec.readFrom, basis);
    const readField = String(spec.readField ?? "");
    if (readFrom === null || readField === "") {
      problems.push({
        where: "readFrom",
        message: isObjectReadFrom(spec.readFrom) && basis !== "locked_input"
          ? "选牌来源只在 locked_input 依据下可用"
          : "请选择对象与字段",
      });
      return fail();
    }
    // R157-54②：依据检查走**同一个** isEditableReadBasis（页面与动作共用一个口径）。
      if (!isEditableReadBasis(basis)) {
        problems.push({
          where: "basis",
          message: `本入口只创建 committed_state / locked_input 的读取；当前依据是 ${basis || "（空）"}`,
        });
        return fail();
      }
    const nodes = [...(draft.graph.nodes ?? [])] as unknown as
      Array<Record<string, unknown>>;
    if (nodes.some((one) => String(one.id ?? "") === nodeId)) {
      problems.push({ where: "nodeId", message: `节点 id 已存在：${nodeId}` });
      return fail();
    }
    nodes.push({
      id: nodeId,
      kind: "read",
      // 26-2：**复制传入的完整声明**（集合带 itemType），不只写 type
      type: { ...decl } as never,
      readFrom,
      readField,
    });
    return {
      draft: { ...draft, graph: { ...draft.graph, nodes } as never },
      diagnostics: [],
    };
  }

  switch (edit.kind) {
    /**
     * R157-54①：**改本图的读取依据**。
     *
     * 三个要点：
     * - 只接受运行时**真正支持**的两值（`isEditableReadBasis`）；
     *   其他值（含 `history`/`plan_state`）给明确不支持反馈、**返原草稿**；
     * - **相同值不算变化** —— 返回原草稿、不产生诊断，避免同值也标脏；
     * - 合法变化**只复制 `graph.basis`**：nodes/exits/扩展字段、queryId、baseDocument 全部原样。
     */
    case "setBasis": {
      const nextBasis = (edit as { kind: "setBasis"; basis?: unknown }).basis;
      if (!isEditableReadBasis(nextBasis)) {
        problems.push({
          where: "basis",
          message: `本入口只支持 committed_state / locked_input；当前请求是 ${String(nextBasis ?? "（空）")}`,
        });
        return fail();
      }
      const current = (draft.graph as { basis?: unknown }).basis;
      if (current === nextBasis) {
        // 同值：**原草稿、无变化、无诊断**（不制造 dirty）
        return { draft, diagnostics: [] };
      }
      return {
        draft: {
          ...draft,
          graph: { ...draft.graph, basis: nextBasis } as never,
        },
        diagnostics: [],
      };
    }
    case "addConstant": {
      if (findNode(edit.nodeId)) {
        problems.push({ where: edit.nodeId, message: "节点 id 已存在" });
        return fail();
      }
  
      const decl: ValueTypeDecl = { type: edit.valueType };
      if (edit.valueType === "bool" && typeof edit.value !== "boolean") {
        problems.push({ where: edit.nodeId, message: "bool 常量需要布尔值" });
        return fail();
      }
      if (edit.valueType === "integer") {
        const value = edit.value;
        if (typeof value !== "number" || !Number.isSafeInteger(value)) {
          problems.push({ where: edit.nodeId, message: "integer 常量需要安全整数" });
          return fail();
        }
      }
      if (edit.valueType === "text") {
        // 25-1：**只接受字符串本身**——不用 String() 强转，
        // 空串与首尾空白都合法且原样保存（不做 trim）。
        if (typeof edit.value !== "string") {
          problems.push({ where: edit.nodeId, message: "文本常量需要字符串" });
          return fail();
        }
      }
      nodes.push({
        id: edit.nodeId,
        kind: "constant",
        type: decl,
        literal: { type: edit.valueType, value: edit.value },
      });
      break;
    }
    case "addEmptyBooleanSet": {
      if (findNode(edit.nodeId)) {
        problems.push({ where: edit.nodeId, message: "节点 id 已存在" });
        return fail();
      }
      // 合法形状：bounded_set + itemType:"bool" + value:[]
      // 这是**显式空布尔集合**，与「未填 args」完全不同。
      nodes.push({
        id: edit.nodeId,
        kind: "constant",
        type: { type: "bounded_set", itemType: "bool" } as ValueTypeDecl,
        literal: { type: "bounded_set", value: [] } as unknown as TypedValue,
      } as ExprNode);
      break;
    }
    case "addIntegerCollection": {
      if (findNode(edit.nodeId)) {
        problems.push({ where: edit.nodeId, message: "节点 id 已存在" });
        return fail();
      }
      // 值必须先由 collectionForm 校验过；这里再挡一次非安全整数，
      // 避免调用方绕过适配层塞进非法数值。
      for (const [index, value] of edit.values.entries()) {
        if (!Number.isSafeInteger(value)) {
          problems.push({
            where: `${edit.nodeId}[${index}]`,
            message: `第 ${index} 项不是安全整数：${JSON.stringify(value)}`,
          });
          return fail();
        }
      }
      // 合法形状：bounded_set + itemType:"integer" + value:[...]（有序、可重复）
      nodes.push({
        id: edit.nodeId,
        kind: "constant",
        type: { type: "bounded_set", itemType: "integer" } as ValueTypeDecl,
        literal: {
          type: "bounded_set", value: [...edit.values],
        } as unknown as TypedValue,
      } as ExprNode);
      break;
    }
    case "setIntegerCollectionValue": {
      const node = findNode(edit.nodeId);
      if (!node) {
        problems.push({ where: edit.nodeId, message: "节点不存在" });
        return fail();
      }
      // **只改整数集合常量**：别的类型明确不支持，也不覆盖（QUEUE 05-1）
      const decl = node.type as { type?: string; itemType?: string } | undefined;
      if (node.kind !== "constant" || decl?.type !== "bounded_set"
          || decl?.itemType !== "integer") {
        problems.push({
          where: edit.nodeId,
          message: "只能改写整数集合常量；该节点不是 bounded_set(integer)",
        });
        return fail();
      }
      for (const [index, value] of edit.values.entries()) {
        if (!Number.isSafeInteger(value)) {
          problems.push({
            where: `${edit.nodeId}[${index}]`,
            message: `第 ${index} 项不是安全整数：${JSON.stringify(value)}`,
          });
          return fail();
        }
      }
      // 保留节点其他字段（id/kind 等），只换 literal 的值
      node.literal = {
        type: "bounded_set", value: [...edit.values],
      } as unknown as TypedValue;
      break;
    }
    case "addTextCollection": {
      if (findNode(edit.nodeId)) {
        problems.push({ where: edit.nodeId, message: "节点 id 已存在" });
        return fail();
      }
      // 元素只接受原生字符串；调用方应先用 parseTextCollection 校验过
      for (const [index, value] of edit.values.entries()) {
        if (typeof value !== "string") {
          problems.push({
            where: `${edit.nodeId}[${index}]`,
            message: `第 ${index} 项不是字符串：${JSON.stringify(value)}`,
          });
          return fail();
        }
      }
      nodes.push({
        id: edit.nodeId,
        kind: "constant",
        type: { type: "bounded_set", itemType: "text" } as ValueTypeDecl,
        literal: {
          type: "bounded_set", value: [...edit.values],
        } as unknown as TypedValue,
      } as ExprNode);
      break;
    }
    case "setTextCollectionValues": {
      const node = findNode(edit.nodeId);
      if (!node) {
        problems.push({ where: edit.nodeId, message: "节点不存在" });
        return fail();
      }
      // **只改文本集合常量**——整数/布尔集合和标量都不覆盖
      const decl = node.type as { type?: string; itemType?: string } | undefined;
      if (node.kind !== "constant" || decl?.type !== "bounded_set"
          || decl?.itemType !== "text") {
        problems.push({
          where: edit.nodeId,
          message: "只能改写文本集合常量；该节点不是 bounded_set(text)",
        });
        return fail();
      }
      for (const [index, value] of edit.values.entries()) {
        if (typeof value !== "string") {
          problems.push({
            where: `${edit.nodeId}[${index}]`,
            message: `第 ${index} 项不是字符串：${JSON.stringify(value)}`,
          });
          return fail();
        }
      }
      // 只换 literal 的值，type 整对象与其他字段保持
      node.literal = {
        type: "bounded_set", value: [...edit.values],
      } as unknown as TypedValue;
      break;
    }
    case "addBooleanCollection": {
      if (findNode(edit.nodeId)) {
        problems.push({ where: edit.nodeId, message: "节点 id 已存在" });
        return fail();
      }
      // 32-1：元素必须是**原生布尔**；调用方应先用 parseBooleanCollection 校验
      for (const [index, value] of edit.values.entries()) {
        if (typeof value !== "boolean") {
          problems.push({
            where: `${edit.nodeId}[${index}]`,
            message: `第 ${index} 项不是布尔值：${JSON.stringify(value)}`,
          });
          return fail();
        }
      }
      nodes.push({
        id: edit.nodeId,
        kind: "constant",
        type: { type: "bounded_set", itemType: "bool" } as ValueTypeDecl,
        literal: {
          type: "bounded_set", value: [...edit.values],
        } as unknown as TypedValue,
      } as ExprNode);
      break;
    }
    case "setBooleanCollectionValues": {
      const node = findNode(edit.nodeId);
      if (!node) {
        problems.push({ where: edit.nodeId, message: "节点不存在" });
        return fail();
      }
      // **只改布尔集合常量**——整数/文本集合与标量都不覆盖
      const decl = node.type as { type?: string; itemType?: string } | undefined;
      if (node.kind !== "constant" || decl?.type !== "bounded_set"
          || decl?.itemType !== "bool") {
        problems.push({
          where: edit.nodeId,
          message: "只能改写布尔集合常量；该节点不是 bounded_set(bool)",
        });
        return fail();
      }
      for (const [index, value] of edit.values.entries()) {
        if (typeof value !== "boolean") {
          problems.push({
            where: `${edit.nodeId}[${index}]`,
            message: `第 ${index} 项不是布尔值：${JSON.stringify(value)}`,
          });
          return fail();
        }
      }
      // 只换 literal 的值，type 整对象与连接保持
      node.literal = {
        type: "bounded_set", value: [...edit.values],
      } as unknown as TypedValue;
      break;
    }
    case "addIntegerAggregate": {
      if (findNode(edit.nodeId)) {
        problems.push({ where: edit.nodeId, message: "节点 id 已存在" });
        return fail();
      }
      // **只接受三个 implemented 的整数聚合**：不在这里开放 declared 工具
      if (!INTEGER_AGGREGATE_TOOLS.includes(edit.tool)) {
        problems.push({
          where: edit.nodeId,
          message: `不支持的工具 ${edit.tool}；整数聚合只有 `
            + INTEGER_AGGREGATE_TOOLS.join("/"),
        });
        return fail();
      }
      // 参数名必须是该工具的正式形参，不接受别名
      const allowedParams = INTEGER_AGGREGATE_PARAMS[edit.tool] ?? [];
      const badParam = edit.args.find((arg) => !allowedParams.includes(String(arg.param ?? "")));
      if (badParam) {
        problems.push({
          where: edit.nodeId,
          message: `参数名 ${String(badParam.param ?? "")} 不属于 ${edit.tool}`
            + `（应为 ${allowedParams.join("/")}）`,
        });
        return fail();
      }
      // **类型由本动作决定**：`count`/`min`/`max` 的结果是 integer，
      // 调用方无法通过参数把它写成 bool 或别的类型。
      nodes.push({
        id: edit.nodeId,
        kind: "tool",
        type: { type: "integer" },
        tool: edit.tool,
        args: edit.args.map((arg) => ({ ...arg })),
      } as ExprNode);
      break;
    }
    case "addTool": {
      if (findNode(edit.nodeId)) {
        problems.push({ where: edit.nodeId, message: "节点 id 已存在" });
        return fail();
      }
      nodes.push({
        id: edit.nodeId,
        kind: "tool",
        type: { type: "bool" },
        tool: edit.tool,
        args: edit.args.map((arg) => ({ ...arg })),
      });
      break;
    }
    case "setConstantValue": {
      const node = findNode(edit.nodeId);
      if (!node) {
        problems.push({ where: edit.nodeId, message: "节点不存在" });
        return fail();
      }
      if (node.kind !== "constant") {
        problems.push({ where: edit.nodeId, message: "只有常量节点可改值" });
        return fail();
      }
      const valueType = node.literal?.type;
      // 25-1：加 text；**没有"更改类型"的动作**，只编辑已有类型的值
      if (valueType !== "bool" && valueType !== "integer" && valueType !== "text") {
        problems.push({
          where: edit.nodeId,
          message: `本片只编辑 bool/integer/text 常量，当前为 ${String(valueType)}`,
        });
        return fail();
      }
      if (valueType === "bool" && typeof edit.value !== "boolean") {
        problems.push({ where: edit.nodeId, message: "bool 常量需要布尔值" });
        return fail();
      }
      if (valueType === "integer") {
        const value = edit.value;
        if (typeof value !== "number" || !Number.isSafeInteger(value)) {
          problems.push({ where: edit.nodeId, message: "integer 常量需要安全整数" });
          return fail();
        }
      }
      if (valueType === "text") {
        // 25-1：**只接受字符串本身**（不 String() 强转）；空串/首尾空白原样保存
        if (typeof edit.value !== "string") {
          problems.push({ where: edit.nodeId, message: "文本常量需要字符串" });
          return fail();
        }
      }
      node.literal = { type: valueType, value: edit.value };
      break;
    }
    case "setToolArgs": {
      const node = findNode(edit.nodeId);
      if (!node) {
        problems.push({ where: edit.nodeId, message: "节点不存在" });
        return fail();
      }
      if (node.kind !== "tool") {
        problems.push({ where: edit.nodeId, message: "只有工具节点有参数" });
        return fail();
      }
      if (!isVariadic(String(node.tool)) && edit.args.length !== (node.args ?? []).length) {
        problems.push({
          where: edit.nodeId,
          message: `工具 ${String(node.tool)} 参数个数固定`,
        });
        return fail();
      }
      node.args = edit.args.map((arg) => ({ ...arg }));
      break;
    }
    case "moveArg": {
      const node = findNode(edit.nodeId);
      if (!node) {
        problems.push({ where: edit.nodeId, message: "节点不存在" });
        return fail();
      }
      if (!isVariadic(String(node.tool))) {
        problems.push({ where: edit.nodeId, message: "只有 all/any 可调整输入顺序" });
        return fail();
      }
      const args = node.args ?? [];
      if (edit.from < 0 || edit.from >= args.length
          || edit.to < 0 || edit.to >= args.length) {
        problems.push({ where: edit.nodeId, message: "参数位置越界" });
        return fail();
      }
      const moved = args.splice(edit.from, 1)[0];
      if (moved !== undefined) args.splice(edit.to, 0, moved);
      node.args = args;
      break;
    }
    case "addExit": {
      // 13-1：只向深拷贝 graph.exits 追加，不改写旧出口、不动其他查询
      const exits = [...((draft.graph.exits ?? []) as FlowExit[])];
      const incoming = edit.exit;
      const exitId = String(incoming?.id ?? "").trim();
      const flow = String(incoming?.flow ?? "").trim();
      const state = String(incoming?.state ?? "").trim();
      const condition = String(incoming?.condition ?? "").trim();
      const target = String(incoming?.target ?? "").trim();

      if (!exitId) problems.push({ where: "exitId", message: "出口 id 不能为空" });
      else if (exits.some((one) => String(one.id ?? "") === exitId)) {
        problems.push({ where: "exitId", message: `出口 id 已存在：${exitId}` });
      }
      if (!flow) problems.push({ where: "flow", message: "需要明确的 flow" });
      if (!state) problems.push({ where: "state", message: "需要明确的 state" });
      if (!target) problems.push({ where: "target", message: "需要明确的目标状态" });

      // condition 必须引用**本图已有的 bool 节点**
      if (!condition) {
        problems.push({ where: "condition", message: "需要明确的条件节点" });
      } else {
        const conditionNode = (draft.graph.nodes ?? [])
          .find((one) => String(one.id ?? "") === condition);
        if (!conditionNode) {
          problems.push({ where: "condition",
                          message: `条件节点不存在：${condition}` });
        } else if (String(conditionNode.type?.type ?? "") !== "bool") {
          problems.push({ where: "condition",
            message: `条件节点 ${condition} 不是 bool`
              + `（是 ${String(conditionNode.type?.type ?? "?")}）` });
        }
      }

      if (problems.length > 0) return fail();

      exits.push({ id: exitId, flow, state, condition, target } as FlowExit);
      return {
        draft: { ...draft, graph: { ...draft.graph, exits } },
        diagnostics: [],
      };
    }
    case "setReadSource": {
      // 23-1：只换来源；节点身份、类型、入边、出口与图元数据一律保持
      const nodeId = String(edit.nodeId ?? "");
      if (nodeId === "") {
        problems.push({ where: "nodeId", message: "需要明确的节点 id" });
        return fail();
      }
      const draftBasis = String((draft.graph as { basis?: unknown }).basis ?? "");
      const readFrom = normalizeReadFrom(edit.readFrom, draftBasis);
      const readField = String(edit.readField ?? "");
      if (readFrom === null || readField === "") {
        problems.push({
          where: "readFrom",
          message: isObjectReadFrom(edit.readFrom) && draftBasis !== "locked_input"
            ? "选牌来源只在 locked_input 依据下可用"
            : "请选择对象与字段",
        });
        return fail();
      }
    const nodes = [...(draft.graph.nodes ?? [])] as unknown as
        Array<Record<string, unknown>>;
      const at = nodes.findIndex((one) => String(one.id ?? "") === nodeId);
      if (at < 0) {
        problems.push({ where: "nodeId", message: `节点不存在：${nodeId}` });
        return fail();
      }
      const node = nodes[at]!;
      // **89**：目标节点已经是**选牌来源**时，不许用普通字符串把它覆盖掉 ——
      // 那是把作者的配置悄悄换掉（原来是静默写成字符串）。
      // 要换种类必须显式转换，这里给具名诊断。
      if (isObjectReadFrom(node.readFrom) && !isObjectReadFrom(readFrom)) {
        problems.push({
          where: "readFrom",
          message: "这个节点读的是玩家选的牌，不能改成普通对象；"
            + "要改请先换成选牌来源，或另建一个读取节点",
        });
        return fail();
      }
      if (String(node.kind ?? "") !== "read") {
        problems.push({
          where: "nodeId",
          message: `只有读取节点能改来源；${nodeId} 是 ${String(node.kind ?? "")}`,
        });
        return fail();
      }
      // 26-1：类型判断**只走 isEditableReadType**（页面与动作共用同一口径）。
      // type 整对象保持，不做类型转换。
      if (!isEditableReadType(node.type)) {
        const shown = String(
          (node.type as Record<string, unknown> | undefined)?.type ?? "");
        problems.push({
          where: "type",
          message: `本入口不支持改这种读取的来源；${nodeId} 是 ${shown || "（空）"}`,
        });
        return fail();
      }
      const basis = String((draft.graph as { basis?: unknown }).basis ?? "");
    // R157-54②：依据检查走**同一个** isEditableReadBasis（页面与动作共用一个口径）。
      if (!isEditableReadBasis(basis)) {
        problems.push({
          where: "basis",
          message: `本入口只改 committed_state / locked_input 的读取；当前依据是 ${basis || "（空）"}`,
        });
        return fail();
      }
      // 只替换两个来源字段；数组位置不变，其余字段原样
      nodes[at] = { ...node, readFrom, readField };
      return {
        draft: { ...draft, graph: { ...draft.graph, nodes } as never },
        diagnostics: [],
      };
    }
    case "addRead": {
      const wanted = String(edit.valueType ?? "");
      if (wanted === "integer" || wanted === "bool" || wanted === "text") {
        return buildRead(edit, { type: wanted });
      }
      if (wanted === "bounded_set") {
        // 26-2 / 27-1 / EC81-REF01：集合必须显式给出 itemType
        const itemType = String((edit as { itemType?: unknown }).itemType ?? "");
        if (!READ_ITEM_TYPES.includes(itemType)) {
          problems.push({
            where: "itemType",
            message: `集合读取需要 itemType 为 ${READ_ITEM_TYPES
              .map((one) => `"${one}"`).join("/")}，收到「${itemType}」`,
          });
          return fail();
        }
        return buildRead(edit, { type: "bounded_set", itemType });
      }
      problems.push({
        where: "valueType",
        message: `只支持 integer / bool / text / bounded_set，收到「${wanted}」`,
      });
      return fail();
    }
    case "addIntegerRead": {
      // 24-1：**固定 integer 的薄入口**，旧调用语义不变
      return buildRead(edit, { type: "integer" });
    }
    case "renameNode": {
      // 19-1：精确按原 id 定位，只改三处引用；其余字段一律保持
      const from = String(edit.nodeId ?? "");
      const to = String(edit.newId ?? "").trim();
      if (!from) {
        problems.push({ where: "nodeId", message: "需要明确的节点 id" });
        return fail();
      }
      if (!to) {
        problems.push({ where: "newId", message: "新节点名称不能为空" });
        return fail();
      }
    const nodes = [...(draft.graph.nodes ?? [])] as unknown as Array<Record<string, unknown>>;
      const at = nodes.findIndex((one) => String(one.id ?? "") === from);
      if (at < 0) {
        problems.push({ where: "nodeId", message: `节点不存在：${from}` });
        return fail();
      }
      const sameName = to === from;
      if (!sameName
          && nodes.some((one, index) => index !== at && String(one.id ?? "") === to)) {
        problems.push({ where: "newId", message: `节点 id 已存在：${to}` });
        return fail();
      }
      if (sameName) {
        // 改成原名：成功且内容不变
        return { draft, diagnostics: [] };
      }
      // ① 目标节点 id（保留其他字段，含未知扩展）
      nodes[at] = { ...nodes[at], id: to };
      // ② 本图所有 args[].from 的边（保留参数顺序、重复边与未知字段）
      for (let i = 0; i < nodes.length; i += 1) {
        const node = nodes[i]!;
        const args = node.args;
        if (!Array.isArray(args) || args.length === 0) continue;
        let touched = false;
        const nextArgs = (args as Array<Record<string, unknown>>).map((arg) => {
          if (String(arg?.from ?? "") !== from) return arg;
          touched = true;
          return { ...arg, from: to };
        });
        if (touched) nodes[i] = { ...node, args: nextArgs };
      }
      // ③ 本图所有 exit.condition 的条件
      const exits = [...(draft.graph.exits ?? [])] as unknown as Array<Record<string, unknown>>;
      for (let i = 0; i < exits.length; i += 1) {
        const exit = exits[i]!;
        if (String(exit.condition ?? "") !== from) continue;
        exits[i] = { ...exit, condition: to };
      }
      return {
        draft: { ...draft, graph: { ...draft.graph, nodes, exits } as never },
        diagnostics: [],
      };
    }
    case "removeExit": {
      // 14-1：按精确 exitId 移除；不改节点、不改其他出口、不补默认
      const exits = [...((draft.graph.exits ?? []) as FlowExit[])];
      const wanted = String(edit.exitId ?? "").trim();
      if (!wanted) {
        problems.push({ where: "exitId", message: "需要明确的出口 id" });
        return fail();
      }
      const at = exits.findIndex((one) => String(one.id ?? "") === wanted);
      if (at < 0) {
        problems.push({ where: "exitId", message: `出口不存在：${wanted}` });
        return fail();
      }
      exits.splice(at, 1);
      // **允许删空**：不检查长度、不补默认出口
      return {
        draft: { ...draft, graph: { ...draft.graph, exits } },
        diagnostics: [],
      };
    }
    case "setExit": {
      const exit = (graph.exits ?? []).find((item) => item.id === edit.exitId);
      if (!exit) {
        problems.push({ where: edit.exitId, message: "出口不存在" });
        return fail();
      }
      if (edit.condition !== undefined) {
        if (edit.condition !== "" && !findNode(edit.condition)) {
          problems.push({
            where: edit.exitId,
            message: `condition 指向不存在的节点 ${edit.condition}`,
          });
          return fail();
        }
        exit.condition = edit.condition;
      }
      if (edit.target !== undefined) exit.target = edit.target;
      break;
    }
    case "removeNode": {
      const node = findNode(edit.nodeId);
      if (!node) {
        problems.push({ where: edit.nodeId, message: "节点不存在" });
        return fail();
      }
      const refs = referencesTo(graph, edit.nodeId);
      if (refs.nodes.length > 0 || refs.exits.length > 0) {
        const from = [
          refs.nodes.length > 0 ? `节点 ${refs.nodes.join("、")}` : "",
          refs.exits.length > 0 ? `出口 ${refs.exits.join("、")}` : "",
        ].filter(Boolean).join("；");
        problems.push({
          where: edit.nodeId,
          message: `仍被引用，不能删除（${from}）。请先改引用再删。`,
        });
        return fail();
      }
      graph.nodes = nodes.filter((item) => item.id !== edit.nodeId);
      break;
    }
    default: {
      problems.push({ where: "edit", message: "未知编辑动作" });
      return fail();
    }
  }

  if (edit.kind !== "removeNode") graph.nodes = nodes;
  return {
    draft: { ...draft, graph },
    diagnostics: problems,
  };
}

/** 供页面「新增节点」用：下一个可用 id。 */
export function suggestNodeId(draft: ExpressionDraft): string {
  return nextNodeId(draft.graph);
}

/** 供页面展示：某出口当前接的 condition 节点（只读展示用）。 */
export function exitOf(graph: ExpressionGraph, exitId: string): FlowExit | undefined {
  return (graph.exits ?? []).find((item) => item.id === exitId);
}
