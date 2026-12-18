/**
 * 载入 → 保存 → 重载 → 再试玩（round41 的完整时序）。
 *
 * round76 我只验了「示例包能载入并执行」，round73 验的是条件示例的重载复位。
 * **中间这段没验**：载入方法示例后重载，示例包还在不在、还能不能试玩。
 *
 * 这一段容易坏，因为重载会走 `page.reload(state)` 重建状态，
 * 而示例包的定义/事件/调用都在文档里——任何一处没被保留，试玩就断。
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

import * as invocation from "../src/rules-v1/invocationForm.ts";
import * as expressionForm from "../src/rules-v1/expressionForm.ts";
import * as capacitySelection from "../src/rules-v1/capacitySelection.ts";
// 用**真实的** pageState 而不是替身：替身会造出产品里不存在的状态
import * as pageState from "../src/rules-v1/pageState.ts";
import * as projectAssets from "../src/rules-v1/projectAssets.ts";
import * as projectAssetView from "../src/rules-v1/projectAssetView.ts";
import { injectFormDeps as realInjectFormDeps }
  from "../src/rules-v1/conditionForm.ts";

class FakeElement {
  tagName: string;
  children: FakeElement[];
  textContent: string;
  value: string;
  selected: boolean;
  disabled: boolean;
  style: Record<string, unknown>;
  listeners: Record<string, Array<(event: unknown) => void>>;
  dataset: Record<string, string>;
  _innerHTML: string;

  constructor(tagName: string) {
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.textContent = "";
    this.value = "";
    this.selected = false;
    this.disabled = false;
    this.style = {};
    this.listeners = {};
    this.dataset = {};
    this._innerHTML = "";
  }
  get options(): FakeElement[] {
    return this.children.filter((child) => child.tagName === "OPTION");
  }
  get innerHTML(): string { return this._innerHTML; }
  set innerHTML(value: string) {
    this._innerHTML = value;
    if (value === "") this.children = [];
  }
  append(child: FakeElement): void { this.children.push(child); }
  addEventListener(type: string, handler: (event: unknown) => void): void {
    (this.listeners[type] ??= []).push(handler);
  }
  fire(type: string): void {
    for (const handler of this.listeners[type] ?? []) handler({ target: this });
  }
  click(): void { this.fire("click"); }
  labels(): string[] { return this.options.map((option) => option.textContent); }
  querySelectorAll(selector: string): FakeElement[] {
    const wantParam = /\[data-param\]/.test(selector);
    const found: FakeElement[] = [];
    const walk = (node: FakeElement) => {
      for (const child of node.children) {
        if (wantParam && child.dataset && child.dataset.param) found.push(child);
        walk(child);
      }
    };
    walk(this);
    return found;
  }
}

const html = readFileSync(new URL("../public/index.html", import.meta.url), "utf8");
const TAGS = new Map<string, string>();
const DEFAULTS = new Map<string, string>();
{
  const pattern = /<(select|input|button|span|pre|div|h3|p)([^>]*\bid="([^"]+)"[^>]*)>/gi;
  let match;
  while ((match = pattern.exec(html)) !== null) {
    TAGS.set(match[3]!, match[1]!.toLowerCase());
    const value = /\bvalue="([^"]*)"/.exec(match[2]!);
    if (value) DEFAULTS.set(match[3]!, value[1]!);
  }
}

interface PendingCall {
  url: string;
  body: Record<string, unknown> | null;
  resolve: (value: unknown) => void;
}

const CATALOG = {
  methods: [{ methodId: "Z.FACE", receiverType: "region",
              parameters: [{ name: "member", type: "objectRef" },
                           { name: "facing", type: "enum" }] }],
  executable: ["Z.FACE"],
};

/** 条件示例包：只有 game 定义，没有区域。 */
const CONDITION_DOC = {
  schemaVersion: "0.2.0", semanticVersion: "0.2.0",
  definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
  flows: [{ id: "main", states: ["s1", "s2"] }],
  queries: [{ expression: {
    nodes: [{ id: "k", kind: "constant", type: { type: "bool" },
              literal: { type: "bool", value: true } }],
    exits: [{ id: "e1", flow: "main", state: "s1", condition: "k", target: "s2" }] } }],
};

