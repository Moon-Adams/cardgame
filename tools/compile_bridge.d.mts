/** 编译桥的类型声明（供测试与页面类型检查）。 */

export interface CompileDiagnostic {
  code: string;
  message: string;
  /** 诊断级别：`info` / `warning` / `error`。旧驱动可能不带。 */
  severity?: string;
  /** 诊断位置；没有位置时为 null。旧驱动可能整段缺失。 */
  source?: {
    definitionId: string;
    fieldPath: string | null;
    nodePath: string | null;
  } | null;
}

export interface CompiledExit {
  id: string | null;
  flow: string | null;
  state: string | null;
  target: string | null;
}

export interface CompiledExpression {
  id: string | null;
  exits: CompiledExit[];
}

export interface CompiledSummary {
  semanticVersion: string | null;
  authorDigest: string | null;
  flows: Record<string, string[] | null>;
  expressions: CompiledExpression[];
  methodBindingCount: number;
}

export interface CompileResult {
  ok: boolean;
  compile?: {
    diagnostics: CompileDiagnostic[];
    compiled: CompiledSummary | null;
  };
  error?: string;
  stage?: string;
}

export interface RunBatch {
  kind: string | null;
  exitId: string | null;
  selected: string[];
  outcomeKind: string | null;
  diagnostics: string[];
}

export interface RunStep {
  kind: string | null;
  exitId: string | null;
  selected: string[];
  outcomeKind: string | null;
  conflicted: string[];
  diagnostics: string[];
}

/** 一次回合的逐回合记录。 */
export interface RunTurn {
  turn: number;
  player: string;
  before: string | null;
  after: string | null;
  /**
   * 是否**真的前进**。按实际流程实例比较，不是状态定义名——
   * `s1 → s1` 是重入、会换实例，只比状态名会把前进记成"没变"。
   */
  changed: boolean;
  /** 停止原因枚举，见 `RunSummary.stopReason`。 */
  stopReason: string;
  /** 是否因预算耗尽而停。 */
  exhausted: boolean;
  /** 是否需要停下并交回调用方（conflict / error / budget）。 */
  paused: boolean;
  /** 该回合开始/结束时的流程实例身份。 */
  instance: string;
  beforeInstance?: string;
  afterInstance?: string;
  /** 冲突的出口 id。 */
  conflicted: string[];
  diagnostics: string[];
  /** **逐步明细**，不是计数。 */
  steps: RunStep[];
  revision: number;
}

/**
 * 输入收集序列的一步（单请求演示，见设计 §3.2）。
 *
 * 字段形状与 Codex round55 的 `reference-input-sequence.json` 一致。
 * 序列**按给定顺序**逐步提交；某步被拒即停止并回传原因。
 */
export interface InputSequenceStep {
  /**
   * 目标流程。**必填**：驱动不会用请求级 `flowId` 顶替，
   * 缺了会给 `missing required field(s): flowId` 并拒绝该步。
   */
  flowId: string;
  /**
   * 声明挂的那个状态。**必填**：驱动用它核对当前绑定，
   * 缺了会拒绝——不能靠「当前态」猜作者想交到哪。
   */
  stateId: string;
  /**
   * 操作类型。**必填**：驱动不会把缺省当作 `submit`。
   * 本片只支持 `"submit"`（`withdraw` 未接，见设计收窄登记）。
   */
  op: "submit";
  /** 提交者（必须在该声明的 `participantRefs` 里）。**必填**。 */
  player: string;
  /** 该参与者填写的字段。**必填**（须为对象）。 */
  payload: Record<string, unknown>;
  /**
   * 本条请求的幂等 id（R62-02）。
   *
   * 给出时用于「同 id 重放返回首次回执、换内容/换 op 报冲突」；
   * 缺省时由 driver 按「请求级 requestId#序号」派生，同一序列重放天然同 id。
   *
   * **轮 id / 代次不在公开步骤里**：由 driver 读运行时真实上下文填入，
   * 浏览器不需要、也不应该自行生成运行轮 id。
   */
  requestId?: string;
}

/** 一步输入的回执。 */
export interface RunInputReply {
  /** 序列内下标。 */
  step: number;
  /** 该步是否被受理。 */
  ok: boolean;
  /** 受理后该轮是否已收齐（`all` 模式下所有参与者都提交）。 */
  complete?: boolean;
  /** 未齐时记下「卡在第几步」；齐时为 null。 */
  waitingAt?: number | null;
  /** 被拒时的人类可读原因。 */
  reason?: string;
}

