/** S01/S02/S07 契约类型（TypeScript 端，与 Python model 及 JSON Schema 对齐）。 */

export type ObjectKind =
  | "match" | "player" | "region" | "flow" | "real_state"
  | "card" | "map" | "pawn" | "site_piece" | "die" | "marker" | "resource";

export type DefinitionKind =
  | "player" | "region" | "material" | "capability"
  | "flow" | "real_state" | "event" | "invocation"
  | "query" | "pattern" | "asset" | "result_view";

export interface DefinitionRef {
  kind: DefinitionKind;
  definitionId: string;
}

export interface ObjectRef {
  matchId: string;
  kind: ObjectKind;
  instanceId: string;
}

export interface LocationRef {
  mapRef: ObjectRef;
  locationId: string;
}

export interface HostRef {
  matchId: string;
  kind: ObjectKind;
  instanceId: string;
}

export interface SlotRef {
  hostRef: HostRef;
  localId: string;
}

export interface TimerSlotRef {
  hostRef: HostRef;
  localId: string;
  generation: number;
}

export interface RegisterSlotRef {
  hostRef: HostRef;
  localId: string;
  allocationId: string;
}

export interface SourceRef {
  definitionId: string;
  fieldPath?: string;
  nodePath?: string;
}

export type ValueType = "bool" | "integer" | "fixed" | "text" | "enum" | "ref" | "bounded_set";

export interface ValueTypeDecl {
  type: ValueType;
  unit?: string;
  scale?: number;
  enumValues?: string[];
  refKind?: ObjectKind;
  itemType?: ValueType;
  minCount?: number;
  maxCount?: number;
  integerMin?: number;
  integerMax?: number;
}

export interface TypedValue {
  type: ValueType;
  value: unknown;
  scale?: number;
}

export type Severity = "info" | "warning" | "error";

export interface Diagnostic {
  code: string;
  severity: Severity;
  message: string;
  source?: SourceRef;
  relatedRefs?: DefinitionRef[];
}

// ---- S02 作者包与编译产物 ----

export interface Definition {
  kind: DefinitionKind;
  id: string;
  name?: string;
  fields?: unknown[];
  body?: Record<string, unknown>;
}

/**
 * 输入收集声明（最小全公开 `all` 片）。
 *
 * **挂在流程上**（`flow.inputRounds`），不是作者包顶层字段——后者会被
 * `author-package.schema.json` 的顶层 `additionalProperties: false` 拒绝。
 * 也不需要新的编译产物字段：编译器把整个 flow 对象放进 `flowIndex`，
 * 声明随它一并带出。
 */
export interface InputRoundDeclaration {
  /** 作者定义身份；**同一流程内唯一**、非空。 */
  id: string;
  /** 挂在该流程的哪个状态上；必须是 `states[]` 的成员。 */
  stateId: string;
  /** 收集模式；本片只接受 `all`（所有参与者都交才收齐）。 */
  mode: "all";
  /** 参与者：指向已声明 `kind: "player"` 的定义 id；非空、不重复。 */
  participantRefs: string[];
  /** 未提交者的结果值；缺省 `null`。 */
  default?: unknown;
}

/** 流程声明：编译器与运行端使用 `id` 与 `states`（首项为入口）。 */
export interface FlowDefinition {
  id: string;
  states: string[];
  /**
   * 输入收集声明。
   *
   * 可选：没有输入的流程不带这个字段。**同一 `stateId` 不得挂两个声明**——
   * 编译期会报 `COMPILE-002`。
   */
  inputRounds?: InputRoundDeclaration[];
  /** 其余作者字段保留，不参与本片校验。 */
  [key: string]: unknown;
}

/** 调用接收者：指向已声明定义，并自报类型（编译期与真实定义比对）。 */
export interface ReceiverBinding {
  instanceId: string;
  kind?: string;
  [key: string]: unknown;
}

/** 方法引用：指向方法目录中的一项。 */
export interface MethodBinding {
  methodId: string;
  [key: string]: unknown;
}

