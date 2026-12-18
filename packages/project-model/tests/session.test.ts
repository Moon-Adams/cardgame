/** TASK-07 作者编辑会话测试：apply/undo/redo、引用一致性、保存重开。 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { AuthorSession } from "../src/rules-v1/session.ts";
import type { AuthorPackage } from "../src/rules-v1/types.ts";

function base(): AuthorPackage {
  return {
    schemaVersion: "0.1.2",
    semanticVersion: "1.0.0",
    packageId: "pkg",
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

test("apply and undo keeps reference consistent", () => {
  const s = new AuthorSession(base());
  s.apply({ type: "renameDefinition", id: "H", newId: "Hand" });
  assert.equal(s.current.definitions?.find((d) => d.id === "Hand")?.id, "Hand");
  // 引用同步更新
  const inv = s.current.invocations?.[0] as { receiverBinding: { instanceId: string } };
  assert.equal(inv.receiverBinding.instanceId, "Hand");
  s.undo();
  assert.equal(s.current.definitions?.find((d) => d.id === "H")?.id, "H");
  const inv2 = s.current.invocations?.[0] as { receiverBinding: { instanceId: string } };
  assert.equal(inv2.receiverBinding.instanceId, "H");
});

test("remove definition drops the calls that referenced it", () => {
  // 接收者被删除后该调用无法解析：删除定义即删除依赖它的调用。
  // 留下 `receiverBinding: null` 会产生一条不符合声明形状、又让下游以为调用还在的记录。
  const s = new AuthorSession(base());
  assert.ok((s.current.invocations ?? []).length > 0);
  s.apply({ type: "removeDefinition", id: "H" });
  assert.ok(!s.current.definitions?.some((d) => d.id === "H"));
  assert.equal((s.current.invocations ?? []).length, 0);
});

test("add duplicate rejected", () => {
  const s = new AuthorSession(base());
  assert.throws(() => s.apply({ type: "addDefinition", definition: { kind: "region", id: "H" } }));
});

test("save reopen keeps configuration", () => {
  const s = new AuthorSession(base());
  s.apply({ type: "addDefinition", definition: { kind: "region", id: "E" } });
  const exported = s.exportDocument();
  const reopened = AuthorSession.importDocument(exported);
  assert.deepEqual(reopened.current, s.current);
});

test("undo redo", () => {
  const s = new AuthorSession(base());
  s.apply({ type: "addDefinition", definition: { kind: "region", id: "E" } });
  s.undo();
  assert.ok(!s.current.definitions?.some((d) => d.id === "E"));
  s.redo();
  assert.ok(s.current.definitions?.some((d) => d.id === "E"));
});

test("rename to existing id rejected", () => {
  // QA-R3-10：改名撞既有 ID 拒绝
  const s = new AuthorSession(base());
  assert.throws(() => s.apply({ type: "renameDefinition", id: "H", newId: "D" }));
});

test("current returns defensive copy", () => {
  // QA-R3-11：current 返回深拷贝，外部修改不改变历史
  const s = new AuthorSession(base());
  const cur = s.current;
  cur.definitions![0]!.id = "MUTATED";
  assert.equal(s.current.definitions?.find((d) => d.id === "H")?.id, "H");
});

test("rename updates method parameter references", () => {
  // QA-R3-10：改名同步更新方法参数里的 target.region 引用
  const doc = base();
  doc.invocations = [{
    id: "Q", receiverBinding: { instanceId: "H" }, methodBinding: { methodId: "Z.TRANSFER" },
    parameters: [{ members: ["C9"], target: { region: "D" } }],
  }];
  const s = new AuthorSession(doc);
  s.apply({ type: "renameDefinition", id: "D", newId: "Discard" });
  const param = (s.current.invocations![0] as { parameters?: Array<{ target?: { region?: string } }> }).parameters![0]!;
  assert.equal(param.target!.region, "Discard");
});

test("update cannot change id", () => {
  // QA-R3-10：普通 update 禁止改 ID
  const s = new AuthorSession(base());
  assert.throws(() => s.apply({ type: "updateDefinition", id: "H", patch: { id: "Hand" } }));
});

function l0Full(): AuthorPackage {
  return {
    schemaVersion: "0.1.9",
    semanticVersion: "1.0.0",
    packageId: "pkg-l0",
    revision: 0,
    definitions: [
      { kind: "player", id: "p1" },
      { kind: "region", id: "H" },
      { kind: "region", id: "D" },
      { kind: "material", id: "C9" },
    ],
    invocations: [{
      id: "Q",
      actorSelector: { player: "p1" },
      receiverBinding: { instanceId: "H" },
      methodBinding: { methodId: "Z.TRANSFER" },
      parameters: [{ members: ["C9"], target: { region: "D" } }],
    }],
    initialSetup: { placements: [{ member: "C9", region: "H" }] },
  };
}

test("rename updates members, actorSelector and initialSetup", () => {
  // R03：C9/p1/H 改名后 members、actorSelector、initialSetup 同步更新
  const s = new AuthorSession(l0Full());
  s.apply({ type: "renameDefinition", id: "C9", newId: "C10" });
  const inv = s.current.invocations?.[0] as unknown as {
    actorSelector: { player: string };
    parameters: Array<{ members: string[]; target: { region: string } }>;
  };
  assert.deepEqual(inv.parameters[0]!.members, ["C10"]);
  assert.equal((s.current.initialSetup as { placements: Array<{ member: string }> }).placements[0]!.member, "C10");

  s.apply({ type: "renameDefinition", id: "p1", newId: "p2" });
  assert.equal((s.current.invocations?.[0] as unknown as { actorSelector: { player: string } }).actorSelector.player, "p2");

  s.apply({ type: "renameDefinition", id: "H", newId: "Hand" });
  const inv3 = s.current.invocations?.[0] as { receiverBinding: { instanceId: string } };
  assert.equal(inv3.receiverBinding.instanceId, "Hand");
  assert.equal((s.current.initialSetup as { placements: Array<{ region: string }> }).placements[0]!.region, "Hand");

  // 普通文本不被误改
  assert.ok(s.current.definitions?.some((d) => d.id === "D"));
});
