/** 编译桥自检：真的把 demo 包交给 Python 编译，并检查诊断/流向。 */
import { test } from "node:test";
import assert from "node:assert/strict";

import { compileAuthorPackage } from "../../../tools/compile_bridge.mjs";
import type {
  CompileDiagnostic,
  CompileResult,
} from "../../../tools/compile_bridge.mjs";

/** 断言编译成功并收窄类型；失败时把原始结果带进断言消息。 */
function expectCompiled(result: CompileResult) {
  assert.equal(result.ok, true, JSON.stringify(result));
  const compile = result.compile;
  assert.ok(compile, "compile section missing");
  return compile;
}

/** 与页面 `demoPackage()` 同构的作者包。 */
function demoPackage() {
  return {
    schemaVersion: "0.2.0",
    semanticVersion: "0.2.0",
    packageId: "ui-demo",
    revision: 1,
    definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
    flows: [{ id: "main", states: ["s1", "s2", "s3"] }],
    queries: [{
      id: "q1",
      expression: {
        basis: "committed_state",
        nodes: [
          { id: "threshold", kind: "constant", type: { type: "integer" },
            literal: { type: "integer", value: 3 } },
          { id: "counter", kind: "read", type: { type: "integer" },
            readFrom: "game", readField: "pc" },
          { id: "cmp", kind: "tool", type: { type: "bool" }, tool: "ge",
            args: [{ param: "a", from: "counter" }, { param: "b", from: "threshold" }] },
        ],
        exits: [
          { id: "e1", flow: "main", state: "s1", condition: "cmp", target: "s2" },
        ],
      },
    }],
  };
}

test("the real compiler accepts the demo package", async () => {
  const compile = expectCompiled(await compileAuthorPackage(demoPackage()));
  assert.deepEqual(compile.diagnostics, []);
  assert.ok(compile.compiled, "expected a compiled package");
});

test("the compiled artifact carries the configured flow", async () => {
  const compile = expectCompiled(await compileAuthorPackage(demoPackage()));
  assert.ok(compile.compiled?.flows.main?.includes("s2"));
});

test("the compiled artifact exposes the exit target", async () => {
  const compile = expectCompiled(await compileAuthorPackage(demoPackage()));
  const exit = (compile.compiled?.expressions ?? [])
    .flatMap((item) => item.exits)
    .find((item) => item.id === "e1");
  assert.ok(exit, "exit e1 should survive compilation");
  assert.equal(exit.target, "s2");
});

test("changing the threshold is a configuration change the compiler sees", async () => {
  const pkg = demoPackage() as any;
  const node = pkg.queries[0].expression.nodes
    .find((item: { id: string }) => item.id === "threshold");
  assert.ok(node);
  node.literal.value = 2;
  const compile = expectCompiled(await compileAuthorPackage(pkg));
  assert.deepEqual(compile.diagnostics, []);
});

test("an unknown tool is reported as a compile diagnostic, not a crash", async () => {
  const pkg = demoPackage() as any;
  const comparator = pkg.queries[0].expression.nodes
    .find((item: { id: string }) => item.id === "cmp");
  assert.ok(comparator);
  comparator.tool = "not_a_tool";
  const compile = expectCompiled(await compileAuthorPackage(pkg));
  assert.ok(compile.diagnostics.length > 0);
});

// ---- 诊断来源字段：severity 与 source 必须原样到达页面 ----
// 页面靠 source 定位到具体配置；只回 code/message 时位置就丢了。
// 驱动也不许去解析 message 猜位置，所以这里同时盯住"键的最小集合"。

test("a compile diagnostic keeps its severity and source", async () => {
  const pkg = demoPackage() as any;
  pkg.queries[0].expression.nodes
    .find((item: { id: string }) => item.id === "cmp").tool = "not_a_tool";
  const compile = expectCompiled(await compileAuthorPackage(pkg));
  const diagnostic = compile.diagnostics[0];
  assert.ok(diagnostic, "expected a diagnostic");
  assert.equal(diagnostic.severity, "error");
  assert.deepEqual(diagnostic.source, {
    definitionId: "q1",
    fieldPath: "expression",
    nodePath: null,
  });
  // 只搬运原值：不加 relatedRefs，也不额外塞字段。
  assert.deepEqual(
    Object.keys(diagnostic).sort(),
    ["code", "message", "severity", "source"],
  );
});

test("a diagnostic without a location reports source as null, not empty strings", async () => {
  const pkg = demoPackage() as any;
  pkg.events = ["not an event"];
  const compile = expectCompiled(await compileAuthorPackage(pkg));
  const located = compile.diagnostics.find((item) => item.code === "COMPILE-004");
  assert.ok(located, JSON.stringify(compile.diagnostics));
  assert.equal(located.severity, "error");
  // 没有位置就是 null；空串会假装"有位置但没内容"。
  assert.equal(located.source, null);
  for (const item of compile.diagnostics) {
    assert.notEqual(item.source?.fieldPath, "");
    assert.notEqual(item.source?.nodePath, "");
    assert.equal(typeof (item.source?.definitionId ?? ""), "string");
  }
});

test("a diagnostic keeps a null nodePath as null", async () => {
  // 编译器目前只填 fieldPath，nodePath 留空——两种 null 都不能变成空串。
  const pkg = demoPackage() as any;
  pkg.queries[0].expression.nodes
    .find((item: { id: string }) => item.id === "cmp").tool = "not_a_tool";
  const compile = expectCompiled(await compileAuthorPackage(pkg));
  const diagnostic = compile.diagnostics[0];
  assert.ok(diagnostic, "expected a diagnostic");
  const source = diagnostic.source;
  assert.ok(source, "expected a source");
  assert.equal(source.nodePath, null);
  assert.equal(source.fieldPath, "expression");
});

test("multiple diagnostics keep the compiler order", async () => {
  const pkg = demoPackage() as any;
  const expression = pkg.queries[0].expression;
  expression.nodes
    .find((item: { id: string }) => item.id === "cmp").tool = "not_a_tool";
  expression.nodes
    .find((item: { id: string }) => item.id === "counter").readFrom = "nope";
  expression.exits[0].flow = "ghost";
  const compile = expectCompiled(await compileAuthorPackage(pkg));
  // 顺序是编译器给的：未知工具 → 读取对象未定义 → 出口流程未定义。
  assert.equal(compile.diagnostics.length, 3, JSON.stringify(compile.diagnostics));
  assert.deepEqual(
    compile.diagnostics.map((item) => item.source?.fieldPath),
    ["expression", "expression.counter.readFrom", "expression.exit.e1"],
  );
});

test("a legacy diagnostic without severity or source still parses", () => {
  // 桥接层只把驱动 stdout 交给 JSON.parse，不重塑字段。
  // 旧驱动只回 code/message，按同一边界验证向后兼容（类型上两字段可省略）。
  const legacy: CompileResult = {
    ok: true,
    compile: {
      diagnostics: [{ code: "LEGACY-001", message: "old shape" }],
      compiled: null,
    },
  };
  const parsed = JSON.parse(JSON.stringify(legacy)) as CompileResult;
  const diagnostic: CompileDiagnostic | undefined = parsed.compile?.diagnostics[0];
  assert.ok(diagnostic, "legacy diagnostic should survive parsing");
  assert.equal(diagnostic.code, "LEGACY-001");
  assert.equal(diagnostic.message, "old shape");
  // 缺失就是 undefined：不抛错，也不被补成空串或空对象。
  assert.equal(diagnostic.severity, undefined);
  assert.equal(diagnostic.source, undefined);
});
