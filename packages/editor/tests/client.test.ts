/** TASK-08 客户端契约测试：按钮/出牌绑定同一方法契约 + 真实上下文（R04）。 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { buildInvocation, methodBindingOf } from "../src/rules-v1/client.ts";
import type { AuthorPackage } from "@cardgame/project-model/rules-v1";

function l0(): AuthorPackage {
  return {
    schemaVersion: "0.1.2",
    semanticVersion: "1.0.0",
    packageId: "pkg-l0",
    revision: 0,
    definitions: [
      { kind: "region", id: "H" },
      { kind: "region", id: "D" },
      { kind: "material", id: "C9" },
    ],
    invocations: [
      { id: "Q", receiverBinding: { instanceId: "H" }, methodBinding: { methodId: "Z.TRANSFER" } },
    ],
  };
}

const ctx = { stateInstance: "S_wait", inputVersion: 0, viewGeneration: 0 };

test("button and card click share method binding", () => {
  const pkg = l0();
  const viaButton = buildInvocation(pkg, "m1", "Q", { members: ["C9"], target: "D" }, ctx);
  const viaClick = buildInvocation(pkg, "m1", "Q", { members: ["C9"], target: "D" }, ctx);
  // 同一方法契约：receiver+methodId 相同，与入口无关
  assert.equal(viaButton.invocationSpecId, "Q");
  assert.equal(viaClick.invocationSpecId, "Q");
  const binding = methodBindingOf(pkg, "Q");
  assert.equal(binding.receiverInstanceId, "H");
  assert.equal(binding.methodId, "Z.TRANSFER");
});

test("each action has unique requestId", () => {
  // QA-R3-12：不同动作生成唯一请求身份
  const pkg = l0();
  const a = buildInvocation(pkg, "m1", "Q", { members: ["C9"], target: "D" }, ctx);
  const b = buildInvocation(pkg, "m1", "Q", { members: ["C9"], target: "D" }, ctx);
  assert.notEqual(a.requestId, b.requestId);
});

test("context binds state instance and versions", () => {
  // R04：真实上下文（非零版本/第二状态/批次）原样绑定，不用固定 S_wait/0/0
  const pkg = l0();
  const req = buildInvocation(pkg, "m1", "Q", { members: ["C9"] }, {
    stateInstance: "S_play", inputVersion: 7, viewGeneration: 11, batchId: "B2",
  });
  assert.equal(req.stateInstance, "S_play");
  assert.equal(req.inputVersion, 7);
  assert.equal(req.viewGeneration, 11);
  assert.equal(req.batchId, "B2");
});

test("unknown invocation rejected", () => {
  assert.throws(() => buildInvocation(l0(), "m1", "UNKNOWN", {}, ctx));
});