/** 对象方法调用声明。 */
export interface InvocationDefinition {
  id: string;
  receiverBinding: ReceiverBinding;
  methodBinding: MethodBinding;
  flowId?: string;
  eventId?: string;
  /** 调用参数；形状由方法目录约束，可为对象或数组。 */
  parameters?: Record<string, unknown> | unknown[];
  /** 调用发起者选择器；形状由方法目录约束。 */
  actorSelector?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface AuthorPackage {
  schemaVersion: "0.1.0" | "0.1.1" | "0.1.2" | "0.1.3" | "0.1.4" | "0.1.5" | "0.1.6" | "0.1.7" | "0.1.8" | "0.1.9" | "0.2.0" | "0.2.1" | "0.2.2" | "0.2.3";
  semanticVersion: string;
  packageId: string;
  revision: number;
  metadata?: Record<string, unknown>;
  definitions?: Definition[];
  flows?: FlowDefinition[];
  events?: unknown[];
  invocations?: InvocationDefinition[];
  queries?: unknown[];
  patterns?: unknown[];
  assets?: Asset[];
  presentation?: Presentation;
  initialSetup?: Record<string, unknown>;
  resultViews?: unknown[];
}

/** EC-04 产物中的一条可执行判定配置。 */
export interface CompiledExpressionEntry {
  id: string;
  collection: "queries" | "patterns";
  basis: "committed_state" | "locked_input" | "history" | "plan_state";
  /** 与 `expression.schema.json#/$defs/ExpressionGraph` 一致。 */
  graph: unknown;
}

export interface CompiledPackage {
  schemaVersion: "0.1.0" | "0.1.1" | "0.1.2" | "0.1.3" | "0.1.4" | "0.1.5" | "0.1.6" | "0.1.7" | "0.1.8" | "0.1.9" | "0.2.0" | "0.2.1" | "0.2.2" | "0.2.3";
  semanticVersion: string;
  packageId: string;
  authorDigest: string;
  compilerVersion: string;
  capabilityProfile?: Record<string, unknown>;
  definitionIndex?: Record<string, unknown>;
  methodBindings?: unknown[];
  flowIndex?: Record<string, unknown>;
  eventIndex?: Record<string, unknown>;
  readPlans?: unknown[];
  budgets?: Record<string, unknown>;
  sourceMap?: Record<string, unknown>;
  /**
   * EC-04：随产物返回的可执行判定图。
   * 结构见 `expression.schema.json#/$defs/ExpressionGraph`。
   */
  expressions?: CompiledExpressionEntry[];
}

// ---- S06 快照与运行记录 ----

export interface MatchSnapshot {
  matchId: string;
  packageRef: Record<string, unknown>;
  semanticVersion: string;
  revision: number;
  lifecycle: string;
  players?: unknown[];
  objects?: unknown[];
  regions?: unknown[];
  flows?: unknown[];
  capabilities?: unknown[];
  scheduler?: Record<string, unknown>;
  rngState?: Record<string, unknown>;
  receiptIndex?: unknown[];
  termination?: Record<string, unknown>;
}

export interface RuntimeRecord {
  id: string;
  matchId: string;
  revision: number;
  kind: string;
  source?: Record<string, unknown>;
  occurrenceId?: string;
  segmentId?: string;
  payload?: Record<string, unknown>;
  disclosure?: Record<string, unknown>;
}

// ---- S07 玩家视图、布局与资产 ----

export interface Element {
  id: string;
  kind: string;
  x: number;
  y: number;
  width: number;
  height: number;
  zIndex: number;
  binding?: Record<string, unknown>;
  style?: Record<string, unknown>;
}

export interface Asset {
  assetId: string;
  mediaType: string;
  contentDigest: string;
  packagePath: string;
}

export interface Presentation {
  canvas: Record<string, unknown>;
  elements: Element[];
  actorVisibility?: unknown[];
  objectBindings?: unknown[];
  resultBindings?: unknown[];
}

export interface PlayerView {
  matchId: string;
  observerRef: ObjectRef;
  revision: number;
  viewGeneration: number;
  phase?: string;
  visibleObjects?: unknown[];
  visibleRegions?: unknown[];
  availableInvocations?: unknown[];
  publicReceipts?: unknown[];
  visibleRecords?: unknown[];
  result?: Record<string, unknown>;
}