export interface RunSummary {
  flowId: string;
  before: string | null;
  after: string | null;
  changed: boolean;
  /** 逐步摘要，按推进顺序（单次模式；回合模式为空数组）。 */
  path: RunStep[];
  /** 总步数：单次模式为路径长度，回合模式为各回合步数之和。 */
  stepCount: number;
  /**
   * 停止原因枚举：
   * - `settled`：没有出口条件成立 —— **停留，不是流程完成**
   * - `conflict`：多个出口同时成立
   * - `error`：求值出错
   * - `budget`：达到步数上限
   * - `invoked`：方法调用试玩模式，本批提交了调用（不走事件循环）
   */
  stopReason: string;
  /** 是否因预算耗尽而停（回合模式取最后一回合）。 */
  exhausted: boolean;
  /** 停止时的流程实例身份；无运行时为 null。 */
  instance: string | null;
  /**
   * 推进**前**的流程实例身份。
   *
   * 与 `changed` 配合使用：`changed` 按实例比较而不是状态名，
   * 因此 `s1 → s1` 这种重入也算前进（会换实例）。
   */
  beforeInstance?: string | null;
  /** 推进**后**的流程实例身份。 */
  afterInstance?: string | null;
  /** 回合模式下的逐回合记录；单次模式为空数组。 */
  turns: RunTurn[];
  revision: number;
  /**
   * 输入序列的逐条回执（按提交顺序）。非输入模式为空数组。
   *
   * **这是「输入真的被受理」的可见证据**：`ok` 为 true 才算进入该轮。
   */
  inputReplies: RunInputReply[];
  /**
   * 卡在序列的第几步；全部收齐或未使用输入时为 null。
   *
   * 与 `stopReason` 分开：`stopReason` 说的是**出口推进**为什么停，
   * `waitingAt` 说的是**输入**还差谁。两者含义不同，不能互相替代。
   */
  waitingAt: number | null;
  /** 本次是否已把输入锁定并冻结。 */
  sealed: boolean;
  /**
   * 冻结后的输入值，形状 `{对象id: {字段: 值}}`。
   *
   * **是封印当时的快照**：之后流程推进到新态会清掉运行时绑定，
   * 这里仍保留当时的值（否则调用方看不到「当时冻了什么」）。
   */
  sealedValues: Record<string, Record<string, unknown>>;
  /**
   * 方法调用试玩的逐条回执（按提交顺序）。
   *
   * 非试玩模式为空数组。**这是「编译通过不等于能跑」的可见证据**：
   * `status` 为 `accepted` 才算真的执行了。
   */
  invocations: RunInvocation[];
  /** 提交后的真实对象状态（区域成员 / 余额 / 每个成员的所处区域与朝向）。 */
  regions: RunRegions | Record<string, never>;
  /**
   * **运行开始之前**的真实对象状态快照（本次初始化完成、任何分支都还没执行）。
   *
   * 与 `regions`（结束态）配对即可做真实前后对照。
   * **可选**：历史响应没有这个字段，允许省略；调用方必须按"缺前态"处理，
   * 不能拿作者定义去补。
   */
  beforeRegions?: RunRegions | Record<string, never>;
}

/** 一次方法调用的提交回执。 */
export interface RunInvocation {
  invocationSpecId: string;
  /** `accepted` / `rejected` 等，来自 `submit_invocation` 的回执状态。 */
  status: string;
  /** 被拒时的人类可读原因；接受时为空串。 */
  reason: string;
  /** 该次提交后的 revision。 */
  revision: number;
}

/** 提交后的对象状态快照。 */
export interface RunRegions {
  regions: Record<string, { members: string[]; balances: Record<string, unknown> }>;
  /** 成员 id → 所处区域与朝向。改朝向的方法（如 FACE）只能靠它看出效果。 */
  placements: Record<string, { region: string | null; facing: string | null }>;
}

export interface CompileAndRunResult extends CompileResult {
  /** 编译失败或未接线时为 null。 */
  run?: RunSummary | null;
}

export function compileAuthorPackage(
  authorPackage: object,
  options?: {
    python?: string;
    methodCatalog?: object;
    capabilityProfile?: object;
    /** 运行输入：按定义分组的字段值（单次模式）。 */
    values?: Record<string, Record<string, unknown>>;
    /** 逐回合输入（回合模式）；给了就走 `run_turns`。 */
    turnValues?: Array<Record<string, Record<string, unknown>>>;
    /**
     * 输入收集序列（单请求演示）。
     *
     * 与 `turnValues`、`invoke` **三者互斥**：同时提供时驱动报冲突并拒绝执行，
     * 不会按某一种模式静默跑下去（沿用 R41-02④ 的同一原则）。
     */
    inputSequence?: InputSequenceStep[];
  /**
   * 试玩初始化：方法调用需要接收者指向的对象真的存在。
   *
   * 区域与成员**必须在作者包里定义过**、且成员数不超过定义容量——
   * 初始化不比作者包宽松。
   */
  setup?: {
    regions: Array<{
      id: string;
      members: string[];
      ordered?: boolean;
      facing?: string;
    }>;
  };
  /**
   * 要提交的调用 id 列表（方法试玩模式）。
   *
   * 与 `turnValues`、`inputSequence` **三者互斥**：任意两个同时提供时驱动
   * **报冲突并拒绝执行**，不会按某一种模式静默跑下去（R41-02④ / DOC-H47-02）。
   * 早先这里写「本字段优先」，与驱动和规则书的实际行为不符。
   */
  invoke?: string[];
  /** 方法试玩时先进入的状态名。 */
  state?: string;
  /** 每回合/单次的步数上限。**省略**才取默认 16；显式值须为正整数。 */
  maxSteps?: number;
    /** 要推进的流程；缺省取编译产物里的第一个。 */
    flowId?: string;
  },
): Promise<CompileAndRunResult>;
