/**
 * R173 后置 72 第 1 步：本地实验桥的类型声明。
 *
 * 与 `region_event_bridge.mjs` 一一对应；字段名沿用 71 worker 的协议
 * （`requestId` 由桥内部生成，页面用 `commandId` 保证幂等）。
 */

/** 一次实验事项（本次调试输入，**不是**已保存的作者配置）。 */
export interface RegionEventExperimentEntry {
  eventId: string;
  /** 支付段：调用的**原始 id 列表**，次序与重复原样保留。 */
  paymentInvocationIds: string[];
  /** 结果段：同上。 */
  resultInvocationIds: string[];
}

/** `open` 的完整请求（工具协议 v1）。 */
export interface RegionEventOpenPayload {
  package: object;
  setup?: object;
  entries: RegionEventExperimentEntry[];
  breakpoints?: string[];
  flowId?: string;
  players?: string[];
}

/** 桥的请求消息。 */
export interface RegionEventBridgeMessage {
  operation: "open" | "step" | "run" | "breakpoints" | "status" | "close";
  payload?: RegionEventOpenPayload;
  sessionId?: string;
  commandId?: string;
  args?: Record<string, unknown>;
}

/** 一次事项的执行记录（直接对应 70 的 dataclass）。 */
export interface RegionEventTraceEntry {
  instanceId: string;
  eventId: string;
  phase: "completed" | "failed";
  segmentStatus: string;
  facts: Array<Record<string, unknown>>;
  diagnostic: Record<string, unknown> | null;
  beforeRevision: number;
  afterRevision: number;
  pendingAfter: number;
}

/** 会话快照 / 命令响应。 */
export interface RegionEventReply {
  protocolVersion: number;
  ok: boolean;
  requestId: string | null;
  stage?: string;
  error?: string;
  sessionId?: string;
  authorDigest?: string;
  matchId?: string;
  status?: string;
  revision?: number;
  flowStates?: Record<string, string>;
  flowInstances?: Record<string, string>;
  pending?: Array<{ itemId: string; eventId: string | null }>;
  active?: string | null;
  regions?: {
    regions: Record<string, { members: string[]; balances: Record<string, unknown> }>;
    placements: Record<string, { region: string | null; facing: string | null }>;
  };
  trace?: RegionEventTraceEntry[];
  traceAll?: RegionEventTraceEntry[];
  closed?: boolean;
  diagnostics?: Array<Record<string, unknown>>;
}

export interface RegionEventBridge {
  request(message: RegionEventBridgeMessage): Promise<RegionEventReply>;
  close(): void;
}

export function createRegionEventBridge(options: {
  python?: string;
  root: string;
}): RegionEventBridge;
