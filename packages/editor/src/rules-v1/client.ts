/** 编辑器客户端契约（TASK-08）：按钮/出牌绑定同一方法契约。

从 AuthorPackage 的 invocation 配置构造统一的 InvocationRequest，与权威服务的
I2 契约对齐；响应形状与 Python MatchService/编译器对齐。UI 面板与浏览器验证在
后续按 C/E 浏览器操作取证。
 */
import type { AuthorPackage } from "@cardgame/project-model/rules-v1";

export interface InvocationRequest {
  requestId: string;
  matchId: string;
  stateInstance: string;
  invocationSpecId: string;
  batchId?: string;
  inputVersion?: number;
  params?: Record<string, unknown>;
  viewGeneration?: number;
}

export interface InputReceipt {
  requestId: string;
  status: "accepted" | "rejected" | "conflict";
  acceptedVersion?: number;
  publicReason?: string;
  executionRef?: string;
}

export interface CompileResponse {
  compiledPackage?: unknown;
  diagnostics: Array<{ code: string; severity: string; message: string }>;
}

export interface PlayerView {
  matchId: string;
  observerRef: { matchId: string; kind: string; instanceId: string };
  revision: number;
  viewGeneration: number;
  phase?: string;
  visibleRegions?: unknown[];
}

// 跨会话命名空间（模块加载时生成，含时间戳+随机），避免重新加载后请求号重复（QA-R3-12）
const namespace = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
let requestSeq = 0;

/** 可信调用上下文：当前投影的状态实例、输入版本、视图代次及可选批次（R04）。 */
export interface InvocationContext {
  stateInstance: string;
  inputVersion: number;
  viewGeneration: number;
  batchId?: string;
}

/** 从作者配置构造一次调用请求；按钮、点击、拖拽复用此契约。 */
export function buildInvocation(
  pkg: AuthorPackage,
  matchId: string,
  invocationSpecId: string,
  params: Record<string, unknown>,
  context: InvocationContext,
): InvocationRequest {
  const spec = pkg.invocations?.find((i) => (i as { id: string }).id === invocationSpecId);
  if (!spec) throw new Error(`unknown invocation ${invocationSpecId}`);
  requestSeq += 1;
  return {
    requestId: `${invocationSpecId}-${matchId}-${namespace}-${requestSeq}`,
    matchId,
    stateInstance: context.stateInstance,
    invocationSpecId,
    params,
    inputVersion: context.inputVersion,
    viewGeneration: context.viewGeneration,
    ...(context.batchId !== undefined ? { batchId: context.batchId } : {}),
  };
}

/** 相同调用配置（按钮/点击/拖拽）应产出相同方法绑定（receiver + methodId）。 */
export function methodBindingOf(pkg: AuthorPackage, invocationSpecId: string): {
  receiverInstanceId: string | undefined;
  methodId: string | undefined;
} {
  const spec = pkg.invocations?.find((i) => (i as { id: string }).id === invocationSpecId);
  const receiver = (spec as { receiverBinding?: { instanceId?: string } }).receiverBinding;
  const method = (spec as { methodBinding?: { methodId?: string } }).methodBinding;
  return { receiverInstanceId: receiver?.instanceId, methodId: method?.methodId };
}
