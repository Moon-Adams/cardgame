/**
 * R278-4：裁决请求与原因标签（纯函数，不碰内核）。
 *
 * 依据 C277/C278：`arbitrateRegionCheckpoint(sessionId, commandId,
 * {checkpointId})` 同命令重试回原回执；`pending` 有事项时状态不能报 completed。
 */
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  arbitrationItemLabel,
  arbitrationItemReason,
  arbitrationQueued,
  arbitrationSummary,
  buildArbitrateRequest,
  queueStateConsistent,
} from "../src/rules-v1/regionEventExperiment.ts";

test("裁决请求只带信封字段", () => {
  const request = buildArbitrateRequest("rs-1", "cmd-1", "ck-1");
  assert.equal(request.operation, "arbitrateRegionCheckpoint");
  assert.equal(request.sessionId, "rs-1");
  assert.equal(request.commandId, "cmd-1");
  assert.equal(request.args.checkpointId, "ck-1");
  // 不能夹带额度/冻结值/随机源
  assert.deepEqual(Object.keys(request).sort(),
                   ["args", "commandId", "operation", "sessionId"]);
});

test("获选没有原因，超额带已用/上限", () => {
  assert.equal(arbitrationItemLabel({ status: "picked" }), "获选");
  assert.equal(arbitrationItemReason({ status: "picked" }), "");
  assert.equal(
    arbitrationItemLabel({ status: "over_quota", quotaUsedBefore: 1, quotaMax: 1 }),
    "超额（已用 1/1）");
});

test("被拒要带原因", () => {
  assert.equal(arbitrationItemLabel({ status: "rejected", reason: "缺来源" }),
               "被拒：缺来源");
  assert.equal(arbitrationItemReason({ status: "rejected", reason: "缺来源" }),
               "缺来源");
});

test("未中签与被拒分开", () => {
  assert.equal(arbitrationItemLabel({ status: "outranked" }), "未中签");
  assert.notEqual(arbitrationItemLabel({ status: "outranked" }), "被拒");
});

test("pending 非空时 completed 不一致", () => {
  assert.equal(queueStateConsistent({ pending: ["ev-1"], status: "completed" }),
               false);
  assert.equal(queueStateConsistent({ pending: [], status: "completed" }), true);
  assert.equal(queueStateConsistent({ pending: ["ev-1"], status: "idle" }), true);
  assert.equal(queueStateConsistent(null), true);
});

test("queued 与摘要", () => {
  assert.deepEqual(arbitrationQueued({ queued: ["ev-1"] }), ["ev-1"]);
  assert.deepEqual(arbitrationQueued({}), []);
  assert.equal(arbitrationSummary({ ok: true, replayed: true }),
               "这个冻结点已经裁决过，沿用原结果");
  assert.equal(arbitrationSummary({ ok: true, queued: ["ev-1"],
                                    consumed: [{ amount: 1 }] }),
               "入队 1 项，扣额 1");
  assert.equal(arbitrationSummary({ ok: false,
                                    error: { stage: "revision",
                                             message: "已过期" } }),
               "revision：已过期");
});
