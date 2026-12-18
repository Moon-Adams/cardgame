/**
 * **事件订阅（`event.trigger`）的版本能力声明** —— 单一来源的 TS 镜像。
 *
 * PLAN（EC-NEXT-R288-TRIGGER 第 1 条）：B 发布的
 * `packages/contracts/schema/rules-v1/event-trigger-versions.json` 是
 * 「当前编辑器、独立编译器和实际运行服务共同支持的订阅格式」，四个消费者
 * 读同一份：
 *
 * 1. 项目模型（本文件的 `supportsEventTrigger`）—— 同步、纯；
 * 2. 编辑器表单 `eventTriggerForm.ts`；
 * 3. 服务端 `tools/serve_editor.mjs`（**直接读 JSON**）；
 * 4. Python `compiler/compile.py` 的 `_TRIGGER_VERSIONS`（**直接读 JSON**）。
 *
 * ### 为什么这里是"镜像"而不是直接 import
 *
 * 浏览器按 URL 直接执行项目模型的 `.ts`，Node 走 `--experimental-strip-types`，
 * 类型检查是 `tsc` —— 三条链路对 JSON 导入属性的支持不一致（实测：
 * `with { type: "json" }` 与 `assert { type: "json" }` 都过不了当前的 tsc 5.7，
 * 而 Node 22 只接受 `with`）。所以运行期用镜像常量，
 * **由 `tests/eventTriggerVersionsDrift.test.ts` 读 JSON 断言两者相等** ——
 * 谁改了 JSON 忘了改这里，测试立刻红。
 *
 * 纪律：**本模块只回答"能不能"，不回答"怎么写"** —— 字段形状由各版本已发布的
 * schema 决定；这里登记的是**产品接线范围**，不放宽旧格式。
 */

/**
 * 与 `event-trigger-versions.json` 的 `eventTrigger` **逐项相同**（顺序也相同）。
 * 改这里必须同时改 JSON，反之亦然；漂移由测试拦。
 */
export const EVENT_TRIGGER_VERSIONS: readonly string[] = Object.freeze([
  "0.2.3",
  "0.2.4",
  "0.2.5",
  "0.2.6",
  "0.2.9",
  "0.2.11",
]);

const SUPPORTED: ReadonlySet<string> = new Set(EVENT_TRIGGER_VERSIONS);

/**
 * 该契约版本能否承载 `event.trigger`（**同步、纯**，无 I/O）。
 *
 * 未声明 / 空串 / 非字符串一律 `false` —— 与「未知版本不写入」的既有纪律一致：
 * 不认识就不写，不猜。
 */
export function supportsEventTrigger(schemaVersion: string): boolean {
  if (typeof schemaVersion !== "string" || schemaVersion === "") return false;
  return SUPPORTED.has(schemaVersion);
}

/** 诊断用的人读清单，例如 `0.2.3 / 0.2.4 / …`。 */
export function eventTriggerVersionList(): string {
  return EVENT_TRIGGER_VERSIONS.join(" / ");
}
