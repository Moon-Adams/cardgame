/**
 * 方法调用表单：读 / 校验 / 回写。
 *
 * 背景（round37）：运行端已能分派 9 个方法，但作者没有表单入口，只能手写 JSON。
 * 这里锁住最小可用的读改写，并确保**未接入的方法不会被列出来**
 * （列了也过不了编译期 `COMPILE-003`）。
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  applyInvocationForm,
  checkInvocationForm,
  editableMethods,
  listInvocations,
  readInvocationForm,
  removeInvocation,
  type CatalogMethod,
} from "../src/rules-v1/invocationForm.ts";

const CATALOG: CatalogMethod[] = [
  { methodId: "Z.TRANSFER", receiverType: "region",
    parameters: [{ name: "members", type: "bounded_set<objectRef>" },
                 { name: "target", type: "regionRef" }] },
  { methodId: "Z.FACE", receiverType: "region",
    parameters: [{ name: "member", type: "objectRef" },
                 { name: "facing", type: "enum" }] },
  { methodId: "Z.QUANTITY", receiverType: "region",
    parameters: [{ name: "quantity", type: "integer" }] },
];

const EXECUTABLE = ["Z.TRANSFER", "Z.FACE"];

function docWith(invocations: unknown): unknown {
  return { schemaVersion: "0.2.0", invocations };
}

test("editableMethods 只列运行端接入的方法", () => {
  const editable = editableMethods(CATALOG, EXECUTABLE).map((item) => item.methodId);
  assert.deepEqual(editable, ["Z.TRANSFER", "Z.FACE"]);
  assert.ok(!editable.includes("Z.QUANTITY"),
    "未接入的方法不该出现在表单里——列了也过不了编译");
});

test("readInvocationForm 摊平声明式参数", () => {
  const document = docWith([{
    id: "inv1", flowId: "main", eventId: "ev1",
    receiverBinding: { instanceId: "table", kind: "region" },
    methodBinding: { methodId: "Z.FACE" },
    parameters: [{ member: "a" }, { facing: "face_down" }],
  }]);
  const form = readInvocationForm(document, 0);
  assert.ok(form);
  assert.equal(form.id, "inv1");
  assert.equal(form.methodId, "Z.FACE");
  assert.equal(form.receiverId, "table");
  assert.equal(form.receiverKind, "region");
  assert.equal(form.parameters.member, "a");
  assert.equal(form.parameters.facing, "face_down");
});

test("readInvocationForm 对不存在的下标返回 null", () => {
  assert.equal(readInvocationForm(docWith([]), 0), null);
});

test("listInvocations 给出下标与 id", () => {
  const document = docWith([{ id: "a" }, { id: "b" }]);
  assert.deepEqual(listInvocations(document), [
    { index: 0, id: "a" }, { index: 1, id: "b" }]);
});

test("checkInvocationForm 报出必填缺失", () => {
  const problems = checkInvocationForm({
    index: -1, id: "", methodId: "", receiverId: "", receiverKind: "",
    flowId: "", eventId: "", parameters: {},
  }, null);
  assert.ok(problems.some((one) => one.includes("id")));
  assert.ok(problems.some((one) => one.includes("方法")));
  assert.ok(problems.some((one) => one.includes("接收者")));
});

test("接收者类型必须与方法的 receiverType 一致", () => {
  const problems = checkInvocationForm({
    index: -1, id: "inv1", methodId: "Z.FACE", receiverId: "table",
    receiverKind: "real_state", flowId: "main", eventId: "ev1",
    parameters: { member: "a", facing: "face_down" },
  }, CATALOG[1]);
  assert.ok(problems.some((one) => one.includes("receiverType")));
});

test("参数必须按声明填全，多填也要报", () => {
  const missing = checkInvocationForm({
    index: -1, id: "inv1", methodId: "Z.FACE", receiverId: "table",
    receiverKind: "region", flowId: "main", eventId: "ev1",
    parameters: { member: "a" },
  }, CATALOG[1]);
  assert.ok(missing.some((one) => one.includes("facing")));

  const extra = checkInvocationForm({
    index: -1, id: "inv1", methodId: "Z.FACE", receiverId: "table",
    receiverKind: "region", flowId: "main", eventId: "ev1",
    parameters: { member: "a", facing: "face_down", surprise: "x" },
  }, CATALOG[1]);
  assert.ok(extra.some((one) => one.includes("surprise")));
});

test("applyInvocationForm 新增一项并转成正式形状", () => {
  const updated = applyInvocationForm(docWith([]), {
    index: -1, id: "inv1", methodId: "Z.FACE", receiverId: "table",
    receiverKind: "region", flowId: "main", eventId: "ev1",
    parameters: { member: "a", facing: "face_down" },
  }, CATALOG[1]) as { invocations: Array<Record<string, unknown>> };

  assert.equal(updated.invocations.length, 1);
  const built = updated.invocations[0]!;
  assert.deepEqual(built.receiverBinding,
    { instanceId: "table", kind: "region" });
  assert.deepEqual(built.methodBinding, { methodId: "Z.FACE" });
  assert.deepEqual(built.parameters, [{ member: "a", facing: "face_down" }]);
});

test("applyInvocationForm 覆盖已有项而不追加", () => {
  const start = docWith([{ id: "old", methodBinding: { methodId: "Z.TRANSFER" } }]);
  const updated = applyInvocationForm(start, {
    index: 0, id: "new", methodId: "Z.FACE", receiverId: "table",
    receiverKind: "region", flowId: "main", eventId: "ev1",
    parameters: { member: "a", facing: "face_down" },
  }, CATALOG[1]) as { invocations: Array<Record<string, unknown>> };
  assert.equal(updated.invocations.length, 1);
  assert.equal(updated.invocations[0]!.id, "new");
});

test("applyInvocationForm 拒绝不合法的表单", () => {
  assert.throws(() => applyInvocationForm(docWith([]), {
    index: -1, id: "", methodId: "Z.FACE", receiverId: "table",
    receiverKind: "region", flowId: "main", eventId: "ev1",
    parameters: { member: "a", facing: "face_down" },
  }, CATALOG[1]), /id/);
});

test("整数参数按声明转成数字", () => {
  const updated = applyInvocationForm(docWith([]), {
    index: -1, id: "inv1", methodId: "Z.QUANTITY", receiverId: "table",
    receiverKind: "region", flowId: "main", eventId: "ev1",
    parameters: { quantity: "3" },
  }, CATALOG[2]) as { invocations: Array<Record<string, unknown>> };
  assert.deepEqual(updated.invocations[0]!.parameters, [{ quantity: 3 }]);

  assert.throws(() => applyInvocationForm(docWith([]), {
    index: -1, id: "inv1", methodId: "Z.QUANTITY", receiverId: "table",
    receiverKind: "region", flowId: "main", eventId: "ev1",
    parameters: { quantity: "三" },
  }, CATALOG[2]), /quantity/);
});

test("集合参数接受 JSON 数组与逗号简写", () => {
  const form = {
    index: -1, id: "inv1", methodId: "Z.TRANSFER", receiverId: "table",
    receiverKind: "region", flowId: "main", eventId: "ev1",
    parameters: { members: '["a","b"]', target: "discard" },
  };
  const fromJson = applyInvocationForm(docWith([]), form, CATALOG[0]) as
    { invocations: Array<Record<string, unknown>> };
  assert.deepEqual(fromJson.invocations[0]!.parameters,
    [{ members: ["a", "b"], target: "discard" }]);

  const comma = applyInvocationForm(docWith([]),
    { ...form, parameters: { members: "a, b", target: "discard" } },
    CATALOG[0]) as { invocations: Array<Record<string, unknown>> };
  assert.deepEqual(comma.invocations[0]!.parameters,
    [{ members: ["a", "b"], target: "discard" }]);
});

test("removeInvocation 按下标删除且不改原文档", () => {
  const start = docWith([{ id: "a" }, { id: "b" }]);
  const after = removeInvocation(start, 0) as { invocations: Array<Record<string, unknown>> };
  assert.deepEqual(after.invocations.map((one) => one.id), ["b"]);
  // 入参未被修改
  assert.deepEqual((start as { invocations: Array<Record<string, unknown>> })
    .invocations.map((one) => one.id), ["a", "b"]);
});

test("removeInvocation 对越界下标是空操作", () => {
  const start = docWith([{ id: "a" }]);
  assert.deepEqual(removeInvocation(start, 5), start);
});