/**
 * 换包反例的**源**样例：真实的 lt 条件包（读 pc → 比阈值 → cmp），
 * 这样阈值控件真的可编辑，才能复现「旧 form 残留」。
 */
const SWITCH_SOURCE_DOC = {
  schemaVersion: "0.2.0", semanticVersion: "0.2.0",
  packageId: "condition-demo", revision: 1,
  definitions: [{ kind: "real_state", id: "game", fields: ["pc"] }],
  flows: [{ id: "main", states: ["s1", "s2", "s3"] }],
  queries: [{ id: "q1", expression: {
    basis: "committed_state",
    nodes: [
      { id: "low_threshold", kind: "constant", type: { type: "integer" },
        literal: { type: "integer", value: 5 } },
      { id: "counter", kind: "read", type: { type: "integer" },
        readFrom: "game", readField: "pc" },
      { id: "cmp", kind: "tool", type: { type: "bool" }, tool: "lt",
        args: [{ param: "a", from: "counter" },
               { param: "b", from: "low_threshold" }] },
    ],
    exits: [
      { id: "e1", flow: "main", state: "s1", condition: "cmp", target: "s2" },
    ],
  } }],
};

function makeDocument() {
  const elements = new Map<string, FakeElement>();
  const body = new FakeElement("body");
  return {
    body, documentElement: body, listeners: {} as Record<string, unknown>,
    getElementById(id: string) {
      if (!elements.has(id)) {
        const element = new FakeElement(TAGS.get(id) ?? "div");
        const fallback = DEFAULTS.get(id);
        if (fallback !== undefined) element.value = fallback;
        elements.set(id, element);
      }
      return elements.get(id)!;
    },
    createElement(tag: string) { return new FakeElement(tag); },
    addEventListener(type: string, handler: unknown) {
      (this.listeners as Record<string, unknown>)[type] = handler;
    },
  };
}

function boot(sourceDoc: unknown = CONDITION_DOC) {
  const pending: PendingCall[] = [];
  const document = makeDocument();
  // 保存的文档：reload 会从 `state.document` 恢复，这里模拟「已保存」
  const pageStub = {
    COMPARATORS: ["lt", "ge"],
    methodDemoPackage() {
      return {
        schemaVersion: "0.2.0", semanticVersion: "0.2.0",
        packageId: "demo-method", revision: 1,
        definitions: [
          { kind: "real_state", id: "game", fields: ["pc"] },
          { kind: "region", id: "table", fields: ["members"],
            body: { capacities: { members: 8 } } },
          { kind: "card", id: "a" }, { kind: "card", id: "b" },
          { kind: "card", id: "c" },
        ],
        flows: [{ id: "main", states: ["s1", "s2"] }],
        queries: [{ id: "q1", expression: {
          basis: "committed_state",
          nodes: [{ id: "always", kind: "constant", type: { type: "bool" },
                    literal: { type: "bool", value: true } }],
          exits: [{ id: "go", flow: "main", state: "s1",
                    condition: "always", target: "s2" }] } }],
        events: [{ id: "ev1", priority: 1, flowId: "main",
                   binding: { state: "s1" }, control: { transition: "s2" } }],
        invocations: [{
          id: "flipB", flowId: "main", eventId: "ev1",
          receiverBinding: { instanceId: "table", kind: "region" },
          methodBinding: { methodId: "Z.FACE" },
          parameters: [{ member: "b" }, { facing: "face_down" }],
        }],
      };
    },
    // 有参 = 换包（走真实 open 从新包重建）；无参 = 页面启动（用本测试样例）
    open: (documentArg?: unknown): unknown => (
      documentArg === undefined
        ? pageState.open(sourceDoc as never)
        : pageState.open(documentArg as never)),
    selectExit: pageState.selectExit,
    // 流程排序走真实纯适配（R48-04）
    editFlowOrder: pageState.editFlowOrder,
    editRegionMemberCapacity: pageState.editRegionMemberCapacity,
    edit: pageState.edit,
    reload: pageState.reload,
    currentThreshold() { return 5; },
    executableMethods() { return CATALOG.executable; },
    injectExecutableMethods() {},
  };

  const sandbox = {
    document, window: {},
    fetch: (url: string, init?: { body?: unknown }) => {
      if (String(url).includes("/api/method-catalog")) {
        return Promise.resolve({ ok: true, json: async () => CATALOG });
      }
      if (String(url).includes("/api/")) {
        const body = init?.body ? JSON.parse(String(init.body))
          : null;
        return new Promise((resolve) => pending.push({ url, body, resolve }));
      }
      return Promise.resolve({ ok: true, json: async () => ({ tools: {} }) });
    },
    page: pageStub, injectFormDeps: realInjectFormDeps, invocation, capacitySelection,
    expressionForm, projectAssets, projectAssetView,
    JSON, Number, String, Boolean, Array, Object, Math, console,
  };
  (sandbox as Record<string, unknown>).globalThis = sandbox;

  const script = html.match(/<script type="module">([\s\S]*?)<\/script>/)![1]!
    .replace(/^\s*import .*$/gm, "");
  vm.createContext(sandbox as unknown as object);
  vm.runInContext(`(async () => {\n${script}\n})()`, sandbox as unknown as object,
                  { filename: "page.js" });
  return { document, pending };
}

const settle = async (rounds = 6) => {
  for (let index = 0; index < rounds; index += 1) {
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
};

function drain(pending: PendingCall[]) {
  for (const item of pending.splice(0)) {
    item.resolve({ ok: true, json: async () => (
      String(item.url).includes("validate-expression")
        ? { problems: [] }
        : { ok: true, compile: { diagnostics: [], compiled: {
              authorDigest: "x", flows: {}, expressions: [] } },
            run: { flowId: "main", before: "s1", after: "s1", changed: false,
                   beforeInstance: "main#1", afterInstance: "main#1",
                   stopReason: "invoked", exhausted: false, instance: "main#1",
                   path: [], stepCount: 0,
                   invocations: [{ invocationSpecId: "flipB",
                                   status: "accepted", reason: "", revision: 1 }],
                   regions: { regions: { table: { members: ["a", "b", "c"],
                                                 balances: {} } },
                              placements: {
                                a: { region: "table", facing: "face_up" },
                                b: { region: "table", facing: "face_down" },
                                c: { region: "table", facing: "face_up" } } } } }) });
  }
}

test("载入方法示例后重载，示例包与调用都还在", async () => {
  const { document, pending } = boot();
  await settle();

  document.getElementById("loadMethodDemo").click();
  await settle();
  drain(pending);

  const before = JSON.parse(document.getElementById("doc").textContent);
  assert.equal(before.packageId, "demo-method", "载入后应是方法示例包");
  assert.equal(before.invocations.length, 1, "示例包应带一条调用");

  // 保存 → 重载
  document.getElementById("reload").click();
  await settle();
  drain(pending);

  const after = JSON.parse(document.getElementById("doc").textContent);
  assert.equal(after.packageId, "demo-method", "重载后示例包丢了");
  assert.deepEqual(after.invocations.map((one: { id: string }) => one.id),
    ["flipB"], "重载后调用丢了");
  assert.ok(after.events?.length === 1, "重载后事件定义丢了");
  assert.ok(after.definitions.some(
    (one: { id: string }) => one.id === "table"), "重载后区域定义丢了");
});

test("重载后仍能发出带 setup 与 invoke 的试玩请求", async () => {
  const { document, pending } = boot();
  await settle();

  document.getElementById("loadMethodDemo").click();
  await settle();
  drain(pending);

  document.getElementById("reload").click();
  await settle();
  drain(pending);

  // 重载后要给出口才能编译/试玩。
  // 方法示例的 `go` 是**常量布尔出口**，没有阈值可编辑，
  // 所以**不走 apply**——对它 apply 会强行填空阈值并产生
  // `threshold is required`，那是测试流程错，不是产品缺陷。
  document.getElementById("exit").value = "go";
  document.getElementById("exit").fire("change");
  await settle();
  assert.equal(document.getElementById("exit").value, "go",
    "反例需要真的选中那个出口");

  // 选调用必须在 render 之后
  document.getElementById("setupRegion").value = "table";
  document.getElementById("setupMembers").value = "a,b,c";
  const select = document.getElementById("setupInvoke");
  select.value = "flipB";
  await settle();

  pending.length = 0;
  document.getElementById("run").click();
  await settle();

  const calls = pending.filter((item) => item.url.includes("/api/compile"));
  assert.equal(calls.length, 1, `重载后应能发 1 个试玩请求，实际 ${calls.length}`);
  const sent = calls[0]!.body as Record<string, unknown> | null;
  assert.ok(sent, "试玩请求没有发送体");
  if (!sent) return;

  const invoke = sent.invoke as string[] | undefined;
  assert.ok(invoke && invoke.includes("flipB"),
    `请求应带 invoke=[flipB]，实际 ${JSON.stringify(sent.invoke)}`);
  const setup = sent.setup as { regions?: Array<Record<string, unknown>> } | undefined;
  assert.ok(setup?.regions?.length === 1, "请求应带 1 个区域的 setup");
  // 页面不该自己给容量：初始化以作者定义为准
  assert.ok(!("capacity" in (setup!.regions![0]!)),
    `页面不该传 capacity，实际 ${JSON.stringify(setup!.regions![0])}`);
  drain(pending);
  await settle();
});

test("未选调用时普通条件试玩不带 setup", async () => {
  const { document, pending } = boot();
  await settle();

  document.getElementById("exit").value = "e1";
  document.getElementById("exit").fire("change");
  await settle();
  document.getElementById("thr").value = "5";
  document.getElementById("thr").fire("input");
  await settle();
  document.getElementById("apply").click();
  await settle();
  drain(pending);

  // 区域/成员框保持默认值（table / a,b,c），但**不选调用**
  document.getElementById("setupInvoke").value = "";
  document.getElementById("pc").value = "1";
  await settle();

  pending.length = 0;
  document.getElementById("run").click();
  await settle();

  const calls = pending.filter((item) => item.url.includes("/api/compile"));
  assert.equal(calls.length, 1, "条件试玩应发出请求");
  const sent = calls[0]!.body as Record<string, unknown> | null;
  assert.ok(sent, "请求没有发送体");
  if (!sent) return;
  // R41-01：普通条件分支不拼 setup，否则只有 game 定义的条件包会被拒
  assert.equal(sent.setup, undefined,
    `条件试玩不该带 setup，实际 ${JSON.stringify(sent.setup)}`);
  assert.equal(sent.invoke, undefined, "条件试玩不该带 invoke");
  drain(pending);
  await settle();
});

test("已选条件出口并输入阈值后换包：旧表单不得残留", async () => {
  // 从**真实 lt 条件包**起步：阈值控件可编辑，才能复现旧 form 残留
  const { document, pending } = boot(SWITCH_SOURCE_DOC);
  await settle();

  // ① 普通条件页：选 e1，输入阈值 2 **未应用**
  document.getElementById("exit").value = "e1";
  document.getElementById("exit").fire("change");
  await settle();
  const thr = document.getElementById("thr");
  thr.value = "2";
  thr.fire("input");
  await settle();
  assert.equal(thr.value, "2", "前置：未应用输入应保留");

  // ② R125：**首次点击被拒绝**——带未应用阈值时不许换包
  const beforeSwap = document.getElementById("doc").textContent;
  document.getElementById("loadMethodDemo").click();
  await settle();
  assert.equal(document.getElementById("doc").textContent, beforeSwap,
    "R125：有未应用草稿时**不得换包**");
  assert.match(String(document.getElementById("projectFileNotice").textContent),
    /未应用的草稿/, "R125：必须点名未应用草稿");
  assert.equal(document.getElementById("thr").value, "2",
    "R125：被拒绝后未应用输入必须保留");

  // ③ R125：**明确放弃**后再换包 → 成功（原有断言保持不变）
  // 用既有「保存并重载」作为**明确放弃**路径：它的语义正是丢弃表单草稿
  document.getElementById("reload").click();
  await settle();
  document.getElementById("loadMethodDemo").click();
  await settle();
  drain(pending);

  // ④ 新包只有 always/go：阈值控件应**禁用**，且不再持有旧值语义
  const after = JSON.parse(document.getElementById("doc").textContent);
  const nodeIds = (after.queries?.[0]?.expression?.nodes ?? [])
    .map((node: { id: string }) => node.id);
  assert.deepEqual(nodeIds, ["always"], `新包应只有 always 节点，实际 ${nodeIds}`);
  assert.ok(!nodeIds.includes("cmp"), "新包不该有旧的 cmp 节点");

  assert.equal(document.getElementById("thr").disabled, true,
    "常量出口没有阈值可编，阈值控件必须禁用");
  assert.equal(document.getElementById("cmp").disabled, true,
    "比较符控件也应禁用");

  // ④ 点「应用编辑」不得产生 compare node cmp not found
  pending.length = 0;
  document.getElementById("apply").click();
  await settle();
  drain(pending);
  const diag = document.getElementById("diag").textContent;
  assert.ok(!String(diag).includes("compare node"),
    `不该出现旧节点的诊断，实际 ${JSON.stringify(diag)}`);

  // ⑤ 方法仍可实际运行
  document.getElementById("setupRegion").value = "table";
  document.getElementById("setupMembers").value = "a,b,c";
  await settle();
  const select = document.getElementById("setupInvoke");
  select.value = "flipB";
  await settle();
  pending.length = 0;
  document.getElementById("run").click();
  await settle();
  const calls = pending.filter((item) => item.url.includes("/api/compile"));
  assert.equal(calls.length, 1, `换包后方法应可运行，实际请求 ${calls.length}`);
  const sent = calls[0]!.body as Record<string, unknown> | null;
  assert.ok(sent, "试玩请求没有发送体");
  if (sent) {
    const invoke = sent.invoke as string[] | undefined;
    assert.ok(invoke?.includes("flipB"), `请求应带 invoke=[flipB]`);
  }
  drain(pending);
  await settle();
});

test("换包后旧包的未应用阈值输入被丢弃（显式操作）", async () => {
  const { document, pending } = boot(SWITCH_SOURCE_DOC);
  await settle();

  document.getElementById("exit").value = "e1";
  document.getElementById("exit").fire("change");
  await settle();
  document.getElementById("thr").value = "7";
  document.getElementById("thr").fire("input");
  await settle();

  // R125：**首次点击被拒绝**
  const beforeSwap2 = document.getElementById("doc").textContent;
  document.getElementById("loadMethodDemo").click();
  await settle();
  assert.equal(document.getElementById("doc").textContent, beforeSwap2,
    "R125：有未应用草稿时不得换包");

  // R125：**明确放弃**后才成功换包
  // 用既有「保存并重载」作为**明确放弃**路径：它的语义正是丢弃表单草稿
  document.getElementById("reload").click();
  await settle();
  document.getElementById("loadMethodDemo").click();
  await settle();
  drain(pending);

  // 换包是明确丢弃旧草稿：之后应可直接编译（不再被旧未应用输入挡住）
  pending.length = 0;
  document.getElementById("compile").click();
  await settle();
  const calls = pending.filter((item) => item.url.includes("/api/compile"));
  assert.equal(calls.length, 1,
    `换包后旧草稿应已丢弃，编译应放行，实际请求 ${calls.length}`);
  drain(pending);
  await settle();
});


test("流程排序：上移后预览入口变化，应用后才写进文档", async () => {
  const { document: dom, pending } = boot(SWITCH_SOURCE_DOC);
  await settle();

  // 该样例流程为 s1/s2/s3，首项即入口
  assert.equal(dom.getElementById("flowEntry").textContent, "s1",
    "初始入口应是首项 s1");
  const before = JSON.parse(dom.getElementById("doc").textContent);
  const flowBefore = before.flows[0].states;

  // 选中末项（s3）连续上移两次 → s3 到首位
  const list = dom.getElementById("flowStates");
  list.value = "2";
  list.fire("change");
  await settle();
  dom.getElementById("flowUp").click();
  await settle();
  dom.getElementById("flowUp").click();
  await settle();

  assert.equal(dom.getElementById("flowEntry").textContent, "s3",
    "预览入口应变成 s3");
  // 未应用：document 仍是原顺序
  const midway = JSON.parse(dom.getElementById("doc").textContent);
  assert.deepEqual(midway.flows[0].states, flowBefore,
    "未应用时文档不能被改动");

  // 未应用必须阻止运行
  pending.length = 0;
  dom.getElementById("run").click();
  await settle();
  assert.equal(pending.filter((item) => item.url.includes("/api/compile")).length,
    0, "流程有未应用排序时必须阻止运行");

  // 应用
  dom.getElementById("flowApply").click();
  await settle();
  drain(pending);

  const after = JSON.parse(dom.getElementById("doc").textContent);
  assert.deepEqual(after.flows[0].states, ["s3", "s1", "s2"],
    `应用后文档应为 s3/s1/s2，实际 ${JSON.stringify(after.flows[0].states)}`);
  assert.equal(dom.getElementById("flowEntry").textContent, "s3");
  // 同一份 JSON 仍可编译
  pending.length = 0;
  dom.getElementById("compile").click();
  await settle();
  assert.equal(pending.filter((item) => item.url.includes("/api/compile")).length,
    1, "应用后应能编译");
  drain(pending);
  await settle();
});

test("流程排序与阈值草稿互不干扰", async () => {
  const { document: dom, pending } = boot(SWITCH_SOURCE_DOC);
  await settle();

  // ① 选出口并输入阈值 2，**不应用**
  dom.getElementById("exit").value = "e1";
  dom.getElementById("exit").fire("change");
  await settle();
  const thr = dom.getElementById("thr");
  thr.value = "2";
  thr.fire("input");
  await settle();

  // ② 只应用流程排序：条件草稿必须保留
  const list = dom.getElementById("flowStates");
  list.value = "2";
  list.fire("change");
  await settle();
  dom.getElementById("flowUp").click();
  await settle();
  dom.getElementById("flowApply").click();
  await settle();
  drain(pending);

  // 阈值草稿仍在、仍算未应用 → 必须继续阻止运行
  assert.equal(dom.getElementById("thr").value, "2",
    "应用流程不得刷掉阈值草稿");
  pending.length = 0;
  dom.getElementById("run").click();
  await settle();
  assert.equal(pending.filter((item) => item.url.includes("/api/compile")).length,
    0, "阈值未应用时仍必须阻止运行");
});


test("流程区：显示的顺序与点击移动的是同一套", async () => {
  const { document: dom, pending } = boot(SWITCH_SOURCE_DOC);
  await settle();

  const list = dom.getElementById("flowStates");
  // 显示出来的顺序必须来自已应用文档
  const shown = () => Array.from(
    { length: list.options.length },
    (_, index) => list.options[index]!.textContent);
  assert.deepEqual(shown(), ["0: s1", "1: s2", "2: s3"],
    "初始应显示已应用顺序");

  // 选中显示的末项（s3）并上移：**移动的必须是显示的 s3**
  list.value = "2";
  list.fire("change");
  await settle();
  dom.getElementById("flowUp").click();
  await settle();

  assert.deepEqual(shown(), ["0: s1", "1: s3", "2: s2"],
    `显示应与操作同源，实际 ${JSON.stringify(shown())}`);
  assert.equal(dom.getElementById("flowEntry").textContent, "s1",
    "入口仍是首项 s1（只是换了相邻两项）");

  // 再上移一次：被移动的仍是同一项（s3）
  list.value = "1";
  list.fire("change");
  await settle();
  dom.getElementById("flowUp").click();
  await settle();
  assert.equal(dom.getElementById("flowEntry").textContent, "s3",
    "s3 移到首位后入口应变成 s3");
  assert.deepEqual(shown(), ["0: s3", "1: s1", "2: s2"],
    `实际 ${JSON.stringify(shown())}`);

  drain(pending);
  await settle();
});


test("容量区：显示 8，输入 03 应用后显示 3，重载仍 3", async () => {
  const { document: dom, pending } = boot(pageState.methodDemoPackage());
  await settle();

  // 方法示例包有 region table，容量 8
  assert.equal(dom.getElementById("regionCapacityId").textContent, "table");
  assert.equal(dom.getElementById("regionCapacityValue").value, "8",
    "应显示已应用的容量 8");

  // 输入 03（数值等价写法，R50-01 起应被接受）
  const input = dom.getElementById("regionCapacityValue");
  input.value = "03";
  input.fire("input");
  await settle();

  // 未应用：不能编译/运行
  pending.length = 0;
  dom.getElementById("compile").click();
  await settle();
  assert.equal(pending.filter((item) => item.url.includes("/api/compile")).length,
    0, "容量未应用时必须阻止编译");

  // 应用
  pending.length = 0;
  dom.getElementById("regionCapacityApply").click();
  await settle();
  drain(pending);

  assert.equal(dom.getElementById("regionCapacityValue").value, "3",
    "应用后应显示规范数字 3");

  const saved = JSON.parse(dom.getElementById("doc").textContent);
  const table = saved.definitions.find((one: { id: string }) => one.id === "table");
  assert.equal(table.body.capacities.members, 3, "文档应保存 3");

  // 保存重载后仍 3
  dom.getElementById("reload").click();
  await settle();
  drain(pending);
  assert.equal(dom.getElementById("regionCapacityValue").value, "3",
    "重载后应仍是 3");
});

test("容量区：应用不清条件表单草稿", async () => {
  const { document: dom, pending } = boot(SWITCH_SOURCE_DOC);
  await settle();

  // 条件表单：选出口、输入阈值 2，不应用
  dom.getElementById("exit").value = "e1";
  dom.getElementById("exit").fire("change");
  await settle();
  const thr = dom.getElementById("thr");
  thr.value = "2";
  thr.fire("input");
  await settle();

  // 条件示例包没有可编辑容量的区域 → 本区应说明且禁用
  const input = dom.getElementById("regionCapacityValue");
  assert.equal(input.disabled, true,
    "没有可编辑容量的区域时本区应禁用");
  assert.match(dom.getElementById("regionCapacityNotice").textContent,
    /没有可编辑成员容量/);

  // 条件草稿仍在
  assert.equal(dom.getElementById("thr").value, "2",
    "容量区不得清掉条件草稿");

  // 运行仍被阻止（条件未应用）
  pending.length = 0;
  dom.getElementById("run").click();
  await settle();
  assert.equal(pending.filter((item) => item.url.includes("/api/compile")).length,
    0, "条件未应用时仍必须阻止运行");
});


test("容量区：输入非法时只写本区诊断，保留草稿与文档", async () => {
  const { document: dom, pending } = boot(pageState.methodDemoPackage());
  await settle();

  const input = dom.getElementById("regionCapacityValue");
  const before = dom.getElementById("doc").textContent;

  // 输入负数（真非法）并应用
  input.value = "-1";
  input.fire("input");
  await settle();
  dom.getElementById("regionCapacityApply").click();
  await settle();

  // ① 本区诊断出现
  const notice = dom.getElementById("regionCapacityNotice").textContent;
  assert.match(notice, /非负整数|members/i,
    `应显示本区诊断，实际 ${JSON.stringify(notice)}`);

  // ② 草稿保留（作者输入不丢，可继续改）
  assert.equal(dom.getElementById("regionCapacityValue").value, "-1",
    "失败后应保留作者输入，不能清空");

  // ③ document 未被改动
  assert.equal(dom.getElementById("doc").textContent, before,
    "失败不得改动作者文档");

  // ④ 仍是未应用状态 → 编译/运行都该被阻止
  pending.length = 0;
  dom.getElementById("compile").click();
  await settle();
  assert.equal(pending.filter((item) => item.url.includes("/api/compile")).length,
    0, "诊断未消除时必须阻止编译");

  // ⑤ 改成合法值仍能成功（草稿未被污染）
  input.value = "4";
  input.fire("input");
  await settle();
  dom.getElementById("regionCapacityApply").click();
  await settle();
  drain(pending);
  assert.equal(dom.getElementById("regionCapacityValue").value, "4",
    "改正后应能成功应用");
  const saved = JSON.parse(dom.getElementById("doc").textContent);
  const table = saved.definitions.find((one: { id: string }) => one.id === "table");
  assert.equal(table.body.capacities.members, 4);
});
